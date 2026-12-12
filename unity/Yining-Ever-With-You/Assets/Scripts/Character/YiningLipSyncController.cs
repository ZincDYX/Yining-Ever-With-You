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
            }
            else
            {
                voice.GetOutputData(samples, 0);
                Vowel = ExpressionPreset.aa;
                desired = Mathf.Clamp01(gain * (Rms(samples) - noiseFloor));
            }
            Weight = Mathf.Lerp(Weight, desired, 1 - Mathf.Exp(-smoothing * Time.unscaledDeltaTime));
        }

        void OnDisable() => ClearVisemes();
    }
}
