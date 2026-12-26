using System.Collections;
using System.Collections.Generic;
using UnityEngine;
using UnityEngine.AI;
using UnityEngine.UI;

namespace Yining
{
    // Runs only after the server has committed this save's terminal outcome.
    // Rendering the scene has no authority to change a date, save or relationship.
    [DefaultExecutionOrder(9150)]
    internal sealed class BedroomFinale : MonoBehaviour
    {
        Transform hand, actorRoot, knuckle;
        Vector3 edge;

        // Follow the solved finger pose, after navigation, the animator and arm IK.
        void LateUpdate()
        {
            if (!hand || !actorRoot) return;
            Vector3 grip = knuckle ? Vector3.Lerp(hand.position, knuckle.position, .82f) :
                hand.position + actorRoot.forward * .066f;
            grip -= actorRoot.right * .012f;
            var rotation = actorRoot.rotation * Quaternion.FromToRotation(Vector3.up,
                actorRoot.InverseTransformDirection(edge)) * Quaternion.Euler(0,18,0);
            transform.SetPositionAndRotation(grip, rotation);
        }

        static Vector3 Flat(Vector3 p) => Vector3.ProjectOnPlane(p, Vector3.up);

        static Mesh Knife()
        {
            var vertices = new List<Vector3>();
            var triangles = new List<int>();
            var colors = new List<Color>();
            var surface = new List<Vector3>();
            void Section(float y0, float w0, float y1, float w1, float depth, Color tint)
            {
                Vector3 V(int i, bool top) => new((i < 2 ? -1 : 1) * (top ? w1 : w0),
                    top ? y1 : y0, (i == 0 || i == 3 ? -1 : 1) * depth);
                void Quad(Vector3 a, Vector3 b, Vector3 c, Vector3 d)
                {
                    int n = vertices.Count;
                    vertices.AddRange(new[] { a, b, c, d });
                    triangles.AddRange(new[] { n, n+1, n+2, n, n+2, n+3 });
                    for (int i = 0; i < 4; i++)
                    {
                        colors.Add(tint);
                        surface.Add(new Vector3(5, 0, 0)); // Bedroom metal
                    }
                }
                for (int i = 0; i < 4; i++)
                {
                    int j = (i+1)%4;
                    Quad(V(i,false), V(j,false), V(j,true), V(i,true));
                }
                Quad(V(0,true), V(1,true), V(2,true), V(3,true));
                Quad(V(3,false), V(2,false), V(1,false), V(0,false));
            }
            Section(-.092f, .016f, .048f, .014f, .013f, new Color(.22f,.10f,.13f));
            Section(.048f, .034f, .061f, .034f, .015f, new Color(.72f,.56f,.31f));
            Section(.061f, .027f, .215f, .02f, .0035f, new Color(.81f,.88f,.96f));
            Section(.215f, .02f, .303f, .0005f, .0035f, new Color(.95f,.98f,1));
            var mesh = new Mesh { name = "Silver blade" };
            mesh.SetVertices(vertices);
            mesh.SetColors(colors);
            mesh.SetTriangles(triangles,0);
            mesh.SetUVs(0,surface);
            mesh.RecalculateNormals();
            return mesh;
        }

        static Image Curtain(Camera view)
        {
            // Cover both eyes at a fixed depth. Never animate the tracked head or FOV.
            var shade = new GameObject("Curtain", typeof(RectTransform), typeof(Canvas), typeof(Image));
            shade.transform.SetParent(view.transform, false);
            var canvas = shade.GetComponent<Canvas>();
            canvas.renderMode = RenderMode.WorldSpace;
            canvas.worldCamera = view;
            canvas.sortingOrder = 1500;
            var panel = (RectTransform)shade.transform;
            panel.localPosition = Vector3.forward * Mathf.Max(.14f, view.nearClipPlane+.05f);
            panel.sizeDelta = Vector2.one * 4;
            var image = shade.GetComponent<Image>();
            image.raycastTarget = false;
            image.color = Color.black;
            return image;
        }

        static bool Place(NavMeshAgent agent, Vector3 eye, Vector3 heading, out Vector3 approach)
        {
            approach = default;
            var filter = new NavMeshQueryFilter { agentTypeID = agent.agentTypeID, areaMask = agent.areaMask };
            var path = new NavMeshPath();
            foreach (float yaw in new[] { 0f, 24f, -24f, 50f, -50f, 82f, -82f, 130f, -130f, 180f })
            {
                Vector3 dir = Quaternion.Euler(0, yaw, 0) * heading;
                if (!NavMesh.SamplePosition(Flat(eye) + dir*.72f, out var end, .38f, filter) ||
                    Flat(end.position-eye).magnitude < .61f) continue;
                foreach (float d in new[] { 2.45f, 1.85f, 1.36f })
                {
                    if (!NavMesh.SamplePosition(Flat(eye) + dir*d, out var start, .47f, filter) ||
                        Flat(start.position-end.position).magnitude < .53f ||
                        !NavMesh.CalculatePath(start.position, end.position, filter, path) ||
                        path.status != NavMeshPathStatus.PathComplete || !agent.Warp(start.position)) continue;
                    approach = end.position;
                    return true;
                }
            }
            return false;
        }

