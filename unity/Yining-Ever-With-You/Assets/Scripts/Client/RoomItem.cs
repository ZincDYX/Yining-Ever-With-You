using UnityEngine;

namespace Yining
{
    //对象 ID 独立于场景层级和 GameObject 名称，根节点与 LookPoint 均不随 UI 更名。
    public sealed class RoomItem : MonoBehaviour
    {
        [SerializeField] string objectId, displayName;
        [SerializeField] Transform lookPoint;
        [SerializeField] Light lamp;
        [SerializeField] Renderer shade;
        [SerializeField] Material lit, unlit;
        [SerializeField] bool available = true;
        [SerializeField] string[] actions;
        [SerializeField] bool catalogBound;

        public string Id => objectId;
        public string Label => displayName;
        public Transform LookPoint => lookPoint;
        public bool Active => lamp && lamp.isActiveAndEnabled;
        public bool IsLamp => lamp;
        public bool Available => available && isActiveAndEnabled && lookPoint && lookPoint.gameObject.activeInHierarchy &&
            TryGetComponent<Collider>(out var collider) && collider.enabled;
        public string[] Actions => catalogBound ? (string[])actions.Clone() :
            IsLamp ? new[] { "inspect", "point_at", "look_at", "toggle" } : new[] { "inspect", "point_at", "look_at" };

        public void Configure(string label, string[] allowed)
        {
            displayName = label;
            actions = (string[])allowed.Clone();
            catalogBound = true;
        }

        public void Initialize(string id, string label, Transform anchor, Light source = null,
            Renderer lampShade = null, Material on = null, Material off = null)
        {
            objectId = id;
            displayName = label;
            lookPoint = anchor;
            lamp = source;
            shade = lampShade;
            lit = on;
            unlit = off;
        }

        public bool Toggle()
        {
            if (!Available || !lamp || !lamp.gameObject.activeInHierarchy) return false;
            bool previous = Active;
            lamp.enabled = !previous;
            if (shade && lit && unlit) shade.sharedMaterial = Active ? lit : unlit;
            return Active != previous;
        }

        public bool Supports(string action) => (!catalogBound || System.Array.IndexOf(actions, action) >= 0) &&
            (action == "inspect" || action == "point_at" || action == "look_at" || action == "toggle" && lamp);
    }
}
