using UnityEngine;

namespace Yining
{
    //只接管指定的人形骨骼。眼球、衣袖、发饰、裙摆留给 VRM，无须修改原模型
    internal sealed class YiningPoseRig
    {
        readonly Transform root;
        readonly Joint chest, neck, head;
        readonly Transform hips;
        readonly Vector3 upright;
        public float Seated { get; set; }
        public Vector3 Seat { get; set; }
        readonly Joint leftThigh, rightThigh, leftShin, rightShin, leftFoot, rightFoot;
        public readonly Arm Left, Right;

        readonly struct Joint
        {
            readonly Transform bone;
            readonly Quaternion bind;

            public Joint(Animator animator, HumanBodyBones id)
            {
                bone = animator.GetBoneTransform(id);
                bind = bone ? bone.localRotation : Quaternion.identity;
            }

            internal void Turn(Transform root, float pitch, float yaw = 0, float roll = 0)
            {
                if (!bone) return;
                Quaternion axes = Quaternion.Inverse(bone.parent.rotation) * root.rotation;
                bone.localRotation = axes * Quaternion.Euler(pitch, yaw, roll) * Quaternion.Inverse(axes) * bind;
            }

            internal void Curl(float degrees)
            {
                if (bone) bone.localRotation = bind * Quaternion.AngleAxis(degrees, Vector3.forward);
            }
        }

        public YiningPoseRig(Animator animator)
        {
            root = animator.transform;
            hips = animator.GetBoneTransform(HumanBodyBones.Hips);
            upright = hips.localPosition;
            chest = new Joint(animator, HumanBodyBones.Chest);
            neck = new Joint(animator, HumanBodyBones.Neck);
            head = new Joint(animator, HumanBodyBones.Head);
            leftThigh = new Joint(animator, HumanBodyBones.LeftUpperLeg);
            rightThigh = new Joint(animator, HumanBodyBones.RightUpperLeg);
            leftShin = new Joint(animator, HumanBodyBones.LeftLowerLeg);
            rightShin = new Joint(animator, HumanBodyBones.RightLowerLeg);
            leftFoot = new Joint(animator, HumanBodyBones.LeftFoot);
            rightFoot = new Joint(animator, HumanBodyBones.RightFoot);
            Left = new Arm(animator, false);
            Right = new Arm(animator, true);
        }

        Vector3 Pelvis(float sit) =>
            Vector3.Lerp(hips.parent.TransformPoint(upright), Seat, sit) +
            root.forward * (.07f * Mathf.Sin(sit * Mathf.PI));

        public Vector3 SeatOffset => Seated > 0
            ? Pelvis(Mathf.SmoothStep(0, 1, Seated)) - hips.position : Vector3.zero;

        public void Pose(Vector2 gaze, float breath, float stride, float leftKnee, float rightKnee, float nod, float tilt)
        {
            float sit = Mathf.SmoothStep(0, 1, Seated);
            float transfer = Mathf.Sin(sit * Mathf.PI);
            // Move the pelvis, never the navigation root. The planted shins
            // counter-rotate while the torso folds forward to transfer weight.
            hips.position = Pelvis(sit);
            chest.Turn(root, 12 * transfer + 4 * sit + gaze.x * .14f - 1.25f * breath, gaze.y * .27f - 3 * stride, -.55f * breath);
            neck.Turn(root, gaze.x * .32f + nod * .25f, gaze.y * .26f, tilt * .33f);
            head.Turn(root, gaze.x * .54f + nod * .75f + .35f * breath, gaze.y * .47f, tilt * .67f);
            leftThigh.Turn(root, Mathf.Lerp(17 * stride, -84, sit), -3 * sit);
            rightThigh.Turn(root, Mathf.Lerp(-17 * stride, -82, sit), 2 * sit);
            leftShin.Turn(root, Mathf.Lerp(29 * leftKnee, 94, sit));
            rightShin.Turn(root, Mathf.Lerp(29 * rightKnee, 88, sit));
            leftFoot.Turn(root, Mathf.Lerp(-17 * stride - 19 * leftKnee, -7, sit));
            rightFoot.Turn(root, Mathf.Lerp(17 * stride - 19 * rightKnee, -3, sit));
        }

        internal sealed class Arm
        {
            readonly Transform root, shoulder, elbow, index;
            readonly float side, upperLength, lowerLength;
            readonly Quaternion shoulderBasis, elbowBasis, wristBasis;
            readonly Joint[] fingers = new Joint[12];
            public Transform Hand { get; }
            Vector3 upperGoal, lowerGoal, wristGoal;
            bool reach;

