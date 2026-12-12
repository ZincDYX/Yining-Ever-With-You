using UnityEngine;

namespace Yining
{
    public static partial class YiningClientSetup
    {
        static partial void AddPlayer(Transform rig, YiningClient client, Camera view)
        {
            var body = rig.gameObject.AddComponent<CharacterController>();
            body.radius = .18f;
            body.height = 1.66f;
            body.center = Vector3.up * .87f;
            body.skinWidth = .025f;
            var controls = rig.gameObject.AddComponent<YiningPlayer>();
            var ui = client.gameObject.AddComponent<DialogueView>();
            controls.Initialize(client, view, ui);
            ui.Initialize(client, controls, view);
        }
    }
}
