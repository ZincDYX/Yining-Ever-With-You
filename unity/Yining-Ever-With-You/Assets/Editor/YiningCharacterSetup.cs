using System;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.SceneManagement;
using UniVRM10;
using Object = UnityEngine.Object;

namespace Yining
{
    public static class YiningCharacterSetup
    {
        public const string PrefabPath = "Assets/Prefabs/Character/YiningCharacter.prefab";
        public const string ScenePath = "Assets/Scenes/CharacterTest.unity";
        const string ModelPath = "Assets/Models/Characters/ShenYining/ShenYining.vrm";

        // A first UPM refresh can schedule the VRM before the final URP shader import.
        // Retry only the missing importer output after the initial refresh has completed.
        [InitializeOnLoadMethod]
        static void CheckInteractiveImport()
        {
            if (!Application.isBatchMode && !AssetDatabase.IsAssetImportWorkerProcess())
                EditorApplication.delayCall += EnsureImported;
        }

        [MenuItem("Tools/Yining/Check VRM Import")]
        public static void EnsureImported()
        {
            if (!File.Exists(ModelPath)) throw new FileNotFoundException(ModelPath);
            var model = AssetDatabase.LoadAssetAtPath<GameObject>(ModelPath);
            if (!model || !model.GetComponent<Vrm10Instance>())
            {
                Debug.Log("YINING_IMPORT retry VRM after shader registration");
                AssetDatabase.ImportAsset(ModelPath, ImportAssetOptions.ForceUpdate |
                    ImportAssetOptions.ForceSynchronousImport);
                model = AssetDatabase.LoadAssetAtPath<GameObject>(ModelPath);
                if (!model || !model.GetComponent<Vrm10Instance>())
                    throw new InvalidOperationException("VRM import failed. Check UniVRM and MToon shaders.");
                if (File.Exists(PrefabPath))
                    AssetDatabase.ImportAsset(PrefabPath, ImportAssetOptions.ForceUpdate |
                        ImportAssetOptions.ForceSynchronousImport);
            }
            var materials = model.GetComponentsInChildren<SkinnedMeshRenderer>(true)
                .SelectMany(r => r.sharedMaterials).Distinct().ToArray();
            if (materials.Length == 0 || materials.Any(m => !m || !m.shader ||
                m.shader.name == "Hidden/InternalErrorShader"))
                throw new InvalidOperationException("Missing VRM materials. Check MToon registration.");
            Debug.Log($"YINING_IMPORT ready materials={materials.Length}");
        }

