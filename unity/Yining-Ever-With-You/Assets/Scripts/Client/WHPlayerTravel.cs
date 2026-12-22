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
        [SerializeField] bool enableStickTravel;
        [SerializeField, Range(.2f, 1f)] float speed = .65f;
        YiningPlayer player;
        Camera eye;
        DialogueView ui;
        YiningClient client;
        NavMeshAgent actor;
        CharacterController body;

        void Start()
        {
            enableStickTravel |= System.Array.IndexOf(System.Environment.GetCommandLineArgs(), "--stick-travel") >= 0;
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
            float axis;
            if (player.Hardware)
            {
                if (!enableStickTravel) return;
                var head = XRDevices.GetDeviceAtXRNode(XRNode.CenterEye);
                if (!head.isValid) head = XRDevices.GetDeviceAtXRNode(XRNode.Head);
                var left = XRDevices.GetDeviceAtXRNode(XRNode.LeftHand);
                if (!head.isValid || !head.TryGetFeatureValue(XRUsages.isTracked, out var tracked) || !tracked ||
                    !left.TryGetFeatureValue(XRUsages.primary2DAxis, out var stick) || Mathf.Abs(stick.x) > .35f) return;
                axis = Mathf.Sign(stick.y) * Mathf.InverseLerp(.25f, 1f, Mathf.Abs(stick.y));
            }
            else
            {
                var keys = Keyboard.current;
                if (player.Mode != "XR 模擬" || keys == null || !body || !body.enabled) return;
                axis = keys.iKey.ReadValue() - keys.kKey.ReadValue();
            }
            if (Mathf.Abs(axis) < .01f) return;
            Vector3 forward = Vector3.ProjectOnPlane(eye.transform.forward, Vector3.up);
            if (forward.sqrMagnitude < .01f) return;
            Vector3 step = forward.normalized * (axis * speed * Mathf.Min(Time.deltaTime, .05f));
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
            if (Physics.CapsuleCast(from + Vector3.up * .23f, from + Vector3.up * 1.43f,
                .18f, step.normalized, step.magnitude + .02f, Physics.DefaultRaycastLayers,
                QueryTriggerInteraction.Ignore)) return;
            transform.position += step;
        }
    }
}
