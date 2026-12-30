using System;
using System.IO;
using System.Net.Http;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using UnityEngine;

namespace Yining
{
    /// <summary>本机神经语音、Windows WAV 或 Azure 代理。流式合成必须收到完整的结束帧。</summary>
    public sealed class LocalSpeech : ISpeechPlaybackProvider
    {
        [Serializable] sealed class Payload
        {
            public string text;
            public string locale;
            public string tone;
            public float rate;
            public float pitch;
        }

        readonly string endpoint;
        readonly string localeOverride;
        public bool SlowCpu { get; } = Array.IndexOf(Environment.GetCommandLineArgs(), "--qing-cpu") >= 0;
        readonly bool qing = Array.IndexOf(Environment.GetCommandLineArgs(), "--qing") >= 0;
        readonly bool probe = Array.IndexOf(Environment.GetCommandLineArgs(), "--yining-probe") >= 0;

        public LocalSpeech(string endpoint = null, string localeOverride = "zh-CN")
        {
            this.endpoint = string.IsNullOrWhiteSpace(endpoint)
                ? (Array.IndexOf(Environment.GetCommandLineArgs(), "--yining-probe") >= 0
                    ? "http://127.0.0.1:18765/v1/speech"
                    : "http://127.0.0.1:8765/v1/speech")
                : endpoint;
            if (!Uri.TryCreate(this.endpoint, UriKind.Absolute, out var address) ||
                address.Scheme != "http" || address.Host != "127.0.0.1" || address.UserInfo.Length != 0)
                throw new ArgumentException("Speech services must run on local loopback.");
            this.localeOverride = localeOverride;
        }

        CancellationTokenSource active;
        AudioSource playing;
        public event Action<SpeechPlaybackEvent> Playback;
        string localLabel = "本機語音";
        public string Label => localeOverride == null ? "語音合成 zh-TW" : localLabel;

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
                    Timeout = TimeSpan.FromSeconds(SlowCpu ? 180 : 18),
                    MaxResponseContentBufferSize = 16 * 1024 * 1024
                };

                var json = JsonUtility.ToJson(new Payload
                {
                    text = request.Text,
                    locale = localeOverride ?? request.Locale,
                    tone = string.IsNullOrEmpty(request.Tone) ? "gentle" : request.Tone,
                    rate = Mathf.Clamp(request.Rate, .5f, 2f),
                    pitch = Mathf.Clamp(request.Pitch, .5f, 2f)
                });
                using var body = new StringContent(json, Encoding.UTF8, "application/json");
                using var message = new HttpRequestMessage(HttpMethod.Post, endpoint)
                {
                    Content = body
                };
                if (streaming || localeOverride != null)
                    message.Headers.Add("X-Yining-Frames", "1");
                var clock = probe ? System.Diagnostics.Stopwatch.StartNew() : null;
                using var response = await http.SendAsync(
                    message, HttpCompletionOption.ResponseHeadersRead, cts.Token);
                long headersMs = clock?.ElapsedMilliseconds ?? 0;
                // A stalled frame or WAV body is outside HttpClient's headers
                // timeout. Close the stream even on Mono reads that ignore cancellation.
                using var abort = cts.Token.Register(response.Dispose);
                response.EnsureSuccessStatusCode();

                if (localeOverride != null)
                {
                    streaming = response.Content.Headers.ContentType?.MediaType == "application/x-yining-pcm";
                    localLabel = "Windows 備用語音";
                    if (response.Headers.TryGetValues("X-Yining-Voice", out var engines))
                        foreach (string engine in engines)
                        {
                            if (engine == "kokoro") localLabel = "Kokoro 本機語音";
                            if (engine == "directed")
                                localLabel = SlowCpu ? "以寧 · 晴 CPU" : qing ? "以寧 · 晴" : "情感語音";
                        }
                }

