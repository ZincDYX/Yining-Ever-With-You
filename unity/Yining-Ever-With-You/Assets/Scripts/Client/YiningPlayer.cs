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
        bool trigger, grip, snap, menu, sim, hardware;
        string watching;
        float gazeTime;
        int attendedDay;
        readonly HashSet<string> introduced = new();
        public float Attention { get; private set; }
        public string Mode => hardware ? "PCVR" : sim ? "XR 模擬" : "PC";
        public bool Hardware => hardware;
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
            sim = Array.Exists(args, s => s == "--xr-sim");
            if (!Array.Exists(args, s => s == "--xr")) yield break;
            while (!ui.Ready) yield return null;
            double deadline = Time.realtimeSinceStartupAsDouble + 20;
            while (!XRBootstrap.Ready && Time.realtimeSinceStartupAsDouble < deadline) yield return null;
            if (XRSettings.isDeviceActive && XRBootstrap.Ready)
            {
                hardware = true;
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
            }
            else Notice = "XR 未連接，已回到 PC";
        }

        public void SelectTarget(string objectId) => client.SelectTarget(objectId);

        void Pick(Ray ray)
        {
            RoomItem item = client.World.Pick(ray);
            SelectTarget(item ? item.Id : "");
            if (item && ui.CanAttend && client.Attend(item.Id, true)) introduced.Add(item.Id);
        }

        void Dwell()
        {
            var date = client.Date;
            if (attendedDay != (date?.day ?? 0))
            {
                attendedDay = date?.day ?? 0;
                introduced.Clear();
            }
            var item = ui.CanAttend && date?.phase == "playing"
                ? client.World.Pick(view.ViewportPointToRay(new Vector3(.5f, .5f, 0))) : null;
            string id = item && !introduced.Contains(item.Id) ? item.Id : "";
            if (id != watching) { watching = id; gazeTime = 0; }
            Attention = 0;
            if (id == "") return;
            gazeTime += Mathf.Min(.1f, Time.unscaledDeltaTime);
            Attention = Mathf.Clamp01(gazeTime / Mathf.Max(1f, date.linger));
            if (Attention >= 1 && client.Attend(id, false)) introduced.Add(id);
        }

        void Update()
        {
            if (!body || !ui || !ui.Ready) return;
            if (hardware)
            {
                TrackDevice();
                Dwell();
                return;
            }
            Dwell();
            var keys = Keyboard.current;
            if (keys != null && keys.escapeKey.wasPressedThisFrame)
            {
                if (client.Busy) client.CancelTurn();
                else ui.ToggleMenu();
            }
            if (keys != null && keys.vKey.wasReleasedThisFrame) client.EndListening();
            if (ui.BlocksMovement) return;
            if (keys != null)
            {
                if (keys.f2Key.wasPressedThisFrame) ui.ToggleMemory();
                if (keys.f3Key.wasPressedThisFrame) ui.ToggleDebug();
                if (keys.f6Key.wasPressedThisFrame)
                {
                    sim = !sim;
                    Notice = "";
                }
                if (keys.homeKey.wasPressedThisFrame)
                {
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
                if (direction.sqrMagnitude > .01f)
                    body.Move(transform.TransformDirection(direction.normalized) * (1.2f * Time.deltaTime));
                if (sim && keys.spaceKey.wasPressedThisFrame)
                    Pick(view.ViewportPointToRay(new Vector3(.5f, .5f, 0)));
            }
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
                Pick(view.ScreenPointToRay(mouse.position.ReadValue()));
        }

        void TrackDevice()
        {
            if (!XRSettings.isDeviceActive)
            {
                client.CancelTurn();
                hardware = sim = false;
                transform.SetPositionAndRotation(spawn, spawnRotation);
                view.transform.SetLocalPositionAndRotation(eye, look);
                body.enabled = true;
                ui.SetHardware(false);
                Notice = "XR 已中斷，回到 PC";
                return;
            }
            var head = InputDevices.GetDeviceAtXRNode(XRNode.CenterEye);
            if (!head.isValid) head = InputDevices.GetDeviceAtXRNode(XRNode.Head);
            if (head.TryGetFeatureValue(CommonUsages.devicePosition, out var headPosition) &&
                head.TryGetFeatureValue(CommonUsages.deviceRotation, out var headRotation))
                view.transform.SetLocalPositionAndRotation(headPosition + Vector3.up * deviceHeight, headRotation);

            var left = InputDevices.GetDeviceAtXRNode(XRNode.LeftHand);
            left.TryGetFeatureValue(CommonUsages.primary2DAxis, out var stick);
            if (Mathf.Abs(stick.x) > .75f && !snap && !ui.BlocksMovement)
            {
                transform.RotateAround(view.transform.position, Vector3.up, 30 * Mathf.Sign(stick.x));
                snap = true;
            }
            if (Mathf.Abs(stick.x) < .35f) snap = false;
            left.TryGetFeatureValue(CommonUsages.primaryButton, out var opening);
            if (opening && !menu) ui.ToggleMenu();
            menu = opening;
            var hand = InputDevices.GetDeviceAtXRNode(XRNode.RightHand);
            hand.TryGetFeatureValue(CommonUsages.triggerButton, out var pressed);
            hand.TryGetFeatureValue(CommonUsages.gripButton, out var listening);
            if (hand.TryGetFeatureValue(CommonUsages.devicePosition, out var handPosition) &&
                hand.TryGetFeatureValue(CommonUsages.deviceRotation, out var handRotation))
            {
                var ray = new Ray(transform.TransformPoint(handPosition + Vector3.up * deviceHeight),
                    transform.TransformDirection(handRotation * Vector3.forward));
                bool uiHit = ui.PointAtUI(ray, pressed && !trigger);
                if (pressed && !trigger && !uiHit && !ui.BlocksMovement) Pick(ray);
            }
            if (listening && !grip && !ui.BlocksMovement) client.BeginListening();
            if (!listening && grip)
            {
                if (hand.isValid) client.EndListening();
                else client.CancelTurn();
            }
            trigger = pressed;
            grip = listening;
        }
    }
}
