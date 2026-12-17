import io
import json
from http.server import BaseHTTPRequestHandler, HTTPServer

from faster_whisper import WhisperModel

model = WhisperModel("base", device="cpu", compute_type="int8")


class SpeechHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path != "/transcribe":
            self.send_error(404)
            return

        size = self.headers.get("Content-Length", "")
        if not size.isdecimal() or not 0 < int(size) <= 5_000_000:
            self.send_error(400, "Expected an audio clip up to 5 MB")
            return

        audio = io.BytesIO(self.rfile.read(int(size)))
        try:
            segments, _ = model.transcribe(
                audio,
                language="zh",
                vad_filter=True,
                hotwords="檯燈 台灯 烏龍茶 紅茶",
            )
            text = "".join(segment.text for segment in segments).strip()
        except Exception as error:
            self.log_error("Transcription failed: %s", error)
            self.send_error(422, "Could not transcribe audio")
            return

        body = json.dumps({"text": text}, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


server = HTTPServer(("127.0.0.1", 8766), SpeechHandler)
print("Speech recognizer ready on http://127.0.0.1:8766", flush=True)
server.serve_forever()