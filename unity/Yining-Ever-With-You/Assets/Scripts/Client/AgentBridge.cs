using System;
using System.IO;
using System.Net.Http;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using UnityEngine;

namespace Yining
{
    [Serializable]
    internal sealed class ClientTimings
    {
        public string profile_id, session_id, turn_id;
        public int recognition_ms = -1, queue_ms = -1, reaction_ms = -1, subtitle_ms = -1, playback_ms = -1, complete_ms;
        public bool interrupted;
        readonly System.Diagnostics.Stopwatch elapsed = System.Diagnostics.Stopwatch.StartNew();
        public int Milliseconds => (int)Math.Min(elapsed.ElapsedMilliseconds, 600000L);
    }

    /// <summary>从 Unity 主线程发起异步 HTTP。仅允许本机，禁止携带记忆跨地址重定向。</summary>
    public sealed class AgentBridge : IDisposable
    {
        readonly HttpClient http;
        Task<float> sensedBudget;
        [Serializable] sealed class Capabilities { public float sensed_turn_budget_seconds = 0; }

        public AgentBridge(string address, int timeoutSeconds = 150, string slot = null)
        {
            var endpoint = new Uri(address);
            if (endpoint.Scheme != "http" || endpoint.Host != "127.0.0.1" ||
                endpoint.UserInfo.Length != 0 || endpoint.PathAndQuery != "/" || endpoint.Fragment.Length != 0)
                throw new ArgumentException("Expected http://127.0.0.1:PORT");

            http = new HttpClient(new HttpClientHandler { UseProxy = false, AllowAutoRedirect = false })
            {
                BaseAddress = endpoint,
                Timeout = TimeSpan.FromSeconds(timeoutSeconds),
                MaxResponseContentBufferSize = 2 * 1024 * 1024
            };
            if (!string.IsNullOrEmpty(slot)) http.DefaultRequestHeaders.Add("X-Yining-Save", slot);
        }

        public Task<SaveList> ListSaves(string profile, CancellationToken token) =>
            Send<SaveList>("GET", "/v1/saves?profile_id=" + Escape(profile), null, token);

        public Task<SelectedSave> OpenSave(string profile, string slot, CancellationToken token) =>
            Send<SelectedSave>("POST", "/v1/saves/open", new OpenSave { profile_id = profile, id = slot }, token);

        public Task<SelectedSave> NewSave(DateCommand command, CancellationToken token) =>
            Send<SelectedSave>("POST", "/v1/saves/new", command, token);

        static string Escape(string id) => Uri.EscapeDataString(id);

        public Task<MindView> ReadMind(string profile, CancellationToken token) =>
            Send<MindView>("GET", "/v1/state/insight?profile_id=" + Escape(profile), null, token);

        public Task<DateView> ReadDate(string profile, CancellationToken token) =>
            Send<DateView>("GET", "/v1/dates?profile_id=" + Escape(profile), null, token);

        public Task<DateView> ChangeDate(DateCommand command, CancellationToken token) =>
            Send<DateView>("POST", "/v1/dates", command, token);

        public Task Presented(Presentation body, CancellationToken token) =>
            Deliver<object>("/v1/presentation", body, token);

        public Task Heard(Heard body, CancellationToken token) =>
            Deliver<object>("/v1/dates/heard", body, token);

        public Task<TurnPlan> Turn(TurnRequest request, CancellationToken token) =>
            Deliver<TurnPlan>("/v1/turns", request, token);

        // Only endpoints whose server records the original turn/action identity
        // are eligible. Do not replay edits, calendar transitions or a new turn.
        Task<T> Deliver<T>(string path, object body, CancellationToken token) where T : class =>
            RecoverTransport(ct => Send<T>("POST", path, body, ct), token);

        static async Task<T> RecoverTransport<T>(Func<CancellationToken, Task<T>> send,
            CancellationToken token, Func<bool> started = null, Func<CancellationToken, Task<T>> recover = null)
        {
            try { return await send(token); }
            catch (Exception ex) when (!token.IsCancellationRequested && started?.Invoke() != true &&
                                       ex is HttpRequestException or IOException or OperationCanceledException)
            {
                // A response can be lost after commit. Keep both IDs, the world
                // snapshot and observations unchanged so the server can replay it.
                using var recovery = CancellationTokenSource.CreateLinkedTokenSource(token);
                recovery.CancelAfter(TimeSpan.FromSeconds(3));
                await Task.Delay(120, recovery.Token);
                return await (recover ?? send)(recovery.Token);
            }
        }