        /// <summary>Keep the original scene objects. Create a reusable variant from the same imported VRM.</summary>
        [MenuItem("Tools/Yining/Setup Character Test")]
        public static void Setup()
        {
            if (EditorApplication.isPlayingOrWillChangePlaymode) throw new InvalidOperationException("Leave Play mode first.");
            for (int i = 0; i < SceneManager.sceneCount; i++)
                if (SceneManager.GetSceneAt(i).isDirty)
                    throw new InvalidOperationException("Save open scenes before setting up CharacterTest.");

            var model = AssetDatabase.LoadAssetAtPath<GameObject>(ModelPath);
            if (!model || !model.GetComponent<Vrm10Instance>())
                throw new FileNotFoundException("Import the authorized VRM 1.0 at " + ModelPath);
            var controller = YiningCharacterAnimations.Ensure();
            YiningCharacterAnimations.EnsureFolder("Assets/Prefabs/Character");
            var scene = EditorSceneManager.OpenScene(ScenePath, OpenSceneMode.Single);
            var vrm = scene.GetRootGameObjects().Select(x => x.GetComponent<Vrm10Instance>()).SingleOrDefault(x => x);
            if (!vrm) throw new InvalidOperationException("CharacterTest needs exactly one VRM 1.0 scene root.");
            if (PrefabUtility.GetPrefabAssetPathOfNearestInstanceRoot(vrm) != ModelPath)
                throw new InvalidOperationException("Unexpected VRM source in CharacterTest. Keep the original instance.");

            var prefab = AssetDatabase.LoadAssetAtPath<GameObject>(PrefabPath);
            if (!prefab)
            {
                if (File.Exists(PrefabPath)) throw new InvalidOperationException("Unexpected asset at " + PrefabPath);
                var temp = (GameObject)PrefabUtility.InstantiatePrefab(model, scene);
                try
                {
                    temp.name = "YiningCharacter";
                    Configure(temp, controller);
                    prefab = PrefabUtility.SaveAsPrefabAsset(temp, PrefabPath);
                }
                finally { Object.DestroyImmediate(temp); }
            }
            ValidatePrefab();

            var subject = Configure(vrm.gameObject, controller);
            var animator = vrm.GetComponent<Animator>();
            var camera = scene.GetRootGameObjects().Select(x => x.GetComponent<Camera>()).Single(x => x && x.CompareTag("MainCamera"));
            Vector3 Bone(HumanBodyBones bone) => animator.GetBoneTransform(bone).position;
            Vector3 right = Bone(HumanBodyBones.RightUpperArm) - Bone(HumanBodyBones.LeftUpperArm);
            Vector3 forward = Vector3.Cross(right, Vector3.up).normalized;
            if (Vector3.Dot(forward, vrm.transform.forward) < .98f)
                throw new InvalidOperationException("Check the avatar forward axis before framing.");
            Vector3 origin = vrm.transform.position;
            float eyes = (Bone(HumanBodyBones.LeftEye).y + Bone(HumanBodyBones.RightEye).y) * .5f - origin.y;
            var bounds = Measure(vrm.gameObject);
            float reach = Vector3.Distance(Bone(HumanBodyBones.RightUpperArm), Bone(HumanBodyBones.RightLowerArm)) +
                Vector3.Distance(Bone(HumanBodyBones.RightLowerArm), Bone(HumanBodyBones.RightHand));
            if (!camera.TryGetComponent<YiningCharacterPreview>(out _))
            {
                var marker = new GameObject("Yining_PreviewTarget").transform;
                marker.position = origin + right.normalized * .45f + forward * .69f + Vector3.up * (eyes - .31f);
                var preview = camera.gameObject.AddComponent<YiningCharacterPreview>();
                preview.Configure(subject, marker, bounds.size.y, eyes, forward);
            }
            if (!EditorSceneManager.SaveScene(scene)) throw new IOException("Could not save " + ScenePath);
            Debug.Log($"YINING_SETUP height={bounds.size.y:F4}m eyes={eyes:F4}m arm={reach:F4}m " +
                      $"facing={forward} springs={vrm.SpringBone.Springs.Count} rendererCount={vrm.GetComponentsInChildren<SkinnedMeshRenderer>().Length}");
        }

        static Bounds Measure(GameObject subject)
        {
            float lo = float.PositiveInfinity, hi = float.NegativeInfinity;
            var mesh = new Mesh();
            try
            {
                foreach (var renderer in subject.GetComponentsInChildren<SkinnedMeshRenderer>())
                {
                    renderer.BakeMesh(mesh);
                    foreach (var point in mesh.vertices)
                    {
                        float y = renderer.transform.TransformPoint(point).y;
                        lo = Mathf.Min(lo, y);
                        hi = Mathf.Max(hi, y);
                    }
                }
            }
            finally { Object.DestroyImmediate(mesh); }
            if (!(hi > lo)) throw new InvalidOperationException("Missing visible skinned geometry.");
            return new Bounds(new Vector3(0, (hi + lo) / 2, 0), Vector3.up * (hi - lo));
        }

        static YiningCharacterController Configure(GameObject root, RuntimeAnimatorController controller)
        {
            var animator = root.GetComponent<Animator>();
            if (!animator || !animator.avatar || !animator.avatar.isHuman || !animator.avatar.isValid)
                throw new InvalidOperationException("A valid Humanoid Avatar is required.");
            if (animator.runtimeAnimatorController && animator.runtimeAnimatorController != controller)
                throw new InvalidOperationException("Existing Animator Controller detected. Keep it or migrate manually.");
            animator.runtimeAnimatorController = controller;
            animator.applyRootMotion = false;
            animator.cullingMode = AnimatorCullingMode.AlwaysAnimate;
            var vrm = root.GetComponent<Vrm10Instance>();
            vrm.UpdateType = Vrm10Instance.UpdateTypes.LateUpdate;
            if (!root.TryGetComponent<AudioSource>(out var audio))
            {
                audio = root.AddComponent<AudioSource>();
                audio.playOnAwake = false;
                audio.spatialBlend = .35f;
                audio.minDistance = 1;
                audio.maxDistance = 8;
            }
            if (!root.TryGetComponent<YiningCharacterController>(out var actor))
                actor = root.AddComponent<YiningCharacterController>();
            PrefabUtility.RecordPrefabInstancePropertyModifications(vrm);
            PrefabUtility.RecordPrefabInstancePropertyModifications(animator);
            return actor;
        }

