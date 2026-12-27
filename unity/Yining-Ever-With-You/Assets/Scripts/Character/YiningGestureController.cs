using System;
using UnityEngine;

namespace Yining
{
    /// <summary>Runs the locomotion and gesture tracks independently, then poses the VRM before SpringBone.</summary>
    [RequireComponent(typeof(Animator), typeof(YiningLookAtController))]
    [DefaultExecutionOrder(8500), DisallowMultipleComponent]
    public sealed class YiningGestureController : MonoBehaviour
    {
        //这些标量由 .anim 曲线驱动。手势通道独立于步态，任何时刻均不写根位移或面部曲线
        [SerializeField, HideInInspector] float breath, stride, leftKnee, rightKnee;
        [SerializeField, HideInInspector] float raiseArm, swing, nod, tilt, present;

        const int UpperLayer = 1;
        static readonly int Idle = Animator.StringToHash("Base Layer.Idle");
        static readonly int Walk = Animator.StringToHash("Base Layer.Walk");
        static readonly int Rest = Animator.StringToHash("Upper.Rest");

        Animator animator;
        YiningLookAtController gaze;
        YiningPoseRig rig;
        YiningExpressionController expression;
        Transform anchor;
        bool reaching, walking, useRight;
        float armWeight;
        bool attending;
        float attentionBlend, attentionRoll;
        internal float AppliedAttentionDegrees { get; private set; }
        int state;
        float deadline;
        string current;
        string queued;
        int lastFrame = -1;

        public event Action<string, string> GestureFinished;
        public bool IsGesturing => current != null;
        public bool IsPointing { get; private set; }
        public bool IsReaching { get; private set; }
        public Transform LeftHand => rig?.Left.Hand;
        public Transform RightHand => rig?.Right.Hand;

        // An orienting movement toward the speaker. The camera bearing sets
        // the inclination, not the words, so this never signals agreement.
        internal void Attend(bool active)
        {
            attending = active;
            AppliedAttentionDegrees = 0;
            if (active) attentionRoll = -Mathf.Clamp(gaze.BodyAngles.y / 18f, -1f, 1f) * 3.5f;
        }

        void Awake()
        {
            animator = GetComponent<Animator>();
            gaze = GetComponent<YiningLookAtController>();
            expression = GetComponent<YiningExpressionController>();
            if (!animator.isHuman || !animator.runtimeAnimatorController)
            {
                Debug.LogError("Yining requires a humanoid and the generated Animator Controller.", this);
                enabled = false;
                return;
            }
            rig = new YiningPoseRig(animator);
            if (gaze) gaze.PoseRig = rig;
        }

        static string Resolve(string gesture)
        {
            return gesture?.ToLowerInvariant() switch
            {
                "wave" => "Wave",
                "nod" => "Nod",
                "headtilt" or "head_tilt" or "tilt" => "HeadTilt",
                "talk" or "present" => "Talk",
                _ => null
            };
        }

        /// <summary>Start a one-shot upper-body track. Opt in to one queued gesture, without restarting the current clip.</summary>
        public bool PlayGesture(string gesture, bool enqueue = false)
        {
            string clip = Resolve(gesture);
            if (!isActiveAndEnabled || clip == null || !animator.isActiveAndEnabled ||
                !animator.runtimeAnimatorController || animator.layerCount <= UpperLayer ||
                anchor || lastFrame == Time.frameCount) return false;
            int hash = Animator.StringToHash("Upper." + clip);
            if (!animator.HasState(UpperLayer, hash)) return false;
            if (IsGesturing)
            {
                if (!enqueue || queued != null) return false;
                queued = clip;
                return true;
            }
            lastFrame = Time.frameCount;
            deadline = Time.unscaledTime + 5f;
            current = clip;
            state = hash;
            animator.CrossFadeInFixedTime(hash, .12f, UpperLayer, 0);
            return true;
        }

        void Finish(string status)
        {
            string previous = current;
            current = null;
            if (animator && animator.isActiveAndEnabled && animator.runtimeAnimatorController &&
                animator.layerCount > UpperLayer && animator.HasState(UpperLayer, Rest))
                animator.CrossFadeInFixedTime(Rest, .16f, UpperLayer, 0);
            if (previous != null) GestureFinished?.Invoke(previous, status);
        }

        public void CancelGesture()
        {
            queued = null;
            if (IsGesturing) Finish("cancelled");
            ClearPoint();
        }