        // An older service or classic flow may need a slow local model even
        // when the room has senses. Query once per bridge, before the first turn.
        async Task<float> ReadSensedBudget()
        {
            using var deadline = new CancellationTokenSource(TimeSpan.FromSeconds(2));
            try
            {
                using var response = await http.GetAsync("/v1/capabilities", deadline.Token);
                if (!response.IsSuccessStatusCode) return 0;
                string json = await response.Content.ReadAsStringAsync();
                return JsonUtility.FromJson<Capabilities>(json)?.sensed_turn_budget_seconds ?? 0;
            }
            catch (Exception error) when (error is HttpRequestException or OperationCanceledException or ArgumentException)
            {
                // Failed discovery is not evidence of a slow classic service.
                return 18;
            }
        }

        async Task<int> RequestBudget(object body)
        {
            float seconds = body is TurnRequest request && request.world?.senses != null
                ? await (sensedBudget ??= ReadSensedBudget()) : 0;
            return RequestBudgetSeconds(body, seconds);
        }

        // The live service finishes the plan before sending HTTP headers. Add
        // six seconds for local queueing, persistence and response transfer.
        static int RequestBudgetSeconds(object body, float seconds) => body switch
        {
            TurnRequest => seconds > 0 && seconds < 144 ? (int)Math.Ceiling(seconds) + 6 : 150,
            Presentation or Yining.Heard or CancelRequest or ActionResult or null => 5,
            _ => 15
        };

        [Serializable] sealed class StreamFrame
        {
            public string type = "";
            public TurnPlan plan = null;
        }

        // Clients advertising reaction support may also receive a single
        // final plan, including a silent action, after the optional cue.
        public Task<TurnPlan> SpokenTurn(TurnRequest body, Func<TurnPlan, Task> opening,
                                         CancellationToken token, Action<ReactionCue> react = null)
        {
            bool started = false;
            Task Present(TurnPlan plan)
            {
                started = true;
                return opening(plan);
            }
            // Recover as a single committed plan. Never include local playback
            // in the network retry deadline or replay an already heard prefix.
            return RecoverTransport(ct => RequestSpokenTurn(body, Present, ct, react), token, () => started,
                ct => Send<TurnPlan>("POST", "/v1/turns", body, ct));
        }

        async Task<TurnPlan> RequestSpokenTurn(TurnRequest body, Func<TurnPlan, Task> opening,
                                                CancellationToken token, Action<ReactionCue> react)
        {
            using var request = new HttpRequestMessage(HttpMethod.Post, "/v1/turns");
            request.Headers.Accept.ParseAdd("application/x-ndjson");
            if (react != null) request.Headers.Add("X-Yining-Reaction", "1");
            request.Content = new StringContent(JsonUtility.ToJson(body), Encoding.UTF8, "application/json");
            using var timeout = CancellationTokenSource.CreateLinkedTokenSource(token);
            timeout.CancelAfter(TimeSpan.FromSeconds(await RequestBudget(body)));
            timeout.Token.ThrowIfCancellationRequested();
            using var response = await http.SendAsync(request, HttpCompletionOption.ResponseHeadersRead, timeout.Token);
            timeout.Token.ThrowIfCancellationRequested();
            if (!response.IsSuccessStatusCode)
                throw new AgentException("Agent HTTP " + (int)response.StatusCode);
            using var abort = timeout.Token.Register(response.Dispose);
            try
            {
                return await ReadSpokenReply(response, opening, timeout, react);
            }
            catch (Exception) when (timeout.IsCancellationRequested)
            {
                // Mono may surface a disposed socket as IOException during a cancelled read.
                throw new OperationCanceledException(timeout.Token);
            }
        }

        static async Task<TurnPlan> ReadSpokenReply(HttpResponseMessage response, Func<TurnPlan, Task> opening,
                                                    CancellationTokenSource timeout, Action<ReactionCue> react)
        {
            var token = timeout.Token;
            if (response.Content.Headers.ContentType?.MediaType != "application/x-ndjson")
            {
                await response.Content.LoadIntoBufferAsync(2 * 1024 * 1024);
                token.ThrowIfCancellationRequested();
                return JsonUtility.FromJson<TurnPlan>(await response.Content.ReadAsStringAsync())
                    ?? throw new AgentException("Agent 回傳空資料");
            }
            using var stream = await response.Content.ReadAsStreamAsync();
            using var input = new StreamReader(stream, new UTF8Encoding(false, true));
            string line = await ReadFrame(input, token);
            var frame = JsonUtility.FromJson<StreamFrame>(line);
            if (frame?.type == "reaction" && react != null)
            {
                react(JsonUtility.FromJson<ReactionCue>(line));
                line = await ReadFrame(input, token);
                frame = JsonUtility.FromJson<StreamFrame>(line);
            }
            if (frame?.type == "final" && react != null)
                return frame.plan ?? throw new AgentException("缺少最終回應");
            if (!string.IsNullOrEmpty(frame?.type)) throw new AgentException("不支援的回應格式");
            var first = DecodePlan(line);
            if (first.actions == null || first.actions.Length != 0 || first.initiative != "speak" ||
                string.IsNullOrWhiteSpace(first.speech_before))
                throw new AgentException("無效的首句");
            // Voice playback has its own timeout. In particular a CPU voice can
            // take longer than the network budget without invalidating a reply.
            timeout.CancelAfter(Timeout.InfiniteTimeSpan);
            await opening(first);
            token.ThrowIfCancellationRequested();
            timeout.CancelAfter(TimeSpan.FromSeconds(10));
            var final = DecodePlan(await ReadFrame(input, token));
            ValidateExtension(first, final);
            return final;
        }

