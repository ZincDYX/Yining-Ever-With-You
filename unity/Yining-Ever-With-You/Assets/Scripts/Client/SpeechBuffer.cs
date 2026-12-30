using System;
using System.Collections.Generic;

namespace Yining
{
    internal sealed class SpeechBuffer
    {
        public const int SampleRate = 24000;

        private readonly object gate = new object();
        private readonly Queue<float> samples = new Queue<float>();
        private int pendingLowByte = -1;
        private int outputSamples;
        private int lastAudioSample;
        private int signalEnd = -1;
        private readonly bool measureSignal;

        public SpeechBuffer() { }
        public SpeechBuffer(bool measureSignal) => this.measureSignal = measureSignal;

        // Probe only. Count complete 10 ms windows at the clip's sample rate,
        // including silence inserted when the network buffer runs dry.
        private int measured;
        private float energy;
        internal int FirstSignalEnd { get { lock (gate) return signalEnd; } }

        private void Measure(float[] data)
        {
            const int window = SampleRate / 100;
            for (int i = 0; i < data.Length; i++)
            {
                energy += data[i] * data[i];
                if (++measured < window) continue;
                if (energy > .005f * .005f * window)
                {
                    signalEnd = outputSamples + i + 1;
                    return;
                }
                energy = 0f;
                measured = 0;
            }
        }

        // Read after the final network frame. Unity may already have pulled
        // ahead of playback, including silence inserted on an underrun.
        public int EndSample
        {
            get { lock (gate) return samples.Count == 0 ? lastAudioSample : outputSamples + samples.Count; }
        }

        public int LastAudioSample
        {
            get
            {
                lock (gate)
                    return lastAudioSample;
            }
        }

        public int BufferedSamples
        {
            get
            {
                lock (gate)
                    return samples.Count;
            }
        }

        public void AddBytes(byte[] bytes, int count)
        {
            lock (gate)
            {
                for (int i = 0; i < count; i++)
                {
                    if (pendingLowByte < 0)
                    {
                        pendingLowByte = bytes[i];
                    }
                    else
                    {
                        short sample = (short)(pendingLowByte | (bytes[i] << 8));
                        samples.Enqueue(sample / 32768f);
                        pendingLowByte = -1;
                    }
                }
            }
        }

        public void ReadSamples(float[] output)
        {
            lock (gate)
            {
                int count = Math.Min(output.Length, samples.Count);
                for (int i = 0; i < count; i++)
                    output[i] = samples.Dequeue();

                if (count > 0)
                    lastAudioSample = outputSamples + count;

                Array.Clear(output, count, output.Length - count);
                if (measureSignal && signalEnd < 0) Measure(output);
                outputSamples += output.Length;
            }
        }
    }
}
