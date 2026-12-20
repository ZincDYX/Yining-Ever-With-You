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
        float deliveryStart, deliveryLength, releaseAt;
        AudioSource speech;
        public string Delivery { get; private set; }
        public float Progress => Delivery == null ? 0 : Mathf.Clamp01(
            (speech && speech.isPlaying ? speech.time : Time.unscaledTime - deliveryStart) / deliveryLength);

        // Streamed audio has no final clip length at onset. Follow the playback clock
        // through the first phrase, then hold eye contact until playback actually ends.
        public void BeginDelivery(string tone, AudioSource source, int letters)
        {
            Delivery = tone is "fond" or "clinging" or "still" or "relieved" ? tone : null;
            speech = source;
            deliveryLength = Mathf.Clamp(letters * .158f, 1.15f, 4.2f);
            deliveryStart = Time.unscaledTime;
            releaseAt = deliveryStart + (source ? 31 : deliveryLength);
        }

        public void ReleaseDelivery()
        {
            releaseAt = Mathf.Min(releaseAt, Time.unscaledTime);
            speech = null;
        }

        float Envelope => Delivery == null ? 0 :
            Mathf.SmoothStep(0, 1, Progress * 6) * Mathf.SmoothStep(1, 0, (Time.unscaledTime - releaseAt) / .28f);

        public Vector2 HeadOffset
        {
            get
            {
                float settle = Mathf.SmoothStep(0, 1, (Progress - .27f) * 4);
                return Envelope * (Delivery switch
                {
                    "still" => new Vector2(6 * settle, -9 + 7 * settle),
                    "clinging" => new Vector2(3 * settle, 10 - 3 * settle),
                    "fond" => new Vector2(-1, -5),
                    "relieved" => new Vector2(3 * (1 - settle), 2),
                    _ => Vector2.zero
                });
            }
        }

        float Accent(ExpressionPreset key, float turn)
        {
            if (key == ExpressionPreset.happy)
                return Delivery switch
                {
                    "still" => .66f * (1 - turn),
                    "clinging" => .79f - .51f * turn,
                    "fond" => .62f - .3f * turn,
                    _ => .32f * turn
                };
            if (key == ExpressionPreset.angry && Delivery == "still") return .38f * turn;
            if (key == ExpressionPreset.sad && Delivery == "clinging") return .4f * turn;
            if (key == ExpressionPreset.relaxed && Delivery == "relieved") return .52f;
            return 0;
        }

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
            Delivery = null;
            speech = null;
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
            if (Time.unscaledTime > releaseAt + .28f) Delivery = null;
            float strength = Envelope;
            float turn = Mathf.SmoothStep(0, 1, (Progress - .34f) / .19f);
            float hold = Delivery is "still" or "clinging" ? strength : 0;
            mixer = vrm.Runtime.Expression;
            elapsed += Time.deltaTime;
            float t = duration > 0 ? Mathf.SmoothStep(0, 1, elapsed / duration) : 1;
            foreach (var channel in channels.Values)
            {
                var key = channel.Key;
                if (key.IsBlink) channel.Value = key.Preset == ExpressionPreset.blink && blink ? blink.Weight * (1 - hold) : 0;
                else if (key.IsMouth) channel.Value = lips && key.Preset == lips.Vowel ? lips.Weight : 0;
                else
                {
                    channel.Value = Mathf.Lerp(channel.Start, channel.Goal, t);
                    if (strength > 0)
                        channel.Value = Mathf.Lerp(channel.Value, Accent(key.Preset, turn), strength);
                }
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
            Delivery = null;
            speech = null;
            mixer = null;
        }
    }
}
