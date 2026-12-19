#if UNITY_EDITOR
using System.Collections;
using UnityEditor;
using UnityEngine;
using UnityEngine.AI;

namespace Yining
{
    // Play Mode only. Does not execute an Agent action or send an observation.
    public static class WHApproachTest
    {
        static readonly string[] Ids = { "book_01", "book_02", "lamp_01", "tea_oolong", "tea_black", "water" };
        static YiningNavigationController running;

        [MenuItem("Tools/Yining/WH 8 - Diagnose and approach")]
        static void Approach() => Run(true);

        [MenuItem("Tools/Yining/WH 9 - Diagnose only")]
        static void Diagnose() => Run(false);

        static bool Busy(YiningClient c) => !c || c.Busy || c.State == DialogueState.Review;

        static void Run(bool walk)
        {
            if (!Application.isPlaying || EditorApplication.isPaused)
            { Debug.LogWarning("[WH/Probe] Enter Play Mode and unpause first."); return; }
            var nav = Object.FindFirstObjectByType<YiningNavigationController>();
            var client = Object.FindFirstObjectByType<YiningClient>();
            if (!nav || !nav.isActiveAndEnabled || nav.IsMoving || running || Busy(client) || !client.World)
            { Debug.LogWarning("[WH/Probe] Wait for idle YiningDemo and finish any dialogue."); return; }
            var agent = nav.GetComponent<NavMeshAgent>();
            if (!agent || !agent.isActiveAndEnabled || !agent.isOnNavMesh)
            { Debug.LogWarning("[WH/Probe] off_mesh"); return; }
            var world = client.World;
            var radiusField = new SerializedObject(world).FindProperty("tabletopRadius");
            if (radiusField == null)
            { Debug.LogWarning("[WH/Probe] Missing DemoWorld.tabletopRadius. Check project version."); return; }
            float radius = radiusField.floatValue;
            var snap = world.Capture();
            RoomItem first = null;
            int count = 0;
            foreach (string id in Ids)
            {
                var item = world.Find(id);
                if (!item || !item.Available)
                { Debug.LogWarning($"[WH/Probe] {id} missing_or_unavailable"); continue; }
                bool exists = false, reachable = false;
                foreach (var entry in snap.objects)
                    if (entry.id == id) { exists = true; reachable = entry.reachable; break; }
                if (!exists) { Debug.LogWarning($"[WH/Probe] {id} absent_from_snapshot"); continue; }
                if (reachable) { count++; continue; }
                if (!first) first = item;
                Vector3 origin = nav.transform.position + Vector3.up * 1.25f;
                Vector3 delta = item.LookPoint.position - origin;
                string blocker = Blocker(origin, item);
                string cause = (delta.magnitude > radius ? " too_far" : "") +
                    (Vector3.Dot(nav.transform.forward, delta) <= 0 ? " behind" : "") +
                    (blocker != null ? " blocked_by=" + blocker : "");
                Debug.Log($"[WH/Probe] {id} unreachable{cause} distance={delta.magnitude:F3}m limit={radius:F2}m", item);
            }
            Debug.Log($"[WH/Probe] reachable={count}/{Ids.Length} revision={snap.revision}");
            if (!walk || !first) return;
            if (!Choose(agent, first, radius, out Vector3 stand))
            {
                Debug.LogWarning($"[WH/Probe] {first.Id} no_clear_stand. Check the blue floor and player position.");
                return;
            }
            running = nav;
            nav.StartCoroutine(ApproachAndCheck(nav, client, first, stand, snap.revision));
        }

        static string Blocker(Vector3 from, RoomItem item)
        {
            if (!Physics.Linecast(from, item.LookPoint.position, out var hit,
                Physics.DefaultRaycastLayers, QueryTriggerInteraction.Ignore)) return null;
            return hit.collider.GetComponentInParent<RoomItem>() == item ? null : hit.collider.name;
        }

        static float PlayerDistance(Vector3 a, Vector3 b, Vector3 p)
        {
            a.y = b.y = p.y = 0f;
            Vector3 d = b - a;
            float t = Mathf.Clamp01(Vector3.Dot(p - a, d) / Mathf.Max(.000001f, d.sqrMagnitude));
            return Vector3.Distance(p, a + d * t);
        }

