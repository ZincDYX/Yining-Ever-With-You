using System;
using System.Collections;
using System.Collections.Generic;
using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.InputSystem;
using UnityEngine.XR;
using InputDevices = UnityEngine.XR.InputDevices;
using CommonUsages = UnityEngine.XR.CommonUsages;

namespace Yining
{
    [RequireComponent(typeof(CharacterController))]
    public sealed class YiningPlayer : MonoBehaviour, IPlayerInputProvider
    {
        [SerializeField] YiningClient client;
        [SerializeField] Camera view;
        [SerializeField] DialogueView ui;
        CharacterController body;
        Vector3 spawn, eye;
        Quaternion spawnRotation, look;
        float pitch;
        float deviceHeight;
        bool trigger, grip, snap, menu, seatClick, sim, hardware;
        string watching;
        public string Seat { get; private set; } = "standing";
        bool movementProbe;
        public bool FreeToObserve => ui.CanAttend && !ui.Reading && !movementProbe;
        public bool Seated => Seat != "standing";
        Vector3 returnPoint;
        Quaternion returnRotation;

        public void Sit(string where)
        {
            if (client.Date?.phase != "playing" || !body || !ui || ui.BlocksMovement ||
                client.State == DialogueState.Acting || where != "bed" && where != "chair") return;
            if (where == Seat) { Stand(); return; }
            if (!Seated)
            {
                returnPoint = transform.position;
                returnRotation = transform.rotation;
            }
            fallSpeed = 0f;
            Seat = where;
            body.enabled = false;
            var target = where == "bed" ? new Vector3(.897f, 1.175f, -1.344f) :
                                          new Vector3(-1.043f, 1.229f, -.642f);
            var forward = where == "bed" ? new Vector3(-.18f, 0, 1) : new Vector3(1, 0, .13f);
            if (!hardware)
            {
                pitch = 0;
                view.transform.SetLocalPositionAndRotation(eye, Quaternion.identity);
                transform.rotation = Quaternion.LookRotation(forward);
            }
            // Translate the tracked origin. Never override headset rotation or tracking.
            transform.position += target - view.transform.position;
        }

        public void Stand()
        {
            if (!Seated) return;
            fallSpeed = 0f;
            Seat = "standing";
            transform.SetPositionAndRotation(returnPoint, returnRotation);
            if (!hardware)
            {
                pitch = Mathf.DeltaAngle(0, look.eulerAngles.x);
                view.transform.SetLocalPositionAndRotation(eye, look);
                body.enabled = true;
            }
        }
        float gazeTime, lostAt;
        string pendingAttention;
        int attendedDay;
        readonly HashSet<string> introduced = new();
        public float Attention { get; private set; }
        public string Mode => hardware ? "PCVR" : sim ? "XR 模擬" : "PC";
        public bool Hardware => hardware;
        public bool PoseReady => !hardware || trackedHead;
        bool trackedHead;
        public string Notice { get; private set; } = "";

        public void Initialize(YiningClient coordinator, Camera camera, DialogueView overlay)
        {
            client = coordinator;
            view = camera;
            ui = overlay;
        }

