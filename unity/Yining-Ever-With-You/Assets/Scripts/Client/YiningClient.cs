using System;
using System.Collections.Generic;
using System.Net.Http;
using System.Threading;
using System.Threading.Tasks;
using UnityEngine;

namespace Yining
{
    /// <summary>单一对话协调器。所有入口从 Unity 主线程调用，Busy 为真时拒绝新轮。</summary>
    public sealed class YiningClient : MonoBehaviour
    {
        [SerializeField] string endpoint = "http://127.0.0.1:8765", profile = "local_demo";
        [SerializeField] YiningCharacterController character;
        [SerializeField] DemoWorld world;
        [SerializeField] Camera player;
        [SerializeField] string voiceProfile = "default";
        [SerializeField] private bool useLocalRecognition;
        [SerializeField] private string ttsEndpoint = "";

        readonly MockSpeech mock = new();
        AgentBridge bridge;
        CancellationTokenSource lifetime, turn;
        IRecognitionProvider asr;
        ISpeechPlaybackProvider speech;
        string sessionId;
        bool inFlight, editing, awaitingResult;
        bool reviewFromAsr;
        double listenStart;

        public DialogueState State { get; private set; }
        public bool Busy => inFlight || editing || State == DialogueState.Listening;
        public string Subtitle { get; private set; } = "歡迎來我家。要一起看看桌上的東西嗎？";
        public string Error { get; private set; } = "";
        public bool SubtitleOnly { get; private set; }
        public string Transcript { get; private set; } = "";
        public string LastActionStatus { get; private set; } = "";
        public string LastTargetId { get; private set; } = "";
        public string LastTurnId { get; private set; } = "";
        public string Provider { get; private set; } = "";
        public string SpeechLabel => ReferenceEquals(asr, speech) ? speech.Label : asr.Label + " / " + speech.Label;
        public bool LampOn => world.LampOn;
        public int WorldRevision => world.Revision;
        public DemoWorld World => world;
        public string DebugInfo { get; private set; } = "";
        public event Action Cleared;

        public void Initialize(Camera view, YiningCharacterController person, DemoWorld room)
        {
            player = view;
            character = person;
            world = room;
        }

        void Awake()
        {
            lifetime = new CancellationTokenSource();
            IRecognitionProvider recognizer = useLocalRecognition
                ? new LocalRecognition()
                : mock;

            ISpeechPlaybackProvider playback = string.IsNullOrWhiteSpace(ttsEndpoint)
                ? mock
                : new LocalSpeech(ttsEndpoint, localeOverride: null);

            BindSpeech(recognizer, playback);
            Configure(endpoint, profile);
        }

        void Start() => character.BindPlayer(player.transform);

        /// <summary>仅在空闲时更换本地 Agent 或存档，同时创建独立会话。</summary>
        public void Configure(string address, string profileId)
        {
            if (Busy) throw new InvalidOperationException("Busy");
            var next = new AgentBridge(address);
            bridge?.Dispose();
            bridge = next;
            endpoint = address;
            profile = profileId;
            ClearView();
        }

        void ClearView()
        {
            world?.ClearVoiceContext();
            reviewFromAsr = false;

            sessionId = Guid.NewGuid().ToString("N");

            if (LastTurnId != "" || State == DialogueState.Review)
                Subtitle = "";

            LastTurnId = LastActionStatus = LastTargetId =
                DebugInfo = Transcript = Error = "";

            SubtitleOnly = false;
            State = DialogueState.Idle;

            Cleared?.Invoke();
        }

        public void BindSpeech(IRecognitionProvider recognizer, ISpeechPlaybackProvider playback)
        {
            if (Busy) throw new InvalidOperationException("Busy");
            asr = recognizer ?? throw new ArgumentNullException(nameof(recognizer));
            speech = playback ?? throw new ArgumentNullException(nameof(playback));
        }

        public void SelectTarget(string id) => world.SelectTarget(id);

