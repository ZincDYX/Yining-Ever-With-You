using System;
using System.IO;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.SceneManagement;

namespace Yining
{
    /// <summary>只创建演示场景，不移动角色测试或组员场景。Setup 重复运行会复用已有资源。</summary>
    public static partial class YiningClientSetup
    {
        public const string ScenePath = "Assets/Scenes/YiningDemo.unity";
        const string PrefabPath = "Assets/Prefabs/Character/YiningCharacter.prefab";
        const string Materials = "Assets/Materials/YiningDemo";

        [Serializable] sealed class Catalog { public Item[] items; }
        [Serializable] sealed class Item { public string id, name; public string[] actions; }

        [MenuItem("Tools/Yining/Setup Demo")]
        public static void Setup()
        {
            if (!CanChangeScene()) return;
            if (File.Exists(ScenePath)) EditorSceneManager.OpenScene(ScenePath);
            else Rebuild();
        }

        static bool CanChangeScene()
        {
            for (int i = 0; i < SceneManager.sceneCount; i++)
                if (SceneManager.GetSceneAt(i).isDirty)
                {
                    if (Application.isBatchMode) throw new InvalidOperationException("Save open scenes before setup");
                    return EditorSceneManager.SaveCurrentModifiedScenesIfUserWantsTo();
                }
            return true;
        }

        [MenuItem("Tools/Yining/Rebuild Demo...")]
        static void ConfirmRebuild()
        {
            if (!EditorUtility.DisplayDialog("Yining", "只重建 YiningDemo，會覆寫這個場景的手動修改。", "重建", "取消")) return;
            Rebuild();
        }

        public static void Rebuild()
        {
            if (!CanChangeScene()) return;
            var prefab = AssetDatabase.LoadAssetAtPath<GameObject>(PrefabPath);
            if (!prefab || !prefab.GetComponent<YiningCharacterController>())
                throw new InvalidOperationException("Run Tools/Yining/Setup Character Test first");
            var scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
            if (!AssetDatabase.IsValidFolder(Materials)) AssetDatabase.CreateFolder("Assets/Materials", "YiningDemo");
            var root = new GameObject("Room").transform;
            var character = ((GameObject)PrefabUtility.InstantiatePrefab(prefab, scene))
                .GetComponent<YiningCharacterController>();
            character.transform.SetPositionAndRotation(Vector3.zero, Quaternion.identity);
            PrefabUtility.RecordPrefabInstancePropertyModifications(character.transform);
            var rig = new GameObject("Player").transform;
            rig.position = new Vector3(0, 0, 2.08f);
            var cameraObject = Group(rig, "Main Camera", new Vector3(0, 1.48f, 0));
            cameraObject.tag = "MainCamera";
            cameraObject.LookAt(new Vector3(0, 1.04f, 0));
            var view = cameraObject.gameObject.AddComponent<Camera>();
            view.fieldOfView = 42;
            view.nearClipPlane = .03f;
            view.farClipPlane = 30;
            view.clearFlags = CameraClearFlags.SolidColor;
            view.backgroundColor = Paint("EDE1CA");
            cameraObject.gameObject.AddComponent<AudioListener>();
            LightRoom(root);
            Decorate(root);
            var collection = Tabletop(root);
            //正式标签从同一份 JSON 导入。执行器未实现的能力不能仅凭配置开启。
            var file = Path.Combine(Application.dataPath, "..", "..", "..", "config", "objects.json");
            var catalog = JsonUtility.FromJson<Catalog>(File.ReadAllText(file));
            foreach (var obj in collection)
            {
                var spec = Array.Find(catalog.items, value => value.id == obj.Id);
                if (spec == null || string.IsNullOrWhiteSpace(spec.name) ||
                    Array.Exists(spec.actions, action => !obj.Supports(action)))
                    throw new InvalidDataException("Invalid catalog entry: " + obj.Id);
                obj.Configure(spec.name, spec.actions);
            }
            var systems = new GameObject("Yining");
            var world = systems.AddComponent<DemoWorld>();
            world.Initialize(view, character, collection);
            var client = systems.AddComponent<YiningClient>();
            client.Initialize(view, character, world);
            AddPlayer(rig, client, view);
            if (!EditorSceneManager.SaveScene(scene, ScenePath)) throw new IOException("Could not save demo");
            AssetDatabase.SaveAssets();
            Debug.Log("Yining demo ready: six interactive items, one listener, one client.");
        }

        static partial void AddPlayer(Transform rig, YiningClient client, Camera view);

        static Color Paint(string hex)
        {
            if (!ColorUtility.TryParseHtmlString("#" + hex, out var value)) throw new ArgumentException(hex);
            return value;
        }

