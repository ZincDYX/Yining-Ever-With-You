using System;
using System.Collections.Generic;
using System.Threading;
using System.Threading.Tasks;
using UnityEngine;
using UnityEngine.AI;
using Holder = Yining.WHRoomInteraction.Holder;

namespace Yining
{
    /// <summary>桌面动作执行器。必要时先走到可操作位置，执行前复核目标。</summary>
    public sealed class DemoWorld : MonoBehaviour, IWorldStateProvider, IActionExecutor
    {
        [SerializeField] RoomItem[] items;
        [SerializeField] Camera player;
        [SerializeField] YiningCharacterController character;
        [SerializeField, Min(.1f)] float tabletopRadius = 1.4f;
        readonly Dictionary<string, RoomItem> registry = new();
        readonly Dictionary<string, (bool available, bool active, Holder holder, Vector3 position, Quaternion rotation)> previous = new();
        const double SelectionLifetimeSeconds = 8;
        const double VoiceLockLifetimeSeconds = 30;

        string selected = "";
        DateTime timestamp; // 当前时间戳

        // 语音目标锁定
        string voiceLocked = "";
        DateTime voicePointedAt;
        DateTime voiceLockExpiresAt;
        bool voiceContextPending, recordingSelection;

        bool executing;
        bool facePlayerAfterAction;
        internal RoomCompanion Companion { get; set; }
        internal WHRoomInteraction Hands { get; set; }
        internal Vector3 ActorPosition => Companion && Companion.enabled ? Companion.Position : character.transform.position;

        void Update()
        {
            if (!facePlayerAfterAction || executing || !player || !character) return;
            var root = character.transform;
            var nav = root.GetComponent<YiningNavigationController>();
            if (nav && nav.IsMoving) { facePlayerAfterAction = false; return; }
            Vector3 toPlayer = Vector3.ProjectOnPlane(player.transform.position - root.position, Vector3.up);
            if (toPlayer.sqrMagnitude < .001f) { facePlayerAfterAction = false; return; }
            var goal = Quaternion.LookRotation(toPlayer);
            root.rotation = Quaternion.RotateTowards(root.rotation, goal, 240f * Time.deltaTime);
            facePlayerAfterAction = Quaternion.Angle(root.rotation, goal) > 1f;
        }

        public int Revision { get; private set; } = 1;

        public bool LampOn => Find("lamp_01") && Find("lamp_01").Active;

        // 普通指向：8 秒有效
        public string Selected =>
            recordingSelection || (DateTime.UtcNow - timestamp).TotalSeconds <= SelectionLifetimeSeconds
                ? selected : "";

        // 当前是否处于语音目标上下文
        public bool HasPendingVoiceContext => voiceContextPending;

        // 当前有效的语音锁定目标
        public string VoiceLockedTarget
        {
            get
            {
                if (!voiceContextPending ||
                    string.IsNullOrEmpty(voiceLocked) ||
                    DateTime.UtcNow > voiceLockExpiresAt)
                    return "";

                RoomItem item = Find(voiceLocked);

                return item && item.Available ? voiceLocked : "";
            }
        }

        public bool VoiceTargetLost => voiceContextPending && voiceLocked != "" && VoiceLockedTarget == "";

        // Carry only a still-valid selection into the recording. Explicit
        // selections may replace or clear it until the user releases the mic.
        public void BeginVoiceSelection()
        {
            ClearVoiceContext();
            selected = Selected;
            recordingSelection = true;
        }

        // 在语音结束时锁定当前指向
        public void LockSelectedTargetForVoice()
        {
            voiceContextPending = true;

            string candidate = Selected;
            recordingSelection = false;
            RoomItem item = Find(candidate);

            if (item && item.Available)
            {
                voiceLocked = item.Id;
                voicePointedAt = timestamp;
            }
            else
            {
                voiceLocked = "";
                voicePointedAt = DateTime.UtcNow;
            }

            voiceLockExpiresAt =
                DateTime.UtcNow.AddSeconds(VoiceLockLifetimeSeconds);
        }

        // 清除语音目标上下文
        public void ClearVoiceContext()
        {
            recordingSelection = voiceContextPending = false;
            voiceLocked = "";
            voicePointedAt = default;
            voiceLockExpiresAt = default;
        }

        public void Initialize(Camera view, YiningCharacterController person, RoomItem[] collection)
        {
            player = view;
            character = person;
            items = collection;
        }