        internal static IEnumerator Play(Camera view, YiningPlayer player, YiningCharacterController actor)
        {
            var agent = actor.GetComponent<NavMeshAgent>();
            var nav = actor.GetComponent<YiningNavigationController>();
            var gesture = actor.GetComponent<YiningGestureController>();
            var bedroom = GameObject.Find("Room/Bedroom");
            var material = bedroom ? bedroom.GetComponentInChildren<MeshRenderer>() : null;
            if (!material || !agent || !agent.isOnNavMesh || !gesture || !gesture.RightHand) yield break;
            var original = new Pose(view.transform.localPosition, view.transform.localRotation);
            var previous = new Pose(actor.transform.position, actor.transform.rotation);
            var curtain = Curtain(view);
            var target = new GameObject("Finale wrist").transform;
            var prop = new GameObject("Keepsake finale", typeof(MeshFilter), typeof(MeshRenderer));
            var blade = Knife();
            prop.GetComponent<MeshFilter>().sharedMesh = blade;
            prop.GetComponent<MeshRenderer>().sharedMaterial = material.sharedMaterial;
            prop.SetActive(false);
            var eyes = view.transform;
            bool tracked = player.Hardware;
            try
            {
                nav.StopMoving();
                actor.CancelGesture();
                actor.ClearPoint();
                actor.LookAtPlayer();
                if (!tracked)
                {
                    eyes.position = new Vector3(-.96f, 1.53f, 1.31f);
                    eyes.rotation = Quaternion.LookRotation(new Vector3(.55f, -.15f, -1f));
                }
                yield return null;
                var forward = Flat(eyes.forward).normalized;
                if (forward.sqrMagnitude < .5f) forward = Vector3.forward;
                bool staged = Place(agent, eyes.position, forward, out var goal);
                var root = actor.transform;
                root.rotation = Quaternion.LookRotation(Flat(eyes.position-root.position));
                if (!tracked) eyes.LookAt(root.position + Vector3.up*1.28f);
                actor.PrepareStill();
                var shoulder = actor.GetComponent<Animator>().GetBoneTransform(HumanBodyBones.RightUpperArm);
                target.position = shoulder.position + root.TransformDirection(new Vector3(.12f,-.28f,.22f));
                var follow = prop.AddComponent<BedroomFinale>();
                follow.hand = gesture.RightHand;
                follow.actorRoot = root;
                follow.knuckle = actor.GetComponent<Animator>().GetBoneTransform(HumanBodyBones.RightMiddleProximal);
                follow.edge = root.up;
                yield return new WaitForSecondsRealtime(.15f);
                bool reach = actor.Reach(target);
                actor.LookAtPlayer();
                prop.SetActive(true);
                bool walked = false;
                float t = 0, poised = -1;
                // Count rendered time. A slow frame must not skip the motion or cut.
                while (t < 8)
                {
                    t += Mathf.Min(Time.unscaledDeltaTime, .075f);
                    curtain.color = new Color(0,0,0,1-Mathf.SmoothStep(0,1,t/.55f));
                    if (t > .85f && poised < 0 && !walked)
                    {
                        walked = staged && nav.MoveTo(goal);
                        if (!walked) poised = t;
                        Debug.Log($"YINING_FINALE approach={walked} arm={reach}");
                    }
                    if (walked && poised < 0 && (!nav.IsMoving || t > 5.6f))
                    {
                        nav.StopMoving();
                        poised = t;
                    }
                    if (!nav.IsMoving)
                    {
                        var toward = Flat(eyes.position-root.position);
                        if (toward.sqrMagnitude > .01f)
                            root.rotation = Quaternion.RotateTowards(root.rotation, Quaternion.LookRotation(toward), 240*Time.deltaTime);
                    }
                    float beat = poised < 0 ? 0 : t-poised;
                    float raise = Mathf.SmoothStep(0,1,beat/.64f);
                    float strike = Mathf.SmoothStep(0,1,(beat-1.08f)/.26f);
                    Vector3 ready = Vector3.Lerp(new Vector3(.12f,-.27f,.23f), new Vector3(.16f,.08f,.22f),raise);
                    var direction = (eyes.position - Vector3.up*.15f - shoulder.position).normalized;
                    target.position = shoulder.position + Vector3.Lerp(root.TransformDirection(ready), direction*.46f, strike);
                    follow.edge = Vector3.Slerp(root.up + root.forward*.32f, direction, strike);
                    if (beat >= 1.31f)
                    {
                        curtain.color = Color.black;
                        Debug.Log("YINING_FINALE cut");
                        yield return new WaitForSecondsRealtime(.85f);
                        break;
                    }
                    yield return null;
                }
            }
            finally
            {
                if (nav) nav.StopMoving();
                if (actor)
                {
                    actor.ClearPoint();
                    actor.ReleaseDelivery();
                    actor.LookAtPlayer();
                    if (agent && agent.isActiveAndEnabled) agent.Warp(previous.position);
                    actor.transform.rotation = previous.rotation;
                }
                if (eyes && !tracked && !player.Hardware)
                    eyes.SetLocalPositionAndRotation(original.position, original.rotation);
                Object.Destroy(target.gameObject);
                Object.Destroy(prop);
                Object.Destroy(blade);
                Object.Destroy(curtain.gameObject);
            }
        }
    }
}