        public bool BeginListening()
        {
            if (Busy) return false;

            // 新一轮语音开始，清除上一轮锁定
            world.ClearVoiceContext();
            reviewFromAsr = false;

            Error = Transcript = "";

            try
            {
                asr.Listen();
                listenStart = Time.realtimeSinceStartupAsDouble;
                State = DialogueState.Listening;
                return true;
            }
            catch (Exception ex)
            {
                world.ClearVoiceContext();
                Recover(ex);
                return false;
            }
        }

        void Update()
        {
            if (State == DialogueState.Listening && Time.realtimeSinceStartupAsDouble > listenStart + 20)
            {
                CancelTurn();
                Error = "聆聽逾時，請重試";
            }
        }

        public void EndListening()
        {
            if (State != DialogueState.Listening) return;

            // 松开语音按键时，锁定当前指向的物品
            world.LockSelectedTargetForVoice();

            State = DialogueState.Recognizing;

            _ = Run(async token =>
            {
                try
                {
                    using var timeout =
                        CancellationTokenSource.CreateLinkedTokenSource(token);

                    timeout.CancelAfter(TimeSpan.FromSeconds(10));

                    var result = await asr.RecognizeAsync(timeout.Token);

                    timeout.Token.ThrowIfCancellationRequested();

                    if (string.IsNullOrWhiteSpace(result?.Text))
                        throw new AgentException("辨識失敗，請重試");

                    Transcript = result.Text.Trim();

                    // 保留语音输入来源标记
                    reviewFromAsr = true;

                    State = DialogueState.Review;
                }
                catch
                {
                    world.ClearVoiceContext();
                    reviewFromAsr = false;
                    throw;
                }
            });
        }

        public bool Submit(string text) => SubmitReviewed(text, null);

        // WH review request v1. The UI supplies the exact item last displayed to the user.
        public bool SubmitReviewed(string text, string whShownId)
        {
            if (Busy || !isActiveAndEnabled) return false;

            if (string.IsNullOrWhiteSpace(text))
            {
                Error = "請先輸入文字";
                return false;
            }

            // 只要当前文本来自语音识别，无论是否经过修改，
            // 都保留 asr 来源标记
            bool fromAsr =
                State == DialogueState.Review && reviewFromAsr;

            // 必须先捕获世界状态，再清除语音锁定
            WorldSnapshot snapshot = world.CaptureForTurn();
            if (fromAsr && world.HasPendingVoiceContext)
            {
                // Never reselect whatever happens to be under the controller at submission.
                string lockedId = world.VoiceLockedTarget;
                if (whShownId == null || whShownId != lockedId || snapshot.pointed_object_id != lockedId)
                {
                    Error = "指向已變更，請重新確認";
                    return false;
                }
                if (!string.IsNullOrEmpty(lockedId))
                {
                    // Explicit confirmation is a new selection of the displayed item.
                    // Preserve the actual original pointing time for the local audit log.
                    string whOriginal = snapshot.pointed_at;
                    snapshot.pointed_at = System.DateTime.UtcNow.ToString("O");
                    if (Debug.isDebugBuild)
                        Debug.Log($"[WH/Review] id={lockedId} original={whOriginal} confirmed={snapshot.pointed_at}");
                }
                else if (Debug.isDebugBuild) Debug.Log("[WH/Review] no_target");
            }

            var request = new TurnRequest
            {
                profile_id = profile,
                session_id = sessionId,

                request_id = Guid.NewGuid().ToString("N"),
                turn_id = Guid.NewGuid().ToString("N"),

                input = new TurnInput
                {
                    text = text.Trim(),
                    source = fromAsr ? "asr" : "text"
                },

                world = snapshot
            };

            // 世界快照已经保存，可以清除本轮语音上下文
            world.ClearVoiceContext();
            reviewFromAsr = false;

            LastTurnId = request.turn_id;

            Transcript = LastActionStatus = LastTargetId =
                Error = DebugInfo = "";

            SubtitleOnly = false;
            State = DialogueState.Thinking;

            _ = Run(token => Converse(request, token));

            return true;
        }
        async Task Run(Func<CancellationToken, Task> operation)
        {
            inFlight = true;
            using var source = CancellationTokenSource.CreateLinkedTokenSource(lifetime.Token);
            turn = source;
            try
            {
                await operation(source.Token);
                source.Token.ThrowIfCancellationRequested();
                if (State != DialogueState.Review) State = DialogueState.Idle;
            }
            catch (OperationCanceledException) when (source.IsCancellationRequested)
            {
                State = DialogueState.Idle;
            }
            catch (Exception ex)
            {
                if (this) Recover(ex);
            }
            finally
            {
                turn = null;
                inFlight = false;
                if (character) character.LookAtPlayer();
            }
        }

