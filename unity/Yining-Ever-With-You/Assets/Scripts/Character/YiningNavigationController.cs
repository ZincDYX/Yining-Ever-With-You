using UnityEngine;
using UnityEngine.AI;

namespace Yining
{
    // One owner of the root. Dialogue verbs and memory writes remain in DemoWorld.
    [DisallowMultipleComponent, RequireComponent(typeof(NavMeshAgent))]
    public sealed class YiningNavigationController : MonoBehaviour
    {
        [SerializeField] Vector3 testPoint = new Vector3(-.95f, 0, 1.78f);
        [SerializeField, Min(1)] float timeoutSeconds = 14f;
        [SerializeField] string lastResult = "idle";
        public string LastResult => lastResult;
        public bool IsMoving { get; private set; }
        public bool HasReachedDestination => lastResult == "arrived";
        NavMeshAgent agent;
        YiningCharacterController actor;
        YiningClient client;
        Transform playerEye;
        Vector3 home, goal;
        Quaternion facing;
        double deadline;
        bool returning, ready, homeSet, whActionMove;
        string operation = "start";
        bool companionMove;

        internal bool Accompany(Vector3 floorPoint)
        {
            if (IsMoving) return false;
            return Begin(floorPoint, false, "companion", social: true);
        }
        Vector3 requested;
        NavMeshQueryFilter Filter => new NavMeshQueryFilter
        {
            agentTypeID = agent.agentTypeID, areaMask = agent.areaMask
        };
        bool Bound => agent && agent.isActiveAndEnabled && agent.isOnNavMesh;
        bool Busy => client && (client.Busy || client.State == DialogueState.Review);

        void Start()
        {
            agent = GetComponent<NavMeshAgent>();
            actor = GetComponent<YiningCharacterController>();
            client = FindAnyObjectByType<YiningClient>();
            var player = FindAnyObjectByType<YiningPlayer>();
            var eye = player ? player.GetComponentInChildren<Camera>() : null;
            playerEye = eye ? eye.transform : null;
            requested = transform.position;
            facing = transform.rotation;
            // In a player build the native agent can wake before the scene's NavMeshSurface.
            // Wait for all OnEnable callbacks and bind only at the authored spawn point.
            if (!agent.enabled && NavMesh.SamplePosition(requested, out _, .12f, Filter))
                agent.enabled = true;
            ready = true;
            if (!Bound) Report("off_mesh");
        }

        // Save the actual first stationary position on the baked surface, before any command moves the actor.
        bool RememberHome()
        {
            if (homeSet) return true;
            if (!Bound || agent.hasPath || agent.pathPending || !agent.updatePosition) return false;
            Vector3 origin = agent.nextPosition;
            if (!NavMesh.SamplePosition(origin, out var hit, .12f, Filter) ||
                Mathf.Abs(hit.position.y - origin.y) > .10f) return false;
            home = hit.position;
            homeSet = true;
            Debug.Log($"[WH/Nav] home_saved home={home:F3} start={requested:F3}", this);
            return true;
        }

        void Report(string result)
        {
            lastResult = result;
            Debug.Log($"[WH/Nav] {result} op={operation} requested={requested:F3} position={transform.position:F3}", this);
        }

        bool Reject(string reason)
        {
            Report(reason);
            return false;
        }

        // True means accepted. Only LastResult == "arrived" means completed.
        public bool MoveTo(Vector3 floorPoint) => Begin(floorPoint, false, "move");
        public bool ReturnHome() => Begin(home, true, "WH2_home");

        // Only the local action executor may request motion during its Acting phase.
        internal bool ReturnForRoom() => client && client.State == DialogueState.Acting &&
            !IsMoving && Begin(home, true, "room_home", true);

        internal bool MoveForAction(Vector3 floorPoint)
        {
            if (!client || client.State != DialogueState.Acting || IsMoving) return false;
            return Begin(floorPoint, false, "action", true);
        }

