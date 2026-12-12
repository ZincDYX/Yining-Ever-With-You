using UnityEngine;
using UnityEngine.InputSystem;

namespace Yining
{
    /// <summary>Desktop-only preview buttons attached to CharacterTest's camera. Never on a player rig.</summary>
    [RequireComponent(typeof(Camera)), DisallowMultipleComponent]
    public sealed class YiningCharacterPreview : MonoBehaviour
    {
        [SerializeField] YiningCharacterController subject;
        [SerializeField] Transform marker;
        [SerializeField] float height;
        [SerializeField] float eyeHeight;
        [SerializeField] Vector3 front;
        [SerializeField] bool showControls;
        AudioClip tone;
        bool walking;
        bool fullBody;

        public void Configure(YiningCharacterController actor, Transform target, float measuredHeight, float eyes, Vector3 forward)
        {
            subject = actor;
            marker = target;
            height = measuredHeight;
            eyeHeight = eyes;
            front = forward;
            Frame(false);
        }

        public void Frame(bool full)
        {
            if (!subject) return;
            fullBody = full;
            var cameraComponent = GetComponent<Camera>();
            cameraComponent.fieldOfView = 44f;
            cameraComponent.nearClipPlane = .03f;
            cameraComponent.farClipPlane = 60f;
            float center = full ? .5f * height : eyeHeight - .16f;
            float halfSpan = full ? .58f * height : Mathf.Max(.425f, height - center + .055f);
            float distance = halfSpan / Mathf.Tan(cameraComponent.fieldOfView * .5f * Mathf.Deg2Rad) + .08f;
            Vector3 focus = subject.transform.position + Vector3.up * center;
            transform.SetPositionAndRotation(focus + front * distance, Quaternion.LookRotation(-front, Vector3.up));
        }

        void Start()
        {
            if (subject) subject.BindPlayer(transform);
        }

        void Update()
        {
            var keys = Keyboard.current;
            if (keys == null) return;
            if (keys.f1Key.wasPressedThisFrame) showControls = !showControls;
            if (keys.f2Key.wasPressedThisFrame) Frame(!fullBody);
        }

        void OnGUI()
        {
            if (!subject || !showControls) return;
            GUILayout.BeginArea(new Rect(16, 16, 200, Mathf.Min(Screen.height - 32, 545)), GUI.skin.box);
            GUILayout.Label("YINING    /    CHARACTER");
            if (GUILayout.Button("Greet")) subject.ApplyPresentation("happy", .65f, .3f, "wave", null);
            if (GUILayout.Button("Angry")) subject.SetExpression("angry", .85f);
            if (GUILayout.Button("Relax")) subject.SetExpression("relaxed", .65f);
            if (GUILayout.Button("Nod")) subject.PlayGesture("nod");
            if (GUILayout.Button("Head tilt")) subject.PlayGesture("headtilt");
            if (GUILayout.Button("Look away")) subject.LookAway();
            if (GUILayout.Button("Look at marker")) subject.LookAt(marker);
            if (GUILayout.Button("Point at marker")) subject.PointAt(marker);
            if (GUILayout.Button("Blink")) subject.GetComponent<YiningBlinkController>().BlinkNow();
            if (GUILayout.Button("Test tone + talk")) PlayTestTone();
            if (GUILayout.Button(walking ? "Stand" : "Walk in place"))
            {
                walking = !walking;
                subject.SetWalkSpeed(walking ? 1 : 0);
            }
            if (GUILayout.Button("Reset"))
            {
                walking = false;
                subject.SetWalkSpeed(0);
                subject.CancelGesture();
                subject.SetExpression("neutral");
                subject.LookAtPlayer();
                subject.Voice.Stop();
            }
            if (GUILayout.Button("F2  /  Camera")) Frame(!fullBody);
            if (GUILayout.Button("F1  /  Hide")) showControls = false;
            GUILayout.EndArea();
        }

        //只在独立测试场景使用本地合成的脉冲音，避免与正式语音模块争用
        public void PlayTestTone()
        {
            if (!subject || subject.Voice.isPlaying) return;
            if (!tone)
            {
                const int rate = 24000;
                var data = new float[2 * rate];
                for (int i = 0; i < data.Length; i++)
                {
                    float t = (float)i / rate;
                    data[i] = .12f * Mathf.Sin(2 * Mathf.PI * 290 * t) * Mathf.Pow(Mathf.Sin(3 * Mathf.PI * t), 4);
                }
                tone = AudioClip.Create("Local RMS test", data.Length, 1, rate, false);
                tone.SetData(data, 0);
            }
            subject.Voice.clip = tone;
            subject.Voice.Play();
            subject.PlayGesture("talk");
        }

        void OnDestroy()
        {
            if (tone) Destroy(tone);
        }
    }
}