        static bool Choose(NavMeshAgent agent, RoomItem item, float radius, out Vector3 best)
        {
            Vector3 target = item.LookPoint.position;
            Vector3 start = agent.transform.position;
            best = start;
            Vector3 eye = start + Vector3.up * 1.25f;
            if (Vector3.Distance(eye, target) <= radius && Blocker(eye, item) == null) return true;
            var player = Object.FindFirstObjectByType<YiningPlayer>();
            var camera = player ? player.GetComponentInChildren<Camera>() : null;
            var filter = new NavMeshQueryFilter { agentTypeID = agent.agentTypeID, areaMask = agent.areaMask };
            var path = new NavMeshPath();
            float score = float.PositiveInfinity;
            // Test only nearby floor points, never warp or relax the object's actual reach limit.
            for (int ring = 0; ring < 5; ++ring)
            for (int i = 0; i < 32; ++i)
            {
                float theta = i * Mathf.PI / 16f;
                Vector3 sample = target + new Vector3(Mathf.Cos(theta), 0f, Mathf.Sin(theta)) *
                    Mathf.Lerp(.5f, radius, ring / 4f);
                sample.y = start.y;
                if (!NavMesh.SamplePosition(sample, out var hit, .16f, filter) ||
                    Mathf.Abs(hit.position.y - start.y) > .10f) continue;
                Vector3 origin = hit.position + Vector3.up * 1.25f;
                float dist = Vector3.Distance(origin, target);
                if (dist > radius - .035f || dist < .4f || Blocker(origin, item) != null) continue;
                if (!agent.CalculatePath(hit.position, path) || path.status != NavMeshPathStatus.PathComplete) continue;
                var corners = path.corners;
                if (corners.Length < 2) continue;
                float length = 0;
                for (int j = 1; j < corners.Length; j++)
                {
                    if (camera && PlayerDistance(corners[j-1], corners[j], camera.transform.position) < .66f)
                    { length = float.PositiveInfinity; break; }
                    length += Vector3.Distance(corners[j-1], corners[j]);
                }
                float cost = length + (dist > radius - .11f ? 1.5f : 0f);
                if (cost >= score) continue;
                score = cost;
                best = hit.position;
            }
            return !float.IsInfinity(score);
        }

        static bool SameTarget(YiningClient c, RoomItem item, int revision)
        {
            return !Busy(c) && c.World && item && item.Available && c.World.Find(item.Id) == item &&
                c.World.Capture().revision == revision;
        }

        static IEnumerator ApproachAndCheck(YiningNavigationController nav, YiningClient client, RoomItem item,
            Vector3 stand, int revision)
        {
            try
            {
                Debug.Log($"[WH/Probe] approach {item.Id} stand={stand:F3}");
                if (Vector3.Distance(nav.transform.position, stand) > .01f)
                {
                    if (!nav.MoveTo(stand)) yield break;
                    while (nav.IsMoving)
                    {
                        if (!SameTarget(client, item, revision))
                        { nav.StopMoving(); Debug.LogWarning("[WH/Probe] interrupted_or_stale"); yield break; }
                        yield return null;
                    }
                    if (!nav.HasReachedDestination) yield break;
                }
                double end = Time.realtimeSinceStartupAsDouble + 3.0;
                while (SameTarget(client, item, revision) && !nav.IsMoving)
                {
                    Vector3 delta = Vector3.ProjectOnPlane(item.LookPoint.position - nav.transform.position, Vector3.up);
                    if (delta.sqrMagnitude < .001f || Time.realtimeSinceStartupAsDouble > end)
                    { Debug.LogWarning("[WH/Probe] turn_failed"); yield break; }
                    Quaternion target = Quaternion.LookRotation(delta);
                    nav.transform.rotation = Quaternion.RotateTowards(nav.transform.rotation, target, 240f * Time.deltaTime);
                    if (Quaternion.Angle(nav.transform.rotation, target) < 1f)
                    {
                        yield return null;
                        if (!SameTarget(client, item, revision) || nav.IsMoving) yield break;
                        var final = client.World.Capture();
                        foreach (var entry in final.objects)
                            if (entry.id == item.Id)
                            {
                                Debug.Log($"[WH/Probe] {item.Id} after_reachable={entry.reachable} position={nav.transform.position:F3}");
                                yield break;
                            }
                        Debug.LogWarning("[WH/Probe] missing_after_move");
                        yield break;
                    }
                    yield return null;
                }
                Debug.LogWarning("[WH/Probe] interrupted_or_stale");
            }
            finally { running = null; }
        }
    }
}
#endif
