using System;
using System.Threading;
using System.Threading.Tasks;
using UnityEngine;

namespace Yining
{
    public enum DialogueState { Idle, Listening, Recognizing, Review, Thinking, Speaking, Acting, Recovery }

    public sealed class ASRResult
    {
        public string Text, Locale;
        public float? Confidence;
        public DateTime StartUtc, EndUtc;
    }

    public sealed class SpeechRequest
    {
        public string Text, Locale, VoiceProfile, Tone, SpeechId, TurnId;
        public float Rate = 1, Pitch = 1, Volume = 1;
    }

    public readonly struct SpeechPlaybackEvent
    {
        public readonly string SpeechId, TurnId, Status, Viseme;
        public readonly float Seconds;
        public SpeechPlaybackEvent(SpeechRequest request, string status, float seconds, string viseme = "")
        {
            SpeechId = request.SpeechId;
            TurnId = request.TurnId;
            Status = status;
            Seconds = seconds;
            Viseme = viseme;
        }
    }

    public interface IRecognitionProvider
    {
        string Label { get; }
        void Listen();
        Task<ASRResult> RecognizeAsync(CancellationToken token);
        void CancelListening();
    }

    public interface IRecognitionPreview
    {
        void Poll();
        string Interim { get; }
    }

    public interface ISpeechPlaybackProvider
    {
        string Label { get; }
        bool Supports(string locale, string voiceProfile);
        event Action<SpeechPlaybackEvent> Playback;
        Task PlayAsync(SpeechRequest request, AudioSource voice, CancellationToken token);
        void Stop();
    }

    /// <summary>无麦克风、无网络。固定转录和程序合成短音用于验证 PTT、振幅口型与中断。</summary>
    public sealed class MockSpeech : ISpeechPlaybackProvider, IRecognitionProvider
    {
        const int Frequency = 24000;
        public string Label => "模擬語音";
        public string Fixture { get; set; } = "我喜歡烏龍茶";
        public event Action<SpeechPlaybackEvent> Playback;
        DateTime started;
        AudioSource playing;

        public bool Supports(string locale, string voiceProfile) => false;
        public void Listen() => started = DateTime.UtcNow;
        public void CancelListening() => started = default;

        public async Task<ASRResult> RecognizeAsync(CancellationToken token)
        {
            if (started == default) throw new AgentException("請重試錄音");
            await Task.Delay(180, token);
            return new ASRResult { Text = Fixture, StartUtc = started, EndUtc = DateTime.UtcNow, Locale = "zh-TW" };
        }

        static AudioClip CreateTone(float seconds)
        {
            var data = new float[Mathf.CeilToInt(Frequency * seconds)];
            for (int i = 0; i < data.Length; i++)
            {
                float t = (float)i / Frequency;
                float envelope = Mathf.Sin(Mathf.PI * t * 3f);
                float fade = Mathf.Clamp01((seconds - t) * 12f);
                data[i] = .09f * envelope * envelope * fade * Mathf.Sin(2 * Mathf.PI * 330 * t);
            }
            var clip = AudioClip.Create("MockSpeech", data.Length, 1, Frequency, false);
            clip.SetData(data, 0);
            return clip;
        }

        public async Task PlayAsync(SpeechRequest request, AudioSource voice, CancellationToken token)
        {
            token.ThrowIfCancellationRequested();
            if (!voice || playing || voice.isPlaying) throw new AgentException("音源不可用");
            var clip = CreateTone(Mathf.Clamp(.08f * request.Text.Length, .65f, 1.6f));
            playing = voice;
            var previous = voice.clip;
            float seconds = 0;
            string final = "error";
            try
            {
                voice.clip = clip;
                voice.Play();
                Playback?.Invoke(new SpeechPlaybackEvent(request, "started", seconds));
                double timeout = Time.realtimeSinceStartupAsDouble + clip.length + 2;
                while (voice && voice.isPlaying)
                {
                    token.ThrowIfCancellationRequested();
                    if (Time.realtimeSinceStartupAsDouble > timeout)
                        throw new AgentException("播放逾時");
                    seconds = (float)voice.timeSamples / clip.frequency;
                    await Task.Yield();
                }
                token.ThrowIfCancellationRequested();
                final = "ended";
            }
            finally
            {
                if (voice && voice.clip == clip)
                {
                    voice.Stop();
                    voice.clip = previous;
                }
                playing = null;
                UnityEngine.Object.Destroy(clip);
                Playback?.Invoke(new SpeechPlaybackEvent(request,
                    token.IsCancellationRequested ? "cancelled" : final, seconds));
            }
        }

        public void Stop()
        {
            if (playing) playing.Stop();
        }
    }
}
