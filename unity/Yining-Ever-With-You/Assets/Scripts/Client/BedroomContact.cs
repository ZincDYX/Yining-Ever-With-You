using UnityEngine;

namespace Yining
{
    /// <summary>Soft contact under the avatar, including when shadow maps are disabled in XR.</summary>
    [DisallowMultipleComponent]
    public sealed class BedroomContact : MonoBehaviour
    {
        [SerializeField] Animator actor;
        static readonly int Feet = Shader.PropertyToID("_YiningFeetXZ");
        Transform left, right;

        public void Bind(Animator person) => actor = person;

        void LateUpdate()
        {
            if (!actor || !actor.isHuman) return;
            if (!left) left = actor.GetBoneTransform(HumanBodyBones.LeftFoot);
            if (!right) right = actor.GetBoneTransform(HumanBodyBones.RightFoot);
            if (!left || !right) return;
            Vector3 a = left.position, b = right.position;
            Shader.SetGlobalVector(Feet, new Vector4(a.x, a.z, b.x, b.z));
        }

        void OnDisable() => Shader.SetGlobalVector(Feet, Vector4.zero);
    }
}