        void Awake()
        {
            // Coordinates are local to the imported furniture meshes, so they
            // follow the group's nonuniform scale or a later room relocation.
            var bedroom = GameObject.Find("Bedroom");
            if (bedroom)
            {
                var observed = new List<RoomItem>(items);
                void Detail(string group, string id, string title, Vector3 at, Vector3 size)
                {
                    var parent = bedroom.transform.Find(group);
                    if (!parent) return;
                    var node = new GameObject(id);
                    node.transform.SetParent(parent, false);
                    node.transform.localPosition = at;
                    node.AddComponent<BoxCollider>().size = size;
                    var item = node.AddComponent<RoomItem>();
                    item.Initialize(id, title, node.transform);
                    // Observation targets never inherit manipulator permissions.
                    item.Configure(title, Array.Empty<string>());
                    observed.Add(item);
                }
                Detail("Bedding", "cat_cushion", "黑白貓抱枕", new(1.107f,.92f,-1.8f), new(.43f,.49f,.33f));
                Detail("Shell", "bass", "電貝斯", new(-.711f,.65f,-1.739f), new(.31f,1.07f,.13f));
                // The single Bookcase collision volume fills the shelf recesses.
                // Project the toy's silhouette onto its open face, not behind that wall.
                Detail("Study", "shelf_cat", "紅項圈貓玩偶", new(.014f,1.262f,-2.18f), new(.222f,.29f,.045f));
                Detail("Study", "comic", "漫畫草稿", new(-1.368f,.80f,-1.957f), new(.30f,.042f,.19f));
                items = observed.ToArray();
            }
            foreach (RoomItem item in items)
            {
                if (!item || string.IsNullOrWhiteSpace(item.Id) || registry.ContainsKey(item.Id))
                    throw new InvalidOperationException("Invalid room item registration");
                registry.Add(item.Id, item);
                // Older room scenes parent the saucer to the movable cup.
                Transform saucer = item.transform.Find("Saucer");
                if (saucer) saucer.SetParent(item.transform.parent, true);
            }
            Refresh();
        }

        public RoomItem Find(string id) => !string.IsNullOrEmpty(id) && registry.TryGetValue(id, out var item)
            ? item : null;

        public void SelectTarget(string id)
        {
            selected = Find(id) ? id : "";
            timestamp = DateTime.UtcNow;
        }

        public RoomItem Pick(Ray ray)
        {
            if (!Physics.Raycast(ray, out var hit, 4f, Physics.DefaultRaycastLayers, QueryTriggerInteraction.Ignore))
                return null;
            var item = hit.collider.GetComponentInParent<RoomItem>();
            return item && item.Available && Find(item.Id) == item ? item : null;
        }

        // Once carried, a prop moves continuously with the player or wrist.
        // Track custody rather than tiny pose changes as a discrete world edit.
        // Capture and execution still use the actual current target coordinates.
        static (bool, bool, Holder, Vector3, Quaternion) ItemState(
            bool available, bool active, Holder holder, Vector3 position, Quaternion rotation) =>
            holder == Holder.None ? (available, active, holder, position, rotation) :
                (available, active, holder, Vector3.zero, Quaternion.identity);

        void Refresh()
        {
            foreach (var pair in registry)
            {
                RoomItem item = pair.Value;
                Transform anchor = item ? item.LookPoint : null;
                var holder = Hands && Hands.ItemId == pair.Key ? Hands.Owner : Holder.None;
                var current = ItemState(item && item.Available, item && item.Active, holder,
                    anchor ? anchor.position : Vector3.zero, item ? item.transform.rotation : Quaternion.identity);
                if (previous.TryGetValue(pair.Key, out var last) && !last.Equals(current)) Revision++;
                previous[pair.Key] = current;
            }
        }

        static float[] Coordinates(Vector3 value) => new[] { value.x, value.y, value.z };

        bool Reachable(RoomItem item)
        {
            if (!item || !item.Available) return false;
            Vector3 origin = ActorPosition + Vector3.up * 1.25f;
            Vector3 delta = item.LookPoint.position - origin;
            return delta.sqrMagnitude <= tabletopRadius * tabletopRadius &&
                Vector3.Dot(delta, character.transform.forward) > 0 &&
                Unobstructed(origin, item);
        }

        static bool Unobstructed(Vector3 from, RoomItem item)
        {
            if (!Physics.Linecast(from, item.LookPoint.position, out var hit,
                    Physics.DefaultRaycastLayers, QueryTriggerInteraction.Ignore)) return true;
            return hit.collider.GetComponentInParent<RoomItem>() == item;
        }

