using System;
using System.Threading.Tasks;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace Yining
{
    [Unity.Scripting.LifecycleManagement.AutoStaticsCleanup]
    public sealed partial class YiningClient
    {
        // Reload the room so a held prop, delayed animation, mic or unfinished
        // journal edit cannot cross the save boundary. Only pass the new binding.
        sealed class Selection
        {
            public string Address, Profile;
            public SelectedSave Save;
            public bool Fresh;
        }

        static Selection pending;
        internal bool FreshVisit { get; private set; }

        void RestoreSelection()
        {
            var next = pending;
            pending = null;
            if (next == null)
            {
                Configure(endpoint, profile);
                return;
            }
            Configure(next.Address, next.Profile, next.Save.id);
            Date = next.Save.date;
            FreshVisit = next.Fresh;
            Subtitle = Date.line;
        }

        internal Task<SaveList> ListSaves() => bridge.ListSaves(profile, lifetime.Token);

        internal async Task<bool> SwitchSave(string slot, string name = "", string gender = "", string style = "name")
        {
            if (Busy || HandlingItem || pending != null) return false;
            editing = true;
            try
            {
                var selected = slot == null
                    ? await bridge.NewSave(new DateCommand { profile_id = profile, session_id = sessionId,
                        command = "start", day = 0, display_name = name, gender = gender, address_style = style },
                        lifetime.Token)
                    : await bridge.OpenSave(profile, slot, lifetime.Token);
                if (!this) return false;
                if (selected?.date == null || string.IsNullOrEmpty(selected.id))
                    throw new InvalidOperationException("Missing save metadata");
                pending = new Selection { Address = endpoint, Profile = profile, Save = selected, Fresh = slot == null };
                var scene = gameObject.scene;
                var load = scene.buildIndex >= 0 ? SceneManager.LoadSceneAsync(scene.buildIndex)
                    : SceneManager.LoadSceneAsync(scene.name);
                if (load != null) return true;
            }
            catch (Exception ex)
            {
                if (this) Debug.LogWarning("Save selection failed: " + ex.GetType().Name);
            }
            pending = null;
            editing = false;
            return false;
        }
    }
}
