using System;
using System.Collections.Generic;
using UnityEngine;
using UniVRM10;

namespace Yining
{
    /// <summary>One writer for VRM 1.0. Runs after audio and pose, before Vrm10Instance (11000).</summary>
    [DefaultExecutionOrder(9500), DisallowMultipleComponent]
    [RequireComponent(typeof(Vrm10Instance), typeof(YiningBlinkController), typeof(YiningLipSyncController))]
    public sealed class YiningExpressionController : MonoBehaviour
    {
        sealed class Channel
        {
            public ExpressionKey Key;
            public float Start, Value, Goal;
        }

        readonly Dictionary<string, Channel> channels = new(StringComparer.OrdinalIgnoreCase);
        Vrm10Instance vrm;
        Vrm10RuntimeExpression mixer;
        YiningBlinkController blink;
        YiningLipSyncController lips;
        float elapsed;
        float duration;

        void Awake()
        {
            vrm = GetComponent<Vrm10Instance>();
            blink = GetComponent<YiningBlinkController>();
            lips = GetComponent<YiningLipSyncController>();
            if (!vrm || !vrm.Vrm)
            {
                Debug.LogError("Yining requires a VRM 1.0 asset.", this);
                enabled = false;
                return;
            }
            foreach (var (preset, clip) in vrm.Vrm.Expression.Clips)
            {
                var key = new ExpressionKey(preset, clip.name);
                if (!key.IsLookAt) channels.TryAdd(key.Name, new Channel { Key = key });
            }
        }

        public bool Supports(string preset) => preset != null && channels.ContainsKey(preset);

        /// <summary>Read the weight after VRM expression overrides, from the last processed frame.</summary>
        public float GetWeight(string preset)
        {
            if (preset != null && mixer != null && channels.TryGetValue(preset, out var channel) &&
                mixer.ActualWeights.TryGetValue(channel.Key, out float weight)) return weight;
            return 0;
        }

        /// <summary>Fade to an emotion or custom clip. "neutral" releases all emotion channels.</summary>
        public bool SetExpression(string preset, float weight = 1f, float transitionSeconds = .3f)
        {
            if (string.IsNullOrEmpty(preset) || float.IsNaN(weight) || float.IsInfinity(weight) ||
                !(transitionSeconds >= 0 && transitionSeconds <= 60)) return false;
            Channel selected = null;
            if (!preset.Equals("neutral", StringComparison.OrdinalIgnoreCase) &&
                (!channels.TryGetValue(preset, out selected) || selected.Key.IsBlink || selected.Key.IsMouth))
                return false;
            elapsed = 0;
            duration = transitionSeconds;
            foreach (var channel in channels.Values)
            {
                channel.Start = channel.Value;
                channel.Goal = selected == channel ? Mathf.Clamp01(weight) : 0;
            }
            return true;
        }

        void LateUpdate()
        {
            if (!vrm || !vrm.isActiveAndEnabled) return;
            mixer = vrm.Runtime.Expression;
            elapsed += Time.deltaTime;
            float t = duration > 0 ? Mathf.SmoothStep(0, 1, elapsed / duration) : 1;
            foreach (var channel in channels.Values)
            {
                var key = channel.Key;
                if (key.IsBlink) channel.Value = key.Preset == ExpressionPreset.blink && blink ? blink.Weight : 0;
                else if (key.IsMouth) channel.Value = lips && key.Preset == lips.Vowel ? lips.Weight : 0;
                else channel.Value = Mathf.Lerp(channel.Start, channel.Goal, t);
                mixer.SetWeight(key, channel.Value);
            }
        }

        void OnDisable()
        {
            foreach (var channel in channels.Values)
            {
                channel.Start = channel.Value = channel.Goal = 0;
                mixer?.SetWeight(channel.Key, 0);
            }
            mixer = null;
        }
    }
}