        static Material Finish(string hex, bool glow = false)
        {
            string name = (glow ? "Glow_" : "Mat_") + hex;
            string path = Materials + "/" + name + ".mat";
            var material = AssetDatabase.LoadAssetAtPath<Material>(path);
            if (!material)
            {
                var shader = Shader.Find("Universal Render Pipeline/Lit");
                if (!shader) throw new InvalidOperationException("URP Lit not found");
                material = new Material(shader) { name = name };
                material.SetColor("_BaseColor", Paint(hex));
                material.SetFloat("_Smoothness", .17f);
                if (glow)
                {
                    material.EnableKeyword("_EMISSION");
                    material.SetColor("_EmissionColor", Paint(hex) * .8f);
                }
                AssetDatabase.CreateAsset(material, path);
            }
            return material;
        }

        static Transform Group(Transform parent, string name, Vector3 local)
        {
            var t = new GameObject(name).transform;
            t.SetParent(parent, false);
            t.localPosition = local;
            return t;
        }

        static Transform Shape(Transform parent, PrimitiveType type, string name, Vector3 position,
            Vector3 scale, string color, bool solid = false, bool glow = false)
        {
            var shape = GameObject.CreatePrimitive(type);
            shape.name = name;
            shape.transform.SetParent(parent, false);
            shape.transform.localPosition = position;
            shape.transform.localScale = scale;
            shape.GetComponent<Renderer>().sharedMaterial = Finish(color, glow);
            if (!solid) UnityEngine.Object.DestroyImmediate(shape.GetComponent<Collider>());
            return shape.transform;
        }

        static Transform Box(Transform parent, string name, Vector3 pos, Vector3 scale, string color,
            bool solid = false, bool glow = false) =>
            Shape(parent, PrimitiveType.Cube, name, pos, scale, color, solid, glow);

        static Transform Round(Transform parent, string name, Vector3 pos, float width, float height,
            string color, bool glow = false) => Shape(parent, PrimitiveType.Cylinder, name, pos,
                new Vector3(width, height * .5f, width), color, false, glow);

        static void LightRoom(Transform root)
        {
            RenderSettings.ambientMode = AmbientMode.Trilight;
            RenderSettings.ambientSkyColor = Paint("B1B1BE");
            RenderSettings.ambientEquatorColor = Paint("928A91");
            RenderSettings.ambientGroundColor = Paint("766762");
            var key = Group(root, "Afternoon", new Vector3(2, 3, 2)).gameObject.AddComponent<Light>();
            key.type = LightType.Directional;
            key.transform.LookAt(new Vector3(0, 1.05f, 0));
            key.color = Paint("FFF1DF");
            key.intensity = .68f;
            key.shadows = LightShadows.Soft;
            key.shadowStrength = .48f;
            RenderSettings.sun = key;
        }

