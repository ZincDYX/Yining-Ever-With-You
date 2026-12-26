"""Local Mandarin recognition for cumulative push-to-talk WAV requests."""
from pathlib import Path
import time
from typing import NamedTuple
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


class _Preview(NamedTuple):
    utterance: str
    rate: int
    frames: int
    stream: object
    envelope: object
    expires: float


def _envelope(pcm, rate):
    # Unity normalizes each prefix separately. Track 10 ms peaks, not samples,
    # so a gain change does not force us to decode the entire phrase again.
    import numpy as np
    return np.maximum.reduceat(np.abs(pcm.astype(np.float32)), np.arange(0, pcm.size, rate // 100))


def _same_prefix(previous, current):
    # PCM16 rounding can change the peaks by one unit after gain adjustment.
    # Compare on the quieter scale to avoid amplifying that error.
    high, low = (previous, current) if previous.max() >= current.max() else (current, previous)
    if low.max() == 0:
        return high.max() == 0
    return abs(high * (low.max() / high.max()) - low).max() <= 2


class MandarinStream:
    """One active utterance, serialized by the HTTP handler's decoder lock.

    The full cumulative prefix lets us recover from a dropped request,
    a changed recording, a restart or a legacy player.
    """
    def __init__(self, recognizer):
        self.recognizer = recognizer
        self._active = None

    def expire(self):
        if self._active and self._active.expires < time.monotonic():
            self._active = None

    def transcribe(self, audio, utterance, partial):
        import numpy as np

        with wave.open(audio, "rb") as wav:
            rate, frames = wav.getframerate(), wav.getnframes()
            if (wav.getsampwidth() != 2 or wav.getnchannels() != 1 or
                    not 8000 <= rate <= 48000 or not 0 < frames <= 25 * rate):
                raise ValueError("Expected mono PCM16 up to 25 seconds")
            pcm = np.frombuffer(wav.readframes(frames), dtype="<i2")
            if pcm.size != frames:
                raise ValueError("Truncated recording")
            self.expire()
            active, self._active = self._active, None
            if (active and active.utterance == utterance and active.rate == rate and active.frames <= frames
                    and _same_prefix(active.envelope, _envelope(pcm[:active.frames], rate))):
                offset, stream = active.frames, active.stream
            else:
                offset, stream = 0, self.recognizer.create_stream()
                # Provide left context when speech starts right at button-down.
                stream.accept_waveform(rate, np.zeros(rate // 5, dtype=np.float32))
            new = pcm[offset:]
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
            self._active = _Preview(utterance, rate, frames, stream, _envelope(pcm, rate), time.monotonic() + 25)
        return result
