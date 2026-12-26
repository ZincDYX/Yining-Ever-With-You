using System;
using System.IO;
using System.Net.Http;
using System.Net.Http.Headers;
using System.Threading;
using System.Threading.Tasks;
using UnityEngine;

namespace Yining
{
    internal sealed class DisabledRecognition : IRecognitionProvider
    {
        public string Label => "文字輸入";
        public void Listen() => throw new AgentException("未啟用麥克風，請用文字輸入。");
        public void CancelListening() { }
        public Task<ASRResult> RecognizeAsync(CancellationToken token) =>
            Task.FromException<ASRResult>(new AgentException("未啟用麥克風"));
    }

    public sealed class LocalRecognition : IRecognitionProvider, IRecognitionPreview
    {
        private const string Endpoint = "http://127.0.0.1:8766/transcribe";
        private static readonly HttpClient Http = new HttpClient(
            new HttpClientHandler { UseProxy = false, AllowAutoRedirect = false });
        private AudioClip recording;
        private string device;
        private DateTime startedAt;
        private string utterance;
        private CancellationTokenSource preview;
        private int nextFrame, captured;
        private string chosen;
        private float[] samples;
        public float Level { get; private set; }
        public string Device => string.IsNullOrEmpty(device) ? "系統預設" : device;

        public string CycleDevice()
        {
            var devices = Microphone.devices;
            if (devices.Length == 0) return "找不到麥克風";
            int next = Array.IndexOf(devices, chosen ?? device) + 1;
            chosen = next < devices.Length ? devices[next] : "";
            return "麥克風 · " + (chosen.Length == 0 ? "系統預設" : chosen);
        }
        private bool decoding;
        private bool microphone;

        public string Label => "本機語音辨識";
        public string Interim { get; private set; } = "";

        public void Listen()
        {
            CancelListening();
            var devices = Microphone.devices;
            if (devices.Length == 0) throw new AgentException("找不到麥克風");
            if (!Application.HasUserAuthorization(UserAuthorization.Microphone))
            {
                Application.RequestUserAuthorization(UserAuthorization.Microphone);
                throw new AgentException("請允許麥克風存取後重試。");
            }
            device = null;
            string selection = Environment.GetEnvironmentVariable("WH_MIC");
            if (chosen != null) device = Array.IndexOf(devices, chosen) >= 0 ? chosen : null;
            else if (!string.IsNullOrWhiteSpace(selection))
            {
                if (!int.TryParse(selection, out int index) || index < 0 || index >= devices.Length)
                    throw new AgentException("麥克風編號無效，請檢查 WH_MIC");
                device = devices[index];
            }
            Begin(Microphone.Start(device, false, 25, 16000), true);
        }

        internal void Begin(AudioClip clip, bool live)
        {
            if (!clip) throw new AgentException("無法開始錄音");
            recording = clip;
            microphone = live;
            startedAt = DateTime.UtcNow;
            utterance = Guid.NewGuid().ToString("N");
            preview = new CancellationTokenSource();
            Interim = "";
            decoding = false;
            captured = 0;
            Level = 0;
            samples = new float[Mathf.Max(1, clip.frequency / 20) * clip.channels];
            nextFrame = Mathf.CeilToInt(clip.frequency * .40f);
        }

        public void Poll()
        {
            if (!recording || !microphone) return;
            int position = Microphone.GetPosition(device);
            if (position <= captured) return;
            captured = position;
            int offset = position - samples.Length / recording.channels;
            if (offset >= 0 && recording.GetData(samples, offset))
            {
                float peak = 0;
                foreach (float sample in samples) peak = Mathf.Max(peak, Mathf.Abs(sample));
                Level = Mathf.Max(peak, Level * .86f);
            }
            Poll(position);
        }

        // Decode growing prefixes. Never enqueue a backlog or submit a partial to the Agent.
        internal void Poll(int frames)
        {
            if (!recording || preview == null || decoding || frames < nextFrame) return;
            nextFrame = frames + Mathf.CeilToInt(recording.frequency * .35f);
            decoding = true;
            _ = Preview(frames, preview.Token);
        }

        private async Task Preview(int frames, CancellationToken token)
        {
            try
            {
                var wav = EncodeWav(recording, frames);
                using var deadline = CancellationTokenSource.CreateLinkedTokenSource(token);
                deadline.CancelAfter(TimeSpan.FromSeconds(5));
                string text = await Decode(wav, utterance, true, deadline.Token);
                if (!token.IsCancellationRequested && text.Length > 0) Interim = text;
            }
            catch (Exception e) when (e is OperationCanceledException || e is AgentException ||
                                      e is HttpRequestException || e is ArgumentException)
            {
                // Silent prefixes and interrupted previews do not fail the final pass.
            }
            finally
            {
                if (!token.IsCancellationRequested) decoding = false;
            }
        }

        private void StopPreview()
        {
            preview?.Cancel();
            preview?.Dispose();
            preview = null;
            decoding = false;
        }