        bool Begin(Vector3 floorPoint, bool goHome, string label, bool forAction = false, bool social = false)
        {
            if (IsMoving) { Debug.LogWarning("[WH/Nav] busy", this); return false; }
            operation = label;
            requested = floorPoint;
            if (!Application.isPlaying || !ready || !isActiveAndEnabled) return Reject("not_ready");
            if (!Bound) return Reject("off_mesh");
            if (!actor || !actor.isActiveAndEnabled) return Reject("missing_actor");
            if ((!forAction && !social && Busy) || (!social && actor.IsGesturing) || actor.IsPointing || agent.hasPath || agent.pathPending)
                return Reject("busy");
            if (!RememberHome()) return Reject("no_valid_home");
            if (goHome) requested = floorPoint = home;
            if (float.IsNaN(floorPoint.sqrMagnitude) || float.IsInfinity(floorPoint.sqrMagnitude)) return Reject("invalid_target");
            if (!NavMesh.SamplePosition(floorPoint, out var hit, .12f, Filter) ||
                Mathf.Abs(hit.position.y - floorPoint.y) > .10f)
                return Reject("invalid_target");
            if (goHome && Vector3.Distance(transform.position, hit.position) <= .04f &&
                agent.velocity.sqrMagnitude <= .0016f)
            {
                transform.rotation = facing;
                Report("arrived");
                return true;
            }
            var path = new NavMeshPath();
            if (!agent.CalculatePath(hit.position, path) || path.status != NavMeshPathStatus.PathComplete)
                return Reject("unreachable");
            goal = hit.position;
            returning = goHome;
            if (!agent.SetPath(path)) return Reject("path_rejected");
            companionMove = social;
            whActionMove = forAction;
            agent.isStopped = false;
            IsMoving = true;
            deadline = Time.realtimeSinceStartupAsDouble + timeoutSeconds;
            Report("walking");
            return true;
        }

        void Update()
        {
            if (!IsMoving)
            {
                if (!homeSet && Time.frameCount > 0) RememberHome();
                return;
            }
            if (!Bound) { Finish("off_mesh"); return; }
            if (!actor || !actor.isActiveAndEnabled) { Finish("missing_actor"); return; }
            if (whActionMove ? (!client || client.State != DialogueState.Acting) : !companionMove && Busy)
            { Finish("interrupted"); return; }
            if (Time.realtimeSinceStartupAsDouble >= deadline) { Finish("timeout"); return; }
            if (playerEye)
            {
                var toPlayer = Vector3.ProjectOnPlane(playerEye.position - transform.position, Vector3.up);
                if (toPlayer.sqrMagnitude < .36f && Vector3.Dot(toPlayer, agent.desiredVelocity) > .001f)
                { Finish("player_blocked"); return; }
            }
            float speed = agent.velocity.magnitude;
            actor.SetWalkSpeed(speed);
            if (agent.pathPending) return;
            if (agent.hasPath && (agent.isPathStale || agent.pathStatus != NavMeshPathStatus.PathComplete))
            { Finish("path_invalid"); return; }
            float tolerance = Mathf.Min(.12f, agent.stoppingDistance + .035f);
            bool close = Vector3.Distance(transform.position, goal) <= tolerance;
            if (close && speed <= .04f && (!agent.hasPath || agent.remainingDistance <= tolerance))
                Finish("arrived");
            else if (!agent.hasPath && !close) Finish("path_lost");
        }

        void Finish(string reason)
        {
            IsMoving = false;
            whActionMove = false;
            if (Bound) { agent.isStopped = true; agent.ResetPath(); }
            if (actor && actor.isActiveAndEnabled) actor.SetWalkSpeed(0);
            if (returning && reason == "arrived") transform.rotation = facing;
            returning = false;
            Report(reason);
        }