        [MenuItem("Tools/Yining/Validate Character Prefab")]
        public static void ValidatePrefab()
        {
            var prefab = AssetDatabase.LoadAssetAtPath<GameObject>(PrefabPath);
            if (!prefab || !prefab.GetComponent<YiningCharacterController>() || !prefab.GetComponent<YiningGestureController>() ||
                !prefab.GetComponent<YiningExpressionController>() || !prefab.GetComponent<YiningBlinkController>() ||
                !prefab.GetComponent<YiningLookAtController>() || !prefab.GetComponent<YiningLipSyncController>() ||
                prefab.GetComponents<AudioSource>().Length != 1 || prefab.GetComponentInChildren<Camera>(true))
                throw new InvalidOperationException("Missing or conflicting character components.");
            if (prefab.GetComponentsInChildren<Transform>(true).Any(t => GameObjectUtility.GetMonoBehavioursWithMissingScriptCount(t.gameObject) != 0))
                throw new InvalidOperationException("Missing script in " + PrefabPath);
            var animator = prefab.GetComponent<Animator>();
            if (!animator || !animator.avatar || !animator.avatar.isHuman || !animator.avatar.isValid ||
                animator.applyRootMotion || !animator.runtimeAnimatorController ||
                animator.runtimeAnimatorController.animationClips.Distinct().Count() < 7)
                throw new InvalidOperationException("Invalid animator or missing animation clips.");
            var vrm = prefab.GetComponent<Vrm10Instance>();
            if (!vrm || !vrm.Vrm || vrm.LookAtTarget || vrm.UpdateType != Vrm10Instance.UpdateTypes.LateUpdate)
                throw new InvalidOperationException("Expected an unbound gaze target and late VRM update.");
            foreach (var bone in new[] { HumanBodyBones.Head, HumanBodyBones.Neck, HumanBodyBones.Chest, HumanBodyBones.LeftUpperArm,
                         HumanBodyBones.RightUpperArm, HumanBodyBones.LeftLowerArm, HumanBodyBones.RightLowerArm,
                         HumanBodyBones.LeftEye, HumanBodyBones.RightEye, HumanBodyBones.LeftHand, HumanBodyBones.RightHand })
                if (!vrm.TryGetBoneTransform(bone, out _)) throw new InvalidOperationException("Missing bone " + bone);
            var clips = vrm.Vrm.Expression.Clips.ToDictionary(x => x.Preset == ExpressionPreset.custom ? x.Clip.name : x.Preset.ToString(), x => x.Clip);
            foreach (var key in new[] { "happy", "angry", "sad", "relaxed", "surprised", "blink", "aa", "ih", "ou", "ee", "oh" })
                if (!clips.TryGetValue(key, out var clip) || clip.MorphTargetBindings.Length == 0)
                    throw new InvalidOperationException("Missing expression " + key);
            var materials = prefab.GetComponentsInChildren<SkinnedMeshRenderer>(true).SelectMany(r => r.sharedMaterials).Distinct().ToArray();
            if (materials.Length == 0 || materials.Any(m => !m || !m.shader || m.shader.name == "Hidden/InternalErrorShader"))
                throw new InvalidOperationException("Check material or shader assignment.");
            Debug.Log($"YINING_PREFAB avatar={animator.avatar.name} clips={animator.runtimeAnimatorController.animationClips.Length} " +
                $"lookAt={vrm.Vrm.LookAt.LookAtType} expressions={clips.Count} materials={materials.Length} " +
                $"shaders={string.Join(",", materials.Select(m => m.shader.name).Distinct())}");
        }
    }
}
