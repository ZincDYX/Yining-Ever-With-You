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
        float deliveryStart, deliveryLength, releaseAt, coldStart;
        AudioSource speech;
        bool anticipating;
        bool previewing;
        internal bool PreviewRendered { get; private set; }
        Channel previewChannel;
        float previewWeight;
        SkinnedMeshRenderer face;
        int highlight = -1, upperLid = -1, brow = -1;
        public string Delivery { get; private set; }
        float progress;
        public float Progress => Delivery == null || anticipating ? 0 : progress;

        void UpdateProgress()
        {
            if (Delivery == null || anticipating) return;
            if (speech && speech.isPlaying && speech.clip)
            {
                float time = (float)speech.timeSamples / speech.clip.frequency;
                // A streamed clip reserves 60 s. Its real end becomes known
                // only after the last packet, so never seek the face backwards.
                float length = lips ? lips.Duration : 0;
                float next = length > 0 ? time / length : Mathf.Min(.72f, time / deliveryLength);
                progress = Mathf.Max(progress, Mathf.Clamp01(next));
            }
            else if (!speech) progress = Mathf.Max(progress, Mathf.Clamp01((Time.unscaledTime - deliveryStart) / deliveryLength));
        }

        // This beat runs while the voice warms up. No delay or silence is added to the audio.
        public void PrepareStill()
        {
            // A streamed suffix can start inside the previous line's hold.
            // Keep the same gaze throughout the gap instead of flashing warm.
            float now = Time.unscaledTime;
            if (Delivery != "still" || now > releaseAt) coldStart = now;
            Delivery = "still";
            anticipating = true;
            speech = null;
            releaseAt = now + 31;
        }

        public void BeginDelivery(string tone, AudioSource source, int letters)
        {
            if (!anticipating) coldStart = Time.unscaledTime;
            anticipating = false;
            Delivery = tone is "fond" or "clinging" or "still" or "relieved" or
                "gentle" or "bright" or "curious" or "questioning" or "reserved" or "soft" or "serious"
                ? tone : null;
            speech = source;
            progress = 0;
            deliveryLength = Mathf.Clamp(letters * .158f, 1.15f, 4.2f);
            deliveryStart = Time.unscaledTime;
            releaseAt = deliveryStart + (source ? 31 : deliveryLength + AfterBeat);
        }

        float AfterBeat => Delivery switch { "still" => .55f, "clinging" => .36f, _ => 0 };

        public void ReleaseDelivery(bool completed = false)
        {
            if (completed) progress = 1;
            releaseAt = Mathf.Min(releaseAt, Time.unscaledTime + (completed ? AfterBeat : 0));
            speech = null;
        }

        float ColdDrop => Mathf.SmoothStep(0, 1, (Time.unscaledTime - coldStart - .02f) / .18f);
        float Envelope => Delivery == null ? 0 :
            (Delivery == "still" ? ColdDrop : Mathf.SmoothStep(0, 1, Progress * 6)) *
            Mathf.SmoothStep(1, 0, (Time.unscaledTime - releaseAt) / .28f);

        // These VRoid targets are separate from the preset, blink, look-at and vowel
        // targets bound in this character's VRM. Other avatars can use just the presets.
        void FindEyeDetails()
        {
            foreach (var renderer in GetComponentsInChildren<SkinnedMeshRenderer>(true))
            {
                var mesh = renderer.sharedMesh;
                if (!mesh) continue;
                int index = mesh.GetBlendShapeIndex("Fcl_EYE_Highlight_Hide");
                if (index < 0) continue;
                face = renderer;
                highlight = index;
                upperLid = mesh.GetBlendShapeIndex("Fcl_EYE_Angry");
                brow = mesh.GetBlendShapeIndex("Fcl_BRW_Angry");
                break;
            }
        }

        void SetEyeDetails(float cold, float lingering = 0)
        {
            if (!face) return;
            // A lingering smile loses some light in the eyes without the angry brow of a cold delivery.
            face.SetBlendShapeWeight(highlight, 98 * cold + 62 * lingering);
            if (upperLid >= 0) face.SetBlendShapeWeight(upperLid, 32 * cold);
            if (brow >= 0) face.SetBlendShapeWeight(brow, 24 * cold);
        }

        public Vector2 HeadOffset
        {
            get
            {
                float settle = Mathf.SmoothStep(0, 1, (Progress - .27f) * 4);
                float emphasis = lips && speech && Delivery != "still" ? lips.Accent : 0;
                return Envelope * (new Vector2(-1.6f * emphasis, 0) + (Delivery switch
                {
                    "still" => new Vector2(7.5f + 1.5f * settle, -1.5f),
                    "clinging" => new Vector2(3.5f * settle, 6 - 5 * settle),
                    "fond" => new Vector2(-1, -5),
                    "relieved" => new Vector2(3 * (1 - settle), 2),
                    "soft" => new Vector2(1.2f + 2 * settle, -1),
                    "bright" => new Vector2(-2 * (1 - settle), 2),
                    "curious" => new Vector2(-1, 4 * settle),
                    "questioning" => new Vector2(1, -3 * settle),
                    "reserved" => new Vector2(2 * settle, 0),
                    "serious" => new Vector2(1 - settle, 0),
                    "gentle" => new Vector2(0, -1.5f * settle),
                    _ => Vector2.zero
                }));
            }
        }

        float Accent(ExpressionPreset key, float turn, float baseline)
        {
            // Everyday delivery shades the current emotional preset. A quiet
            // response must not replace a distressed expression with a smile.
            if (Delivery == "soft")
                return key == ExpressionPreset.sad ? Mathf.Lerp(baseline, .34f, turn * .55f) : baseline;
            if (Delivery is "gentle" or "bright" or "curious" or "questioning" or "reserved" or "serious")
            {
                if (key != ExpressionPreset.happy) return baseline;
                return Delivery switch
                {
                    "bright" => Mathf.Lerp(baseline, .76f, .54f * (1 - turn)),
                    "curious" => Mathf.Lerp(baseline, .26f, .25f * turn),
                    "gentle" => Mathf.Lerp(baseline, .22f, .3f * turn),
                    _ => baseline * (1 - .75f * turn)
                };
            }
            if (key == ExpressionPreset.happy)
                return Delivery switch
                {
                    "still" => 0,
                    "clinging" => .62f - .28f * turn,
                    "fond" => .62f - .3f * turn,
                    _ => .24f + .39f * turn
                };
            if (key == ExpressionPreset.angry && Delivery == "still") return .21f;
            if (key == ExpressionPreset.sad && Delivery == "clinging") return .09f * turn;
            if (key == ExpressionPreset.relaxed && Delivery == "relieved") return .58f - .24f * turn;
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
            FindEyeDetails();
            foreach (var (preset, clip) in vrm.Vrm.Expression.Clips)
            {
                var key = new ExpressionKey(preset, clip.name);
                if (!key.IsLookAt) channels.TryAdd(key.Name, new Channel { Key = key });
            }
        }

        public bool Supports(string preset) => preset != null && channels.ContainsKey(preset);

        // Keep the last committed goals untouched. Rejection, interruption
        // and successful hand-off all blend from the current rendered values.
        internal bool Preview(ExpressionPlan cue)
        {
            if (cue == null || cue.preset is not ("neutral" or "angry" or "happy" or "sad" or "relaxed" or "surprised")
                || !(cue.weight >= 0 && cue.weight <= 1) ||
                !(cue.transition_seconds >= 0 && cue.transition_seconds <= 3)) return false;
            Channel selected = null;
            if (cue.preset != "neutral" && !channels.TryGetValue(cue.preset, out selected)) return false;
            previewChannel = selected;
            previewWeight = cue.weight;
            previewing = true;
            PreviewRendered = false;
            BeginBlend(Mathf.Clamp(cue.transition_seconds, .18f, .75f));
            return true;
        }

        internal void ReleasePreview()
        {
            if (!previewing) return;
            previewing = false;
            PreviewRendered = false;
            BeginBlend(.35f);
        }

        void BeginBlend(float seconds)
        {
            elapsed = 0;
            duration = seconds;
            foreach (var channel in channels.Values) channel.Start = channel.Value;
        }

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
            anticipating = false;
            SetEyeDetails(0);
            speech = null;
            previewing = false;
            PreviewRendered = false;
            BeginBlend(transitionSeconds > 0 ? Mathf.Max(.38f, transitionSeconds) : 0);
            foreach (var channel in channels.Values)
            {
                channel.Goal = selected == channel ? Mathf.Clamp01(weight) : 0;
            }
            return true;
        }

        void LateUpdate()
        {
            if (!vrm || !vrm.isActiveAndEnabled) return;
            if (Time.unscaledTime > releaseAt + .28f)
            {
                Delivery = null;
                anticipating = false;
            }
            UpdateProgress();
            float strength = Envelope;
            float turn = Mathf.SmoothStep(0, 1, (Progress - .34f) / .19f);
            float hold = Delivery == "still" ? strength : Delivery == "clinging" ? strength * turn : 0;
            SetEyeDetails(Delivery == "still" ? strength : 0, Delivery == "clinging" ? hold : 0);
            mixer = vrm.Runtime.Expression;
            elapsed += Time.deltaTime;
            float t = duration > 0 ? Mathf.SmoothStep(0, 1, elapsed / duration) : 1;
            foreach (var channel in channels.Values)
            {
                var key = channel.Key;
                if (key.IsBlink) channel.Value = key.Preset == ExpressionPreset.blink && blink ? blink.Weight * (1 - hold) : 0;
                else if (key.IsMouth) channel.Value = lips ? lips.WeightFor(key.Preset) : 0;
                else
                {
                    float prior = channel.Value;
                    float goal = previewing ? (channel == previewChannel ? previewWeight : 0) : channel.Goal;
                    channel.Value = Mathf.Lerp(channel.Start, goal, t);
                    if (strength > 0)
                        channel.Value = Mathf.Lerp(channel.Value, Accent(key.Preset, turn, channel.Value), strength);
                    if (duration > 0 && (t < 1 || strength > 0 || Mathf.Abs(channel.Value - prior) > .05f))
                        channel.Value = Mathf.MoveTowards(prior, channel.Value, 3.2f * Time.unscaledDeltaTime);
                }
                mixer.SetWeight(key, channel.Value);
            }
            PreviewRendered = previewing;
        }

        void OnDisable()
        {
            foreach (var channel in channels.Values)
            {
                channel.Start = channel.Value = channel.Goal = 0;
                mixer?.SetWeight(channel.Key, 0);
            }
            Delivery = null;
            anticipating = false;
            SetEyeDetails(0);
            speech = null;
            mixer = null;
            previewing = false;
            PreviewRendered = false;
        }
    }
}