        async Task Converse(TurnRequest request, CancellationToken token)
        {
            var plan = await bridge.Turn(request, token);
            token.ThrowIfCancellationRequested();
            if (plan.protocol_version != "1.0" || plan.turn_id != request.turn_id ||
                plan.world_revision != request.world.revision || string.IsNullOrEmpty(plan.plan_id) ||
                plan.actions == null || plan.actions.Length > 2)
                throw new AgentException("回應與目前輪次不符");
            var ids = new HashSet<string>();
            foreach (var action in plan.actions)
                if (action == null || string.IsNullOrWhiteSpace(action.action_id) || !ids.Add(action.action_id))
                    throw new AgentException("無效的動作編號");

            Provider = plan.provider;
            if (plan.expression != null)
                character.SetExpression(plan.expression.preset, plan.expression.weight, plan.expression.transition_seconds);
            RoomItem target = world.Find(plan.gaze?.target_id);
            if (target && target.Available) character.LookAt(target.LookPoint);
            else if (plan.gaze?.kind == "away") character.LookAway();
            else character.LookAtPlayer();
            await Speak(plan.speech_before, plan.speech_style, token, plan.gesture);
            int revision = plan.world_revision;
            foreach (var action in plan.actions)
            {
                token.ThrowIfCancellationRequested();
                State = DialogueState.Acting;
                LastTargetId = action.target_id;
                var result = await world.ExecuteAsync(action, revision, token);
                result.profile_id = request.profile_id;
                result.turn_id = request.turn_id;
                result.session_id = request.session_id;
                result.plan_id = plan.plan_id;
                LastActionStatus = result.status;
                revision = result.world_revision;
                //物理变化已发生，打断只抑制后续台词，不撤回该动作的回执。
                ActionReceipt ack;
                awaitingResult = true;
                try
                {
                    ack = await bridge.Report(result, lifetime.Token);
                }
                catch (HttpRequestException) when (!lifetime.IsCancellationRequested)
                {
                    ack = await bridge.Report(result, lifetime.Token);
                }
                finally
                {
                    awaitingResult = false;
                }
                token.ThrowIfCancellationRequested();
                await Speak(ack.speech_after, plan.speech_style, token);
                if (result.status != "succeeded") break;
            }
        }

        async Task Speak(string text, SpeechStyle style, CancellationToken token, string gesture = null)
        {
            bool gesturePlayed = false;

            void PlayReplyGesture()
            {
                if (gesturePlayed || token.IsCancellationRequested ||
                    string.IsNullOrEmpty(gesture) || gesture == "none")
                    return;

                gesturePlayed = true;
                character.PlayGesture(gesture);
            }

            if (string.IsNullOrWhiteSpace(text))
            {
                PlayReplyGesture();
                return;
            }

            State = DialogueState.Speaking;
            Subtitle = text;

            var request = new SpeechRequest
            {
                Text = text,
                SpeechId = Guid.NewGuid().ToString("N"),
                TurnId = LastTurnId,
                Locale = style?.locale ?? "zh-TW",
                Tone = style?.tone ?? "gentle",
                Rate = style?.rate ?? 1,
                Pitch = style?.pitch ?? 1,
                Volume = style?.volume ?? 1,
                VoiceProfile = voiceProfile
            };

            void OnPlayback(SpeechPlaybackEvent playbackEvent)
            {
                if (playbackEvent.SpeechId == request.SpeechId &&
                    playbackEvent.Status == "started")
                    PlayReplyGesture();
            }

            speech.Playback += OnPlayback;
            try
            {
                if (speech != mock && !speech.Supports(request.Locale, request.VoiceProfile))
                    throw new AgentException("語音設定不可用");

                using var timeout = CancellationTokenSource.CreateLinkedTokenSource(token);
                timeout.CancelAfter(TimeSpan.FromSeconds(30));
                await speech.PlayAsync(request, character.Voice, timeout.Token);
            }
            catch (Exception) when (!token.IsCancellationRequested)
            {
                speech.Stop();
                SubtitleOnly = true;
                PlayReplyGesture();
            }
            finally
            {
                speech.Playback -= OnPlayback;
            }

            token.ThrowIfCancellationRequested();
        }

