import io
import json
import re
import sys
import wave
from array import array
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock
from pathlib import Path


class RecognitionServer(ThreadingHTTPServer):
    streaming = None

    def service_actions(self):
        super().service_actions()
        if self.streaming and SpeechHandler.decoder.acquire(blocking=False):
            try:
                self.streaming.expire()
            finally:
                SpeechHandler.decoder.release()


class SpeechHandler(BaseHTTPRequestHandler):
    decoder = Lock()

    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path != "/health":
            return self.send_error(404)
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        try:
            model = "zipformer-zh" if getattr(self.server, "streaming", None) else "base"
            self.wfile.write(json.dumps(dict(service="yining-asr", version=1, model=model)).encode())
        except ConnectionError:
            return

    def do_POST(self):
        self.connection.settimeout(12)
        size = self.headers.get("Content-Length", "")
        if len(size) > 7 or not size.isdecimal() or not 0 < int(size) <= 5_000_000:
            return self.send_error(400, "Expected an audio clip up to 5 MB")
        # Drain bounded bodies before rejecting. Windows can otherwise reset
        # the connection before a caller receives its 403.
        body = self.rfile.read(int(size))
        if self.headers.get("Origin") or self.headers.get("X-Yining-ASR") != "1":
            return self.send_error(403)
        if self.path != "/transcribe":
            return self.send_error(404)
        if len(body) != int(size) or self.headers.get_content_type() != "audio/wav":
            return self.send_error(400, "Invalid audio")
        audio = io.BytesIO(body)
        partial = self.headers.get("X-Yining-Partial") == "1"
        utterance = self.headers.get("X-Yining-Utterance", "")
        if utterance and not re.fullmatch("[0-9a-fA-F]{32}", utterance):
            return self.send_error(400, "Invalid utterance id")
        try:
            # Never queue stale intermediate decodes behind an in-flight clip.
            # One decoder bounds CPU usage, including when a preview client disconnects.
            text = ""
            if self.decoder.acquire(blocking=not partial):
                try:
                    streaming = getattr(self.server, "streaming", None)
                    if streaming:
                        text = streaming.transcribe(audio, utterance, partial)
                    else:
                        text = recognize(self.server.model, audio, partial=partial)
                finally:
                    self.decoder.release()
        except Exception as error:
            self.log_error("Transcription failed: %s", error)
            self.send_error(422, "Could not transcribe audio")
            return

        body = json.dumps({"text": text}, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except ConnectionError:
            # Releasing push-to-talk cancels any outstanding preview.
            return


def recognize(model, audio, *, partial=False):
    # A push-to-talk clip is a single independent utterance. Avoid multiple
    # temperature retries when the microphone picks up silence or background noise.
    # A clipped word at the end of a growing prefix can make Whisper repeat
    # the same phrase until the model's absolute token limit.
    duration = 0.
    if isinstance(audio, io.BytesIO) and audio.getbuffer()[:4] == b"RIFF":
        with wave.open(audio, "rb") as wav:
            duration = wav.getnframes() / wav.getframerate()
        audio.seek(0)
    limit = min(360, 18 + int(18 * duration)) if duration else None
    segments, _ = model.transcribe(audio, language="zh", vad_filter=True,
                                   max_new_tokens=limit, no_repeat_ngram_size=5 if partial else 0,
                                   beam_size=1 if partial else 3, temperature=0.0, condition_on_previous_text=False,
                                   vad_parameters=dict(min_speech_duration_ms=100, threshold=.35,
                                                       min_silence_duration_ms=350, speech_pad_ms=200),
                                   hotwords="檯燈 台灯 烏龍茶 紅茶")
    text = "".join(segment.text for segment in segments).strip()
    if duration and len(text) > 10 + 12 * duration:
        text = ""
    if text or partial or not duration:
        return text
    # Short, soft utterances can miss VAD. Require actual energy and an
    # independent speech probability before offering a second-pass draft.
    audio.seek(0)
    with wave.open(audio, "rb") as wav:
        if wav.getsampwidth() != 2 or wav.getnchannels() != 1:
            return ""
        pcm = array("h", wav.readframes(wav.getnframes()))
        if sys.byteorder != "little":
            pcm.byteswap()
        if len(pcm) < .25 * wav.getframerate() or len(pcm) > 25 * wav.getframerate():
            return ""
    mean = sum(pcm) / len(pcm)
    variance = sum(x * x for x in pcm) / len(pcm) - mean * mean
    if variance < (.004 * 32768) ** 2 or max(map(abs, pcm)) < .025 * 32768:
        return ""
    audio.seek(0)
    retry, _ = model.transcribe(audio, language="zh", vad_filter=False, beam_size=3,
                                temperature=0., max_new_tokens=limit, condition_on_previous_text=False)
    draft = "".join(s.text for s in retry if s.no_speech_prob < .35 and s.avg_logprob > -1.).strip()
    return draft if len(draft) <= 10 + 12 * duration else ""


def load_model():
    from faster_whisper import WhisperModel
    cached = Path(__file__).resolve().parents[1] / "runtime/whisper-base"
    model = str(cached) if (cached / "model.bin").is_file() else "base"
    return WhisperModel(model, device="cpu", compute_type="int8", cpu_threads=4)


def main():
    import mandarin_stream
    streaming = mandarin_stream.load() if mandarin_stream.installed() else None
    if sys.argv[1:] == ["--stdin-pcm"]:
        # Authoring stays independent of game service lifetime and port ownership.
        pcm = sys.stdin.buffer.read(1_600_001)
        if not 6400 <= len(pcm) <= 1_600_000 or len(pcm) % 2:
            raise SystemExit("Invalid PCM")
        audio = io.BytesIO()
        with wave.open(audio, "wb") as stream:
            stream.setparams((1, 2, 16000, 0, "NONE", ""))
            stream.writeframes(pcm)
        audio.seek(0)
        text = streaming.transcribe(audio, "", False) if streaming else recognize(load_model(), audio)
        print(json.dumps({"text": text}))
        return
    with RecognitionServer(("127.0.0.1", 8766), SpeechHandler) as server:
        server.streaming = streaming
        if streaming:
            # Pay the initial ONNX allocation before the first key press.
            silence = io.BytesIO()
            with wave.open(silence, "wb") as wav:
                wav.setparams((1, 2, 16000, 0, "NONE", ""))
                wav.writeframes(bytes(16000))
            silence.seek(0)
            streaming.transcribe(silence, "", False)
        else:
            server.model = load_model()
            import numpy as np
            silence = np.zeros(8000, dtype=np.float32)
            warm, _ = server.model.transcribe(silence, language="zh", temperature=0.0,
                                              beam_size=1, max_new_tokens=4)
            list(warm)
            recognize(server.model, silence)
        print("Speech recognizer ready on http://127.0.0.1:8766", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
