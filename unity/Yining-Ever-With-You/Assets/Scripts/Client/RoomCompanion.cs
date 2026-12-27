using System;
using System.Threading;
using System.Threading.Tasks;
using UnityEngine;
using UnityEngine.AI;

namespace Yining
{
    // The model chooses a social intention. Only the local navigation owner can
    // move the actor. A request to accompany is never an object action receipt.
    public sealed class RoomCompanion : MonoBehaviour
    {
        static readonly Vector3 BedHip = new(.882f, .673f, -.592f);
        static readonly Vector3 Dock = new(.318f, 0, -.598f);
        static readonly Vector3 WindowSide = new(.37f, 0, -1.86f);
        static readonly Vector3 Entry = new(-.96f, 0, 1.31f);
        NavMeshPath path;
        YiningClient client;
        YiningCharacterController actor;
        YiningNavigationController nav;
        YiningGestureController pose;
        NavMeshAgent agent;
        Transform eye;
        YiningPlayer player;
        Transform watch;
        Vector3 destination, lastPlayer;
        bool pendingSeat, walking, sitting, manual, automatic, opening;
        float blend, nextPlan, together, observeAt, greetingUntil;
        int day, invited;
        string travel = "idle";

        public bool Seated => blend >= .995f;
        public bool Following => manual || automatic;
        public bool Moving => walking || pendingSeat || (blend > 0 && !Seated);
        public bool Opening => opening;
        public string Travel => travel;
        public Transform Head => actor ? actor.Head : null;
        public Vector3 Position => Vector3.Lerp(actor.transform.position,
            new Vector3(BedHip.x, actor.transform.position.y, BedHip.z), blend);
        public float BesideTime => together;
        NavMeshQueryFilter Filter => new() { agentTypeID = agent.agentTypeID, areaMask = agent.areaMask };

        public void Bind(YiningClient owner, YiningCharacterController character, Camera camera)
        {
            path = new NavMeshPath();
            client = owner;
            eye = camera.transform;
            player = camera.GetComponentInParent<YiningPlayer>();
            actor = character;
            pose = actor.GetComponent<YiningGestureController>();
            nav = actor.GetComponent<YiningNavigationController>();
            agent = actor.GetComponent<NavMeshAgent>();
            enabled = nav && agent && pose && player;
        }

        bool Sample(Vector3 point, float radius, out Vector3 floor)
        {
            point.y = 0;
            floor = Vector3.zero;
            if (!agent || !agent.isActiveAndEnabled || !agent.isOnNavMesh ||
                !NavMesh.SamplePosition(point, out var hit, radius, Filter) ||
                Mathf.Abs(hit.position.y) > .1f) return false;
            floor = hit.position;
            return agent.CalculatePath(floor, path) && path.status == NavMeshPathStatus.PathComplete;
        }

        static float Distance(Vector3 a, Vector3 b) => Vector3.ProjectOnPlane(a - b, Vector3.up).magnitude;

        public void BeginVisit(int visit)
        {
            if (!enabled || day == visit) return;
            ResetVisit();
            day = visit;
            // Both anchors are inside the room. Never warp across a wall
            // on a resumed visit or through a player's current location.
            bool window = visit == 1 && client.Date?.window_arrival == true;
            if (window && Sample(WindowSide, .46f, out var spot) && Distance(eye.position, spot) > .61f
                && NavMesh.CalculatePath(spot, Dock, agent.areaMask, path)
                && path.status == NavMeshPathStatus.PathComplete && agent.Warp(spot))
            {
                actor.transform.rotation = Quaternion.LookRotation(Vector3.ProjectOnPlane(eye.position - spot, Vector3.up));
                actor.LookAtPlayer();
                greetingUntil = Time.unscaledTime + 2.2f;
                opening = true;
                return;
            }
            if (visit == 1 && Sample(Entry, .38f, out var entry) && Distance(eye.position, entry) > .61f)
            {
                agent.Warp(entry);
                Debug.Log($"YINING_ENTRY {actor.transform.position:F3}");
                actor.transform.rotation = Quaternion.LookRotation(Vector3.back);
            }
            opening = true;
            GoToBed();
        }