            public Arm(Animator animator, bool right)
            {
                root = animator.transform;
                side = right ? 1 : -1;
                shoulder = animator.GetBoneTransform(right ? HumanBodyBones.RightUpperArm : HumanBodyBones.LeftUpperArm);
                elbow = animator.GetBoneTransform(right ? HumanBodyBones.RightLowerArm : HumanBodyBones.LeftLowerArm);
                Hand = animator.GetBoneTransform(right ? HumanBodyBones.RightHand : HumanBodyBones.LeftHand);
                index = animator.GetBoneTransform(right ? HumanBodyBones.RightIndexIntermediate : HumanBodyBones.LeftIndexIntermediate);
                Vector3 x = root.right * side;
                upperLength = Vector3.Distance(shoulder.position, elbow.position);
                lowerLength = Vector3.Distance(elbow.position, Hand.position);
                shoulderBasis = Quaternion.Inverse(root.rotation) *
                    Quaternion.FromToRotation(elbow.position - shoulder.position, x) * shoulder.rotation;
                elbowBasis = Quaternion.Inverse(root.rotation) *
                    Quaternion.FromToRotation(Hand.position - elbow.position, x) * elbow.rotation;
                wristBasis = Quaternion.Inverse(root.rotation) * Hand.rotation;
                int first = (int)(right ? HumanBodyBones.RightIndexProximal : HumanBodyBones.LeftIndexProximal);
                for (int i = 0; i < fingers.Length; i++) fingers[i] = new Joint(animator, (HumanBodyBones)(first + i));
            }

            public bool CanTarget(Vector3 world, bool touch)
            {
                Vector3 local = root.InverseTransformDirection(world - shoulder.position);
                float d = local.magnitude;
                return local.z > .05f && local.x * side >= -.24f && d > .14f &&
                    d < (touch ? upperLength + lowerLength - .005f : 4f);
            }

            //解析两段 IK。腕部只沿指向伸出，只有实际可达时才接受接触
            public void Aim(Vector3 world, bool touch)
            {
                reach = touch;
                Vector3 relative = root.InverseTransformDirection(world - shoulder.position);
                Vector3 ray = relative.normalized;
                float distance = touch ? relative.magnitude :
                    Mathf.Min((upperLength + lowerLength) * .94f, Mathf.Max(.11f, relative.magnitude - .11f));
                float along = (upperLength * upperLength - lowerLength * lowerLength + distance * distance) / (2 * distance);
                float offset = Mathf.Sqrt(Mathf.Max(0, upperLength * upperLength - along * along));
                var pole = Vector3.ProjectOnPlane(new Vector3(side * .65f, -1, -.15f), ray).normalized;
                if (pole.sqrMagnitude < .1f) pole = Vector3.Cross(ray, Vector3.up).normalized;
                Vector3 hinge = ray * along + pole * offset;
                upperGoal = hinge.normalized;
                lowerGoal = (ray * distance - hinge).normalized;
                wristGoal = ray;
            }

            public bool Aligned(Vector3 world)
            {
                Vector3 ray = world - shoulder.position;
                if (Vector3.Angle(ray, Hand.position - shoulder.position) > 5) return false;
                return !index || Vector3.Angle(ray, index.position - Hand.position) < 21;
            }

            public void Pose(float breath, float stride, float wave, float swing, float present, float aiming, float seated)
            {
                float raise = Mathf.Clamp01(wave);
                float offer = Mathf.Clamp01(present);
                float walk = -stride * side;
                Vector3 x = Vector3.right * side;
                var upper = new Vector3(side * (.28f + breath * .02f), -.95f, -.08f + .2f * walk).normalized;
                var lower = new Vector3(-side * .035f, -.96f, .25f + .26f * walk).normalized;
                upper = Vector3.Slerp(upper, new Vector3(.16f * side, -.98f, .12f), seated);
                lower = Vector3.Slerp(lower, new Vector3(-.40f * side, -.38f, .83f), seated);
                upper = Vector3.Slerp(upper, new Vector3(.85f, -.39f, .32f).normalized, raise);
                lower = Vector3.Slerp(lower, new Vector3(.08f + swing * .19f, .96f, .25f).normalized, raise);
                upper = Vector3.Slerp(upper, new Vector3(-.47f, -.79f, .33f).normalized, offer);
                lower = Vector3.Slerp(lower, new Vector3(.44f, .42f, .86f).normalized, offer);
                Vector3 wrist = Vector3.Slerp(lower, new Vector3(swing * .52f, 1, .06f).normalized, raise);
                if (aiming > 0)
                {
                    upper = Vector3.Slerp(upper, upperGoal, aiming);
                    lower = Vector3.Slerp(lower, lowerGoal, aiming);
                    wrist = Vector3.Slerp(wrist, wristGoal, aiming);
                }

                shoulder.rotation = root.rotation * Quaternion.FromToRotation(x, upper) * shoulderBasis;
                elbow.rotation = root.rotation * Quaternion.FromToRotation(x, lower) * elbowBasis;
                var handRotation = Quaternion.FromToRotation(x, wrist);
                //挥手时掌心朝前，介绍动作掌心略向上，避免整只手腕跟着肘部拧转
                float adjust = Mathf.Max(raise, offer);
                if (adjust > 0)
                {
                    Vector3 normal = Vector3.ProjectOnPlane(raise > 0 ? Vector3.forward : Vector3.up, wrist);
                    float twist = Vector3.SignedAngle(handRotation * Vector3.down, normal, wrist);
                    handRotation = Quaternion.AngleAxis(twist * adjust, wrist) * handRotation;
                }
                Hand.rotation = root.rotation * handRotation * wristBasis;
                for (int i = 0; i < fingers.Length; i++)
                {
                    float rest = (11 + 3 * (i / 3)) * (1 - adjust * .9f);
                    float closed = reach ? (i < 3 ? 13 : 29) : (i >= 3 ? 48 : 0);
                    fingers[i].Curl(-side * Mathf.Lerp(rest, closed, aiming));
                }
            }
        }
    }
}
