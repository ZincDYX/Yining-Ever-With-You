using System;
using System.Collections.Generic;
using System.Threading;
using System.Threading.Tasks;
using UnityEngine;

namespace Yining
{
    /// <summary>一张固定桌面的执行器。没有导航或拿取能力，越界时报告失败。</summary>
    public sealed class DemoWorld : MonoBehaviour, IWorldStateProvider, IActionExecutor
    {
        [SerializeField] RoomItem[] items;
        [SerializeField] Camera player;
        [SerializeField] YiningCharacterController character;
        [SerializeField, Min(.1f)] float tabletopRadius = 1.4f;
        readonly Dictionary<string, RoomItem> registry = new();
        readonly Dictionary<string, (bool available, bool active, Vector3 position, Quaternion rotation)> previous = new();
        string selected = "";
        DateTime timestamp;
        bool executing;

        public int Revision { get; private set; } = 1;
        public bool LampOn => Find("lamp_01") && Find("lamp_01").Active;
        public string Selected => (DateTime.UtcNow - timestamp).TotalSeconds <= 8 ? selected : "";

        public void Initialize(Camera view, YiningCharacterController person, RoomItem[] collection)
        {
            player = view;
            character = person;
            items = collection;
        }

        void Awake()
        {
            foreach (RoomItem item in items)
            {
                if (!item || string.IsNullOrWhiteSpace(item.Id) || registry.ContainsKey(item.Id))
                    throw new InvalidOperationException("Invalid room item registration");
                registry.Add(item.Id, item);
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

        void Refresh()
        {
            foreach (var pair in registry)
            {
                RoomItem item = pair.Value;
                Transform anchor = item ? item.LookPoint : null;
                var current = (item && item.Available, item && item.Active,
                    anchor ? anchor.position : Vector3.zero, item ? item.transform.rotation : Quaternion.identity);
                if (previous.TryGetValue(pair.Key, out var last) && !last.Equals(current)) Revision++;
                previous[pair.Key] = current;
            }
        }

        static float[] Coordinates(Vector3 value) => new[] { value.x, value.y, value.z };

        bool Reachable(RoomItem item)
        {
            if (!item || !item.Available) return false;
            Vector3 origin = character.transform.position + Vector3.up * 1.25f;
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
            var records = new List<WorldObject>();
            foreach (var item in items)
            {
                if (!item || !item.Available) continue;
                records.Add(new WorldObject
                {
                    id = item.Id, name = item.Label, active = item.Active,
                    position = Coordinates(item.LookPoint.position), reachable = Reachable(item),
                    visible = Unobstructed(character.transform.position + Vector3.up * 1.4f, item),
                    actions = item.Actions
                });
            }
            return new WorldSnapshot
            {
                revision = Revision, objects = records.ToArray(),
                capabilities = new[] { "inspect", "point_at", "look_at", "toggle" },
                player_position = Coordinates(player.transform.position),
                character_position = Coordinates(character.transform.position),
                pointed_object_id = Selected, pointed_at = (Selected == "" ? DateTime.UtcNow : timestamp).ToString("O")
            };
        }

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
                return result;
            }
            token.ThrowIfCancellationRequested();
            RoomItem item = Find(action.target_id);
            if (executing) return Finish("failed", "busy");
            if (!item) return Finish("failed", "unknown_target");
            if (!item.Supports(action.type)) return Finish("failed", "unsupported_action");
            if (!item.Available) return Finish("failed", "unavailable");
            Refresh();
            if (revision != Revision) return Finish("failed", "stale_world");
            if (!Reachable(item)) return Finish("failed", "unreachable");
            if (!(action.timeout_seconds > 0 && action.timeout_seconds <= 30))
                return Finish("failed", "invalid_timeout");

            executing = true;
            try
            {
                character.CancelGesture();
                character.LookAt(item.LookPoint);
                bool point = action.type == "point_at";
                if (point && !character.PointAt(item.LookPoint)) return Finish("failed", "ik_unavailable");
                // A look can be accompanied by an optional gesture, never by moving the prop.
                if (action.type == "inspect" && item.Supports("point_at")) character.PointAt(item.LookPoint);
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
                    character.ClearPoint();
                    character.LookAtPlayer();
                }
                executing = false;
            }
        }
    }
}