        IEnumerator Start()
        {
            body = GetComponent<CharacterController>();
            spawn = transform.position;
            spawnRotation = transform.rotation;
            eye = view.transform.localPosition;
            look = view.transform.localRotation;
            pitch = Mathf.DeltaAngle(0f, view.transform.localEulerAngles.x);
            string[] args = Environment.GetCommandLineArgs();
            int probe = Array.IndexOf(args, "--yining-probe");
            movementProbe = probe >= 0 && probe + 1 < args.Length && args[probe + 1] == "room";
            sim = Array.Exists(args, s => s == "--xr-sim");
            if (!Array.Exists(args, s => s == "--xr")) yield break;
            while (!ui.Ready) yield return null;
            Debug.Log("[WH/XR] v1 requested");
            var retry = new WaitForSecondsRealtime(.25f);
            while (true)
            {
                double deadline = Time.realtimeSinceStartupAsDouble + 20;
                bool warned = false;
                while (!XRBootstrap.Ready || !WHDisplayRunning())
                {
                    if (!warned && Time.realtimeSinceStartupAsDouble >= deadline)
                    {
                        warned = true;
                        Notice = "XR 等待連接，暫用 PC";
                        Debug.LogWarning($"[WH/XR] waiting ready={XRBootstrap.Ready} display={WHDisplayRunning()} active={XRSettings.isDeviceActive}");
                    }
                    yield return retry;
                }
                Notice = "";
                Stand();
                fallSpeed = 0f;
                hardware = true;
                sim = false;
                deviceHeight = 0f;
                whLostAt = -1;
                whNextLog = 0;
                whSamples = 0;
                trigger = grip = menu = snap = false;
                body.enabled = false;
                var systems = new List<XRInputSubsystem>();
                SubsystemManager.GetSubsystems(systems);
                foreach (var system in systems)
                {
                    if (!system.running) continue;
                    system.TrySetTrackingOriginMode(TrackingOriginModeFlags.Floor);
                    if (system.GetTrackingOriginMode() == TrackingOriginModeFlags.Device)
                        deviceHeight = eye.y;
                    break;
                }
                view.transform.SetLocalPositionAndRotation(Vector3.zero, Quaternion.identity);
                ui.SetHardware(true);
                Debug.Log($"[WH/XR] mode=PCVR display=True active={XRSettings.isDeviceActive}");
                while (hardware) yield return retry;
            }
        }

        public void SelectTarget(string objectId) => client.SelectTarget(objectId);

        void Pick(Ray ray)
        {
            Choose(client.World.Pick(ray));
        }

        void Choose(RoomItem item)
        {
            SelectTarget(item ? item.Id : "");
            if (item && item.Id == "comic" && ui.CanAttend)
            {
                ui.ToggleManuscript();
                return;
            }
            if (item && ui.CanAttend && !ui.Reading && client.Attend(item.Id, true)) pendingAttention = item.Id;
        }

        void Dwell()
        {
            var date = client.Date;
            if (attendedDay != (date?.day ?? 0))
            {
                attendedDay = date?.day ?? 0;
                introduced.Clear();
                pendingAttention = null;
            }
            if (pendingAttention != null && !client.Busy)
            {
                if (client.State != DialogueState.Recovery && client.Error == "") introduced.Add(pendingAttention);
                pendingAttention = null;
            }
            var item = !client.HoldingProp && ui.CanAttend && !ui.Reading && date?.phase == "playing"
                ? client.World.Pick(view.ViewportPointToRay(new Vector3(.5f, .5f, 0))) : null;
            string id = item && !introduced.Contains(item.Id) ? item.Id : "";
            if (id != "") lostAt = Time.unscaledTime;
            else if (ui.CanAttend && !client.HoldingProp && !ui.Reading && Time.unscaledTime - lostAt < .18f)
                return; // tolerate a momentary miss without counting it as dwell
            if (id != watching) { watching = id; gazeTime = 0; }
            Attention = 0;
            if (id == "") return;
            gazeTime += Mathf.Min(.1f, Time.unscaledDeltaTime);
            Attention = Mathf.Clamp01(gazeTime / Mathf.Max(1f, date.linger));
            if (Attention >= 1 && client.Attend(id, false)) pendingAttention = id;
        }

        // CharacterController.Move needs vertical displacement even without WASD input.
        float fallSpeed;

        void MoveDesktop(Vector3 step, float dt)
        {
            if (hardware || Seated || !body || !body.enabled)
            {
                fallSpeed = 0f;
                return;
            }
            if (dt <= 0f) return;

            // Bound a stalled frame and keep a small downward contact motion at rest.
            dt = Mathf.Min(dt, .05f);
            fallSpeed = Mathf.Max(-12f, fallSpeed + Physics.gravity.y * dt);
            step.y = Mathf.Min(-.5f, fallSpeed) * dt;
            CollisionFlags hits = body.Move(step);
            if ((hits & CollisionFlags.Below) != 0) fallSpeed = 0f;
        }

        Vector3 SlidePast(Vector3 step, Vector3 center, float radius)
        {
            var delta = Vector3.ProjectOnPlane(transform.position - center, Vector3.up);
            if ((delta + step).sqrMagnitude >= radius * radius || Vector3.Dot(step, delta) >= 0) return step;
            return Vector3.ProjectOnPlane(step, delta);
        }