        bool PlayerObserves(RoomItem item)
        {
            if (!player || !player.isActiveAndEnabled) return false;
            Vector3 v = player.WorldToViewportPoint(item.LookPoint.position);
            return v.z > 0 && v.z < 4 && v.x > 0 && v.x < 1 && v.y > 0 && v.y < 1 &&
                Unobstructed(player.transform.position, item);
        }

        public WorldSnapshot Capture()
        {
            Refresh();
            bool hasVoiceContext = voiceContextPending;

            string pointedTarget = hasVoiceContext
                ? VoiceLockedTarget
                : Selected;

            DateTime pointedTime = pointedTarget == ""
                ? DateTime.UtcNow
                : hasVoiceContext
                    ? voicePointedAt
                    : timestamp;
            var records = new List<WorldObject>();
            foreach (var item in items)
            {
                if (!item || !item.Available) continue;
                records.Add(new WorldObject
                {
                    id = item.Id, name = item.Label, active = item.Active,
                    position = Coordinates(item.LookPoint.position), reachable = Reachable(item),
                    visible = (item.Id == pointedTarget && PlayerObserves(item)) ||
                        Unobstructed(ActorPosition + Vector3.up * (Companion && Companion.Seated ? 1.28f : 1.4f), item),
                    actions = item.Actions
                });
            }
            return new WorldSnapshot
            {
                revision = Revision, objects = records.ToArray(),
                capabilities = new[] { "inspect", "point_at", "look_at", "toggle" },
                player_position = Coordinates(player.transform.position),
                character_position = Coordinates(ActorPosition),
                pointed_object_id = pointedTarget,
                pointed_at = pointedTime.ToString("O")
            };
        }

        // Keep the immediate reach check independent of walking. Only a submitted turn
        // pays for a path search. No new verb is exposed to the language model.
        public WorldSnapshot CaptureForTurn()
        {
            WorldSnapshot snapshot = Capture();
            if (Hands && (Hands.TravelLocked || Hands.ControlsBody))
            {
                // Report only physically available actions. Looking at a nearby
                // prop does not require dropping a cup or disturbing the grasp.
                snapshot.capabilities = Carrying ? new[] { "look_at", "inspect" } : Array.Empty<string>();
                return snapshot;
            }
            if (!character || executing) return snapshot;
            var nav = character.GetComponent<YiningNavigationController>();
            if (!nav || !nav.isActiveAndEnabled || nav.IsMoving) return snapshot;
            var capabilities = new List<string>(snapshot.capabilities);
            foreach (var record in snapshot.objects)
            {
                if (record.reachable || !record.visible || (Hands && record.id == Hands.ItemId)) continue;
                RoomItem item = Find(record.id);
                if (!item || !item.Available || record.id.Length > 71 || capabilities.Count >= 32) continue;
                if (WhStand(item, out Vector3 stand))
                {
                    capabilities.Add("approach_" + record.id);
                    if (Debug.isDebugBuild) Debug.Log($"[WH/Turn] route {record.id} stand={stand:F3}", this);
                }
                else if (Debug.isDebugBuild) Debug.Log($"[WH/Turn] {record.id} no_clear_stand", this);
            }
            snapshot.capabilities = capabilities.ToArray();
            return snapshot;
        }

        static float WhSegment(Vector3 a, Vector3 b, Vector3 p)
        {
            a.y = b.y = p.y = 0;
            Vector3 ab = b - a;
            float k = Mathf.Clamp01(Vector3.Dot(p - a, ab) / Mathf.Max(.000001f, ab.sqrMagnitude));
            return Vector3.Distance(p, a + k * ab);
        }

        internal bool StandNear(RoomItem item, out Vector3 best) => WhStand(item, out best);