        public void ResumeVisit(int visit)
        {
            if (!enabled || day == visit) return;
            day = visit;
            actor.LookAtPlayer();
            GoToBed();
        }

        public void ResetVisit()
        {
            if (walking) nav.StopMoving();
            manual = automatic = pendingSeat = opening = sitting = walking = false;
            watch = null;
            together = blend = greetingUntil = 0;
            day = invited = 0;
            travel = "idle";
            if (pose) pose.Sit(BedHip, 0);
            if (player) player.Stand();
        }

        internal void CancelSeat()
        {
            StopSocial();
            sitting = false;
        }

        public void ToggleFollow()
        {
            if (client.LocalRoomTurn || client.TravelLocked) return;
            if (!enabled || client.Date?.phase != "playing" || client.State == DialogueState.Acting) return;
            bool start = !Following;
            StopSocial();
            manual = start;
            if (manual) StartFollowing();
        }

        void StartFollowing()
        {
            sitting = false;
            lastPlayer = eye.position + Vector3.up + Vector3.right * 3;
            nextPlan = 0;
            travel = "following";
            actor.LookAtPlayer();
        }

        // A model-initiated approach can outlive the HTTP request. Relinquish
        // just that observation when the player speaks or chooses another item.
        internal void ReleaseWatch()
        {
            if (watch) StopSocial();
        }

        void StopSocial()
        {
            if (walking) nav.StopMoving();
            manual = automatic = pendingSeat = opening = walking = false;
            watch = null;
            travel = "idle";
        }

        public void GoToBed()
        {
            if (client.TravelLocked || !enabled || Seated || client.State == DialogueState.Acting) return;
            if (walking) nav.StopMoving();
            walking = manual = automatic = false;
            watch = null;
            if (!Sample(Dock, .31f, out destination) || Distance(destination, eye.position) < .48f)
            {
                Blocked();
                return;
            }
            pendingSeat = true;
            if (Distance(destination, actor.transform.position) > .11f) Walk(destination);
        }

        public void Intent(TurnPlan plan)
        {
            if (client.TravelLocked || !enabled || opening || manual || plan.actions.Length != 0) return;
            if (plan.movement == "follow")
            {
                StopSocial();
                automatic = true;
                StartFollowing();
            }
            else if (plan.movement == "bed") GoToBed();
            else if (plan.movement == "approach" && client.World.Find(plan.gaze?.target_id) is RoomItem item &&
                     item && item.Available && client.World.StandNear(item, out var stand))
            {
                StopSocial();
                sitting = false;
                watch = item.LookPoint;
                destination = stand;
                observeAt = Time.unscaledTime + 8;
            }
            else if (automatic) StopSocial();
        }

        public async Task PrepareAction(CancellationToken token)
        {
            if (!enabled) return;
            StopSocial();
            sitting = false;
            while (this && enabled && blend > 0)
            {
                token.ThrowIfCancellationRequested();
                await Task.Yield();
            }
        }

        void Walk(Vector3 to)
        {
            destination = to;
            if (!nav.Accompany(to)) { Blocked(); return; }
            walking = true;
            travel = "following";
        }

        void Blocked()
        {
            pendingSeat = walking = opening = false;
            watch = null;
            nextPlan = Time.unscaledTime + 1;
            travel = "blocked";
        }

