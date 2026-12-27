using UnityEngine;
using UniVRM10;

namespace Yining
{
    public interface ICharacterController
    {
        AudioSource Voice { get; }
        bool SetExpression(string preset, float weight = 1f, float transitionSeconds = .3f);
        void BindPlayer(Transform head);
        void LookAt(Transform target);
        void LookAtPlayer();
        void LookAway();
        void ClearTarget();
        bool IsLookingAt(Transform target);
        bool PlayGesture(string gesture);
        bool IsGesturing { get; }
        void CancelGesture();
        void SetWalkSpeed(float metersPerSecond);
        bool PointAt(Transform target);
        bool IsPointing { get; }
        void ClearPoint();
    }

    /// <summary>Facade for the local avatar. Call on the Unity main thread with resolved scene anchors.</summary>
    [RequireComponent(typeof(Vrm10Instance), typeof(YiningExpressionController), typeof(YiningGestureController))]
    [DisallowMultipleComponent]
    public sealed class YiningCharacterController : MonoBehaviour, ICharacterController
    {
        YiningExpressionController expression;
        YiningGestureController gestures;
        YiningLookAtController gaze;
        AudioSource voice;

        public AudioSource Voice => voice ? voice : voice = GetComponent<AudioSource>();
        public bool IsGesturing => gestures && gestures.IsGesturing;
        public bool IsPointing => gestures && gestures.IsPointing;
        public bool IsReaching => gestures && gestures.IsReaching;

        public Transform Head { get; private set; }

        void Awake()
        {
            expression = GetComponent<YiningExpressionController>();
            gestures = GetComponent<YiningGestureController>();
            gaze = GetComponent<YiningLookAtController>();
            // The seated pose lowers the face well outside its standing mesh
            // bounds. Recompute bounds even when the old box left the frustum.
            foreach (var skin in GetComponentsInChildren<SkinnedMeshRenderer>(true))
                skin.updateWhenOffscreen = true;
            var animator = GetComponent<Animator>();
            if (!animator || !animator.isHuman) return;
            Head = animator.GetBoneTransform(HumanBodyBones.Head);
            if (!Head) return;

            // Configure before UniVRM builds its spring buffers in Start. In
            // head space, lowering the hips cannot fling the fringe upward.
            foreach (var spring in GetComponent<Vrm10Instance>().SpringBone.Springs)
            {
                if (spring.Name != "Hair" || spring.Joints.Count == 0) continue;
                var root = spring.Joints[0];
                if (!root || !root.transform.IsChildOf(Head)) continue;
                spring.Center = Head;
                var tip = spring.Joints[spring.Joints.Count - 1];
                if (!tip || Vector3.Dot(tip.transform.position - Head.position, transform.forward) < .035f) continue;
                foreach (var joint in spring.Joints)
                {
                    if (!joint) continue;
                    joint.m_dragForce = Mathf.Max(.74f, joint.m_dragForce);
                    joint.m_stiffnessForce = Mathf.Max(1.35f, joint.m_stiffnessForce);
                }
            }
        }

        public bool SetExpression(string preset, float weight = 1f, float transitionSeconds = .3f) =>
            expression.SetExpression(preset, weight, transitionSeconds);

        public void BindPlayer(Transform head) => gaze.BindPlayer(head);
        public void LookAt(Transform target) => gaze.LookAt(target);
        public void LookAtPlayer() => gaze.LookAtPlayer();
        internal void AttendPlayer()
        {
            gaze.LookAtPlayer();
            gestures.Attend(true);
        }

        internal bool ShowReaction(ReactionCue cue)
        {
            if (cue?.gaze?.kind is not ("player" or "away") || !string.IsNullOrEmpty(cue.gaze.target_id)
                || !expression.Preview(cue.expression)) return false;
            gestures.Attend(false);
            if (cue.gaze.kind == "away") gaze.LookAway();
            else gaze.LookAtPlayer();
            return true;
        }

        internal void EndAttention()
        {
            gestures.Attend(false);
            expression.ReleasePreview();
        }
        public void LookAway() => gaze.LookAway();
        public void ClearTarget() => gaze.ClearTarget();
        public bool IsLookingAt(Transform target) => gaze.IsLookingAt(target);
        public void BeginDelivery(string tone, int letters, bool voiced) =>
            expression.BeginDelivery(tone, voiced ? Voice : null, letters);
        public void PrepareStill() => expression.PrepareStill();
        public void ReleaseDelivery(bool completed = false) => expression.ReleaseDelivery(completed);
        public bool PlayGesture(string gesture) => gestures.PlayGesture(gesture);
        public void CancelGesture() => gestures.CancelGesture();
        public void SetWalkSpeed(float metersPerSecond) => gestures.SetWalkSpeed(metersPerSecond);
        public bool PointAt(Transform target) => gestures.PointAt(target);
        public bool Reach(Transform wristAnchor) => gestures.PointAt(wristAnchor, true);
        public void ClearPoint() => gestures.ClearPoint();

        /// <summary>Apply a validated pose. Return false if an emotion or gesture was unavailable.</summary>
        public bool ApplyPresentation(string preset, float weight, float seconds, string gesture, Transform focus)
        {
            if (!SetExpression(preset, weight, seconds)) return false;
            LookAt(focus);
            return string.IsNullOrEmpty(gesture) || gesture == "none" || PlayGesture(gesture);
        }
    }
}
