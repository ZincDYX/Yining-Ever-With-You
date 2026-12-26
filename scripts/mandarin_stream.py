"""Local Mandarin recognition for cumulative push-to-talk WAV requests."""
from pathlib import Path
import time
import wave


MODEL = "sherpa-onnx-streaming-zipformer-zh-int8-2025-06-30"
DIRECTORY = Path(__file__).resolve().parents[1] / "runtime" / MODEL
FILES = ("tokens.txt", "encoder.int8.onnx", "decoder.onnx", "joiner.int8.onnx")
RATE = 16000


def installed():
    return all((DIRECTORY / name).is_file() for name in FILES)


def load():
    from sherpa_onnx import OnlineRecognizer
    return MandarinStream(OnlineRecognizer.from_transducer(
        tokens=str(DIRECTORY / FILES[0]), encoder=str(DIRECTORY / FILES[1]),
        decoder=str(DIRECTORY / FILES[2]), joiner=str(DIRECTORY / FILES[3]),
        num_threads=2, provider="cpu", sample_rate=RATE,
        decoding_method="modified_beam_search", max_active_paths=6))


class MandarinStream:
    """One active utterance, serialized by the HTTP handler's decoder lock.

    Keep only the decoder state and frame offset. The full cumulative prefix
    lets us recover from a dropped request, a restart or a legacy player.
    """
    def __init__(self, recognizer):
        self.recognizer = recognizer
        self._active = None

    def expire(self):
        if self._active and self._active[-1] < time.monotonic():
            self._active = None

    def transcribe(self, audio, utterance, partial):
        import numpy as np

        with wave.open(audio, "rb") as wav:
            rate, frames = wav.getframerate(), wav.getnframes()
            if (wav.getsampwidth() != 2 or wav.getnchannels() != 1 or
                    not 8000 <= rate <= 48000 or not 0 < frames <= 25 * rate):
                raise ValueError("Expected mono PCM16 up to 25 seconds")
            self.expire()
            active, self._active = self._active, None
            if active and active[0] == utterance and active[1] == rate and active[2] <= frames:
                offset, stream = active[2], active[3]
            else:
                offset, stream = 0, self.recognizer.create_stream()
                # Provide left context when speech starts right at button-down.
                stream.accept_waveform(rate, np.zeros(rate // 5, dtype=np.float32))
            wav.setpos(offset)
            new = np.frombuffer(wav.readframes(frames - offset), dtype="<i2")
            if new.size != frames - offset:
                raise ValueError("Truncated recording")
            if new.size:
                stream.accept_waveform(rate, new.astype(np.float32) / 32768)
        if not partial:
            # Flush the right context, even when key-up added no more samples.
            stream.accept_waveform(rate, np.zeros(rate // 2, dtype=np.float32))
            stream.input_finished()
        while self.recognizer.is_ready(stream):
            self.recognizer.decode_stream(stream)
        result = self.recognizer.get_result(stream).strip()
        if partial and utterance:
            self._active = (utterance, rate, frames, stream, time.monotonic() + 25)
        return result
