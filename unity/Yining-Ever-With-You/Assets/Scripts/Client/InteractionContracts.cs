using System;
using System.Threading;
using System.Threading.Tasks;

namespace Yining
{
    //JsonUtility 只走公开字段。命名与 protocols 中的 JSON 保持一致。
    [Serializable]
    public class TurnInput
    {
        public string text, source;
    }

    [Serializable]
    public class WorldObject
    {
        public string id, name, state = "available";
        public string[] actions;
        public bool visible = true, reachable = true, active;
        public float[] position;
    }

    [Serializable]
    public sealed class Senses
    {
        public string focus = "", held = "", partner_held = "", handed = "";
        public float dwell, idle, distance, motion;
        public int revisits, page, flips;
        public bool interrupted, room, arrival;
        public string seat = "standing", posture = "standing", travel = "idle";
        public float together;
    }

    [Serializable] public sealed class Presentation
    {
        public string profile_id, session_id, turn_id;
        public bool complete;
        public int characters;
    }

    [Serializable]
    public class WorldSnapshot
    {
        public Senses senses;
        public int revision;
        public float[] player_position, character_position;
        public string pointed_object_id, pointed_at;
        public WorldObject[] objects;
        public string[] capabilities;
    }

    [Serializable]
    public class TurnRequest
    {
        public int date_number;
        public string protocol_version = "1.0", profile_id, session_id, turn_id, request_id;
        public TurnInput input;
        public WorldSnapshot world;
    }

    [Serializable]
    public class SaveEntry
    {
        public string id, label, phase, updated;
        public int day;
        public bool available;
    }

    [Serializable]
    public class SaveList
    {
        public string current;
        public SaveEntry[] items;
    }

    [Serializable]
    public class OpenSave
    {
        public string id, profile_id;
    }

    [Serializable]
    public class SelectedSave
    {
        public string id;
        public DateView date;
    }

    [Serializable]
    public class DateCommand
    {
        public string profile_id, session_id, command, display_name = "", gender = "", address_style = "name";
        public int day, read_pages;
    }

    [Serializable]
    public class DateView
    {
        public bool live_arrival, window_arrival, cinematic;
        public int day, stories, revision;
        public float mood, trust, concern, linger, affinity;
        public string phase, line, ending, emotion, opening, edition, display_name, gender, address, address_style;
    }

    [Serializable]
    public class MindGauge
    {
        public string key, label;
        public float value, delta;
    }

    [Serializable]
    public class MindView
    {
        public string attitude;
        public int events;
        public MindGauge[] gauges, traits;
    }

    [Serializable]
    public class Heard
    {
        public string profile_id, session_id, action_id, turn_id;
    }

    [Serializable]
    public class ExpressionPlan
    {
        public string preset;
        public float weight, transition_seconds;
    }

    [Serializable]
    public class GazePlan
    {
        public string kind, target_id;
    }

    // A reaction is an ephemeral, non-verbal cue. It has no line, action,
    // memory or navigation fields and never creates a presentation receipt.
    [Serializable]
    public sealed class ReactionCue
    {
        public string turn_id;
        public ExpressionPlan expression;
        public GazePlan gaze;
    }

    [Serializable]
    public class SpeechStyle
    {
        public string locale, tone;
        public float rate, pitch, volume;
    }

    [Serializable]
    public class PlannedAction
    {
        public string action_id, type, target_id;
        public float timeout_seconds;
    }

    [Serializable]
    public class TurnPlan
    {
        public string protocol_version, turn_id, plan_id, provider, speech_before, gesture, follow_up_policy, initiative, movement;
        public bool confirmed_input;
        public int world_revision;
        public string[] memory_refs;
        public ExpressionPlan expression;
        public GazePlan gaze;
        public SpeechStyle speech_style;
        public PlannedAction[] actions;
    }

    [Serializable]
    public class ObservedEvent
    {
        public string event_id, actor = "yining", target_id, action;
        public string[] participants;
        public bool active;
    }

    [Serializable]
    public class ActionResult
    {
        public string protocol_version = "1.0", profile_id, session_id, turn_id, plan_id, action_id;
        public string status, reason_code = "";
        public int world_revision, duration_ms;
        public ObservedEvent[] observed_events = Array.Empty<ObservedEvent>();
    }

    [Serializable]
    public class ActionReceipt
    {
        public string status, speech_after;
        public bool reconciled;
    }

    [Serializable]
    public class MemoryItem
    {
        public string id, kind, key, value, content, source_kind, created_at, status, expires_at;
        public string[] choices;
    }

    [Serializable] public class MemoryPage { public MemoryItem[] items; }
    [Serializable] public class TraceSummary { public string summary; }
    [Serializable] internal class Correction { public string value; }
    [Serializable] internal class ClearMemories { public string profile_id; public bool confirm; }
    [Serializable] internal class CancelRequest { public string profile_id, session_id; }

    public interface IWorldStateProvider
    {
        WorldSnapshot Capture();
    }

    public interface IActionExecutor
    {
        /// <summary>仅在执行完成后报告成功。revision 取自计划对应的快照。</summary>
        Task<ActionResult> ExecuteAsync(PlannedAction action, int revision, CancellationToken cancellation);
    }

    public interface IPlayerInputProvider
    {
        string Mode { get; }
        void SelectTarget(string objectId);
    }

    //独立协议桩，绝不报告真实观察事件。演示场景用 DemoWorld。
    public sealed class MockWorld : IWorldStateProvider, IActionExecutor
    {
        public WorldSnapshot Capture() => new WorldSnapshot
        {
            revision = 1, player_position = new[] { 0f, 1.5f, 2f }, character_position = new float[3],
            pointed_at = DateTime.UtcNow.ToString("O"), pointed_object_id = "",
            objects = new[] { new WorldObject { id = "book_01", name = "測試書",
                position = new[] { 0f, 1f, .6f }, actions = new[] { "inspect" } } },
            capabilities = new[] { "inspect" }
        };

        public Task<ActionResult> ExecuteAsync(PlannedAction action, int revision, CancellationToken token)
        {
            token.ThrowIfCancellationRequested();
            string reason = revision != 1 ? "stale_world" : action.target_id != "book_01" ? "unknown_target"
                : action.type != "inspect" ? "unsupported_action" : "mock_not_observed";
            return Task.FromResult(new ActionResult { action_id = action.action_id, world_revision = 1,
                status = "failed", reason_code = reason });
        }
    }
}
