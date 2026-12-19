using Unity.AI.Navigation;
using UnityEditor;
using UnityEngine;
using UnityEngine.AI;
using UnityEngine.SceneManagement;

namespace Yining
{
    // Edit only the open scene. Bake and Save stay under the user's control.
    public static class WHRoomSetup
    {
        const string Menu = "Tools/Yining/WH - Prepare Room";
        static T GetOrAdd<T>(GameObject go) where T : Component =>
            go.TryGetComponent<T>(out var c) ? c : Undo.AddComponent<T>(go);

        static void Record(Object o)
        {
            if (PrefabUtility.IsPartOfPrefabInstance(o))
                PrefabUtility.RecordPrefabInstancePropertyModifications(o);
            EditorUtility.SetDirty(o);
        }

        [MenuItem(Menu)]
        static void Prepare()
        {
            var scene = SceneManager.GetActiveScene();
            if (EditorApplication.isPlayingOrWillChangePlaymode || scene.name != "YiningDemo" ||
                SceneManager.sceneCount != 1 || UnityEditor.SceneManagement.PrefabStageUtility.GetCurrentPrefabStage() != null)
            { Debug.LogError("[WH] Open only YiningDemo, outside Play and Prefab Mode."); return; }
            var nav = GameObject.Find("/Navigation");
            var room = GameObject.Find("/Room");
            var actor = GameObject.Find("/YiningCharacter");
            var player = GameObject.Find("/Player");
            if (!nav || !room || !player || !player.GetComponent<YiningPlayer>() || !actor || !actor.GetComponent<YiningCharacterController>() ||
                !nav.TryGetComponent<NavMeshSurface>(out var surface) ||
                nav.transform.lossyScale != Vector3.one || Quaternion.Angle(nav.transform.rotation, Quaternion.identity) > .1f)
            { Debug.LogError("[WH] Check Navigation (scale 1, no rotation), Room and YiningCharacter."); return; }

            var floor = room.transform.Find("Floor");
            int layer = floor ? floor.gameObject.layer : -1;
            int area = NavMesh.GetAreaFromName("Not Walkable");
            if (!floor || layer <= 0 || area < 0 || surface.layerMask.value != (1 << layer))
            { Debug.LogError("[WH] Assign Room/Floor to NavFloor, include ONLY that layer in Navigation."); return; }

            string[] parts = { "Tea table/Walnut", "Bench/Seat", "Shelves" };
            string[] labels = { "WH_Table", "WH_Bench", "WH_Shelves" };
            var footprints = new Bounds[parts.Length];
            for (int i = 0; i < parts.Length; i++)
            {
                var part = room.transform.Find(parts[i]);
                if (!part) { Debug.LogError("[WH] Missing Room/" + parts[i]); return; }
                var pieces = part.GetComponentsInChildren<MeshRenderer>();
                if (pieces.Length == 0) { Debug.LogError("[WH] No geometry: " + parts[i]); return; }
                var bounds = pieces[0].bounds;
                foreach (var piece in pieces) bounds.Encapsulate(piece.bounds);
                footprints[i] = bounds;
                Transform existing = nav.transform.Find(labels[i]);
                if (existing && !existing.GetComponent<NavMeshModifierVolume>())
                { Debug.LogError("[WH] Name conflict: " + labels[i]); return; }
            }
            if (!EditorUtility.DisplayDialog("WH | YiningDemo",
                "按当前家具边界配置三个禁行区、角色寻路、玩家移动组件（摇杆默认关闭）和 4 cm 体素。若角色仍在原点，会将其后移 16 cm。请随后手动 Bake。可用 Ctrl+Z 撤销本次配置。",
                "配置", "取消")) return;
            Undo.IncrementCurrentGroup();
            int group = Undo.GetCurrentGroup();
            Undo.SetCurrentGroupName("WH Prepare Room");
            try
            {
                Undo.RecordObject(surface, "WH surface");
                surface.overrideVoxelSize = true;
                surface.voxelSize = .04f;
                Record(surface);
                float floorY = floor.GetComponent<Renderer>() ? floor.GetComponent<Renderer>().bounds.max.y : 0f;
                for (int i = 0; i < parts.Length; i++)
                {
                    var node = nav.transform.Find(labels[i]);
                    if (!node)
                    {
                        node = new GameObject(labels[i]).transform;
                        Undo.RegisterCreatedObjectUndo(node.gameObject, labels[i]);
                        Undo.SetTransformParent(node, nav.transform, labels[i]);
                    }
                    var volume = GetOrAdd<NavMeshModifierVolume>(node.gameObject);
                    Undo.RecordObjects(new Object[] { node.gameObject, node, volume }, labels[i]);
                    node.gameObject.layer = layer;
                    var b = footprints[i];
                    node.SetPositionAndRotation(new Vector3(b.center.x, floorY + .45f, b.center.z), Quaternion.identity);
                    node.localScale = Vector3.one;
                    volume.center = Vector3.zero;
                    // 22 cm character radius + 8 cm safety margin on all four sides.
                    volume.size = new Vector3(b.size.x + .60f, 1.2f, b.size.z + .60f);
                    volume.area = area;
                    volume.enabled = true;
                    Record(volume);
                }
                var agent = GetOrAdd<NavMeshAgent>(actor);
                Undo.RecordObject(agent, "WH agent");
                agent.agentTypeID = surface.agentTypeID;
                agent.radius = .22f;
                agent.height = 1.65f;
                agent.baseOffset = 0;
                agent.speed = 1.2f;
                agent.angularSpeed = 360;
                agent.acceleration = 8f;
                agent.stoppingDistance = .06f;
                agent.autoBraking = true;
                agent.updatePosition = agent.updateRotation = true;
                agent.enabled = false; // Enabled by the controller after the surface registers.
                Record(agent);
                if (actor.transform.position.sqrMagnitude < .0001f)
                {
                    Undo.RecordObject(actor.transform, "WH stand behind table");
                    actor.transform.position = new Vector3(0, 0, -.16f);
                    Record(actor.transform);
                }
                if (actor.TryGetComponent<Animator>(out var animator) && animator.applyRootMotion)
                {
                    Undo.RecordObject(animator, "WH root motion");
                    animator.applyRootMotion = false;
                    Record(animator);
                }
                GetOrAdd<YiningNavigationController>(actor);
                GetOrAdd<WHPlayerTravel>(player);
                Selection.activeGameObject = nav;
                Debug.Log("[WH] Prepared. Click Bake on Navigation, wait, save, then test in Play Mode.");
            }
            catch (System.Exception)
            {
                Undo.RevertAllDownToGroup(group);
                throw;
            }
            Undo.CollapseUndoOperations(group);
        }
    }
}
