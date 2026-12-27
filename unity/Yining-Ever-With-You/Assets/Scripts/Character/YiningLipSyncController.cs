using System;
using System.Collections.Generic;
using UnityEngine;
using UniVRM10;

namespace Yining
{
    public readonly struct VisemeCue
    {
        public readonly float Seconds;
        public readonly string Vowel;
        public readonly float Weight;

        public VisemeCue(float seconds, string vowel, float weight = 1f)
        {
            Seconds = seconds;
            Vowel = vowel;
            Weight = weight;
        }
    }

    /// <summary>Call after provider-specific phoneme mapping. Unknown vowels represent silence.</summary>
    public interface IVisemeProvider
    {
        bool TryGetCues(string speechId, out IReadOnlyList<VisemeCue> cues);
    }

    /// <summary>Samples a single externally owned AudioSource. Never starts or stops playback.</summary>
    [RequireComponent(typeof(AudioSource)), DisallowMultipleComponent]
    public sealed class YiningLipSyncController : MonoBehaviour
    {
        [SerializeField, Range(1f, 50f)] float gain = 12f;
        [SerializeField, Range(0f, .15f)] float noiseFloor = .005f;
        [SerializeField, Range(1f, 60f)] float smoothing = 15f;

        readonly float[] samples = new float[512];
        readonly float[] spectrum = new float[1024];
        static readonly ExpressionPreset[] Vowels =
            { ExpressionPreset.aa, ExpressionPreset.ih, ExpressionPreset.ou, ExpressionPreset.ee, ExpressionPreset.oh };
        readonly float[] blend = new float[Vowels.Length];
        AudioClip measuredClip;
        int measuredSamples;
        public float Accent { get; private set; }

        internal void SetAudioLength(AudioClip clip, int frames)
        {
            measuredClip = clip;
            measuredSamples = frames;
        }

        internal float Duration => voice && measuredClip && voice.clip == measuredClip
            ? (float)measuredSamples / measuredClip.frequency : 0;

        public float WeightFor(ExpressionPreset preset)
        {
            for (int i = 0; i < blend.Length; i++) if (preset == Vowels[i]) return Weight * blend[i];
            return 0;
        }

        float Band(float low, float high)
        {
            float scale = 2f * spectrum.Length / AudioSettings.outputSampleRate;
            int limit = Mathf.Min(Mathf.CeilToInt(high * scale), spectrum.Length);
            float sum = 0;
            for (int k = Mathf.CeilToInt(low * scale); k < limit; k++) sum += spectrum[k] * spectrum[k];
            return Mathf.Sqrt(sum);
        }

        // Broad spectral envelopes approximate open, spread and rounded shapes.
        // Explicit phoneme cues from a provider always take precedence.
        void ShapeFromVoice(float amplitude)
        {
            // Silence has no formants. Release the last shape with the energy
            // envelope instead of forming a spurious "ou" in every short pause.
            if (amplitude <= .01f) return;
            voice.GetSpectrumData(spectrum, 0, FFTWindow.Hanning);
            float low = Band(190, 520), middle = Band(520, 1050);
            float back = Band(1050, 1750), front = Band(1750, 3400);
            float open = Mathf.SmoothStep(0, 1, Mathf.InverseLerp(.18f, .66f, middle / (low + middle + .00001f)));
            float wide = Mathf.SmoothStep(0, 1, Mathf.InverseLerp(.26f, .71f, front / (front + back + .00001f)));
            float round = Mathf.Clamp01(1 - (back + front) / (.6f * (low + middle) + .00001f));
            float alpha = 1 - Mathf.Exp(-29 * Time.unscaledDeltaTime);
            float peak = 0;
            for (int i = 0; i < blend.Length; i++)
            {
                float target = i switch
                {
                    0 => open * (1 - wide) * (1 - round),
                    1 => (1 - open) * wide,
                    2 => (1 - open) * (1 - wide),
                    3 => open * wide,
                    _ => open * (1 - wide) * round
                };
                blend[i] = Mathf.Lerp(blend[i], target, alpha);
                if (blend[i] > peak) { peak = blend[i]; Vowel = Vowels[i]; }
            }
        }
        AudioSource voice;
        VisemeCue[] timeline;
        AudioClip timelineClip;
        int activeIndex;