        void Update()
        {
            if (!body || !ui || !ui.Ready) return;
            if (hardware)
            {
                trackedHead = TrackDevice();
                if (trackedHead) Dwell();
                else
                {
                    // Never introduce a prop from a stale tracking pose.
                    watching = "";
                    Attention = gazeTime = 0;
                }
                return;
            }
            Dwell();
            var keys = Keyboard.current;
            if (keys != null && !ui.TextFocused && keys.escapeKey.wasPressedThisFrame)
            {
                if (client.Busy) client.CancelTurn();
                else ui.ToggleMenu();
            }
            if (keys != null && keys.vKey.wasReleasedThisFrame) client.EndListening();
            if (ui.BlocksMovement)
            {
                MoveDesktop(Vector3.zero, Time.deltaTime);
                return;
            }
            Vector3 step = Vector3.zero;
            if (keys != null)
            {
                if (keys.f2Key.wasPressedThisFrame) ui.ToggleMemory();
                if (keys.f3Key.wasPressedThisFrame) ui.ToggleDebug();
                if (keys.f4Key.wasPressedThisFrame && !keys.altKey.isPressed) Notice = client.NextMicrophone();
                if (keys.f6Key.wasPressedThisFrame)
                {
                    sim = !sim;
                    Notice = "";
                }
                if (keys.bKey.wasPressedThisFrame) Sit("bed");
                if (keys.cKey.wasPressedThisFrame) Sit("chair");
                if (keys.fKey.wasPressedThisFrame) client.Room?.ToggleFollow();
                if (keys.eKey.wasPressedThisFrame) Stand();
                if (keys.homeKey.wasPressedThisFrame)
                {
                    Stand();
                    fallSpeed = 0f;
                    body.enabled = false;
                    transform.SetPositionAndRotation(spawn, spawnRotation);
                    view.transform.SetLocalPositionAndRotation(eye, look);
                    pitch = Mathf.DeltaAngle(0f, view.transform.localEulerAngles.x);
                    body.enabled = true;
                }
                if (keys.vKey.wasPressedThisFrame) client.BeginListening();
                if (keys.tKey.wasPressedThisFrame) ui.FocusInput();
                var direction = new Vector3(keys.dKey.ReadValue() - keys.aKey.ReadValue(), 0,
                    keys.wKey.ReadValue() - keys.sKey.ReadValue());
                if (!Seated && body.enabled && direction.sqrMagnitude > .01f)
                {
                    step = transform.TransformDirection(direction.normalized) * (1.2f * Time.deltaTime);
                    if (client.Room && client.Room.enabled)
                    {
                        step = SlidePast(step, client.Room.Position, .52f);
                        if (client.Room.Head) step = SlidePast(step, client.Room.Head.position, .56f);
                    }
                }
            }
            MoveDesktop(step, Time.deltaTime);
            if (sim && keys != null && keys.spaceKey.wasPressedThisFrame)
                Pick(view.ViewportPointToRay(new Vector3(.5f, .5f, 0)));
            var mouse = Mouse.current;
            if (mouse == null) return;
            if (mouse.rightButton.isPressed)
            {
                var delta = mouse.delta.ReadValue();
                transform.Rotate(0, delta.x * .12f, 0);
                pitch = Mathf.Clamp(pitch - delta.y * .12f, -75, 75);
                view.transform.localRotation = Quaternion.Euler(pitch, 0, 0);
            }
            if (mouse.leftButton.wasPressedThisFrame && (!EventSystem.current ||
                !EventSystem.current.IsPointerOverGameObject()))
            {
                Ray ray = view.ScreenPointToRay(mouse.position.ReadValue());
                RoomItem item = client.World.Pick(ray);
                if (!ui.CanAttend || ui.Reading || !client.UseProp(item, ray)) Choose(item);
            }
        }

        readonly List<XRDisplaySubsystem> whDisplays = new List<XRDisplaySubsystem>();
        double whLostAt = -1, whNextLog;
        int whSamples;

        bool WHDisplayRunning()
        {
            whDisplays.Clear();
            SubsystemManager.GetSubsystems(whDisplays);
            foreach (var display in whDisplays)
                if (display.running) return true;
            return false;
        }

