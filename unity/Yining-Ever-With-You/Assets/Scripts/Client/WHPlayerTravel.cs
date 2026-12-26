using UnityEngine;
using UnityEngine.AI;
using UnityEngine.InputSystem;
using UnityEngine.XR;
using XRDevices = UnityEngine.XR.InputDevices;
using XRUsages = UnityEngine.XR.CommonUsages;

namespace Yining
{
    // Supplemental travel only. The existing player keeps ownership of tracking, picking and snap turning.
    [DisallowMultipleComponent]
    public sealed class WHPlayerTravel : MonoBehaviour
    {
        bool roomScaleOnly;
        readonly RaycastHit[] obstacles = new RaycastHit[24];
        [SerializeField, Range(.2f, 1f)] float speed = .65f;
        YiningPlayer player;
        Camera eye;
        DialogueView ui;
        YiningClient client;
        NavMeshAgent actor;
        CharacterController body;

        void Start()
        {
            roomScaleOnly = System.Array.IndexOf(System.Environment.GetCommandLineArgs(), "--room-scale-only") >= 0;
            player = GetComponent<YiningPlayer>();
            eye = GetComponentInChildren<Camera>();
            body = GetComponent<CharacterController>();
            client = FindAnyObjectByType<YiningClient>();
            ui = client ? client.GetComponent<DialogueView>() : null;
            var person = FindAnyObjectByType<YiningCharacterController>();
            if (person) actor = person.GetComponent<NavMeshAgent>();
        }

        void LateUpdate()
        {
            if (!player || !player.PoseReady || player.Seated || !player.isActiveAndEnabled || !eye || !actor || !ui || !ui.Ready ||
                ui.BlocksMovement || !client || client.State == DialogueState.Review) return;
            Vector2 stick;
            if (player.Hardware)
            {
                if (roomScaleOnly) return;
                var left = XRDevices.GetDeviceAtXRNode(XRNode.LeftHand);
                if (!left.isValid || (left.TryGetFeatureValue(XRUsages.isTracked, out var tracked) && !tracked) ||
                    !left.TryGetFeatureValue(XRUsages.primary2DAxis, out stick)) return;
            }
            else
            {
                var keys = Keyboard.current;
                if (player.Mode != "XR 模擬" || keys == null || !body || !body.enabled) return;
                stick = new Vector2(keys.lKey.ReadValue() - keys.jKey.ReadValue(),
                                    keys.iKey.ReadValue() - keys.kKey.ReadValue());
            }
            var step = TravelVector(stick, eye.transform.forward, transform.forward) *
                       (speed * Mathf.Min(Time.deltaTime, .05f));
            if (step.sqrMagnitude < .00000001f) return;
            Vector3 from = eye.transform.position;
            from.y = transform.position.y;
            var filter = new NavMeshQueryFilter { agentTypeID = actor.agentTypeID, areaMask = actor.areaMask };
            if (!NavMesh.SamplePosition(from, out var a, .10f, filter) ||
                !NavMesh.SamplePosition(from + step, out var b, .10f, filter) ||
                Vector3.ProjectOnPlane(a.position - from, Vector3.up).sqrMagnitude > .000004f ||
                Vector3.ProjectOnPlane(b.position - from - step, Vector3.up).sqrMagnitude > .000004f ||
                NavMesh.Raycast(a.position, b.position, out _, filter)) return;
            Vector3 person = client.Room && client.Room.enabled ? client.Room.Position : actor.transform.position;
            Vector3 separation = Vector3.ProjectOnPlane(from - person, Vector3.up);
            if ((separation + step).sqrMagnitude < .36f &&
                (separation + step).sqrMagnitude < separation.sqrMagnitude) return;
            if (!player.Hardware) { body.Move(step); return; }
            int n = Physics.CapsuleCastNonAlloc(from + Vector3.up * .23f, from + Vector3.up * 1.43f,
                .18f, step.normalized, obstacles, step.magnitude + .02f, Physics.DefaultRaycastLayers,
                QueryTriggerInteraction.Ignore);
            if (n == obstacles.Length) return;
            for (int i = 0; i < n; i++)
                if (!client.IsCarried(obstacles[i].collider)) return;
            transform.position += step;
        }

        // A radial dead zone gives the same speed on diagonals; pitching the
        // headset down to inspect the carried prop never moves the rig vertically.
        public static Vector3 TravelVector(Vector2 stick, Vector3 gaze, Vector3 fallback)
        {
            var heading = Vector3.ProjectOnPlane(gaze, Vector3.up);
            if (heading.sqrMagnitude < .01f) heading = Vector3.ProjectOnPlane(fallback, Vector3.up);
            heading.Normalize();
            var axes = stick.normalized * Mathf.InverseLerp(.21f, 1, stick.magnitude);
            return heading * axes.y + Vector3.Cross(Vector3.up, heading) * axes.x;
        }
    }
}
