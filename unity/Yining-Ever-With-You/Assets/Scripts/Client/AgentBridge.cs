using System;
using System.IO;
using System.Net.Http;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using UnityEngine;

namespace Yining
{
    /// <summary>从 Unity 主线程发起异步 HTTP。仅允许本机，禁止携带记忆跨地址重定向。</summary>
    public sealed class AgentBridge : IDisposable
    {
        readonly HttpClient http;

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
            Send<object>("POST", "/v1/presentation", body, token);

        public Task Heard(Heard body, CancellationToken token) =>
            Send<object>("POST", "/v1/dates/heard", body, token);

        public Task<TurnPlan> Turn(TurnRequest request, CancellationToken token) =>
            Send<TurnPlan>("POST", "/v1/turns", request, token);

        // A plain JSON reply remains a single plan. A streamed reply carries
        // one approved opening, then the same plan with an optional suffix.
        public async Task<TurnPlan> SpokenTurn(TurnRequest body, Func<TurnPlan, Task> opening,
                                               CancellationToken token)
        {
            using var request = new HttpRequestMessage(HttpMethod.Post, "/v1/turns");
            request.Headers.Accept.ParseAdd("application/x-ndjson");
            request.Content = new StringContent(JsonUtility.ToJson(body), Encoding.UTF8, "application/json");
            using var response = await http.SendAsync(request, HttpCompletionOption.ResponseHeadersRead, token);
            if (!response.IsSuccessStatusCode)
                throw new AgentException("Agent HTTP " + (int)response.StatusCode);
            using var timeout = CancellationTokenSource.CreateLinkedTokenSource(token);
            timeout.CancelAfter(TimeSpan.FromSeconds(50));
            using var abort = timeout.Token.Register(response.Dispose);
            if (response.Content.Headers.ContentType?.MediaType != "application/x-ndjson")
            {
                await response.Content.LoadIntoBufferAsync(2 * 1024 * 1024);
                token.ThrowIfCancellationRequested();
                return JsonUtility.FromJson<TurnPlan>(await response.Content.ReadAsStringAsync())
                    ?? throw new AgentException("Agent 回傳空資料");
            }
            using var stream = await response.Content.ReadAsStreamAsync();
            using var input = new StreamReader(stream, new UTF8Encoding(false, true));
            var first = await ReadPlan(input, token);
            if (first.actions == null || first.actions.Length != 0 || first.initiative != "speak" ||
                string.IsNullOrWhiteSpace(first.speech_before))
                throw new AgentException("無效的首句");
            await opening(first);
            var final = await ReadPlan(input, token);
            ValidateExtension(first, final);
            return final;
        }

        static async Task<TurnPlan> ReadPlan(StreamReader input, CancellationToken token)
        {
            var line = await input.ReadLineAsync();
            token.ThrowIfCancellationRequested();
            if (string.IsNullOrEmpty(line) || line.Length > 65536)
                throw new AgentException("回應不完整");
            return JsonUtility.FromJson<TurnPlan>(line) ?? throw new AgentException("Agent 回傳空資料");
        }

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
            Send<ActionReceipt>("POST", "/v1/actions/results", result, token);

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

        async Task<T> Send<T>(string method, string path, object body, CancellationToken token) where T : class
        {
            using var request = new HttpRequestMessage(new HttpMethod(method), path);
            if (body != null)
                request.Content = new StringContent(JsonUtility.ToJson(body), Encoding.UTF8, "application/json");
            using var response = await http.SendAsync(request, token);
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
