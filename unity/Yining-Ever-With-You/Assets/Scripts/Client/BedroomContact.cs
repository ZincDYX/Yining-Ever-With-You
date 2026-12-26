using UnityEngine;

namespace Yining
{
    /// <summary>Soft contact under the avatar, including when shadow maps are disabled in XR.</summary>
    [DefaultExecutionOrder(8900), DisallowMultipleComponent]
    public sealed class BedroomContact : MonoBehaviour
    {
        [SerializeField] Animator actor;
        static readonly int Feet = Shader.PropertyToID("_YiningFeetXZ");
        static readonly int Teas = Shader.PropertyToID("_YiningTeasXZ");
        static readonly int WaterAlbum = Shader.PropertyToID("_YiningWaterAlbumXZ");
        Transform left, right, table, black, oolong, water, album;

        void Start()
        {
            var root = GameObject.Find("Room/Tea table");
            if (!root) return;
            table = root.transform;
            black = table.Find("tea_black");
            oolong = table.Find("tea_oolong");
            water = table.Find("water");
            album = table.Find("book_01");
        }

        // Return an off-table coordinate as soon as the base leaves the wood.
        // No mesh queries, scene searches or managed allocations in LateUpdate.
        Vector2 ContactXZ(Transform prop)
        {
            if (!prop || !prop.gameObject.activeInHierarchy) return new Vector2(8,8);
            Vector3 p = prop.position;
            Vector3 q = table.InverseTransformPoint(p);
            if (Mathf.Abs(q.y-.002f) > .012f || q.x*q.x/.228484f + q.z*q.z/.098596f > 1f)
                return new Vector2(8,8);
            return new Vector2(p.x,p.z);
        }

        void Pair(int id, Transform a, Transform b)
        {
            Vector2 p = ContactXZ(a), q = ContactXZ(b);
            Shader.SetGlobalVector(id, new Vector4(p.x,p.y,q.x,q.y));
        }

        public void Bind(Animator person) => actor = person;

        void LateUpdate()
        {
            if (table)
            {
                Pair(Teas,black,oolong);
                Pair(WaterAlbum,water,album);
            }
            if (!actor || !actor.isHuman) return;
            if (!left) left = actor.GetBoneTransform(HumanBodyBones.LeftFoot);
            if (!right) right = actor.GetBoneTransform(HumanBodyBones.RightFoot);
            if (!left || !right) return;
            Vector3 a = left.position, b = right.position;
            Shader.SetGlobalVector(Feet, new Vector4(a.x, a.z, b.x, b.z));
        }

        void OnDisable()
        {
            Shader.SetGlobalVector(Feet, Vector4.zero);
            Shader.SetGlobalVector(Teas, Vector4.zero);
            Shader.SetGlobalVector(WaterAlbum, Vector4.zero);
        }
    }
}
