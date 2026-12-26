using UnityEngine;
using UniVRM10;

namespace Yining
{
    /// <summary>Track a world anchor. The gesture rig steers the upper body, UniVRM steers the eyes.</summary>
    [RequireComponent(typeof(Vrm10Instance)), DisallowMultipleComponent, DefaultExecutionOrder(8200)]
    public sealed class YiningLookAtController : MonoBehaviour
    {
        enum Mode { Player, Target, Away, Forward }

        [SerializeField, Range(1f, 20f)] float speed = 9f;
        [SerializeField, Range(20f, 80f)] float maxYaw = 65;
        [SerializeField, Range(15f, 55f)] float maxPitch = 48;

        Vrm10Instance vrm;
        Transform head, player, target, proxy;
        Transform hips;
        Vector3 restHips;
        Mode mode;
        Vector2 angles;

        public Vector3 TargetPosition => proxy ? proxy.position : transform.position + transform.forward;

        //留少量角度给眼球。头颈姿态和点头由同一骨骼驱动器计算
        internal YiningPoseRig PoseRig { private get; set; }
        internal Vector2 BodyAngles => angles * .82f;

        void Awake()
        {
            //仅驱动标量的控制器未提供 Humanoid 身体平移曲线，保留导入的站立高度。
            var bodyAnimator = GetComponent<Animator>();
            if (bodyAnimator && bodyAnimator.isHuman)
            {
                hips = bodyAnimator.GetBoneTransform(HumanBodyBones.Hips);
                restHips = hips.localPosition;
                if (restHips.y < .2f)
                {
                    var skeleton = bodyAnimator.avatar.humanDescription.skeleton;
                    foreach (var bone in skeleton)
                        if (bone.name == hips.name) restHips = bone.position;
                }
            }
            vrm = GetComponent<Vrm10Instance>();
            if (!vrm.TryGetBoneTransform(HumanBodyBones.Head, out head))
            {
                Debug.LogError("Missing VRM head bone.", this);
                enabled = false;
                return;
            }
            proxy = new GameObject("Yining gaze anchor").transform;
            proxy.SetParent(transform, false);
        }

        void Start()
        {
            if (!player && Camera.main) player = Camera.main.transform;
        }

        public void BindPlayer(Transform headAnchor) => player = headAnchor;

        public void LookAt(Transform anchor)
        {
            target = anchor;
            mode = anchor ? Mode.Target : Mode.Player;
        }

        public void LookAtPlayer() => LookAt(null);
        public void LookAtDefault() => LookAtPlayer();
        public void LookAway() => mode = Mode.Away;
        public void ClearTarget()
        {
            mode = Mode.Forward;
            target = null;
        }

        /// <summary>True only after a visible front-facing goal has converged and the head has followed.</summary>
        public bool IsLookingAt(Transform anchor)
        {
            if (!isActiveAndEnabled || !anchor || !anchor.gameObject.activeInHierarchy || !head ||
                !vrm || !vrm.isActiveAndEnabled || vrm.LookAtTarget != proxy) return false;
            if (!(mode == Mode.Target && target == anchor || mode == Mode.Player && player == anchor)) return false;
            var origin = vrm.Runtime.LookAt.LookAtOriginTransform;
            Vector3 aim = anchor.position - origin.position;
            return aim.sqrMagnitude > .0001f && Vector3.Angle(aim, TargetPosition - origin.position) < 5f &&
                Vector3.Angle(aim, origin.forward) < 20f;
        }

        void LateUpdate()
        {
            if (hips && restHips.y > .2f && hips.localPosition.y < .2f)
                hips.localPosition = restHips;
            if (!vrm || !head || !proxy || !vrm.isActiveAndEnabled) return;
            if (mode == Mode.Target && (!target || !target.gameObject.activeInHierarchy)) LookAtPlayer();
            Transform current = mode == Mode.Player ? player : mode == Mode.Target ? target : null;
            // The gesture rig lowers the pelvis later in this frame.
            var origin = vrm.Runtime.LookAt.LookAtOriginTransform.position + (PoseRig?.SeatOffset ?? Vector3.zero);
            Vector3 local = Vector3.forward;
            if (mode == Mode.Away) local = new Vector3(-.7f, -.24f, 1f);
            else if (current && current.gameObject.activeInHierarchy)
            {
                local = transform.InverseTransformDirection(current.position - origin);
                if (local.z < .02f) local = Vector3.forward;
            }
            float yaw = Mathf.Atan2(local.x, local.z) * Mathf.Rad2Deg;
            float pitch = -Mathf.Asin(Mathf.Clamp(local.normalized.y, -1, 1)) * Mathf.Rad2Deg;
            var goal = new Vector2(Mathf.Clamp(pitch, -maxPitch, maxPitch), Mathf.Clamp(yaw, -maxYaw, maxYaw));
            angles = Vector2.Lerp(angles, goal, 1 - Mathf.Exp(-speed * Time.deltaTime));
            proxy.position = origin + transform.TransformDirection(Quaternion.Euler(angles.x, angles.y, 0) * Vector3.forward) * 2f;
            vrm.LookAtTargetType = VRM10ObjectLookAt.LookAtTargetTypes.SpecifiedTransform;
            vrm.LookAtTarget = proxy;
        }

        void OnDisable()
        {
            angles = default;
            if (vrm && proxy && vrm.LookAtTarget == proxy)
            {
                vrm.LookAtTarget = null;
                vrm.Runtime.LookAt.SetYawPitchManually(0, 0);
            }
        }

        void OnDestroy()
        {
            if (proxy) Destroy(proxy.gameObject);
        }
    }
}