        bool WhStand(RoomItem item, out Vector3 best)
        {
            best = character.transform.position;
            var agent = character.GetComponent<NavMeshAgent>();
            if (!agent || !agent.isActiveAndEnabled || !agent.isOnNavMesh || agent.pathPending ||
                agent.hasPath || !item || !item.Available) return false;
            Vector3 target = item.LookPoint.position;
            Vector3 start = best;
            Vector3 eye = start + Vector3.up * 1.25f;
            if (Vector3.Distance(eye, target) <= tabletopRadius && Unobstructed(eye, item)) return true;
            var filter = new NavMeshQueryFilter { agentTypeID = agent.agentTypeID, areaMask = agent.areaMask };
            var path = new NavMeshPath();
            float score = float.PositiveInfinity;
            for (int ring = 0; ring < 5; ring++)
            for (int i = 0; i < 32; i++)
            {
                float angle = i * Mathf.PI / 16f;
                Vector3 sample = target + new Vector3(Mathf.Cos(angle), 0f, Mathf.Sin(angle)) *
                    Mathf.Lerp(.5f, tabletopRadius, ring / 4f);
                sample.y = start.y;
                if (!NavMesh.SamplePosition(sample, out var hit, .16f, filter) ||
                    Mathf.Abs(hit.position.y - start.y) > .10f) continue;
                Vector3 origin = hit.position + Vector3.up * 1.25f;
                float distance = Vector3.Distance(origin, target);
                if (distance > tabletopRadius - .035f || distance < .4f || !Unobstructed(origin, item)) continue;
                if (!agent.CalculatePath(hit.position, path) || path.status != NavMeshPathStatus.PathComplete) continue;
                // Leave the player a view of the prop, even when the shortest path ends
                // between the camera and the switch. Prefer a stand beside the table.
                float viewCost = 0f;
                if (player)
                {
                    Vector3 cameraPosition = player.transform.position;
                    float clearance = WhSegment(cameraPosition, target, hit.position);
                    if (clearance < agent.radius + .10f) continue;
                    float separation = Vector3.ProjectOnPlane(hit.position - cameraPosition, Vector3.up).magnitude;
                    viewCost = 6f * Mathf.Max(0f, 1.35f - separation) +
                               3f * Mathf.Max(0f, .55f - clearance);
                }
                Vector3[] corners = path.corners;
                if (corners.Length < 2) continue;
                float length = 0;
                for (int j = 1; j < corners.Length; j++)
                {
                    if (player && WhSegment(corners[j-1], corners[j], player.transform.position) < .66f)
                    { length = float.PositiveInfinity; break; }
                    length += Vector3.Distance(corners[j-1], corners[j]);
                }
                float cost = length + viewCost + (distance > tabletopRadius - .11f ? 1.5f : 0f);
                if (cost < score) { score = cost; best = hit.position; }
            }
            return !float.IsInfinity(score);
        }

        async Task<string> WhApproachAsync(RoomItem item, int revision, double deadline, CancellationToken token)
        {
            var nav = character.GetComponent<YiningNavigationController>();
            if (!nav || !nav.isActiveAndEnabled || nav.IsMoving) return "unreachable";
            if (!WhStand(item, out Vector3 stand)) return "no_clear_stand";
            string Check()
            {
                token.ThrowIfCancellationRequested();
                if (!this || !isActiveAndEnabled || !character || !nav || !nav.isActiveAndEnabled) return "unavailable";
                if (Time.realtimeSinceStartupAsDouble >= deadline) return "timeout";
                if (!item || !item.Available || Find(item.Id) != item) return "unavailable";
                Refresh();
                return Revision == revision ? "" : "stale_world";
            }
            string reason = Check();
            if (reason != "") return reason;
            bool ownsPath = false;
            try
            {
                if (Vector3.Distance(character.transform.position, stand) > .01f)
                {
                    character.ClearTarget();
                    if (!nav.MoveForAction(stand)) return "unreachable";
                    ownsPath = true;
                    if (Debug.isDebugBuild) Debug.Log($"[WH/Turn] approach {item.Id} stand={stand:F3}", this);
                    while (nav && nav.IsMoving)
                    {
                        await Task.Yield();
                        reason = Check();
                        if (reason != "") return reason;
                    }
                    ownsPath = false;
                    if (!nav || !nav.HasReachedDestination) return nav ? nav.LastResult : "unavailable";
                }
                while (true)
                {
                    reason = Check();
                    if (reason != "") return reason;
                    Vector3 delta = Vector3.ProjectOnPlane(item.LookPoint.position - character.transform.position, Vector3.up);
                    if (delta.sqrMagnitude < .001f) return "unreachable";
                    Quaternion goal = Quaternion.LookRotation(delta);
                    var root = character.transform;
                    root.rotation = Quaternion.RotateTowards(root.rotation, goal, 240f * Time.deltaTime);
                    if (Quaternion.Angle(root.rotation, goal) < 1f) break;
                    await Task.Yield();
                }
                await Task.Yield();
                reason = Check();
                if (reason != "") return reason;
                if (!Reachable(item)) return "unreachable";
                if (Debug.isDebugBuild) Debug.Log($"[WH/Turn] in_range {item.Id}", this);
                return "";
            }
            finally
            {
                if (ownsPath && nav && nav.IsMoving) nav.StopMoving();
            }
        }