        static void Decorate(Transform root)
        {
            const string wood = "835540", pale = "E6CCAE", green = "6C8679";
            Box(root, "Floor", new Vector3(0, -.05f, .6f), new Vector3(6, .1f, 5), wood, true);
            for (int i = 0; i < 20; i++)
                Box(root, "Oak", new Vector3(0, .001f, -1.775f + .25f * i), new Vector3(6, .002f, .246f),
                    i % 3 == 0 ? "BA8967" : "C69773");
            Box(root, "Rug", new Vector3(0, .005f, .62f), new Vector3(2.65f, .008f, 1.95f), "904D46");
            Box(root, "Rug border", new Vector3(0, .01f, .62f), new Vector3(2.55f, .005f, 1.85f), pale);
            Box(root, "Rug weave", new Vector3(0, .014f, .62f), new Vector3(2.50f, .005f, 1.80f), "AC6F5B");
            foreach (int sign in new[] { -1, 1 })
            {
                Box(root, "Wall", new Vector3(sign * 3f, 1.45f, .6f), new Vector3(.08f, 2.9f, 5f), "F5E3CC", true);
                Box(root, "Wall", new Vector3(0, 1.45f, .6f + sign * 2.5f), new Vector3(6, 2.9f, .08f), "F5E3CC", true);
                Box(root, "Wainscot", new Vector3(0, .47f, .6f + sign * 2.445f),
                    new Vector3(5.94f, .94f, .04f), green);
                Box(root, "Rail", new Vector3(0, .95f, .6f + sign * 2.425f),
                    new Vector3(5.94f, .06f, .06f), wood);
            }
            var ceiling = Box(root, "Ceiling", new Vector3(0, 2.92f, .6f), new Vector3(6, .08f, 5), "F9EADA");
            ceiling.GetComponent<Renderer>().shadowCastingMode = ShadowCastingMode.Off;
            //主光来自正面，装饰墙不遮断整个室内的方向光。
            foreach (Transform child in root)
                if (child.name == "Wall" || child.name == "Wainscot" || child.name == "Rail")
                    child.GetComponent<Renderer>().shadowCastingMode = ShadowCastingMode.Off;

            var window = Group(root, "Window", new Vector3(1.58f, 1.64f, -1.8f));
            Box(window, "Sky", Vector3.zero, new Vector3(1.78f, 1.34f, .045f), "BFDCDC", false, true);
            for (int i = 0; i < 9; i++)
            {
                float h = .16f + (i * 7 % 5) * .06f;
                Box(window, "Skyline", new Vector3(-.8f + .2f * i, -.65f + h / 2, .03f),
                    new Vector3(.2f, h, .015f), i % 2 == 0 ? "8FB6AC" : "A6C4BB");
            }
            foreach (float x in new[] { -.88f, 0f, .88f })
                Box(window, "Mullion", new Vector3(x, 0, .08f), new Vector3(.048f, 1.38f, .09f), pale);
            foreach (float y in new[] { -.66f, .18f, .66f })
                Box(window, "Rail", new Vector3(0, y, .08f), new Vector3(1.85f, .045f, .10f), pale);
            Box(window, "Sill", new Vector3(0, -.66f, .12f), new Vector3(2, .06f, .29f), wood);
            for (int i = 0; i < 6; i++)
                Round(window, "Curtain", new Vector3(.72f + .075f * i, -.21f, .19f + .03f * (i % 2)),
                    .105f, 2.25f, i % 2 == 0 ? "D3896B" : "BB755D");
            var art = Group(root, "Print", new Vector3(-.46f, 1.68f, -1.8f));
            art.localScale = Vector3.one * .53f;
            Box(art, "Frame", Vector3.zero, new Vector3(.8f, .96f, .062f), wood);
            Box(art, "Mat", Vector3.forward * .034f, new Vector3(.74f, .90f, .012f), "FFEDD4");
            Box(art, "Paper", Vector3.forward * .042f, new Vector3(.60f, .76f, .01f), "DDA782");
            Round(art, "Sun", new Vector3(-.08f, .10f, .05f), .30f, .012f, "FFE3AB")
                .localEulerAngles = new Vector3(90, 0, 0);
            Box(art, "Sea", new Vector3(0, -.22f, .06f), new Vector3(.6f, .32f, .012f), green);

            var shelf = Group(root, "Shelves", new Vector3(-1.52f, 0, -1.6f));
            Box(shelf, "Back", new Vector3(0, 1, -.14f), new Vector3(1.49f, 2, .05f), "583F36", true);
            for (int i = 0; i < 3; i++)
                Box(shelf, "Side", new Vector3((i - 1) * .72f, 1, 0), new Vector3(.045f, 2, .36f), wood);
            string[] spines = { "AD5C50", "AEC1A4", "C99350", "557981", "E5C8A5" };
            for (int row = 0; row <= 5; row++)
            {
                Box(shelf, "Shelf", new Vector3(0, row * .39f + .06f, 0), new Vector3(1.56f, .046f, .39f), wood);
                if (row == 5) break;
                for (int i = 0; i < 15; i++)
                {
                    if (i == 7 || row == 3 && i > 7 || row == 2 && i < 7) continue;
                    float h = .19f + ((i * 7 + row) % 5) * .025f;
                    Box(shelf, "Book", new Vector3((i - 7) * .088f, row * .39f + .09f + h / 2, .03f),
                        new Vector3(.081f, h, .22f), spines[(i * 3 + row) % 5]);
                }
            }
            Plant(shelf, new Vector3(.31f, 1.26f, .05f));
            Plant(window, new Vector3(-.49f, -.63f, .13f));
            var bench = Group(root, "Bench", new Vector3(1.38f, 0, -1.13f));
            Box(bench, "Seat", new Vector3(0, .28f, 0), new Vector3(1.6f, .45f, .75f), green, true);
            Box(bench, "Back", new Vector3(0, .52f, -.32f), new Vector3(1.6f, .74f, .18f), green);
            Box(bench, "Cushion", new Vector3(-.4f, .684f, -.13f), new Vector3(.42f, .39f, .18f), "D3896B")
                .localEulerAngles = new Vector3(-15, 0, 9);
            Box(root, "Entry", new Vector3(-2.94f, 1, 1.5f), new Vector3(.06f, 2, 1), wood);
        }