        static bool WHRotation(UnityEngine.XR.InputDevice device, out Quaternion rotation)
        {
            rotation = Quaternion.identity;
            if (!device.isValid) return false;
            if (device.TryGetFeatureValue(CommonUsages.trackingState, out var state) &&
                (state & UnityEngine.XR.InputTrackingState.Rotation) == 0) return false;
            if (device.TryGetFeatureValue(CommonUsages.centerEyeRotation, out rotation) &&
                Quaternion.Dot(rotation, rotation) > .5f) return true;
            return device.TryGetFeatureValue(CommonUsages.deviceRotation, out rotation) &&
                Quaternion.Dot(rotation, rotation) > .5f;
        }

        static bool WHPosition(UnityEngine.XR.InputDevice device, out Vector3 position)
        {
            position = Vector3.zero;
            if (!device.isValid) return false;
            if (device.TryGetFeatureValue(CommonUsages.trackingState, out var state) &&
                (state & UnityEngine.XR.InputTrackingState.Position) == 0) return false;
            return device.TryGetFeatureValue(CommonUsages.centerEyePosition, out position) ||
                device.TryGetFeatureValue(CommonUsages.devicePosition, out position);
        }

        // WH/Pointer v1. Use the OpenXR aim pose where possible, keeping grip
        // tracking as a fallback for controllers without the pointer controls.
        LineRenderer whBeam, whTip;
        double whReportAt;
        UnityEngine.InputSystem.XR.XRController whController;
        UnityEngine.InputSystem.Controls.Vector3Control whAimPos;
        UnityEngine.InputSystem.Controls.QuaternionControl whAimRot;
        UnityEngine.InputSystem.Controls.ButtonControl whAimTracked;
        UnityEngine.InputSystem.Controls.AxisControl whTriggerAxis;

        void WHReadRightControls()
        {
            var right = UnityEngine.InputSystem.XR.XRController.rightHand;
            if (right == whController) return;
            whController = right;
            whAimPos = right?.TryGetChildControl<UnityEngine.InputSystem.Controls.Vector3Control>("pointer/position")
                ?? right?.TryGetChildControl<UnityEngine.InputSystem.Controls.Vector3Control>("pointerPosition");
            whAimRot = right?.TryGetChildControl<UnityEngine.InputSystem.Controls.QuaternionControl>("pointer/rotation")
                ?? right?.TryGetChildControl<UnityEngine.InputSystem.Controls.QuaternionControl>("pointerRotation");
            whAimTracked = right?.TryGetChildControl<UnityEngine.InputSystem.Controls.ButtonControl>("pointer/isTracked");
            whTriggerAxis = right?.TryGetChildControl<UnityEngine.InputSystem.Controls.AxisControl>("trigger");
        }

        bool WHRightRay(UnityEngine.XR.InputDevice hand, out Ray ray, out string source)
        {
            ray = default;
            source = "none";
            Vector3 p = Vector3.zero;
            Quaternion q = default;
            if (whAimPos != null && whAimRot != null && (whAimTracked == null || whAimTracked.isPressed))
            {
                p = whAimPos.ReadValue();
                q = whAimRot.ReadValue();
                if (Quaternion.Dot(q, q) > .5f && p.sqrMagnitude > .000001f) source = "aim";
            }
            if (source == "none")
            {
                if (!hand.isValid ||
                    (hand.TryGetFeatureValue(CommonUsages.isTracked, out var tracked) && !tracked) ||
                    !hand.TryGetFeatureValue(CommonUsages.devicePosition, out p) ||
                    !hand.TryGetFeatureValue(CommonUsages.deviceRotation, out q) ||
                    !(Quaternion.Dot(q, q) > .5f)) return false;
                source = "grip";
            }
            ray = new Ray(transform.TransformPoint(p + Vector3.up * deviceHeight),
                transform.TransformDirection(q.normalized * Vector3.forward));
            return true;
        }