        public void SetWalkSpeed(float metersPerSecond)
        {
            if (!isActiveAndEnabled || !animator.isActiveAndEnabled || !animator.runtimeAnimatorController) return;
            bool moving = metersPerSecond > .04f && !float.IsInfinity(metersPerSecond);
            if (moving == walking) return;
            walking = moving;
            animator.CrossFadeInFixedTime(walking ? Walk : Idle, .2f, 0, 0);
        }

        /// <summary>Point along the object ray. A true return accepts the request only. Read IsPointing after IK.</summary>
        public bool PointAt(Transform target, bool reach = false)
        {
            if (!isActiveAndEnabled || !target || !target.gameObject.activeInHierarchy ||
                IsGesturing || anchor || rig == null || !animator.isActiveAndEnabled) return false;
            useRight = reach || transform.InverseTransformPoint(target.position).x >= 0;
            var arm = useRight ? rig.Right : rig.Left;
            if (!arm.CanTarget(target.position, reach)) return false;
            anchor = target;
            reaching = reach;
            armWeight = 0;
            IsPointing = IsReaching = false;
            gaze.LookAt(target);
            return true;
        }

        public void ClearPoint()
        {
            anchor = null;
            IsPointing = IsReaching = false;
        }

        void Update()
        {
            if (!IsGesturing)
            {
                if (queued != null)
                {
                    string next = queued;
                    queued = null;
                    if (!PlayGesture(next)) GestureFinished?.Invoke(next, "unavailable");
                }
                return;
            }
            if (Time.unscaledTime > deadline || !animator.isActiveAndEnabled || !animator.runtimeAnimatorController)
            {
                queued = null;
                Finish("timed_out");
                return;
            }
            var info = animator.GetCurrentAnimatorStateInfo(UpperLayer);
            if (info.fullPathHash == state && info.normalizedTime >= 1 && !animator.IsInTransition(UpperLayer))
                Finish("succeeded");
        }

        public void Sit(Vector3 hipPosition, float blend)
        {
            if (rig == null) return;
            rig.Seat = hipPosition;
            rig.Seated = Mathf.Clamp01(blend);
        }

        void LateUpdate()
        {
            if (rig == null) return;
            Vector2 angles = gaze.isActiveAndEnabled ? gaze.BodyAngles : Vector2.zero;
            var offset = expression && !walking && !anchor ? expression.HeadOffset : Vector2.zero;
            // An arm clip can still be finishing when the player starts a
            // new turn. Only head clips and physical constraints own the neck.
            bool available = !walking && !anchor && current is not ("Nod" or "HeadTilt");
            attentionBlend = Mathf.MoveTowards(attentionBlend, attending && available ? 1 : 0,
                Time.unscaledDeltaTime / (attending ? .28f : .38f));
            float amount = available ? Mathf.SmoothStep(0, 1, attentionBlend) : 0;
            var baseline = new Vector2(Mathf.Clamp(nod + offset.x, -17, 17), Mathf.Clamp(tilt + offset.y, -18, 18));
            var pose = new Vector2(Mathf.Clamp(baseline.x - 3.2f * amount, -17, 17),
                                   Mathf.Clamp(baseline.y + attentionRoll * amount, -18, 18));
            rig.Pose(angles, breath, stride, leftKnee, rightKnee, pose.x, pose.y);
            AppliedAttentionDegrees = attending ? (pose - baseline).magnitude : 0;
            var arm = useRight ? rig.Right : rig.Left;
            if (!anchor || !anchor.gameObject.activeInHierarchy || !arm.CanTarget(anchor.position, reaching)) ClearPoint();
            armWeight = Mathf.MoveTowards(armWeight, anchor ? 1 : 0, Time.deltaTime * 4);
            if (anchor) arm.Aim(anchor.position, reaching);
            rig.Left.Pose(breath, stride, 0, 0, present, !useRight ? armWeight : 0, rig.Seated);
            rig.Right.Pose(breath, stride, raiseArm, swing, 0, useRight ? armWeight : 0, rig.Seated);
            if (anchor && armWeight >= 1)
            {
                IsPointing = !reaching && arm.Aligned(anchor.position);
                IsReaching = reaching && Vector3.Distance(anchor.position, arm.Hand.position) < .025f;
            }
        }

        void OnDisable()
        {
            CancelGesture();
            armWeight = 0;
            Attend(false);
            attentionBlend = 0;
        }
    }
}
