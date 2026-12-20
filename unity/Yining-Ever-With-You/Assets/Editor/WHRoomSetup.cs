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

        internal static void BedroomVolumes(Transform nav, Transform room)
        {
            var floor = room.Find("Floor");
            int layer = floor.gameObject.layer;
            int area = NavMesh.GetAreaFromName("Not Walkable");
            // Use the actual blocking colliders, not the bounds of the decorative mesh.
            var entries = new (string part, string label)[]
            {
                ("Tea table/Walnut", "WH_Table"),
                ("Bedroom/Bedding/Frame", "WH_Bed"),
                ("Bedroom/Study/Bookcase", "WH_Shelves"),
                ("Bedroom/Study/Desk", "WH_Desk"),
                ("Bedroom/Study/Chair", "WH_Chair"),
                ("Bedroom/Wardrobe/Closet", "WH_Closet"),
                ("Bedroom/Keepsakes/Console", "WH_Console"),
                ("Bedroom/Keepsakes/Plant", "WH_Plant"),
                ("Bedroom/Shell/Nightstand", "WH_Nightstand"),
                ("Bedroom/Shell/Bass", "WH_Bass")
            };
            Physics.SyncTransforms();
            float floorY = floor.GetComponent<Renderer>() ? floor.GetComponent<Renderer>().bounds.max.y : 0f;
            foreach (var entry in entries)
            {
                var node = nav.Find(entry.label);
                if (node && !node.TryGetComponent<NavMeshModifierVolume>(out _))
                    throw new System.InvalidOperationException("Unexpected object at Navigation/" + entry.label);
                if (!node)
                {
                    node = new GameObject(entry.label).transform;
                    Undo.RegisterCreatedObjectUndo(node.gameObject, entry.label);
                    Undo.SetTransformParent(node, nav, entry.label);
                }
                var volume = GetOrAdd<NavMeshModifierVolume>(node.gameObject);
                Undo.RecordObjects(new Object[] { node.gameObject, node, volume }, entry.label);
                node.gameObject.layer = layer;
                var b = room.Find(entry.part).GetComponent<Collider>().bounds;
                node.SetPositionAndRotation(new Vector3(b.center.x, floorY + .45f, b.center.z), Quaternion.identity);
                node.localScale = Vector3.one;
                volume.center = Vector3.zero;
                // The bake already erodes the walking surface by the 22 cm agent radius.
                // Keep 6 cm extra on each side, leaving the aisle by the tea table open.
                const float padding = .12f;
                volume.size = new Vector3(b.size.x + padding, 1.2f, b.size.z + padding);
                volume.area = area;
                volume.enabled = true;
                Record(volume);
            }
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

            if (!EditorUtility.DisplayDialog("WH | YiningDemo",
                "按当前家具边界配置家具禁行区、角色寻路、玩家移动组件（摇杆默认关闭）和 4 cm 体素。若角色仍在原点，会将其后移 16 cm。请随后手动 Bake。可用 Ctrl+Z 撤销本次配置。",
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
                BedroomVolumes(nav.transform, room.transform);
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