        public void StopMoving() { if (IsMoving) Finish("cancelled"); }
        void OnDisable()
        {
#if UNITY_EDITOR
            StopAllCoroutines();
            checking = false;
#endif
            StopMoving();
        }

#if UNITY_EDITOR
        [ContextMenu("WH 1 - Walk around table")]
        void TestWalk()
        {
            if (!Application.isPlaying || !ready || !Bound || IsMoving) return;
            TestTable();
            if (lastResult == "table_excluded") Begin(testPoint, false, "WH1_walk");
        }
        [ContextMenu("WH 2 - Return home")]
        void TestReturn() => ReturnHome();
        [ContextMenu("WH 3 - Outside room")]
        void TestInvalid() => Begin(new Vector3(8, 0, 8), false, "WH3_outside");
        [ContextMenu("WH 4 - Cancel")]
        void TestCancel() => StopMoving();
        [ContextMenu("WH 5 - Check table exclusion")]
        void TestTable()
        {
            if (!Application.isPlaying || !ready || !Bound || IsMoving) return;
            operation = "WH5_table";
            requested = new Vector3(0, 0, .61f);
            bool walkable = NavMesh.SamplePosition(requested, out _, .12f, Filter);
            Report(walkable ? "table_still_walkable" : "table_excluded");
        }

        bool checking;
        [ContextMenu("WH 6 - Round trip and check items")]
        void RoundTrip()
        {
            if (!Application.isPlaying || !ready || !isActiveAndEnabled || !Bound || IsMoving || checking || Busy)
            {
                Debug.LogWarning("[WH/Nav] Start Play and wait for an idle agent on the mesh.", this);
                return;
            }
            if (!RememberHome() || Vector3.Distance(transform.position, home) > .12f ||
                Vector3.Distance(testPoint, home) < .4f)
            {
                Debug.LogWarning("[WH/Nav] Use WH 2 first or restart Play. Check Test Point.", this);
                return;
            }
            StartCoroutine(CheckBothWays());
        }

        System.Collections.IEnumerator CheckBothWays()
        {
            checking = true;
            try
            {
                TestTable();
                if (lastResult != "table_excluded" || !Begin(testPoint, false, "WH1_walk")) yield break;
                while (IsMoving) yield return null;
                if (!HasReachedDestination || operation != "WH1_walk") yield break;
                if (!ReturnHome()) yield break;
                while (IsMoving) yield return null;
                if (!HasReachedDestination || operation != "WH2_home") yield break;
                yield return null;
                if (IsMoving || operation != "WH2_home" || Vector3.Distance(transform.position, home) > .12f)
                    yield break;
                Debug.Log("[WH/Nav] round_trip_ok", this);
                CheckItems();
            }
            finally { checking = false; }
        }

        [ContextMenu("WH 7 - Check item reachability")]
        void CheckItems()
        {
            if (!Application.isPlaying || !ready || IsMoving || !client || !client.World || Busy)
            {
                Debug.LogWarning("[WH/Items] Wait for idle Play Mode with DemoWorld.", this);
                return;
            }
            var world = client.World;
            var snapshot = world.Capture();
            var lines = new System.Text.StringBuilder();
            string[] ids = { "book_01", "book_02", "lamp_01", "tea_oolong", "tea_black", "water" };
            int count = 0;
            foreach (var id in ids)
            {
                var item = world.Find(id);
                if (!item || !item.Available)
                {
                    lines.AppendLine($"{id} missing_or_unavailable");
                    continue;
                }
                bool found = false;
                foreach (var entry in snapshot.objects)
                {
                    if (entry.id != id) continue;
                    found = true;
                    if (entry.reachable) count++;
                    Vector3 delta = item.LookPoint.position - (transform.position + Vector3.up * 1.25f);
                    bool inFront = Vector3.Dot(delta, transform.forward) > 0;
                    lines.AppendLine($"{id} reachable={entry.reachable} visible={entry.visible} distance={delta.magnitude:F2}m front={inFront}");
                    break;
                }
                if (!found) lines.AppendLine($"{id} absent_from_snapshot");
            }
            Debug.Log($"[WH/Items] reachable={count}/{ids.Length} revision={snapshot.revision}\n{lines}", this);
        }
#endif
    }
}