        LineRenderer WHMakeLine(string title, float width)
        {
            var go = new GameObject(title);
            go.transform.SetParent(transform, false);
            var line = go.AddComponent<LineRenderer>();
            line.useWorldSpace = true;
            line.positionCount = 2;
            line.alignment = LineAlignment.View;
            line.numCapVertices = 8;
            line.startWidth = line.endWidth = width;
            line.shadowCastingMode = UnityEngine.Rendering.ShadowCastingMode.Off;
            line.receiveShadows = false;
            // The existing uGUI canvas already includes this stereo-compatible
            // vertex color material in the Windows build. No runtime Shader.Find.
            line.sharedMaterial = UnityEngine.UI.Graphic.defaultGraphicMaterial;
            return line;
        }

        void WHClearRay()
        {
            if (whBeam) whBeam.enabled = false;
            if (whTip) whTip.enabled = false;
            if (ui && ui.Ready) ui.WHAimHint(null);
        }

        void OnDisable() => WHClearRay();

        void WHShowRay(Ray ray, float distance, Color color)
        {
            if (!whBeam) whBeam = WHMakeLine("WH right ray", .005f);
            if (!whTip) whTip = WHMakeLine("WH aim dot", .021f);
            whBeam.enabled = whTip.enabled = true;
            whBeam.startColor = whBeam.endColor = whTip.startColor = whTip.endColor = color;
            Vector3 end = ray.GetPoint(Mathf.Max(.001f, distance - .008f));
            whBeam.SetPosition(0, ray.origin);
            whBeam.SetPosition(1, end);
            Vector3 edge = view.transform.right * .0015f;
            whTip.SetPosition(0, end - edge);
            whTip.SetPosition(1, end + edge);
        }

        int whGrabFrame = -1;
        string whGrabId = "";
        internal string WHGrabTarget => whGrabFrame == Time.frameCount ? whGrabId : "";

        bool WHRightPointer(UnityEngine.XR.InputDevice hand, double now)
        {
            WHReadRightControls();
            bool hasButton = hand.TryGetFeatureValue(CommonUsages.triggerButton, out var button);
            bool hasAxis = hand.TryGetFeatureValue(CommonUsages.trigger, out float axis);
            if (!hasAxis && whTriggerAxis != null)
            {
                axis = whTriggerAxis.ReadValue();
                hasAxis = true;
            }
            bool down = (hasButton && button) || (hasAxis && axis >= (trigger ? .30f : .67f));
            bool click = down && !trigger;
            bool report = click || now >= whReportAt;
            if (report) whReportAt = now + 2;
            if (!WHRightRay(hand, out var ray, out string source))
            {
                WHClearRay();
                ui.WHAimHint("右手未追蹤");
                if (report) Debug.Log($"[WH/Pointer] no_pose right={hand.isValid} click={click} axis={axis:F2}");
                return down;
            }

            bool uiHit = ui.PointAtUI(ray, click, out float uiDistance);
            bool blocked = ui.BlocksMovement;
            // Reuse the same registered 4 m collider pick as the desktop and WH tests.
            RoomItem item = !uiHit && !blocked ? client.World.Pick(ray) : null;
            bool hit = Physics.Raycast(ray, out var surface, 4f, Physics.DefaultRaycastLayers, QueryTriggerInteraction.Ignore);
            float length = uiHit ? uiDistance : (hit ? surface.distance : 4f);
            Color color = uiHit ? new Color(1f,.72f,.12f) :
                item ? new Color(.12f,1f,.3f) : new Color(.08f,.83f,1f);
            WHShowRay(ray, length, color);
            ui.WHAimHint(uiHit ? "介面" : blocked ? null : client.PlayerCarrying ? "左扳機遞出 · A 放回" :
                item ? item.Label + (WHRoomInteraction.Portable(item.Id) ? "  ·  A 拿取" : "  ·  扳機看看") : null);
            whGrabFrame = Time.frameCount;
            whGrabId = item ? item.Id : "";
            if (click && !uiHit && !blocked) Choose(item);
            if (report)
            {
                string colliderName = hit ? surface.collider.name : "-";
                string targetId = item ? item.Id : "-";
                Debug.Log($"[WH/Pointer] pose={source} click={click} axis={axis:F2} ui={uiHit} blocked={blocked} collider={colliderName} target={targetId} selected={client.World.Selected}");
            }
            return down;
        }

        void SuspendPointer()
        {
            WHClearRay();
            if (grip) client.CancelTurn();
            // Treat held controls on tracking recovery as held, not a new press.
            grip = false;
            awaitRelease = true;
            trigger = snap = menu = true;
        }

