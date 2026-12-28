using System;
using System.Collections.Generic;
using System.Net.Http;
using System.Threading;
using System.Threading.Tasks;
using UnityEngine;

namespace Yining
{
    /// <summary>单一对话协调器。所有入口从 Unity 主线程调用，Busy 为真时拒绝新轮。</summary>
    public sealed partial class YiningClient : MonoBehaviour
    {
        [SerializeField] string endpoint = "http://127.0.0.1:8765", profile = "local_demo";
        [SerializeField] YiningCharacterController character;
        [SerializeField] DemoWorld world;
        [SerializeField] Camera player;
        [SerializeField] string voiceProfile = "default";
        [SerializeField] bool useLocalRecognition = true;
        [SerializeField] string ttsEndpoint = "";

        readonly MockSpeech mock = new();
        bool subtitles;
        AgentBridge bridge;
        CancellationTokenSource lifetime, turn;
        IRecognitionProvider asr;
        ISpeechPlaybackProvider speech;
        (string turn, string line, SpeechStyle style, Presentation completion, Heard heard) failedVoice;
        bool replaying;
        string sessionId;
        bool inFlight, editing, awaitingResult;
        bool awaitingObservation;
        Task releasingObservation = Task.CompletedTask;
        float glanceUntil;
        double listenStart;
        ClientTimings timings;
        int lastRecognitionMs = -1;
        public bool Ambient { get; private set; }
        public bool Interrupted { get; private set; }
        public event Action Offered;
        public Func<Senses> Sense;
        public Func<int> VisiblePage;
        int lastPage, readPages;
        float pageSeconds;
        public Transform Manuscript;

        public DialogueState State { get; private set; }
        public bool Busy => inFlight || editing || State == DialogueState.Listening;
        internal bool Observing => Ambient && awaitingObservation && State == DialogueState.Thinking;
        public string Subtitle { get; private set; } = "歡迎來我家。要一起看看桌上的東西嗎？";
        public string PartialTranscript => (State == DialogueState.Listening || State == DialogueState.Recognizing)
            && asr is IRecognitionPreview preview ? preview.Interim : "";
        public string Error { get; private set; } = "";
        public bool SubtitleOnly { get; private set; }
        public bool VoiceUnavailable => SubtitleOnly && !subtitles;
        internal bool CanReplayVoice => VoiceUnavailable && !Busy && State == DialogueState.Idle &&
            failedVoice.turn == LastTurnId && failedVoice.line == Subtitle && !string.IsNullOrWhiteSpace(Subtitle);
        public string Transcript { get; private set; } = "";
        public string LastActionStatus { get; private set; } = "";
        public string LastTargetId { get; private set; } = "";
        public string LastTurnId { get; private set; } = "";
        public string Provider { get; private set; } = "";
        internal string[] LastMemoryRefs { get; private set; } = Array.Empty<string>();
        public string SpeechLabel => ReferenceEquals(asr, speech) ? speech.Label :
            asr.Label + " / " + (subtitles ? "僅字幕" : speech.Label);
        public bool LampOn => world.LampOn;
        public int WorldRevision => world.Revision;
        public DemoWorld World => world;
        public string DebugInfo { get; private set; } = "";
        public DateView Date { get; private set; }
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
            var args = Environment.GetCommandLineArgs();
            bool probe = Array.IndexOf(args, "--yining-probe") >= 0;
            bool windows = Array.IndexOf(args, "--local-voice") >= 0;
            subtitles = Array.IndexOf(args, "--subtitles") >= 0;
            bool azure = Array.IndexOf(args, "--azure-voice") >= 0;
            bool noMic = Array.IndexOf(args, "--no-mic") >= 0;
            bool mic = !probe && !noMic &&
                (useLocalRecognition || Array.IndexOf(args, "--whisper") >= 0);
            IRecognitionProvider recognizer = mic ? new LocalRecognition() :
                probe && !noMic ? mock : new DisabledRecognition();
            string url = azure ? "http://127.0.0.1:8767/synthesize-stream" : ttsEndpoint;
            ISpeechPlaybackProvider playback = probe && !windows ? mock :
                windows || string.IsNullOrWhiteSpace(url) ? new LocalSpeech() :
                new LocalSpeech(url, localeOverride: null);
            BindSpeech(recognizer, playback);
            RestoreSelection();
        }

        public RoomCompanion Room { get; private set; }

        void Start()
        {
            character.BindPlayer(player.transform);
            Room = gameObject.AddComponent<RoomCompanion>();
            Room.Bind(this, character, player);
            var rig = player.GetComponentInParent<YiningPlayer>();
            if (rig && Room.enabled && GameObject.Find("Room/Bedroom"))
            {
                if (!rig.TryGetComponent<WHPlayerTravel>(out _)) rig.gameObject.AddComponent<WHPlayerTravel>();
                if (!rig.TryGetComponent(out whItems))
                    whItems = rig.gameObject.AddComponent<WHRoomInteraction>();
            }
            if (world)
            {
                world.Companion = Room;
                world.Hands = whItems;
            }
        }

        /// <summary>仅在空闲时更换本地 Agent 或存档，同时创建独立会话。</summary>
        public void Configure(string address, string profileId, string slot = null)
        {
            if (Busy) throw new InvalidOperationException("Busy");
            var next = new AgentBridge(address, slot: slot);
            bridge?.Dispose();
            bridge = next;
            endpoint = address;
            if (Room) Room.ResetVisit();
            profile = profileId;
            Date = null;
            LastMemoryRefs = Array.Empty<string>();
            ClearView();
        }