        public void CancelTurn()
        {
            world?.ClearVoiceContext();
            reviewFromAsr = false;

            bool cancelAgent = inFlight && !awaitingResult &&
                State != DialogueState.Recognizing && LastTurnId != "";

            turn?.Cancel();
            speech?.Stop();
            asr?.CancelListening();
            if (character)
            {
                character.CancelGesture();
                character.ClearPoint();
                character.LookAtPlayer();
            }
            Transcript = "";
            State = DialogueState.Idle;
            if (cancelAgent) _ = NotifyCancellation(LastTurnId);
        }

        async Task NotifyCancellation(string id)
        {
            try { await bridge.Cancel(id, profile, sessionId, lifetime.Token); }
            catch (Exception ex)
            {
                if (this && !lifetime.IsCancellationRequested && LastTurnId == id)
                    Error = "取消回報失敗 · " + ex.GetType().Name;
            }
        }

        void Recover(Exception ex)
        {
            State = DialogueState.Recovery;
            Error = ex switch
            {
                AgentException known => known.Message,
                OperationCanceledException => "回應逾時，請重試",
                HttpRequestException => "無法連接本機 Agent，請確認服務已啟動",
                _ => "操作失敗 · " + ex.GetType().Name
            };
            if (Debug.isDebugBuild) Debug.LogWarning("Yining client: " + ex.GetType().Name);
        }

        /// <summary>value 为空时仅查询。删除、清空必须经 UI 二次确认并指定 confirm。</summary>
        public async Task<MemoryItem[]> Memories(string id = null, string value = null,
            bool confirm = false, bool clearAll = false)
        {
            if (Busy) return null;
            editing = true;
            Error = "";
            try
            {
                var token = lifetime.Token;
                if (clearAll && confirm) await bridge.Clear(profile, token);
                else if (!string.IsNullOrEmpty(id) && confirm) await bridge.Delete(profile, id, token);
                else if (!string.IsNullOrEmpty(id) && !string.IsNullOrWhiteSpace(value))
                    await bridge.Correct(profile, id, value.Trim(), token);
                else return (await bridge.Read(profile, token)).items;
                ClearView();
                return (await bridge.Read(profile, token)).items;
            }
            catch (Exception ex)
            {
                if (this) Recover(ex);
                return null;
            }
            finally { editing = false; }
        }

        public async Task ReadTrace()
        {
            if (!Debug.isDebugBuild || Busy || LastTurnId == "") return;
            string id = LastTurnId;
            try
            {
                var trace = await bridge.Trace(profile, id, lifetime.Token);
                if (LastTurnId == id) DebugInfo = trace.summary;
            }
            catch (Exception ex) { if (this && LastTurnId == id) Recover(ex); }
        }

        public async Task<bool> ResetProfile(bool confirm)
        {
            if (Busy || !confirm) return false;
            editing = true;
            try
            {
                await bridge.Reset(profile, lifetime.Token);
                ClearView();
                return true;
            }
            catch (Exception ex)
            {
                if (this) Recover(ex);
                return false;
            }
            finally { editing = false; }
        }

        void OnDisable() => CancelTurn();

        void OnDestroy()
        {
            lifetime?.Cancel();
            lifetime?.Dispose();
            bridge?.Dispose();
        }
    }
}
