import json
import os
import re
import struct
from getpass import getpass
from http.server import BaseHTTPRequestHandler, HTTPServer
from time import perf_counter
from xml.sax.saxutils import escape

import requests

VOICE = "zh-TW-HsiaoChenNeural"
AZURE_URL = "https://{}.tts.speech.microsoft.com/cognitiveservices/v1"


class TtsHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        self.connection.settimeout(12)
        size = self.headers.get("Content-Length", "")
        if len(size) > 5 or not size.isdecimal() or not 0 < int(size) <= 8192:
            return self.send_error(400, "Invalid request size")
        body = self.rfile.read(int(size))
        if self.headers.get("Origin") or self.headers.get_content_type() != "application/json":
            return self.send_error(403)
        if self.path not in ("/synthesize", "/synthesize-stream"):
            return self.send_error(404)
        streaming = self.path == "/synthesize-stream"
        try:
            payload = json.loads(body)
            text = payload["text"].strip()
            rate, pitch = (float(payload.get(key, 1)) for key in ("rate", "pitch"))
            if not (0.5 <= rate <= 2 and 0.5 <= pitch <= 2):
                raise ValueError("Invalid prosody")
        except (ValueError, KeyError, TypeError, AttributeError):
            self.send_error(400, "Expected JSON with a text field")
            return

        if not isinstance(text, str) or not text:
            self.send_error(400, "Text is empty")
            return

        ssml = (
            '<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" '
            f'xml:lang="zh-TW"><voice name="{VOICE}">'
            f'<prosody rate="{(rate - 1) * 100:+.1f}%" pitch="{(pitch - 1) * 100:+.1f}%">'
            f'{escape(text)}</prosody></voice></speak>'
        )
        output_format = (
            "raw-24khz-16bit-mono-pcm" if streaming
            else "riff-24khz-16bit-mono-pcm"
        )

        started = perf_counter()
        try:
            with self.server.session.post(
                self.server.url,
                allow_redirects=False,
                data=ssml.encode("utf-8"),
                headers={
                    "Ocp-Apim-Subscription-Key": self.server.key,
                    "Content-Type": "application/ssml+xml",
                    "X-Microsoft-OutputFormat": output_format,
                    "User-Agent": "Yining-TTS-Test",
                },
                timeout=(5, 12),
                stream=True,
            ) as response:
                response.raise_for_status()
                if response.status_code != 200:
                    return self.send_error(502)
                if streaming:
                    self.forward_audio(response, started)
                    return
                wav = response.content
        except requests.RequestException as error:
            self.log_error("Azure speech request failed: %s", error)
            self.send_error(502, "Azure Speech request failed")
            return

        print(f"Azure WAV ready in {perf_counter() - started:.2f}s", flush=True)
        self.send_response(200)
        self.send_header("Content-Type", "audio/wav")
        self.send_header("Content-Length", str(len(wav)))
        self.end_headers()
        self.wfile.write(wav)

    def forward_audio(self, response, started):
        self.close_connection = True
        try:
            self.send_response(200)
            framed = self.headers.get("X-Yining-Frames") == "1"
            self.send_header("Content-Type", "application/x-yining-pcm" if framed else "application/octet-stream")
            self.send_header("Connection", "close")
            self.end_headers()

            first_chunk = True
            for chunk in response.iter_content(chunk_size=4096):
                if not chunk:
                    continue
                if framed:
                    self.wfile.write(struct.pack("<I", len(chunk)))
                self.wfile.write(chunk)
                self.wfile.flush()
                if first_chunk:
                    print(
                        f"First PCM chunk forwarded in {perf_counter() - started:.2f}s",
                        flush=True,
                    )
                    first_chunk = False
            if framed and not first_chunk:
                self.wfile.write(struct.pack("<I", 0))
                self.wfile.flush()
        except (OSError, requests.RequestException) as error:
            self.log_error("Audio stream ended early: %s", error)


def main():
    region = os.environ.get("YINING_AZURE_REGION", "eastus")
    if not re.fullmatch("[a-z0-9]{2,40}", region):
        raise SystemExit("Invalid Azure region")
    with HTTPServer(("127.0.0.1", 8767), TtsHandler) as server, requests.Session() as session:
        server.session = session
        server.url = AZURE_URL.format(region)
        server.key = getpass("Azure Speech key: ").strip()
        if not server.key:
            raise SystemExit("Azure key required")
        print("Azure TTS ready on port 8767", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