        static async Task<string> ReadFrame(StreamReader input, CancellationToken token)
        {
            var line = await input.ReadLineAsync();
            token.ThrowIfCancellationRequested();
            if (line == null) throw new EndOfStreamException("Missing response frame");
            if (string.IsNullOrEmpty(line) || line.Length > 65536)
                throw new AgentException("回應不完整");
            return line;
        }

        static TurnPlan DecodePlan(string line) =>
            JsonUtility.FromJson<TurnPlan>(line) ?? throw new AgentException("Agent 回傳空資料");

        static void ValidateExtension(TurnPlan first, TurnPlan final)
        {
            string text = final.speech_before;
            if (string.IsNullOrEmpty(text) || text.Length > 1200 ||
                !text.StartsWith(first.speech_before, StringComparison.Ordinal))
                throw new AgentException("續句與首句不符");
            final.speech_before = first.speech_before;
            if (JsonUtility.ToJson(first) != JsonUtility.ToJson(final))
                throw new AgentException("續句改動了原始動作或演出");
            final.speech_before = text;
        }

        public Task<ActionReceipt> Report(ActionResult result, CancellationToken token) =>
            Deliver<ActionReceipt>("/v1/actions/results", result, token);

        public Task Cancel(string turn, string profile, string session, CancellationToken token) =>
            Send<object>("POST", "/v1/turns/" + Escape(turn) + "/cancel",
                new CancelRequest { profile_id = profile, session_id = session }, token);

        public Task<MemoryPage> Read(string profile, CancellationToken token) =>
            Send<MemoryPage>("GET", "/v1/memories?choices=true&profile_id=" + Escape(profile), null, token);

        public Task Correct(string profile, string id, string value, CancellationToken token) =>
            Send<object>("PATCH", "/v1/memories/" + Escape(id) + "?profile_id=" + Escape(profile),
                new Correction { value = value }, token);

        public Task Delete(string profile, string id, CancellationToken token) =>
            Send<object>("DELETE", "/v1/memories/" + Escape(id) + "?profile_id=" + Escape(profile), null, token);

        public Task Clear(string profile, CancellationToken token) =>
            Send<object>("POST", "/v1/memories/clear", new ClearMemories { profile_id = profile, confirm = true }, token);

        public Task Reset(string profile, CancellationToken token) =>
            Send<object>("POST", "/v1/profiles/reset", new ClearMemories { profile_id = profile, confirm = true }, token);

        public Task<TraceSummary> Trace(string profile, string turn, CancellationToken token) =>
            Send<TraceSummary>("GET", "/v1/trace/" + Escape(turn) + "?profile_id=" + Escape(profile), null, token);

        internal async Task ReportTimings(ClientTimings data)
        {
            // No retries and no dependency on this request for the next turn.
            try
            {
                using var deadline = new CancellationTokenSource(TimeSpan.FromSeconds(2));
                await Send<object>("POST", "/v1/client-timings", data, deadline.Token);
            }
            catch (Exception) { /* Older servers, switched saves and shutdown are valid. */ }
        }

        async Task<T> Send<T>(string method, string path, object body, CancellationToken token) where T : class
        {
            using var request = new HttpRequestMessage(new HttpMethod(method), path);
            if (body != null)
                request.Content = new StringContent(JsonUtility.ToJson(body), Encoding.UTF8, "application/json");
            using var timeout = CancellationTokenSource.CreateLinkedTokenSource(token);
            timeout.CancelAfter(TimeSpan.FromSeconds(await RequestBudget(body)));
            timeout.Token.ThrowIfCancellationRequested();
            using var response = await http.SendAsync(request, timeout.Token);
            timeout.Token.ThrowIfCancellationRequested();
            if (!response.IsSuccessStatusCode)
                throw new AgentException("Agent HTTP " + (int)response.StatusCode);
            if (typeof(T) == typeof(object)) return null;
            string json = await response.Content.ReadAsStringAsync();
            token.ThrowIfCancellationRequested();
            return JsonUtility.FromJson<T>(json) ?? throw new AgentException("Agent 回傳空資料");
        }

        public void Dispose() => http.Dispose();
    }

    public sealed class AgentException : Exception
    {
        public AgentException(string message) : base(message) { }
    }
}