        public async Task<ASRResult> RecognizeAsync(CancellationToken token)
        {
            if (!recording) throw new AgentException("請先錄音");
            StopPreview();
            var clip = recording;
            recording = null;
            var start = startedAt;
            int rate = clip.frequency;
            int frames = microphone ? Mathf.Max(captured, Microphone.GetPosition(device)) : clip.samples;
            Debug.Log($"YINING_ASR final frames={frames} rate={rate}");
            byte[] wav;
            try
            {
                if (frames <= 0) throw new AgentException("沒有錄到聲音，請重試");
                wav = EncodeWav(clip, frames);
            }
            finally
            {
                if (microphone) Microphone.End(device);
                UnityEngine.Object.Destroy(clip);
            }

            string text;
            try
            {
                text = await Decode(wav, utterance, false, token);
            }
            catch (HttpRequestException)
            {
                throw new AgentException("無法連接本機語音辨識，請稍後重試。");
            }
            if (text.Length == 0) text = Interim; // Review only. Never submit a partial automatically.
            if (text.Length == 0)
                throw new AgentException("沒聽清楚 · 按 F4 切換麥克風");
            return new ASRResult
            {
                Text = text, Locale = "zh-TW", StartUtc = start,
                EndUtc = start.AddSeconds((double)frames / rate)
            };
        }

        private static async Task<string> Decode(byte[] wav, string utterance, bool partial, CancellationToken token)
        {
            using var message = new HttpRequestMessage(HttpMethod.Post, Endpoint);
            message.Headers.Add("X-Yining-ASR", "1");
            // Each request still carries the full recording so a lost preview is recoverable.
            message.Headers.Add("X-Yining-Utterance", utterance);
            if (partial) message.Headers.Add("X-Yining-Partial", "1");
            message.Headers.ExpectContinue = false;
            message.Content = new ByteArrayContent(wav);
            message.Content.Headers.ContentType = new MediaTypeHeaderValue("audio/wav");
            var timer = System.Diagnostics.Stopwatch.StartNew();
            using var response = await Http.SendAsync(message, token);
            if (!response.IsSuccessStatusCode)
            {
                Debug.LogWarning($"YINING_ASR status={(int)response.StatusCode} partial={partial}");
                throw new AgentException("辨識服務沒能處理錄音，請重錄或改用文字。");
            }
            string json = await response.Content.ReadAsStringAsync();
            var result = JsonUtility.FromJson<TranscriptResponse>(json);
            string text = result?.text?.Trim() ?? "";
            Debug.Log($"YINING_ASR partial={partial} ms={timer.ElapsedMilliseconds} chars={text.Length}");
            return text;
        }

        public void CancelListening()
        {
            StopPreview();
            Interim = "";
            if (!recording) return;
            if (microphone) Microphone.End(device);
            UnityEngine.Object.Destroy(recording);
            recording = null;
        }

        [Serializable]
        private sealed class TranscriptResponse
        {
            public string text;
        }

        private static byte[] EncodeWav(AudioClip clip, int frames)
        {
            float[] samples = new float[frames * clip.channels];
            if (!clip.GetData(samples, 0))
                throw new AgentException("無法讀取錄音");

            float peak = 0f;
            double sum = 0;
            for (int frame = 0; frame < frames; frame++)
            {
                float mono = 0f;
                for (int c = 0; c < clip.channels; c++) mono += samples[frame * clip.channels + c];
                mono /= clip.channels;
                peak = Mathf.Max(peak, Mathf.Abs(mono));
                sum += mono * mono;
            }
            float rms = Mathf.Sqrt((float)(sum / frames));
            float gain = peak > .005f && rms > .0008f ? Mathf.Clamp(.62f / peak, 1f, 16f) : 1f;
            if (frames < clip.frequency * .25f) throw new AgentException("錄音太短，請按住 V 說完整句子再鬆開");
            if (peak < .0001f) throw new AgentException("麥克風沒有訊號 · 按 F4 切換裝置");
            int dataBytes = frames * sizeof(short);
            using var stream = new MemoryStream(44 + dataBytes);
            using var writer = new BinaryWriter(stream);

            writer.Write(new[] { 'R', 'I', 'F', 'F' });
            writer.Write(36 + dataBytes);
            writer.Write(new[] { 'W', 'A', 'V', 'E', 'f', 'm', 't', ' ' });
            writer.Write(16);
            writer.Write((short)1); // PCM
            writer.Write((short)1); // Mono
            writer.Write(clip.frequency);
            writer.Write(clip.frequency * sizeof(short));
            writer.Write((short)sizeof(short));
            writer.Write((short)16);
            writer.Write(new[] { 'd', 'a', 't', 'a' });
            writer.Write(dataBytes);

            for (int frame = 0; frame < frames; frame++)
            {
                float sample = 0;
                for (int channel = 0; channel < clip.channels; channel++)
                    sample += samples[frame * clip.channels + channel];

                sample = Mathf.Clamp(sample * gain / clip.channels, -1f, 1f);
                writer.Write((short)Mathf.RoundToInt(sample * short.MaxValue));
            }

            return stream.ToArray();
        }
    }
}
