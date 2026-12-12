using System;
using System.Collections;
using UnityEngine;
using UnityEngine.XR.Management;

namespace Yining
{
    //桌面路径不探测设备。仅在渲染系统就绪后手动启动已注册的 OpenXR loader。
    [Unity.Scripting.LifecycleManagement.AutoStaticsCleanup]
    public sealed partial class XRBootstrap : MonoBehaviour
    {
        public static bool Ready { get; private set; }

        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.BeforeSceneLoad)]
        static void Install()
        {
            Ready = Array.IndexOf(Environment.GetCommandLineArgs(), "--xr") < 0;
            if (!Ready) DontDestroyOnLoad(new GameObject("XR session", typeof(XRBootstrap)));
        }

        IEnumerator Start()
        {
            yield return null;
            var manager = XRGeneralSettings.Instance?.Manager;
            if (manager && manager.activeLoader == null)
            {
                yield return manager.InitializeLoader();
                if (manager.activeLoader != null) manager.StartSubsystems();
            }
            Ready = true;
        }

        void OnDestroy()
        {
            var manager = XRGeneralSettings.Instance?.Manager;
            if (!manager || manager.activeLoader == null) return;
            manager.StopSubsystems();
            manager.DeinitializeLoader();
        }
    }
}