        void PlanAlongside()
        {
            nextPlan = Time.unscaledTime + .65f;
            Vector3 p = eye.position;
            if (Distance(p, lastPlayer) < .34f && travel != "blocked") return;
            lastPlayer = p;
            float best = float.PositiveInfinity;
            Vector3 choice = default;
            // Choose a side with a clear route. Never walk through the player
            // or place the character directly in front of what they are reading.
            for (int i = 0; i < 12; i++)
            {
                Vector3 offset = Quaternion.Euler(0, i * 30, 0) * Vector3.forward;
                if (!Sample(p + offset * .92f, .26f, out var to) || Distance(p, to) < .72f) continue;
                float cost = 0;
                var corners = path.corners;
                for (int j = 1; j < corners.Length; j++)
                {
                    var a = corners[j - 1];
                    var delta = corners[j] - a;
                    float t = Mathf.Clamp01(Vector3.Dot(p - a, delta) / Mathf.Max(.0001f, delta.sqrMagnitude));
                    if (Distance(a + t * delta, p) < .55f) { cost = float.PositiveInfinity; break; }
                    cost += delta.magnitude;
                }
                cost += .54f * Mathf.Abs(Vector3.Dot(eye.forward, offset));
                if (cost >= best) continue;
                best = cost;
                choice = to;
            }
            if (float.IsInfinity(best)) { Blocked(); return; }
            if (Distance(actor.transform.position, choice) > .32f) Walk(choice);
            else travel = "arrived";
        }

        bool Turn(Vector3 direction)
        {
            direction.y = 0;
            if (direction.sqrMagnitude < .001f) return true;
            var q = Quaternion.LookRotation(direction);
            actor.transform.rotation = Quaternion.RotateTowards(actor.transform.rotation, q, 195 * Time.deltaTime);
            return Quaternion.Angle(actor.transform.rotation, q) < 5;
        }

        public void Observe(Senses s)
        {
            if (!enabled) return;
            s.room = true;
            s.seat = player.Seat;
            s.posture = Seated ? "bed" : nav.IsMoving ? "walking" : "standing";
            s.travel = travel;
            s.together = Mathf.Min(3600, together);
            s.distance = Mathf.Min(100, Vector3.Distance(eye.position, Position + Vector3.up * (Seated ? 1.28f : 1.5f)));
        }

        void Update()
        {
            if (!client || !player || !actor || client.Date?.phase != "playing") return;
            if (!player.PoseReady) { together = 0; return; }
            if (client.State == DialogueState.Acting || client.TravelLocked) return;
            if (opening && greetingUntil > 0)
            {
                if (Time.unscaledTime < greetingUntil) return;
                greetingUntil = 0;
                GoToBed();
            }
            if (walking && !nav.IsMoving)
            {
                walking = false;
                if (!nav.HasReachedDestination || Distance(actor.transform.position, destination) > .19f)
                    Blocked();
                else travel = "arrived";
            }
            if (pendingSeat && !walking && Turn(new Vector3(-1, 0, .54f)))
            {
                sitting = true;
                pendingSeat = false;
                actor.LookAtPlayer();
            }
            blend = Mathf.MoveTowards(blend, sitting ? 1 : 0, Time.deltaTime / (sitting ? 1.12f : .88f));
            pose.Sit(BedHip, blend);
            if (Seated)
            {
                opening = false;
                travel = "arrived";
                Vector3 toward = (eye.position - BedHip).normalized;
                Turn(Vector3.RotateTowards(Vector3.left, Vector3.ProjectOnPlane(toward, Vector3.up),
                    .78f, 0));
            }
            bool beside = Seated && player.Seat == "bed" && Distance(eye.position, BedHip) < 1.2f;
            together = beside ? together + Time.deltaTime : 0;
            if (together >= 2.1f && day != invited && !client.Busy && player.FreeToObserve && client.Consider())
                invited = day;
            if (blend > 0 || walking || pendingSeat || nav.IsMoving) return;
            if (watch && Time.unscaledTime < observeAt)
            {
                if (Distance(destination, actor.transform.position) > .2f) Walk(destination);
                else { Turn(watch.position - actor.transform.position); actor.LookAt(watch); }
                return;
            }
            if (watch) { watch = null; actor.LookAtPlayer(); }
            if (Following && Time.unscaledTime >= nextPlan) PlanAlongside();
            if (!walking && !client.Busy) Turn(eye.position - actor.transform.position);
        }
    }
}