        bool awaitRelease;

        bool TrackDevice()
        {
            double now = Time.realtimeSinceStartupAsDouble;
            if (!WHDisplayRunning())
            {
                SuspendPointer();
                if (whLostAt < 0) whLostAt = now;
                if (now - whLostAt < 2) return false;
                Debug.LogWarning("[WH/XR] display stopped, waiting for restart");
                client.CancelTurn();
                Stand();
                hardware = sim = false;
                transform.SetPositionAndRotation(spawn, spawnRotation);
                view.transform.SetLocalPositionAndRotation(eye, look);
                body.enabled = true;
                ui.SetHardware(false);
                Notice = "XR 已中斷，回到 PC";
                return false;
            }
            whLostAt = -1;
            var center = InputDevices.GetDeviceAtXRNode(XRNode.CenterEye);
            var head = InputDevices.GetDeviceAtXRNode(XRNode.Head);
            bool rotOK = WHRotation(center, out var headRotation) || WHRotation(head, out headRotation);
            bool posOK = WHPosition(center, out var headPosition) || WHPosition(head, out headPosition);
            if (!rotOK || !posOK)
            {
                SuspendPointer();
                ui.WHAimHint("頭顯追蹤中斷");
                return false;
            }
            view.transform.localRotation = headRotation.normalized;
            view.transform.localPosition = headPosition + Vector3.up * deviceHeight;

            var left = InputDevices.GetDeviceAtXRNode(XRNode.LeftHand);
            if (whSamples < 60 && now >= whNextLog)
            {
                whNextLog = now + 1;
                whSamples++;
                bool rightOK = InputDevices.GetDeviceAtXRNode(XRNode.RightHand).isValid;
                Debug.Log($"[WH/XR] rot={rotOK} pos={posOK} yaw={view.transform.localEulerAngles.y:F1} center={center.isValid} head={head.isValid} L={left.isValid} R={rightOK}");
            }
            left.TryGetFeatureValue(CommonUsages.primary2DAxisClick, out var seatedButton);
            if (seatedButton && !seatClick && !ui.BlocksMovement)
            {
                if (Seated) Stand();
                else
                {
                    Vector3 headPos = view.transform.position;
                    var bed = Vector3.ProjectOnPlane(headPos - new Vector3(.897f, 0, -1.344f), Vector3.up);
                    var chair = Vector3.ProjectOnPlane(headPos - new Vector3(-1.043f, 0, -.642f), Vector3.up);
                    Sit(bed.sqrMagnitude < chair.sqrMagnitude ? "bed" : "chair");
                }
            }
            seatClick = seatedButton;
            var hand = InputDevices.GetDeviceAtXRNode(XRNode.RightHand);
            hand.TryGetFeatureValue(CommonUsages.primary2DAxis, out var stick);
            if (Mathf.Abs(stick.x) > .75f && !snap && !ui.BlocksMovement)
            {
                transform.RotateAround(view.transform.position, Vector3.up, 30 * Mathf.Sign(stick.x));
                snap = true;
            }
            if (Mathf.Abs(stick.x) < .35f) snap = false;
            left.TryGetFeatureValue(CommonUsages.primaryButton, out var opening);
            if (opening && !menu) ui.ToggleMenu();
            menu = opening;
            if (!hand.isValid || (hand.TryGetFeatureValue(CommonUsages.isTracked, out var hasPose) && !hasPose))
            {
                if (grip) client.CancelTurn();
                grip = false;
                awaitRelease = trigger = true;
                WHClearRay();
                ui.WHAimHint("右手未追蹤");
                return true;
            }
            hand.TryGetFeatureValue(CommonUsages.gripButton, out var listening);
            if (!listening) awaitRelease = false;
            // Grip takes priority over a trigger pressed on the same frame.
            // Process the final pick before freezing the ASR target on release.
            if (listening && !grip && !awaitRelease)
            {
                grip = !ui.BlocksMovement && client.BeginListening();
                awaitRelease = !grip;
            }
            trigger = WHRightPointer(hand, now);
            if (!listening && grip)
            {
                client.EndListening();
                grip = false;
            }
            return true;
        }
    }
}
