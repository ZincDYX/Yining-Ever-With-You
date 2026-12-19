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

    public sealed class LocalRecognition : IRecognitionProvider
    {
        private const string Endpoint = "http://127.0.0.1:8766/transcribe";

        private static readonly HttpClient Http = new HttpClient(
            new HttpClientHandler { UseProxy = false, AllowAutoRedirect = false });

        private AudioClip recording;
        private DateTime startedAt;

        public string Label => "本機語音辨識";

        public void Listen()
        {
            CancelListening();

            if (Microphone.devices.Length == 0)
                throw new AgentException("找不到麥克風");

            var permission = Application.HasUserAuthorization(UserAuthorization.Microphone);
            if (!permission)
            {
                Application.RequestUserAuthorization(UserAuthorization.Microphone);
                throw new AgentException("請允許麥克風存取後重試。");
            }
            recording = Microphone.Start(null, false, 25, 16000);
            if (recording == null)
                throw new AgentException("無法開始錄音");

            startedAt = DateTime.UtcNow;
        }

        public async Task<ASRResult> RecognizeAsync(CancellationToken token)
        {
            if (recording == null)
                throw new AgentException("請先錄音");

            AudioClip clip = recording;
            DateTime start = startedAt;
            int frames = Microphone.GetPosition(null);
            Microphone.End(null);
            recording = null;

            byte[] wav;
            try
            {
                if (frames <= 0)
                    throw new AgentException("沒有錄到聲音，請重試");

                wav = EncodeWav(clip, frames);
            }
            finally
            {
                UnityEngine.Object.Destroy(clip);
            }

            using var audio = new ByteArrayContent(wav);
            audio.Headers.Add("X-Yining-ASR", "1");
            audio.Headers.ContentType = new MediaTypeHeaderValue("audio/wav");
            HttpResponseMessage result;
            try
            {
                result = await Http.PostAsync(Endpoint, audio, token);
            }
            catch (HttpRequestException)
            {
                throw new AgentException("無法連接語音辨識服務，你可以先用文字輸入。");
            }

            using var response = result;

            if (!response.IsSuccessStatusCode)
                throw new AgentException("語音辨識失敗，請重試或檢查 8766。");

            string json = await response.Content.ReadAsStringAsync();
            var transcript = JsonUtility.FromJson<TranscriptResponse>(json);
            return new ASRResult
            {
                Text = transcript?.text ?? "",
                Locale = "zh-TW",
                StartUtc = start,
                EndUtc = start.AddSeconds((double)frames / ClipSampleRate(wav))
            };
        }

        public void CancelListening()
        {
            if (recording == null)
                return;

            Microphone.End(null);
            UnityEngine.Object.Destroy(recording);
            recording = null;
        }

        [Serializable]
        private sealed class TranscriptResponse
        {
            public string text;
        }

        private static int ClipSampleRate(byte[] wav) => BitConverter.ToInt32(wav, 24);

        private static byte[] EncodeWav(AudioClip clip, int frames)
        {
            float[] samples = new float[frames * clip.channels];
            if (!clip.GetData(samples, 0))
                throw new AgentException("無法讀取錄音");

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

                sample = Mathf.Clamp(sample / clip.channels, -1f, 1f);
                writer.Write((short)Mathf.RoundToInt(sample * short.MaxValue));
            }

            return stream.ToArray();
        }
    }
}
