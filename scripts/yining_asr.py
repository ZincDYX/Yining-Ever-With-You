import io
import json
import sys
import wave
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path


class SpeechHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path != "/health":
            return self.send_error(404)
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"service":"yining-asr","version":1,"model":"base"}')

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
        try:
            text = recognize(self.server.model, audio, partial=self.headers.get("X-Yining-Partial") == "1")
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
    segments, _ = model.transcribe(audio, language="zh", vad_filter=True,
                                   beam_size=1 if partial else 3, temperature=0.0, condition_on_previous_text=False,
                                   vad_parameters=dict(min_speech_duration_ms=100, threshold=.35,
                                                       min_silence_duration_ms=350, speech_pad_ms=200),
                                   hotwords="檯燈 台灯 烏龍茶 紅茶")
    return "".join(segment.text for segment in segments).strip()


def load_model():
    from faster_whisper import WhisperModel
    cached = Path(__file__).resolve().parents[1] / "runtime/whisper-base"
    model = str(cached) if (cached / "model.bin").is_file() else "base"
    return WhisperModel(model, device="cpu", compute_type="int8", cpu_threads=4)


def main():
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
        print(json.dumps({"text": recognize(load_model(), audio)}))
        return
    with HTTPServer(("127.0.0.1", 8766), SpeechHandler) as server:
        server.model = load_model()
        # Initialise the decoder and VAD before reporting readiness. The first
        # microphone request should not pay for lazy model initialisation.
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