                SpeechBuffer buffer = null;
                if (streaming)
                {
                    if (response.Content.Headers.ContentType?.MediaType != "application/x-yining-pcm")
                        throw new AgentException("請更新本機語音服務。");
                    buffer = new SpeechBuffer(probe);
                    download = ReceivePcmAsync(response, buffer, cts.Token);

                    // This is 200 ms of waveform, not a 200 ms sleep. If the
                    // first packet already has enough samples, play immediately.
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

                long readyMs = clock?.ElapsedMilliseconds ?? 0;
                playing = voice;
                voice.clip = clip;
                voice.loop = false;
                // Timing and pitch are already in the waveform. Gain belongs to the player.
                voice.pitch = 1f;
                voice.volume = Mathf.Clamp01(request.Volume);
                voice.Play();

                if (!voice.isPlaying)
                    throw new AgentException("無法播放語音");
                if (clock != null)
                    Debug.Log($"COURSE_AUDIO turn={request.TurnId} streaming={streaming} headersMs={headersMs} " +
                              $"bufferMs={readyMs - headersMs} playMs={clock.ElapsedMilliseconds - readyMs}");

                var lips = voice.GetComponent<YiningLipSyncController>();
                if (lips) lips.SetAudioLength(clip, buffer == null ? clip.samples : 0);
                Playback?.Invoke(new SpeechPlaybackEvent(request, "started", 0));

                bool measure = probe && buffer != null;
                while (voice && voice.isPlaying)
                {
                    cts.Token.ThrowIfCancellationRequested();
                    seconds = (float)voice.timeSamples / clip.frequency;
                    // Read-ahead is not playback. Only report a signal after
                    // the clip clock has crossed the measured PCM window.
                    int signalEnd = measure ? buffer.FirstSignalEnd : -1;
                    if (signalEnd > 0 && voice.timeSamples >= signalEnd)
                    {
                        measure = false;
                        long stamp = (long)(Time.realtimeSinceStartupAsDouble * 1000);
                        Debug.Log($"COURSE_PCM turn={request.TurnId} timeMs={stamp} sample={signalEnd}");
                    }

                    if (download != null && download.IsCompleted)
                    {
                        await download;
                        if (lips) lips.SetAudioLength(clip, buffer.EndSample);
                        if (buffer.BufferedSamples == 0 &&
                            voice.timeSamples >= buffer.LastAudioSample)
                            break;
                    }

                    await Task.Yield();
                }

                cts.Token.ThrowIfCancellationRequested();
                if (download != null)
                {
                    if (!download.IsCompleted || buffer.BufferedSamples != 0)
                        throw new InvalidDataException("Playback stopped early");
                    await download;
                }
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
            int total = 0;
            while (true)
            {
                await ReadExact(stream, bytes, 4, token).ConfigureAwait(false);
                int count = BitConverter.ToInt32(bytes, 0);
                if (count == 0)
                {
                    if (total == 0 || total % 2 != 0) throw new InvalidDataException("Incomplete PCM");
                    return;
                }
                total += count;
                if (count < 0 || count > bytes.Length || total > SpeechBuffer.SampleRate * 60 * 2)
                    throw new InvalidDataException("Invalid PCM frame");
                await ReadExact(stream, bytes, count, token).ConfigureAwait(false);
                buffer.AddBytes(bytes, count);
            }
        }

        static async Task ReadExact(Stream stream, byte[] bytes, int size, CancellationToken token)
        {
            int offset = 0;
            while (offset < size)
            {
                int read = await stream.ReadAsync(bytes, offset, size - offset, token).ConfigureAwait(false);
                if (read == 0) throw new EndOfStreamException("Missing end-of-speech frame");
                offset += read;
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
            var clip = AudioClip.Create("Yining local speech", samples.Length / channels, channels, rate, false);
            if (!clip.SetData(samples, 0))
            {
                UnityEngine.Object.Destroy(clip);
                throw new InvalidDataException("PCM upload failed");
            }
            return clip;
        }
    }
}