        public string SpeechId { get; private set; }
        public ExpressionPreset Vowel { get; private set; }
        public float Weight { get; private set; }

        void Awake() => voice = GetComponent<AudioSource>();

        /// <summary>Bind immediately after Play, before the next LateUpdate. Returns false for invalid cues.</summary>
        public bool BeginVisemes(string speechId, IReadOnlyList<VisemeCue> cues)
        {
            ClearVisemes();
            if (string.IsNullOrEmpty(speechId) || !voice || !voice.clip ||
                cues == null || cues.Count < 1 || cues.Count > 8192) return false;
            var data = new VisemeCue[cues.Count];
            float previous = 0;
            for (int index = 0; index < data.Length; index++)
            {
                var cue = cues[index];
                if (!(cue.Seconds >= previous && cue.Seconds <= voice.clip.length &&
                      cue.Weight >= 0 && cue.Weight <= 1)) return false;
                previous = cue.Seconds;
                data[index] = cue;
            }
            SpeechId = speechId;
            timeline = data;
            timelineClip = voice.clip;
            return true;
        }

        public void ClearVisemes(string speechId = null)
        {
            if (speechId != null && speechId != SpeechId) return;
            timeline = null;
            timelineClip = null;
            SpeechId = null;
            activeIndex = -1;
            Array.Clear(blend, 0, blend.Length);
            Accent = 0;
            Vowel = ExpressionPreset.aa;
            Weight = 0;
        }

        public static float Rms(float[] data)
        {
            if (data == null || data.Length == 0) return 0;
            double energy = 0;
            for (int i = 0; i < data.Length; i++) energy += data[i] * data[i];
            return double.IsNaN(energy) || double.IsInfinity(energy) ? 0 : (float)Math.Sqrt(energy / data.Length);
        }

        void LateUpdate()
        {
            if (!voice || !voice.isPlaying || !voice.clip)
            {
                ClearVisemes();
                return;
            }
            if (timeline != null && timelineClip != voice.clip) ClearVisemes();
            float desired;
            if (timeline != null)
            {
                float seconds = (float)voice.timeSamples / voice.clip.frequency;
                while (activeIndex >= 0 && timeline[activeIndex].Seconds > seconds) activeIndex--;
                while (activeIndex + 1 < timeline.Length && timeline[activeIndex + 1].Seconds <= seconds) activeIndex++;
                var cue = activeIndex < 0 ? default : timeline[activeIndex];
                Vowel = cue.Vowel switch
                {
                    "aa" => ExpressionPreset.aa,
                    "ih" => ExpressionPreset.ih,
                    "ou" => ExpressionPreset.ou,
                    "ee" => ExpressionPreset.ee,
                    "oh" => ExpressionPreset.oh,
                    _ => ExpressionPreset.neutral
                };
                desired = Vowel == ExpressionPreset.neutral ? 0 : cue.Weight;
                // Keep cue timing tied to the actual playback cursor. Cross-fade
                // neighbouring vowels rather than snapping all five VRM weights.
                if (desired > 0)
                {
                    float alpha = 1 - Mathf.Exp(-55 * Time.unscaledDeltaTime);
                    for (int i = 0; i < blend.Length; i++)
                        blend[i] = Mathf.Lerp(blend[i], Vowels[i] == Vowel ? 1 : 0, alpha);
                }
            }
            else
            {
                voice.GetOutputData(samples, 0);
                desired = Mathf.Clamp01(gain * (Rms(samples) - noiseFloor));
                ShapeFromVoice(desired);
            }
            Accent = Mathf.Lerp(Accent, desired, 1 - Mathf.Exp(-10 * Time.unscaledDeltaTime));
            Weight = Mathf.Lerp(Weight, desired, 1 - Mathf.Exp(-2f * smoothing * Time.unscaledDeltaTime));
        }

        void OnDisable() => ClearVisemes();
    }
}
