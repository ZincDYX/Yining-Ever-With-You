using System;
using System.IO;
using System.Net.Http;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using UnityEngine;

namespace Yining
{
    /// <summary>显式启用 Windows 本地 zh-CN 語音。台词仍使用 zh-TW 文字，发声为大陆普通话。</summary>
    public sealed class LocalSpeech : ISpeechPlaybackProvider
    {
        [Serializable] sealed class Payload
        {
            public string text;
            public string locale;
        }

        readonly string endpoint;
        readonly string localeOverride;

        public LocalSpeech(string endpoint = null, string localeOverride = "zh-CN")
        {
            this.endpoint = string.IsNullOrWhiteSpace(endpoint)
                ? (Array.IndexOf(Environment.GetCommandLineArgs(), "--yining-probe") >= 0
                    ? "http://127.0.0.1:18765/v1/speech"
                    : "http://127.0.0.1:8765/v1/speech")
                : endpoint;
            this.localeOverride = localeOverride;
        }

        CancellationTokenSource active;
        AudioSource playing;
        public event Action<SpeechPlaybackEvent> Playback;
        public string Label => "zh-CN fallback";

        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.AfterSceneLoad)]
        static void Install()
        {
            if (Array.IndexOf(Environment.GetCommandLineArgs(), "--local-voice") < 0) return;
            var client = UnityEngine.Object.FindAnyObjectByType<YiningClient>();
            if (client && !client.Busy) client.BindSpeech(new MockSpeech(), new LocalSpeech());
        }

        //接受繁体中文输入，始终向后端明确请求 zh-CN，不请求假冒的台湾声线。
        public bool Supports(string locale, string profile) => profile == "default" &&
            (locale == "zh-TW" || locale == "zh-CN");

        public async Task PlayAsync(SpeechRequest request, AudioSource voice, CancellationToken token)
        {
            token.ThrowIfCancellationRequested();
            if (!voice || voice.isPlaying || active != null || !Supports(request.Locale, request.VoiceProfile))
                throw new AgentException("本機語音不可用");

            using var cts = CancellationTokenSource.CreateLinkedTokenSource(token);
            active = cts;

            AudioClip clip = null;
            Task download = null;
            var oldClip = voice.clip;
            float oldPitch = voice.pitch;
            float oldVolume = voice.volume;
            bool oldLoop = voice.loop;
            string status = "error";
            float seconds = 0f;

            try
            {
                bool streaming = endpoint.EndsWith("/synthesize-stream", StringComparison.Ordinal);

                using var http = new HttpClient(
                    new HttpClientHandler { AllowAutoRedirect = false, UseProxy = false })
                {
                    Timeout = TimeSpan.FromSeconds(18),
                    MaxResponseContentBufferSize = 16 * 1024 * 1024
                };

                var json = JsonUtility.ToJson(new Payload
                {
                    text = request.Text,
                    locale = localeOverride ?? request.Locale
                });
                using var body = new StringContent(json, Encoding.UTF8, "application/json");
                using var message = new HttpRequestMessage(HttpMethod.Post, endpoint)
                {
                    Content = body
                };
                using var response = await http.SendAsync(
                    message, HttpCompletionOption.ResponseHeadersRead, cts.Token);
                response.EnsureSuccessStatusCode();

                SpeechBuffer buffer = null;
                if (streaming)
                {
                    buffer = new SpeechBuffer();
                    download = ReceivePcmAsync(response, buffer, cts.Token);

                    // Buffer about 200 ms before starting playback.
                    while (buffer.BufferedSamples < SpeechBuffer.SampleRate / 5 &&
                           !download.IsCompleted)
                    {
                        cts.Token.ThrowIfCancellationRequested();
                        await Task.Yield();
                    }

                    if (download.IsCompleted)
                        await download;

                    if (buffer.BufferedSamples == 0)
                        throw new AgentException("沒有收到語音");

                    clip = AudioClip.Create(
                        "Yining streamed speech", SpeechBuffer.SampleRate * 60,
                        1, SpeechBuffer.SampleRate, true, buffer.ReadSamples);
                }
                else
                {
                    clip = DecodePcm(await response.Content.ReadAsByteArrayAsync());
                }

                cts.Token.ThrowIfCancellationRequested();
                if (!voice || voice.isPlaying)
                    throw new AgentException("音源忙碌");

                playing = voice;
                voice.clip = clip;
                voice.loop = false;
                voice.pitch = Mathf.Clamp(request.Rate, .5f, 2f);
                voice.volume = Mathf.Clamp01(request.Volume);
                voice.Play();

                if (!voice.isPlaying)
                    throw new AgentException("無法播放語音");

                Playback?.Invoke(new SpeechPlaybackEvent(request, "started", 0));

                while (voice && voice.isPlaying)
                {
                    cts.Token.ThrowIfCancellationRequested();
                    seconds = (float)voice.timeSamples / clip.frequency;

                    if (download != null && download.IsCompleted)
                    {
                        await download;
                        if (buffer.BufferedSamples == 0 &&
                            voice.timeSamples >= buffer.LastAudioSample)
                            break;
                    }

                    await Task.Yield();
                }

                cts.Token.ThrowIfCancellationRequested();
                status = "ended";
            }
            finally
            {
                bool cancelled = cts.IsCancellationRequested;
                cts.Cancel();

                if (voice && clip && voice.clip == clip)
                {
                    voice.Stop();
                    voice.clip = oldClip;
                    voice.pitch = oldPitch;
                    voice.volume = oldVolume;
                    voice.loop = oldLoop;
                }

                if (clip)
                    UnityEngine.Object.Destroy(clip);

                playing = null;
                active = null;

                if (download != null)
                {
                    try { await download; }
                    catch (Exception) { /* Playback already handles failure or cancellation. */ }
                }

                Playback?.Invoke(new SpeechPlaybackEvent(
                    request, cancelled ? "cancelled" : status, seconds));
            }
        }

        private static async Task ReceivePcmAsync(
            HttpResponseMessage response, SpeechBuffer buffer, CancellationToken token)
        {
            using var stream = await response.Content.ReadAsStreamAsync().ConfigureAwait(false);
            var bytes = new byte[4096];

            while (true)
            {
                int count = await stream.ReadAsync(bytes, 0, bytes.Length, token)
                    .ConfigureAwait(false);
                if (count == 0)
                    return;

                buffer.AddBytes(bytes, count);
            }
        }

        public void Stop()
        {
            active?.Cancel();
            if (playing) playing.Stop();
        }

        //RIFF 可以在 fmt 与 data 之间带元数据块，不固定假设 44 字节头部。
        public static AudioClip DecodePcm(byte[] bytes)
        {
            if (bytes == null || bytes.Length < 44 || bytes.Length > 16 * 1024 * 1024)
                throw new InvalidDataException("Invalid WAV size");
            using var stream = new MemoryStream(bytes, false);
            using var reader = new BinaryReader(stream);
            if (reader.ReadUInt32() != 0x46464952 || reader.ReadUInt32() > bytes.Length - 8 ||
                reader.ReadUInt32() != 0x45564157) throw new InvalidDataException("Invalid RIFF");
            int channels = 0, rate = 0, offset = 0, size = 0;
            while (stream.Position + 8 <= stream.Length)
            {
                uint id = reader.ReadUInt32();
                int length = reader.ReadInt32();
                long end = stream.Position + length;
                if (length < 0 || end > stream.Length) throw new InvalidDataException("Invalid WAV chunk");
                if (id == 0x20746D66)
                {
                    if (length < 16 || reader.ReadUInt16() != 1) throw new InvalidDataException("PCM required");
                    channels = reader.ReadUInt16();
                    rate = reader.ReadInt32();
                    reader.ReadInt32();
                    int align = reader.ReadUInt16();
                    if (reader.ReadUInt16() != 16 || channels < 1 || channels > 2 || align != 2 * channels ||
                        rate < 8000 || rate > 96000) throw new InvalidDataException("PCM16 required");
                }
                else if (id == 0x61746164) { offset = (int)stream.Position; size = length; }
                stream.Position = end + (length & 1);
            }
            if (channels == 0 || size == 0 || size % (2 * channels) != 0)
                throw new InvalidDataException("WAV missing PCM");
            var samples = new float[size / 2];
            for (int i = 0; i < samples.Length; i++)
                samples[i] = BitConverter.ToInt16(bytes, offset + i * 2) / 32768f;
            var clip = AudioClip.Create("Windows local speech", samples.Length / channels, channels, rate, false);
            if (!clip.SetData(samples, 0))
            {
                UnityEngine.Object.Destroy(clip);
                throw new InvalidDataException("PCM upload failed");
            }
            return clip;
        }
    }
}