        bool Carrying => Hands && Hands.Holding && !Hands.TravelLocked && Hands.Owner == Holder.Yining;

        internal bool CanObserveWithFullHands(PlannedAction action) =>
            character && Carrying && (action.type is "look_at" or "inspect") && Reachable(Find(action.target_id));

        public async Task<ActionResult> ExecuteAsync(PlannedAction action, int revision, CancellationToken token)
        {
            double start = Time.realtimeSinceStartupAsDouble;
            var result = new ActionResult { action_id = action.action_id };
            ActionResult Finish(string status, string reason = "")
            {
                Refresh();
                result.duration_ms = Math.Max(0, (int)((Time.realtimeSinceStartupAsDouble - start) * 1000));
                result.status = status;
                result.reason_code = reason;
                result.world_revision = Revision;
                if (Debug.isDebugBuild)
                    Debug.Log($"[WH/Turn] {action.type} {action.target_id} {status} reason={reason} ms={result.duration_ms} revision={Revision}", this);
                return result;
            }
            token.ThrowIfCancellationRequested();
            RoomItem item = Find(action.target_id);
            bool observing = CanObserveWithFullHands(action);
            bool occupied = (character && character.IsReaching) || (Hands && (Hands.TravelLocked || Hands.ControlsBody));
            if (executing || (occupied && !observing)) return Finish("failed", "busy");
            if (!item) return Finish("failed", "unknown_target");
            if (!item.Supports(action.type)) return Finish("failed", "unsupported_action");
            if (!item.Available) return Finish("failed", "unavailable");
            Refresh();
            if (revision != Revision) return Finish("failed", "stale_world");
            if (!character) return Finish("failed", "unavailable");
            var whNav = character.GetComponent<YiningNavigationController>();
            if (whNav && whNav.IsMoving) return Finish("failed", "busy");
            if (!(action.timeout_seconds > 0 && action.timeout_seconds <= 30))
                return Finish("failed", "invalid_timeout");

            executing = true;
            try
            {
                if (!observing) character.CancelGesture();
                if (!Reachable(item))
                {
                    facePlayerAfterAction = true;
                    string approachError = await WhApproachAsync(item, revision, start + action.timeout_seconds, token);
                    token.ThrowIfCancellationRequested();
                    if (approachError != "")
                        return Finish(approachError == "timeout" ? "timed_out" : "failed", approachError);
                    Refresh();
                    if (Revision != revision) return Finish("failed", "stale_world");
                    if (!Reachable(item)) return Finish("failed", "unreachable");
                }
                character.LookAt(item.LookPoint);
                bool point = action.type == "point_at";
                if (point && !character.PointAt(item.LookPoint)) return Finish("failed", "ik_unavailable");
                // A look can be accompanied by an optional gesture, never by moving the prop.
                if (!observing && action.type == "inspect" && item.Supports("point_at")) character.PointAt(item.LookPoint);
                double stable = -1;
                //等待实际到位后再保持一小段展示时间，超时绝不生成成功观察。
                while (true)
                {
                    await Task.Yield();
                    token.ThrowIfCancellationRequested();
                    double now = Time.realtimeSinceStartupAsDouble;
                    if (now - start >= action.timeout_seconds) return Finish("timed_out", "timeout");
                    if (!item || !item.Available) return Finish("failed", "unavailable");
                    Refresh();
                    if (Revision != revision) return Finish("failed", "stale_world");
                    if (!Reachable(item)) return Finish("failed", "unreachable");
                    bool ready = character.IsLookingAt(item.LookPoint) && (!point || character.IsPointing);
                    if (!ready) stable = -1;
                    else if (stable < 0) stable = now;
                    else if (now - stable > .48) break;
                }
                if (action.type == "toggle" && !item.Toggle()) return Finish("failed", "unavailable");
                result.observed_events = new[]
                {
                    new ObservedEvent
                    {
                        event_id = Guid.NewGuid().ToString("N"), action = action.type,
                        target_id = item.Id, active = item.Active,
                        participants = PlayerObserves(item) ? new[] { "yining", "player" } : new[] { "yining" }
                    }
                };
                return Finish("succeeded");
            }
            finally
            {
                if (character)
                {
                    if (!observing) character.ClearPoint();
                    character.LookAtPlayer();
                }
                executing = false;
            }
        }
    }
}
