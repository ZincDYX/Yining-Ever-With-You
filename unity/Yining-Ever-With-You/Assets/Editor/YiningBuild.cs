using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using UnityEditor.Build;
using UnityEditor.Rendering;
using UnityEngine.Rendering;
using UnityEditor;
using UnityEditor.Build.Reporting;
using UnityEditor.XR.Management;
using UnityEditor.XR.Management.Metadata;
using UnityEditor.XR.OpenXR.Features;
using UnityEngine;
using UnityEngine.XR.Management;
using UnityEngine.XR.OpenXR;

namespace Yining
{
    public static class YiningBuild
    {
        [MenuItem("Tools/Yining/Prepare PC and optional OpenXR")]
        public static void Prepare()
        {
            YiningCharacterSetup.Setup();
            YiningClientSetup.Setup();
            const BuildTargetGroup group = BuildTargetGroup.Standalone;
            if (!EditorBuildSettings.TryGetConfigObject(XRGeneralSettings.settingsKey,
                out XRGeneralSettingsPerBuildTarget settings) || !settings)
            {
                if (!AssetDatabase.IsValidFolder("Assets/XR")) AssetDatabase.CreateFolder("Assets", "XR");
                const string path = "Assets/XR/XRGeneralSettingsPerBuildTarget.asset";
                settings = AssetDatabase.LoadAssetAtPath<XRGeneralSettingsPerBuildTarget>(path);
                if (!settings)
                {
                    settings = ScriptableObject.CreateInstance<XRGeneralSettingsPerBuildTarget>();
                    AssetDatabase.CreateAsset(settings, path);
                }
                EditorBuildSettings.AddConfigObject(XRGeneralSettings.settingsKey, settings, true);
            }
            if (!settings.HasManagerSettingsForBuildTarget(group))
                settings.CreateDefaultManagerSettingsForBuildTarget(group);
            var general = settings.SettingsForBuildTarget(group);
            general.InitManagerOnStart = false;
            var manager = general.Manager;
            if (!manager.activeLoaders.Any(x => x is OpenXRLoader) &&
                !XRPackageMetadataStore.AssignLoader(manager, typeof(OpenXRLoader).FullName, group))
                throw new InvalidOperationException("Cannot register OpenXR");
            manager.automaticLoading = false;
            manager.automaticRunning = false;
            foreach (var obj in new UnityEngine.Object[] { settings, general, manager }) EditorUtility.SetDirty(obj);

            FeatureHelpers.RefreshFeatures(group);
            var xr = OpenXRSettings.GetSettingsForBuildTargetGroup(group);
            if (!xr) throw new InvalidOperationException("No OpenXR settings");
            int count = 0;
            foreach (var feature in xr.GetFeatures())
            {
                if (!feature || !(feature.GetType().Name is "OculusTouchControllerProfile"
                    or "ValveIndexControllerProfile" or "HTCViveControllerProfile"
                    or "KHRSimpleControllerProfile" or "MicrosoftMotionControllerProfile")) continue;
                feature.enabled = true;
                EditorUtility.SetDirty(feature);
                count++;
            }
            EditorUtility.SetDirty(xr);
            var demo = new EditorBuildSettingsScene(YiningClientSetup.ScenePath, true);
            EditorBuildSettings.scenes = new[] {demo}.Concat(EditorBuildSettings.scenes
                .Where(s => File.Exists(s.path) && s.path != demo.path)).ToArray();
            AssetDatabase.SaveAssets();
            Debug.Log($"YINING_XR profiles={count} autoXR={general.InitManagerOnStart}");
            if (count == 0) throw new InvalidOperationException("No controller profiles enabled");
        }

        [MenuItem("Tools/Yining/Build Windows")]
        public static void Windows()
        {
            var folder = Environment.GetEnvironmentVariable("YINING_BUILD_PREVIEW") == "1" ? "WindowsPreview" : "Windows";
            var target = Path.GetFullPath("../../runtime/" + folder + "/Yining.exe");
            Directory.CreateDirectory(Path.GetDirectoryName(target));
            YiningMaterialVariants.Collect();
            BuildReport report;
            try
            {
                report = BuildPipeline.BuildPlayer(new BuildPlayerOptions {
                    locationPathName = target, target = BuildTarget.StandaloneWindows64,
                    scenes = new[] { YiningClientSetup.ScenePath }, options = BuildOptions.None
                });
            }
            finally { YiningMaterialVariants.Release(); }
            Debug.Log($"YINING_BUILD {report.summary.result} errors={report.summary.totalErrors} bytes={report.summary.totalSize}");
            // Shader compilation can report errors even when Unity emits a player.
            if (report.summary.result != BuildResult.Succeeded || report.summary.totalErrors != 0)
                throw new InvalidOperationException($"Windows build failed ({report.summary.totalErrors} errors)");
        }

        //构建机显式调用。只用于复验生成场景，常规构建保留所有手工修改。
        public static void RebuildDemoAndPlayer()
        {
            YiningClientSetup.Rebuild();
            Windows();
        }
    }

    //仅在显式单场景构建中按引用材质过滤。保留渲染管线、阴影、雾、实例化及 XR 变体。
    [Unity.Scripting.LifecycleManagement.NoAutoStaticsCleanup]
    public sealed class YiningMaterialVariants : IPreprocessShaders
    {
        static readonly string[] Names = { "_ALPHATEST_ON", "_ALPHABLEND_ON", "_NORMALMAP",
            "_MTOON_EMISSIVEMAP", "_MTOON_RIMMAP", "_MTOON_PARAMETERMAP",
            "_MTOON_OUTLINE_WORLD", "_MTOON_OUTLINE_SCREEN" };
        static readonly HashSet<int> Used = new();
        const string MToon = "VRM10/Universal Render Pipeline/MToon10";
        public int callbackOrder => 1000;

        public static void Release() => Used.Clear();

        static int Signature(IEnumerable<string> keywords)
        {
            int bits = 0;
            foreach (string keyword in keywords)
            {
                int i = Array.IndexOf(Names, keyword);
                if (i >= 0) bits |= 1 << i;
            }
            return bits;
        }

        public static void Collect()
        {
            Used.Clear();
            foreach (var path in AssetDatabase.GetDependencies(YiningClientSetup.ScenePath))
            {
                if (!path.EndsWith(".vrm", StringComparison.OrdinalIgnoreCase) &&
                    !path.EndsWith(".mat", StringComparison.OrdinalIgnoreCase)) continue;
                foreach (var m in AssetDatabase.LoadAllAssetsAtPath(path).OfType<Material>())
                    if (m.shader && m.shader.name == MToon) Used.Add(Signature(m.shaderKeywords));
            }
            Debug.Log("YINING_MATERIAL signatures=" + string.Join(",", Used));
        }

        public void OnProcessShader(Shader shader, ShaderSnippetData pass, IList<ShaderCompilerData> data)
        {
            if (Used.Count == 0 || shader.name != MToon || data.Count == 0) return;
            if (pass.passName != "UniversalForward" && pass.passName != "MToonOutline") return;
            int before = data.Count;
            var keys = data.Select(d => Signature(d.shaderKeywordSet.GetShaderKeywords().Select(k => k.name))).ToArray();
            int available = keys.Aggregate(0, (a, b) => a | b);
            var keep = new HashSet<int>(Used.Select(mask => mask & available));
            if (!keep.IsSubsetOf(keys)) return;
            for (int i = before - 1; i >= 0; i--)
                if (!keep.Contains(keys[i])) data.RemoveAt(i);
            Debug.Log($"YINING_VARIANTS {pass.passName} {before} -> {data.Count}");
        }
    }
}
