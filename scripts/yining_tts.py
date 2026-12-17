import json
from getpass import getpass
from http.server import BaseHTTPRequestHandler, HTTPServer
from time import perf_counter
from xml.sax.saxutils import escape

import requests

VOICE = "zh-TW-HsiaoChenNeural"
AZURE_URL = "https://eastus.tts.speech.microsoft.com/cognitiveservices/v1"

speech_key = getpass("Paste Azure Speech Key 1 and press Return: ").strip()
session = requests.Session()


class TtsHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path not in ("/synthesize", "/synthesize-stream"):
            self.send_error(404)
            return

        streaming = self.path == "/synthesize-stream"
        size = self.headers.get("Content-Length", "")
        if not size.isdecimal() or not 0 < int(size) <= 8192:
            self.send_error(400, "Invalid request size")
            return

        try:
            payload = json.loads(self.rfile.read(int(size)))
            text = payload["text"].strip()
        except (ValueError, KeyError, TypeError, AttributeError):
            self.send_error(400, "Expected JSON with a text field")
            return

        if not text:
            self.send_error(400, "Text is empty")
            return

        ssml = (
            '<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" '
            f'xml:lang="zh-TW"><voice name="{VOICE}">'
            f'{escape(text)}</voice></speak>'
        )
        output_format = (
            "raw-24khz-16bit-mono-pcm" if streaming
            else "riff-24khz-16bit-mono-pcm"
        )

        started = perf_counter()
        try:
            with session.post(
                AZURE_URL,
                data=ssml.encode("utf-8"),
                headers={
                    "Ocp-Apim-Subscription-Key": speech_key,
                    "Content-Type": "application/ssml+xml",
                    "X-Microsoft-OutputFormat": output_format,
                    "User-Agent": "Yining-TTS-Test",
                },
                timeout=(5, 12),
                stream=True,
            ) as response:
                response.raise_for_status()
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
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Connection", "close")
            self.end_headers()

            first_chunk = True
            for chunk in response.iter_content(chunk_size=4096):
                if not chunk:
                    continue
                self.wfile.write(chunk)
                self.wfile.flush()
                if first_chunk:
                    print(
                        f"First PCM chunk forwarded in {perf_counter() - started:.2f}s",
                        flush=True,
                    )
                    first_chunk = False
        except (OSError, requests.RequestException) as error:
            self.log_error("Audio stream ended early: %s", error)


with HTTPServer(("127.0.0.1", 8767), TtsHandler) as server:
    print("Azure TTS ready on port 8767", flush=True)
    server.serve_forever()