using System;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.Animations;
using UnityEngine;

namespace Yining
{
    /// <summary>Create missing authorable .anim curves without replacing subsequent hand edits.</summary>
    internal static class YiningCharacterAnimations
    {
        const string Clips = "Assets/Animations/Clips";
        const string Controllers = "Assets/Animations/Controllers";
        const string ControllerPath = Controllers + "/Yining.controller";
        const string MaskPath = Controllers + "/YiningUpper.mask";
        static readonly string[] Locomotion = { "breath", "stride", "leftKnee", "rightKnee" };
        static readonly string[] UpperBody = { "raiseArm", "swing", "nod", "tilt", "present" };

        public static AnimatorController Ensure()
        {
            EnsureFolder(Clips);
            EnsureFolder(Controllers);
            var controller = AssetDatabase.LoadAssetAtPath<AnimatorController>(ControllerPath);
            if (!controller)
            {
                if (File.Exists(ControllerPath)) throw new InvalidOperationException("Unexpected controller asset.");
                controller = AnimatorController.CreateAnimatorControllerAtPath(ControllerPath);
                controller.AddLayer("Upper");
                var layers = controller.layers;
                layers[1].avatarMask = UpperMask();
                layers[1].defaultWeight = 1;
                controller.layers = layers;
            }
            if (controller.layers.Length < 2 || controller.layers[1].name != "Upper")
                throw new InvalidOperationException("Yining expects locomotion at layer 0 and Upper at layer 1.");

            var body = controller.layers[0].stateMachine;
            var upper = controller.layers[1].stateMachine;
            State(body, "Idle", 0, 4.1f, true, new[] { 0f, .54f, 1f, .69f, .31f, .04f, 0f });
            State(body, "Walk", 1, 1.08f, true,
                new[] { .15f, .42f, .15f, .42f, .15f },
                new[] { 0f, .72f, 1f, .7f, 0f, -.72f, -1f, -.7f, 0f },
                new[] { .08f, .14f, .3f, .88f, 1f, .3f, 0f, .06f, .08f },
                new[] { 1f, .3f, 0f, .06f, .08f, .14f, .3f, .88f, 1f });

            State(upper, "Rest", 0, 6.2f, true, null, null, null, new[] { 0f, -.4f, 1.2f, .4f, 0f });
            State(upper, "Wave", 1, 2.1f, false,
                new[] { 0f, .5f, .98f, 1f, 1f, 1f, .97f, .42f, 0f },
                new[] { 0f, 0f, -.21f, 1f, -.93f, .9f, -.57f, .1f, 0f },
                new[] { 0f, 3f, -2f, .5f, 0f }, new[] { 0f, 4f, 5f, 3f, 0f });
            State(upper, "Nod", 2, .86f, false, null, null, new[] { 0f, -3f, 11f, 14f, 4f, -1.5f, 0f });
            State(upper, "HeadTilt", 3, 1.45f, false, null, null, null, new[] { 0f, -7f, -11f, -9f, 0f });
            State(upper, "Talk", 4, 1.8f, false, null, null, new[] { 0f, 4f, 0f, 3.5f, 0f }, null,
                new[] { 0f, .6f, .92f, .75f, .87f, .28f, 0f });
            AssetDatabase.SaveAssets();
            return controller;
        }

        internal static void EnsureFolder(string path)
        {
            if (AssetDatabase.IsValidFolder(path)) return;
            string parent = Path.GetDirectoryName(path)?.Replace('\\', '/');
            if (string.IsNullOrEmpty(parent)) throw new DirectoryNotFoundException(path);
            EnsureFolder(parent);
            AssetDatabase.CreateFolder(parent, Path.GetFileName(path));
        }

        static AvatarMask UpperMask()
        {
            var mask = AssetDatabase.LoadAssetAtPath<AvatarMask>(MaskPath);
            if (mask) return mask;
            mask = new AvatarMask { name = "YiningUpper" };
            foreach (var part in new[] { AvatarMaskBodyPart.LeftLeg, AvatarMaskBodyPart.RightLeg,
                         AvatarMaskBodyPart.LeftFootIK, AvatarMaskBodyPart.RightFootIK })
                mask.SetHumanoidBodyPartActive(part, false);
            AssetDatabase.CreateAsset(mask, MaskPath);
            return mask;
        }

        static void State(AnimatorStateMachine machine, string name, int order, float length, bool loop, params float[][] tracks)
        {
            string path = Clips + "/Yining" + name + ".anim";
            var clip = AssetDatabase.LoadAssetAtPath<AnimationClip>(path);
            if (!clip)
            {
                if (File.Exists(path)) throw new InvalidOperationException("Unexpected clip at " + path);
                clip = new AnimationClip { name = "Yining" + name, frameRate = 60 };
                string[] properties = name == "Walk" || name == "Idle" ? Locomotion : UpperBody;
                for (int i = 0; i < properties.Length; i++)
                {
                    var points = i < tracks.Length && tracks[i] != null ? tracks[i] : new float[] { 0, 0 };
                    var curve = new AnimationCurve();
                    for (int n = 0; n < points.Length; n++)
                        curve.AddKey(new Keyframe(length * n / (points.Length - 1), points[n]));
                    for (int n = 1; n < points.Length - 1; n++) curve.SmoothTangents(n, 0);
                    clip.SetCurve("", typeof(YiningGestureController), properties[i], curve);
                }
                var settings = AnimationUtility.GetAnimationClipSettings(clip);
                settings.loopTime = loop;
                AnimationUtility.SetAnimationClipSettings(clip, settings);
                AssetDatabase.CreateAsset(clip, path);
            }
            var state = machine.states.FirstOrDefault(x => x.state.name == name).state;
            if (!state)
            {
                state = machine.AddState(name, new Vector3(300, 40 + order * 60, 0));
                state.writeDefaultValues = false;
                if (order == 0) machine.defaultState = state;
            }
            if (!state.motion) state.motion = clip;
            if (clip.length <= .1f || AnimationUtility.GetCurveBindings(clip).Length == 0)
                throw new InvalidOperationException("Missing animated channels in " + path);
        }
    }
}