        static void Plant(Transform parent, Vector3 pos)
        {
            var t = Group(parent, "Plant", pos);
            Round(t, "Pot", new Vector3(0, .062f, 0), .155f, .124f, "D3896B");
            Round(t, "Soil", new Vector3(0, .126f, 0), .135f, .008f, "583F36");
            for (int i = 0; i < 7; i++)
            {
                var stem = Group(t, "Stem", Vector3.up * .119f);
                stem.localEulerAngles = new Vector3(0, i * 51f, 12 + i * 8);
                Shape(stem, PrimitiveType.Sphere, "Leaf", Vector3.up * .104f,
                    new Vector3(.068f, .198f, .023f), i % 2 == 0 ? "598263" : "88A669");
            }
        }

        static RoomItem[] Tabletop(Transform root)
        {
            var desk = Group(root, "Tea table", new Vector3(0, .85f, .61f));
            Box(desk, "Walnut", Vector3.down * .033f, new Vector3(1.91f, .066f, .65f), "B47C55", true);
            Box(desk, "Runner", Vector3.up * .003f, new Vector3(1.87f, .006f, .48f), "DAAE87");
            foreach (float x in new[] { -.82f, .82f })
                foreach (float z in new[] { -.22f, .22f })
                    Box(desk, "Leg", new Vector3(x, -.43f, z), new Vector3(.085f, .79f, .085f), "835540", true);
            return new[]
            {
                Cup(desk, "tea_oolong", "烏龍茶", .39f, "81A898", "B76E26"),
                Cup(desk, "tea_black", "紅茶", .16f, "AB5341", "873F23"),
                Cup(desk, "water", "水", -.07f, "76A3BC", "D2EBF2"),
                Book(desk, "book_01", "第一本書", -.315f, "557981"),
                Book(desk, "book_02", "第二本書", -.59f, "AD5C50"),
                Lamp(desk)
            };
        }

        static RoomItem Register(Transform item, string id, string label, Vector3 size,
            Light light = null, Renderer shade = null)
        {
            var collider = item.gameObject.AddComponent<BoxCollider>();
            collider.center = Vector3.up * size.y * .5f;
            collider.size = size;
            var anchor = Group(item, "LookPoint", Vector3.up * size.y * .78f);
            var component = item.gameObject.AddComponent<RoomItem>();
            component.Initialize(id, label, anchor, light, shade,
                light ? Finish("FFDC9C", true) : null, light ? Finish("D69D69") : null);
            return component;
        }

        static RoomItem Cup(Transform desk, string id, string label, float x, string glaze, string infusion)
        {
            var t = Group(desk, id, new Vector3(x, .007f, 0));
            Round(desk, "Saucer", t.localPosition + Vector3.up * .008f, .184f, .016f, glaze);
            Round(t, "Cup", Vector3.up * .078f, .135f, .13f, glaze);
            Round(t, "Rim", Vector3.up * .143f, .134f, .005f, "F9EADA");
            Round(t, "Drink", Vector3.up * .146f, .117f, .002f, infusion);
            Round(t, "Band", Vector3.up * .046f, .137f, .008f, "FFE3AB");
            return Register(t, id, label, new Vector3(.16f, .15f, .16f));
        }

        static RoomItem Book(Transform desk, string id, string label, float x, string cover)
        {
            var t = Group(desk, id, new Vector3(x, .007f, -.025f));
            t.localEulerAngles = new Vector3(0, x < -.5f ? -8 : 8, 0);
            Box(t, "Paper", new Vector3(0, .033f, 0), new Vector3(.205f, .048f, .303f), "FFEDD4");
            foreach (float y in new[] { .005f, .061f })
                Box(t, "Cover", new Vector3(0, y, 0), new Vector3(.218f, .01f, .315f), cover);
            Box(t, "Spine", new Vector3(.106f, .033f, 0), new Vector3(.013f, .066f, .315f), cover);
            Round(t, "Seal", new Vector3(0, .067f, -.035f), .075f, .002f, "FFE3AB");
            return Register(t, id, label, new Vector3(.219f, .068f, .315f));
        }

        static RoomItem Lamp(Transform desk)
        {
            var t = Group(desk, "lamp_01", new Vector3(.713f, .007f, -.055f));
            Round(t, "Foot", Vector3.up * .018f, .204f, .036f, "835540");
            Round(t, "Brass", Vector3.up * .182f, .032f, .335f, "C99350");
            var shade = Round(t, "Linen", Vector3.up * .403f, .285f, .212f, "D69D69").GetComponent<Renderer>();
            Round(t, "Braid", Vector3.up * .309f, .288f, .016f, "BF8251");
            var source = Group(t, "Bulb", Vector3.up * .239f).gameObject.AddComponent<Light>();
            source.type = LightType.Point;
            source.range = 1.7f;
            source.intensity = .09f;
            source.color = Paint("FFCF92");
            source.enabled = false;
            return Register(t, "lamp_01", "檯燈", new Vector3(.286f, .51f, .286f), source, shade);
        }
    }
}