        void ClearView()
        {
            Interrupted = false;
            glanceUntil = 0;
            failedVoice = default;
            world?.ClearVoiceContext();
            sessionId = Guid.NewGuid().ToString("N");
            if (LastTurnId != "" || State == DialogueState.Review) Subtitle = "";
            LastTurnId = LastActionStatus = LastTargetId = DebugInfo = Transcript = Error = Provider = "";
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

        public string MicStatus => asr is LocalRecognition mic
            ? $"{mic.Device}  {new string('▮', Mathf.Clamp(Mathf.CeilToInt(mic.Level * 60), 0, 8))}  · 鬆開 V 或點結束"
            : "說完鬆開 V 或點結束";

        public string NextMicrophone()
        {
            if (Busy || asr is not LocalRecognition mic) return "";
            if (State == DialogueState.Recovery) Error = "";
            return mic.CycleDevice();
        }

        public bool BeginListening()
        {
            // Start capturing on the key-down frame. A cancelled line may
            // still be waiting for its playback receipt when V is released.
            if (Busy && (Ambient || State == DialogueState.Speaking)) CancelTurn();
            else if (Busy) return false;
            Ambient = false;
            world.ClearVoiceContext();
            Error = Transcript = Subtitle = "";
            SubtitleOnly = false;
            try
            {
                asr.Listen();
                world.BeginVoiceSelection();
                listenStart = Time.realtimeSinceStartupAsDouble;
                State = DialogueState.Listening;
                Room?.ReleaseWatch();
                glanceUntil = 0;
                if (character && !HandlingItem) character.AttendPlayer();
                return true;
            }
            catch (Exception ex)
            {
                Recover(ex);
                return false;
            }
        }

        void Update()
        {
            if (glanceUntil > 0 && Time.unscaledTime >= glanceUntil)
            {
                glanceUntil = 0;
                if (!Busy && !HandlingItem && character) character.LookAtPlayer();
            }
            int page = Date?.phase == "playing" && Application.isFocused ? VisiblePage?.Invoke() ?? 0 : 0;
            if (page != lastPage) { pageSeconds = 0; lastPage = page; }
            if (page >= 1 && page <= 3)
            {
                // Ignore accidental flips and long stalls. Each page needs its own dwell.
                pageSeconds += Mathf.Min(.1f, Time.unscaledDeltaTime);
                if (pageSeconds >= .8f) readPages |= 1 << (page - 1);
            }
            if (State == DialogueState.Listening && asr is IRecognitionPreview preview)
            {
                try { preview.Poll(); }
                catch (Exception error) when (error is AgentException or ArgumentException or UnityException)
                {
                    // Finalize the last captured samples on device removal.
                    // EndListening only opens review and never submits the draft.
                    Debug.LogWarning($"YINING_ASR capture={error.GetType().Name}");
                    EndListening();
                }
            }
            if (State == DialogueState.Listening && Time.realtimeSinceStartupAsDouble > listenStart + 20)
            {
                EndListening();
            }
        }

        public void EndListening()
        {
            if (State != DialogueState.Listening) return;
            // Freeze the selection at the end of recording. Looking away during
            // recognition must not bind a different prop to the user's words.
            world.LockSelectedTargetForVoice();
            State = DialogueState.Recognizing;
            lastRecognitionMs = -1;
            var recognition = System.Diagnostics.Stopwatch.StartNew();
            _ = Run(async token =>
            {
                using var timeout = CancellationTokenSource.CreateLinkedTokenSource(token);
                timeout.CancelAfter(TimeSpan.FromSeconds(10));
                ASRResult result;
                try
                {
                    result = await asr.RecognizeAsync(timeout.Token);
                    timeout.Token.ThrowIfCancellationRequested();
                    if (string.IsNullOrWhiteSpace(result?.Text)) throw new AgentException("辨識失敗，請重試");
                }
                catch (Exception error) when (!token.IsCancellationRequested &&
                    (error is OperationCanceledException or HttpRequestException or AgentException or
                        System.IO.IOException or ArgumentException or UnityException) &&
                    asr is IRecognitionPreview preview &&
                    !string.IsNullOrWhiteSpace(preview.Interim))
                {
                    Transcript = preview.Interim.Trim();
                    State = DialogueState.Review;
                    Error = "僅保留即時辨識文字 · 請核對後再送出";
                    return;
                }
                Transcript = result.Text.Trim();
                lastRecognitionMs = (int)recognition.ElapsedMilliseconds;
                State = DialogueState.Review;
            });
        }

        // Reading an optional journal must never acquire the conversation lock.
        public Task<MindView> ReadMind() => bridge.ReadMind(profile, lifetime.Token);

        public async Task<bool> Calendar(string command = "", string displayName = "", string gender = "",
            string addressStyle = "name")
        {
            if (Busy) return false;
            editing = true;
            Error = "";
            try
            {
                await releasingObservation;
                Date = command == "" ? await bridge.ReadDate(profile, lifetime.Token) :
                    await bridge.ChangeDate(new DateCommand { profile_id = profile, session_id = sessionId,
                        display_name = displayName, gender = gender, address_style = addressStyle,
                        day = Date?.day ?? 0, command = command, read_pages = command == "end" ? readPages : 0 }, lifetime.Token);
                if (command == "start" || command == "next") return StartVisit();
                else if (Date.phase == "playing" && LastTurnId == "") Subtitle = Date.line;
                else if (command == "end") Room?.ResetVisit();
                return true;
            }
            catch (Exception ex)
            {
                if (this) Recover(ex);
                return false;
            }
            finally { editing = false; }
        }

        internal bool StartVisit()
        {
            ClearView();
            SelectTarget("");
            readPages = lastPage = 0;
            pageSeconds = 0;
            Room?.BeginVisit(Date.day);
            if (Date.live_arrival && Sense != null)
            {
                // No canned mood or greeting on a returning model visit.
                // Release the calendar lock before handing over to dialogue.
                editing = false;
                Subtitle = "";
                return SendInput("…", "ambient", arrival: true);
            }
            Subtitle = Date.line;
            bool guarded = Date.trust <= .47f;
            var arrivalFace = new ExpressionPlan { preset = guarded ? "sad" : "happy",
                weight = .42f, transition_seconds = .24f };
            var greeting = new SpeechStyle
            {
                tone = guarded ? "soft" : Date.day == 1 ? "fond" : "clinging",
                rate = guarded ? .92f : .97f, pitch = 1, volume = .92f
            };
            LastTurnId = Guid.NewGuid().ToString("N");
            _ = Run(token => Speak(Date.line, greeting, token, guarded ? "nod" : "wave", arrivalFace));
            return true;
        }

        public bool Attend(string id, bool pointed)
        {
            InterruptObservation();
            if (Busy || State == DialogueState.Review || Date?.phase != "playing") return false;
            SelectTarget(id);
            return world.Selected == id && SendInput("看看這個", pointed ? "point" : "gaze");
        }

        public string LastInitiative { get; private set; } = "";
        internal string InitiativeGaze { get; private set; }
        internal string InitiativeGesture { get; private set; }
        internal string InitiativeMovement { get; private set; }
        internal ReactionCue Reaction { get; private set; }

        internal bool ReactToHandoff(string id)
        {
            if (!whItems || whItems.Owner != WHRoomInteraction.Holder.Yining || whItems.ItemId != id)
                return false;
            return SendInput("…", "ambient", handed: id);
        }

        internal bool UseProp(RoomItem item, Ray aim)
        {
            if (item || PlayerCarrying) InterruptObservation();
            return whItems && whItems.Interact(item, aim);
        }

        internal void InterruptObservation()
        {
            if (Observing) CancelTurn();
        }

        public bool Consider()
        {
            if (Busy || TravelLocked || CanReplayVoice || State != DialogueState.Idle ||
                Date?.phase != "playing" || Sense == null)
                return false;
            return SendInput("…", "ambient");
        }

        public bool Submit(string text) => SubmitReviewed(text, "");

        public bool SubmitReviewed(string text, string displayedTarget)
        {
            return SendInput(text, State == DialogueState.Review ? "asr" : "text", displayedTarget);
        }

        bool SendInput(string text, string source, string displayedTarget = "", bool arrival = false, string handed = "")
        {
            bool observation = source == "ambient" && !arrival && string.IsNullOrEmpty(handed);
            if (!observation) InterruptObservation();
            if (Busy || !isActiveAndEnabled || (Date != null && Date.phase != "playing")) return false;
            if (string.IsNullOrWhiteSpace(text))
            {
                Error = "請先輸入文字";
                return false;
            }
            var snapshot = world.CaptureForTurn();
            if (Sense != null)
            {
                snapshot.senses = Sense();
                snapshot.senses.arrival = arrival;
                if (whItems) whItems.Observe(snapshot.senses, handed);
            }
            if (source == "asr" && world.HasPendingVoiceContext)
            {
                // A confirmed item gets a new timestamp only if the review
                // label still refers to that exact, available selection.
                if (displayedTarget != world.VoiceLockedTarget || displayedTarget != snapshot.pointed_object_id)
                {
                    Error = "指向已變更，請重新確認";
                    return false;
                }
                if (!string.IsNullOrEmpty(displayedTarget))
                    snapshot.pointed_at = DateTime.UtcNow.ToString("O");
            }
            var request = new TurnRequest
            {
                profile_id = profile, session_id = sessionId,
                request_id = Guid.NewGuid().ToString("N"), turn_id = Guid.NewGuid().ToString("N"),
                date_number = Date?.day ?? 0,
                input = new TurnInput { text = text.Trim(), source = source },
                world = snapshot
            };
            world.ClearVoiceContext();
            LastTurnId = request.turn_id;
            failedVoice = default;
            Transcript = LastActionStatus = LastTargetId = Error = DebugInfo = Provider = "";
            SubtitleOnly = false;
            LastInitiative = "";
            InitiativeGaze = InitiativeGesture = InitiativeMovement = "";
            Reaction = null;
            LastMemoryRefs = Array.Empty<string>();
            Ambient = source == "ambient";
            awaitingObservation = observation;
            if (!observation)
            {
                glanceUntil = 0;
                Room?.ReleaseWatch();
            }
            if (!Ambient) Subtitle = "";
            Interrupted = false;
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
            catch (Exception) when (source.IsCancellationRequested)
            {
                // A disposed HTTP stream can throw IOException on cancellation.
                if (turn == source && State != DialogueState.Listening) State = DialogueState.Idle;
            }
            catch (Exception ex)
            {
                if (this && !Ambient) Recover(ex);
                else if (this) State = DialogueState.Idle;
            }
            finally
            {
                // Barge-in can have started recognition while the previous
                // operation was unwinding. Only the owner can release its lock.
                if (turn == source)
                {
                    turn = null;
                    inFlight = false;
                    Ambient = false;
                    awaitingObservation = false;
                    if (character && State != DialogueState.Listening)
                    {
                        character.EndAttention();
                        if (LastInitiative == "watch" && !source.IsCancellationRequested)
                            glanceUntil = Time.unscaledTime + 4;
                        else character.LookAtPlayer();
                    }
                }
            }
        }

        bool ValidateReply(TurnRequest request, TurnPlan plan, CancellationToken token)
        {
            token.ThrowIfCancellationRequested();
            if (plan.protocol_version != "1.0" || plan.turn_id != request.turn_id ||
                plan.world_revision != request.world.revision || string.IsNullOrEmpty(plan.plan_id) ||
                plan.actions == null || plan.actions.Length > 2)
                throw new AgentException("回應與目前輪次不符");
            var ids = new HashSet<string>();
            foreach (var action in plan.actions)
                if (action == null || string.IsNullOrWhiteSpace(action.action_id) || !ids.Add(action.action_id))
                    throw new AgentException("無效的動作編號");

            LastMemoryRefs = plan.memory_refs ?? Array.Empty<string>();
            Provider = plan.provider;
            if (Provider?.StartsWith("fallback:", StringComparison.Ordinal) == true)
            {
                // An unsolicited check must never ask the player to retry it.
                if (Ambient) return false;
                // The service committed verified input but rejected its own
                // performance. Do not speak the draft or repeat the write.
                if (plan.confirmed_input)
                {
                    Error = "聽到了，回覆沒接上 · 可以繼續聊";
                    return false;
                }
                throw new AgentException(Provider switch
                {
                    "fallback:timeout" => "回應逾時 · 已保留輸入",
                    "fallback:http_429" => "對話服務忙碌 · 請稍後再試",
                    "fallback:http_401" or "fallback:http_403" => "對話服務未授權 · 請檢查啟動器設定",
                    _ => "未收到完整回覆 · 已保留輸入"
                });
            }
            return true;
        }

        void DirectReply(TurnPlan plan)
        {
            character.EndAttention();
            if (plan.expression != null && string.IsNullOrEmpty(plan.speech_before))
                character.SetExpression(plan.expression.preset, plan.expression.weight, plan.expression.transition_seconds);
            RoomItem target = world.Find(plan.gaze?.target_id);
            if (plan.gaze?.target_id == "comic" && Manuscript) character.LookAt(Manuscript);
            else if (target && target.Available) character.LookAt(target.LookPoint);
            else if (plan.gaze?.kind == "away") character.LookAway();
            else character.LookAtPlayer();
        }

        WHRoomInteraction whItems;
        string whTurnId;
        internal bool LocalRoomTurn => whLocalTurn;
        internal YiningCharacterController Character => character;
        internal bool HandlingItem => whItems && whItems.ControlsBody;
        internal bool HoldingProp => whItems && whItems.Holding;
        internal bool PlayerCarrying => whItems && whItems.Owner == WHRoomInteraction.Holder.Player;
        internal bool IsCarried(Collider hit) => whItems && whItems.IsCarried(hit);
        internal bool TravelLocked => whItems && whItems.TravelLocked;

        async Task<string> BedroomAction(WHRoomInteraction items, string target, CancellationToken token)
        {
            if (!Room || !Room.isActiveAndEnabled || !items.ReadyForCommand) return "not_ready";
            if (target == "sit" && Room.Opening && !Room.Seated)
            {
                // The first visit already owns a route to the bed. Wait for it instead of restarting it.
                double limit = Time.realtimeSinceStartupAsDouble + 20;
                try
                {
                    while (Room && Room.Opening && !Room.Seated && Time.realtimeSinceStartupAsDouble < limit)
                    {
                        token.ThrowIfCancellationRequested();
                        if (!items || !items.ReadyForCommand) return "not_ready";
                        await Task.Yield();
                    }
                    token.ThrowIfCancellationRequested();
                    if (!Room || !Room.Seated) return Room && Room.Travel == "blocked" ? "seat_blocked" : "seat_timeout";
                    return "seated";
                }
                finally { if (Room && Room.Opening && !Room.Seated) Room.CancelSeat(); }
            }
            if (target == "sit" && Room.Seated && !Room.Following) return "seated";

            // RoomCompanion advances its blend in Update, which is suspended in Acting.
            if (target != "reset")
            {
                using var stand = CancellationTokenSource.CreateLinkedTokenSource(token);
                stand.CancelAfter(4000);
                try { await Room.PrepareAction(stand.Token); }
                catch (OperationCanceledException) when (!token.IsCancellationRequested)
                { return "stand_timeout"; }
                token.ThrowIfCancellationRequested();
                if (!Room || !Room.isActiveAndEnabled || !items || !items.ReadyForCommand ||
                    Room.Moving || Room.Seated) return "not_ready";
            }
            if (target == "stand") return "standing";
            if (target == "sit")
            {
                bool completed = false;
                try
                {
                    Room.GoToBed();
                    double until = Time.realtimeSinceStartupAsDouble + 20;
                    while (Time.realtimeSinceStartupAsDouble < until)
                    {
                        token.ThrowIfCancellationRequested();
                        if (!Room || !Room.isActiveAndEnabled || !items || !items.ReadyForCommand)
                            return "not_ready";
                        if (Room.Travel == "blocked") return "seat_blocked";
                        if (Room.Seated) { completed = true; return "seated"; }
                        await Task.Yield();
                    }
                    return "seat_timeout";
                }
                finally { if (!completed && Room) Room.CancelSeat(); }
            }
            State = DialogueState.Acting;
            return await items.RunRoomCommand(target, token);
        }

        internal void RoomHint(string message)
        {
            if (whLocalTurn && State == DialogueState.Acting) Subtitle=message;
        }

        bool whLocalTurn;
        async Task RoomTurn(string target, string label, CancellationToken token)
        {
            var room = whItems;
            whLocalTurn = true;
            Provider = "Unity Room";
            whTurnId = LastTurnId;
            LastTargetId = target;
            State = DialogueState.Thinking;
            bool delivery = target.StartsWith("give/", StringComparison.Ordinal);
            bool sit = target == "sit";
            bool stand = target == "stand";
            bool reset = target == "reset";
            bool pickup = !reset && (target.StartsWith("tea_") || target.StartsWith("book_") || target == "water");
            Subtitle = delivery ? $"我試著把{label}遞給你。" : sit ? "我去床邊坐下。" :
                stand ? "我這就起身。" : reset ? "正在復位物品。" : pickup ? $"我試著拿起{label}。" : $"我試著走到{label}。";
            Debug.Log($"[WH/Command] begin target={target}",this);
            try
            {
                // Let SubmitReviewed finish and the input field lose focus.
                await Task.Yield();
                token.ThrowIfCancellationRequested();
                string result = room ? await BedroomAction(room, target, token) : "missing_component";
                token.ThrowIfCancellationRequested();
                bool ok = delivery ? result == "delivered" :
                    sit ? result == "seated" : stand ? result == "standing" : reset ? result == "restored" : pickup ? result == "held_by_yining" : result == "arrived";
                LastActionStatus = ok ? "succeeded" : "failed";
                DebugInfo = "Unity Room / " + result;
                world.Capture();
                Debug.Log($"[WH/Command] {LastActionStatus} target={target} result={result} revision={world.Revision}",this);
                string reply;
                if (ok) reply = delivery ? "給你，接好了。" : sit ? "我坐好了。" :
                    stand ? "我站起來了。" : reset ? "物品已經放回原位了。" : pickup ? $"我拿起{label}了。" : $"我到{label}了。";
                else switch (result)
                {
                    case "not_received": reply="你還沒接到，東西還在我手上。"; break;
                    case "player_moved": reply="你離得有點遠了，靠近些再試吧。"; break;
                    case "nothing_to_deliver": reply="要我把哪件東西遞給你？"; break;
                    case "transfer_blocked": case "transfer_lost": reply="這次沒交接好，物品已復位。"; break;
                    case "seat_blocked": reply="床邊的路被擋住了，請讓出一點空間。"; break;
                    case "seat_timeout": reply="我還沒坐穩，這次先停下來。"; break;
                    case "stand_timeout": reply="我還沒站穩，等一下再試吧。"; break;
                    case "hands_full": reply = "先把手上的東西放回原位吧。"; break;
                    case "empty_hands": reply = "現在沒有需要復位的物品。"; break;
                    case "actor_busy": case "action_busy": case "wait_for_arrival":
                        reply = "我還在忙，請等一下再試。"; break;
                    case "no_clear_stand": case "player_blocked": case "path_rejected": case "unreachable":
                        reply = "我過不去，可以讓出一點空間再試嗎？"; break;
                    case "missing_component": case "not_ready": reply = "房間互動還沒準備好。"; break;
                    case "pickup_blocked": reply = "有東西擋住了，我沒拿起來。"; break;
                    case "grip_lost": reply = "我沒拿穩，物品已復位。"; break;
                    default: reply = delivery ? "這次沒能把東西交給你。" : pickup ? $"我沒能拿起{label}。" : "這次動作沒有完成。"; break;
                }
                await Speak(reply, null, token);
            }
            catch (OperationCanceledException)
            {
                if (LastActionStatus == "") { LastActionStatus = "cancelled"; Subtitle = "已打斷。"; }
                Debug.Log($"[WH/Command] interrupted target={target} status={LastActionStatus}",this);
                throw;
            }
            finally { whLocalTurn = false; }
        }

        async Task Converse(TurnRequest request, CancellationToken token)
        {
            var connection = bridge;
            var sample = request.input.source is "text" or "asr" ? new ClientTimings
            {
                profile_id = request.profile_id, session_id = request.session_id, turn_id = request.turn_id,
                recognition_ms = request.input.source == "asr" ? lastRecognitionMs : -1
            } : null;
            timings = sample;
            try
            {
                await PlayTurn(request, token);
            }
            catch (Exception error) when (!token.IsCancellationRequested)
            {
                // If the last local transport attempt failed, release only this
                // turn's pending/acting lock. A completed turn is immutable.
                if (whTurnId != request.turn_id && Provider?.StartsWith("fallback:", StringComparison.Ordinal) != true)
                    await AbandonPendingTurn(request);
                token.ThrowIfCancellationRequested();
                if (Ambient || State is not (DialogueState.Speaking or DialogueState.Acting)) throw;
                // A lost suffix, action receipt or calendar refresh must not
                // restore the original command and invite a second execution.
                Error = LastActionStatus != "" ? "動作結果未能同步 · 請勿重送" :
                    State == DialogueState.Acting ? "動作已中止 · 請先確認物品狀態" :
                    "回覆未能完整同步 · 請勿重送";
                Debug.LogWarning($"YINING_DELIVERY interrupted={error.GetType().Name} phase={State}");
            }
            finally
            {
                if (timings == sample) timings = null;
                if (sample != null)
                {
                    sample.complete_ms = sample.Milliseconds;
                    sample.interrupted = token.IsCancellationRequested;
                    _ = connection.ReportTimings(sample);
                }
            }
        }

        async Task AbandonPendingTurn(TurnRequest request)
        {
            if (!this || lifetime.IsCancellationRequested) return;
            using var deadline = CancellationTokenSource.CreateLinkedTokenSource(lifetime.Token);
            deadline.CancelAfter(TimeSpan.FromSeconds(1));
            try { await bridge.Cancel(request.turn_id, request.profile_id, request.session_id, deadline.Token); }
            catch (Exception error)
            {
                Debug.LogWarning($"YINING_TURN release={error.GetType().Name}");
            }
        }

        async Task<ActionResult> PrepareFirstAction(PlannedAction action, CancellationToken token)
        {
            // A handover, missing tracking or a paused pose blend can stall
            // Room.Update. Don't seize an occupied arm or leave the Agent acting.
            double start = Time.realtimeSinceStartupAsDouble;
            ActionResult Blocked(bool timeout) => new ActionResult
            {
                action_id = action.action_id, world_revision = world.Revision,
                status = timeout ? "timed_out" : "failed",
                reason_code = timeout ? "timeout" : "busy",
                duration_ms = (int)((Time.realtimeSinceStartupAsDouble - start) * 1000)
            };
            if (world.CanObserveWithFullHands(action)) return null;
            if (TravelLocked || HandlingItem) return Blocked(false);
            using var deadline = CancellationTokenSource.CreateLinkedTokenSource(token);
            deadline.CancelAfter(TimeSpan.FromSeconds(4));
            try { await Room.PrepareAction(deadline.Token); }
            catch (OperationCanceledException) when (!token.IsCancellationRequested) { return Blocked(true); }
            token.ThrowIfCancellationRequested();
            return TravelLocked || HandlingItem ? Blocked(false) : null;
        }

        async Task PlayTurn(TurnRequest request, CancellationToken token)
        {
            // Only explicit player commands in a live bedroom visit. Keep the Agent's
            // action contract, streaming dialogue and acknowledgment pipeline intact.
            if (whItems && Date?.phase == "playing" &&
                (request.input.source == "text" || request.input.source == "asr") &&
                WHRoomInteraction.ParseRoom(request.input.text, out var whTarget, out var whLabel))
            {
                await RoomTurn(whTarget, whLabel, token);
                return;
            }
            TurnPlan plan = null;
            ActionResult blockedAction = null;
            string opening = "";
            int delivered = 0;
            bool acknowledge = false, complete = false;
            bool spokenInput = request.input.source is "text" or "asr";
            if (spokenInput) character.AttendPlayer();

            void React(ReactionCue cue)
            {
                if (!this || !character || token.IsCancellationRequested || Reaction != null ||
                    cue?.turn_id != request.turn_id || LastTurnId != request.turn_id ||
                    State != DialogueState.Thinking || HandlingItem) return;
                if (character.ShowReaction(cue))
                {
                    Reaction = cue;
                    if (timings?.turn_id == request.turn_id) timings.reaction_ms = timings.Milliseconds;
                }
            }

            async Task PresentOpening(TurnPlan first)
            {
                if (!ValidateReply(request, first, token)) return;
                plan = first;
                acknowledge = true;
                opening = first.speech_before;
                Room?.Intent(first);
                DirectReply(first);
                await Speak(opening, first.speech_style, token, first.gesture, first.expression);
                if (!SubtitleOnly || subtitles)
                    delivered = System.Text.Encoding.UTF32.GetByteCount(opening) / 4;
            }

            try
            {
                // A player can take control of the UI immediately. Only the next
                // HTTP call must wait for the old per-save turn lock to clear.
                await releasingObservation;
                token.ThrowIfCancellationRequested();
                if (timings?.turn_id == request.turn_id) timings.queue_ms = timings.Milliseconds;
                plan = request.world.senses != null && !Ambient && !subtitles
                    ? await bridge.SpokenTurn(request, PresentOpening, token, spokenInput ? (Action<ReactionCue>)React : null)
                    : await bridge.Turn(request, token);
                if (!ValidateReply(request, plan, token)) return;
                awaitingObservation = false;
                if (opening.Length == 0)
                {
                    if (plan.actions.Length > 0 && Room)
                        blockedAction = await PrepareFirstAction(plan.actions[0], token);
                    else Room?.Intent(plan);
                    if (Ambient)
                    {
                        LastInitiative = plan.initiative;
                        InitiativeGaze = plan.gaze?.kind;
                        InitiativeGesture = plan.gesture;
                        InitiativeMovement = plan.movement;
                        if (plan.initiative == "wait")
                        {
                            if (Date != null) Date = await bridge.ReadDate(profile, token);
                            return;
                        }
                    }
                    if (plan.initiative == "offer") Offered?.Invoke();
                    if (blockedAction == null) DirectReply(plan);
                }

                if (blockedAction != null)
                {
                    // Mark the unplayed line as cut and report the real result.
                    acknowledge = !string.IsNullOrEmpty(plan.speech_before);
                }
                else if (string.IsNullOrEmpty(plan.speech_before))
                {
                    if (plan.gesture != "none" && character.PlayGesture(plan.gesture) && plan.actions.Length > 0)
                    {
                        // Only an action that needs the same bones must wait.
                        // An unvoiced glance can finish while the player speaks.
                        var gesture = character.GetComponent<YiningGestureController>();
                        while (gesture && gesture.isActiveAndEnabled && gesture.IsGesturing)
                        {
                            token.ThrowIfCancellationRequested();
                            await Task.Yield();
                        }
                    }
                }
                else
                {
                    acknowledge = true;
                    string remaining = plan.speech_before.Substring(opening.Length);
                    if (remaining.Length > 0 && !VoiceUnavailable)
                        await Speak(remaining, plan.speech_style, token, opening.Length == 0 ? plan.gesture : null,
                            opening.Length == 0 ? plan.expression : null);
                    complete = !token.IsCancellationRequested && (!SubtitleOnly || subtitles);
                    if (complete)
                        delivered = System.Text.Encoding.UTF32.GetByteCount(plan.speech_before) / 4;
                    if (opening.Length > 0) Subtitle = plan.speech_before;
                    if (VoiceUnavailable && !token.IsCancellationRequested)
                    {
                        // Only a validated final plan can upgrade a cut opening.
                        // Keep the original receipt IDs even if a later replay also fails.
                        var completion = request.world.senses == null ? null : new Presentation
                        {
                            profile_id = request.profile_id, session_id = request.session_id,
                            turn_id = request.turn_id, complete = true,
                            characters = System.Text.Encoding.UTF32.GetByteCount(plan.speech_before) / 4
                        };
                        failedVoice = (request.turn_id, plan.speech_before, plan.speech_style, completion, null);
                    }
                }
            }
            finally
            {
                // A cut during the suffix only credits the fully heard opening.
                if (acknowledge && request.world.senses != null)
                {
                    var receipt = new Presentation
                    {
                        profile_id = request.profile_id, session_id = request.session_id, turn_id = request.turn_id,
                        complete = complete, characters = delivered
                    };
                    try { await bridge.Presented(receipt, lifetime.Token); }
                    catch (Exception) { /* Missing acknowledgment stays unpresented. */ }
                }
            }
            int revision = plan.world_revision;
            foreach (var action in plan.actions)
            {
                token.ThrowIfCancellationRequested();
                State = DialogueState.Acting;
                LastTargetId = action.target_id;
                var result = blockedAction ?? await world.ExecuteAsync(action, revision, token);
                result.profile_id = request.profile_id;
                result.turn_id = request.turn_id;
                result.session_id = request.session_id;
                result.plan_id = plan.plan_id;
                LastActionStatus = result.status;
                revision = result.world_revision;
                // Replace intent as soon as the executor reports failure, even
                // if reporting that result to the service subsequently stalls.
                if (!token.IsCancellationRequested && result.status != "succeeded")
                    Subtitle = FailedActionLine(result.reason_code);
                //物理变化已发生，打断只抑制后续台词，不撤回该动作的回执。
                ActionReceipt ack;
                awaitingResult = true;
                try
                {
                    ack = await bridge.Report(result, lifetime.Token);
                }
                finally
                {
                    awaitingResult = false;
                    if (token.IsCancellationRequested) await AbandonPendingTurn(request);
                }
                token.ThrowIfCancellationRequested();
                string line = ActionDelivery(result, ack);
                if (ack.reconciled) break;
                await Speak(line, plan.speech_style, token);
                if (result.status != "succeeded") break;
                if (Date != null && plan.actions.Length == 1 && action.type == "inspect" &&
                    !string.IsNullOrWhiteSpace(line))
                {
                    // Playback completion means the line was presented, not that anyone understood it.
                    var heard = new Heard { profile_id = request.profile_id, session_id = request.session_id,
                        turn_id = request.turn_id, action_id = action.action_id };
                    if (!SubtitleOnly) await bridge.Heard(heard, token);
                    else if (VoiceUnavailable) failedVoice.heard = heard;
                }
            }
            if (Date != null) Date = await bridge.ReadDate(profile, token);
        }

        static string ActionDelivery(ActionResult result, ActionReceipt receipt)
        {
            if (receipt == null || receipt.status != result.status)
                throw new AgentException("動作回執不符");
            if (receipt.reconciled) return "";
            return result.status == "succeeded" ? receipt.speech_after : FailedActionLine(result.reason_code);
        }

        // A failed receipt carries only a generic retry prompt. Use the executor's
        // actual observation for both subtitles and voice. Never claim a new state.
        static string FailedActionLine(string reason) => reason switch
        {
            "unknown_target" => "我找不到你指的那個了。",
            "unavailable" => "剛才沒能完成，我碰不到它了。",
            "unreachable" => "我這邊夠不到。",
            "busy" => "等一下，我這邊還沒忙完。",
            "timeout" => "我沒趕上，先停一下。",
            "stale_world" => "咦，剛才有變化。我先停一下。",
            "ik_unavailable" => "我沒法指給你看。",
            _ => "啊，剛才那下沒能完成。"
        };

        // A replay only renders the last approved, still-visible subtitle.
        // It cannot resubmit the input, reapply an action or advance the story.
        internal bool ReplayVoice()
        {
            if (!CanReplayVoice || !isActiveAndEnabled) return false;
            var failed = failedVoice;
            SubtitleOnly = false;
            _ = Run(async token =>
            {
                replaying = true;
                try
                {
                    await Speak(failed.line, failed.style, token);
                    token.ThrowIfCancellationRequested();
                    if (LastTurnId != failed.turn || Subtitle != failed.line) return;
                    if (VoiceUnavailable)
                    {
                        failedVoice = failed;
                        return;
                    }
                    // Record only the newly completed playback. The input and
                    // all scene actions have already been processed.
                    if (failed.completion != null) await bridge.Presented(failed.completion, lifetime.Token);
                    else if (failed.heard != null) await bridge.Heard(failed.heard, lifetime.Token);
                }
                catch (Exception error) when (!token.IsCancellationRequested)
                {
                    Error = "重播未能完整同步 · 請勿重送";
                    Debug.LogWarning($"YINING_REPLAY sync={error.GetType().Name}");
                }
                finally { replaying = false; }
            });
            return true;
        }

        async Task Speak(string text, SpeechStyle style, CancellationToken token, string gesture = null,
            ExpressionPlan face = null)
        {
            bool gesturePlayed = false, started = false, ended = false;

            // Blend from the listening cue straight to the approved expression.
            // Waiting for the synthesizer here would flash the previous face.
            // Mouth movement, vocal accents and gestures still follow the audio.
            if (face != null && !token.IsCancellationRequested)
                character.SetExpression(face.preset, face.weight, face.transition_seconds);

            void PlayReplyGesture()
            {
                if (gesturePlayed || token.IsCancellationRequested) return;
                gesturePlayed = true;
                if (!string.IsNullOrWhiteSpace(text))
                    character.BeginDelivery(style?.tone ?? "gentle", text.Length, started);
                if (!string.IsNullOrEmpty(gesture) && gesture != "none") character.PlayGesture(gesture);
            }

            if (string.IsNullOrWhiteSpace(text))
            {
                PlayReplyGesture();
                return;
            }

            State = DialogueState.Speaking;
            // A failed pre-action line must not mask a successful scene reply.
            SubtitleOnly = false;
            failedVoice = default;
            if (style?.tone == "still") character.PrepareStill();
            Subtitle = text;
            if (timings?.turn_id == LastTurnId && timings.subtitle_ms < 0)
                timings.subtitle_ms = timings.Milliseconds;
            if (subtitles)
            {
                SubtitleOnly = true;
                PlayReplyGesture();
                return;
            }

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
                if (playbackEvent.SpeechId != request.SpeechId || playbackEvent.TurnId != request.TurnId) return;
                if (playbackEvent.Status == "started")
                {
                    if (timings?.turn_id == request.TurnId && timings.playback_ms < 0)
                        timings.playback_ms = timings.Milliseconds;
                    started = true;
                    PlayReplyGesture();
                    if (speech is IVisemeProvider provider &&
                        provider.TryGetCues(request.SpeechId, out var cues) &&
                        character.TryGetComponent<YiningLipSyncController>(out var lips))
                        lips.BeginVisemes(request.SpeechId, cues);
                }
                else if (playbackEvent.Status == "ended" && started) ended = true;
            }

            async Task PlayOnce(CancellationToken ct)
            {
                await speech.PlayAsync(request, character.Voice, ct);
                ct.ThrowIfCancellationRequested();
                if (!ended) throw new System.IO.InvalidDataException("Incomplete playback");
            }

            speech.Playback += OnPlayback;
            try
            {
                if (speech is not MockSpeech && !speech.Supports(request.Locale, request.VoiceProfile))
                    throw new AgentException("語音設定不可用");

                using var timeout = CancellationTokenSource.CreateLinkedTokenSource(token);
                // The CPU version of Qing renders a complete sentence before playback.
                bool cpuVoice = speech is LocalSpeech local && local.SlowCpu;
                timeout.CancelAfter(TimeSpan.FromSeconds(cpuVoice ? 240 : 30));
                try
                {
                    await PlayOnce(timeout.Token);
                }
                catch (Exception error) when (!started && !timeout.IsCancellationRequested &&
                    (error is HttpRequestException || error is System.IO.IOException ||
                     error is System.IO.InvalidDataException || error is OperationCanceledException))
                {
                    // No audio started, so one fresh request cannot repeat an audible phrase.
                    Debug.LogWarning($"YINING_SPEECH retry={error.GetType().Name}");
                    speech.Stop();
                    await Task.Delay(150, timeout.Token);
                    await PlayOnce(timeout.Token);
                }
            }
            catch (Exception error) when (!token.IsCancellationRequested)
            {
                // The exception message can contain user text or a service address.
                Debug.LogWarning($"YINING_SPEECH fallback={error.GetType().Name} provider={speech.Label}");
                speech.Stop();
                SubtitleOnly = true;
                failedVoice = (request.TurnId, text, style, null, null);
                PlayReplyGesture();
            }
            finally
            {
                speech.Playback -= OnPlayback;
                // A cut after playback started must release the face, even if
                // this segment degraded to subtitles. Do not end a newer line.
                if (character && started && LastTurnId == request.TurnId)
                    character.ReleaseDelivery(ended && !token.IsCancellationRequested);
            }

            token.ThrowIfCancellationRequested();
        }

        public void CancelTurn()
        {
            bool detach = Observing;
            world?.ClearVoiceContext();
            bool cancelAgent = inFlight && !replaying && !whLocalTurn && LastTurnId != whTurnId && !awaitingResult &&
                turn?.IsCancellationRequested == false && State != DialogueState.Recognizing && LastTurnId != "";
            if (State == DialogueState.Speaking) Interrupted = true;
            turn?.Cancel();
            if (detach)
            {
                // Only a not-yet-presented background observation has no
                // speech, gesture, action, or receipt to unwind. Its cancelled
                // Run is no longer the owner and cannot reset the next turn.
                turn = null;
                inFlight = Ambient = awaitingObservation = false;
            }
            speech?.Stop();
            asr?.CancelListening();
            if (character)
            {
                Room?.ReleaseWatch();
                glanceUntil = 0;
                character.EndAttention();
                character.ReleaseDelivery();
                if (!HandlingItem)
                {
                    character.CancelGesture();
                    character.ClearPoint();
                }
                character.LookAtPlayer();
            }
            Transcript = "";
            State = DialogueState.Idle;
            if (cancelAgent)
            {
                var release = NotifyCancellation(LastTurnId);
                if (detach) releasingObservation = release;
            }
        }

        async Task NotifyCancellation(string id)
        {
            try { await bridge.Cancel(id, profile, sessionId, lifetime.Token); }
            catch (Exception ex)
            {
                if (this && !lifetime.IsCancellationRequested && LastTurnId == id && State == DialogueState.Idle)
                    Error = "取消回報失敗 · " + ex.GetType().Name;
            }
        }

        void Recover(Exception ex)
        {
            world?.ClearVoiceContext();
            bool recognizing = State == DialogueState.Recognizing;
            State = DialogueState.Recovery;
            Error = ex switch
            {
                AgentException known => known.Message,
                OperationCanceledException => recognizing ? "辨識逾時，請重試或改用文字" : "對話服務逾時，請重試",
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
                if (Date != null) Date = await bridge.ReadDate(profile, token);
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
            if (!Debug.isDebugBuild || Busy || LastTurnId == "" || LastTurnId == whTurnId) return;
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
                if (Room) Room.ResetVisit();
                Date = null;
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
