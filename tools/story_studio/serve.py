"""Loopback authoring and opt-in writing tools. No Git access from the browser."""
import argparse
import hashlib
import http.client
import json
import os
import sys
import tempfile
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from build import ROOT, render
sys.path.insert(0, str(ROOT / "agent/src"))
from yining_agent.story import StoryBook
from assistant_tools import SERVICES, assist

TARGET = ROOT / "config/story.json"
WRITE = threading.Lock()
PROJECT = hashlib.sha256(str(ROOT.resolve()).encode("utf-8")).hexdigest()


class StudioServer(ThreadingHTTPServer):
    allow_reuse_address = False


def can_reopen(port):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        conn.request("HEAD", "/")
        response = conn.getresponse()
        return response.status == 200 and response.getheader("X-Yining-Studio") == PROJECT
    except (OSError, http.client.HTTPException):
        return False
    finally:
        conn.close()


def replace_story(target, previous, next_book):
    if target.is_symlink():
        raise ValueError("symlink")
    current = StoryBook.model_validate_json(target.read_bytes())
    if current != previous or next_book.revision != current.revision + 1:
        raise FileExistsError("story changed")
    data = json.dumps(next_book.model_dump(), ensure_ascii=False, indent=2) + "\n"
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False, suffix=".tmp") as output:
        tmp = Path(output.name)
        output.write(data.encode("utf8"))
        output.flush()
        os.fsync(output.fileno())
    try:
        if StoryBook.model_validate_json(target.read_bytes()) != current:
            raise FileExistsError("story changed")
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        return

    def reply(self, code, value, html=False):
        buf = (value if html else json.dumps(value)).encode("utf8")
        self.send_response(code)
        self.send_header("Content-Type", ("text/html" if html else "application/json") + ";charset=utf-8")
        self.send_header("Content-Length", str(len(buf)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(buf)

    def allowed(self):
        return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"

    def do_HEAD(self):
        if not self.allowed() or self.path != "/":
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("X-Yining-Studio", PROJECT)
        self.end_headers()

    def do_GET(self):
        if not self.allowed() or self.path != "/":
            return self.reply(404, {})
        self.reply(200, render(), True)

    def do_POST(self):
        length = self.headers.get("Content-Length", "")
        if not length.isdecimal() or len(length) > 7 or not 0 < int(length) <= 2200000:
            return self.reply(413, {})
        # Drain the bounded body before closing. Windows can otherwise reset
        # the socket before the caller receives a cross-origin rejection.
        self.connection.settimeout(5)
        body = self.rfile.read(int(length))
        if (not self.allowed() or self.path not in ("/save", "/tools", "/polish", "/review", "/dictate", "/handoff")
                or self.headers.get("Origin") != "http://" + self.headers["Host"]
                or self.headers.get("Content-Type") != "application/json"
                or self.headers.get("X-Yining-Editor") != "1"):
            return self.reply(403, {})
        try:
            raw = json.loads(body)
            if self.path != "/save":
                return self.reply(200, assist(self.path, raw, TARGET))
            previous = StoryBook.model_validate(raw["previous"])
            candidate = StoryBook.model_validate(raw["candidate"])
            with WRITE:
                replace_story(TARGET, previous, candidate)
        except FileExistsError:
            return self.reply(409, {})
        except BlockingIOError:
            return self.reply(429, {})
        except (ValueError, TypeError, KeyError):
            return self.reply(422, {})
        except OSError:
            return self.reply(500, {})
        except Exception:
            # Never put API diagnostics, spoken text or credentials in errors.
            return self.reply(502, {})
        self.reply(200, {"revision":candidate.revision})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8768)
    parser.add_argument("--no-browser", action="store_true")
    options = parser.parse_args()
    try:
        server = StudioServer(("127.0.0.1", options.port), Handler)
    except OSError:
        if not options.no_browser and can_reopen(options.port):
            webbrowser.open(f"http://127.0.0.1:{options.port}/")
            return
        raise SystemExit(f"无法使用端口 {options.port}，请检查是否有其他项目在运行。")
    with server:
        url = f"http://127.0.0.1:{server.server_port}/"
        print(url, flush=True)
        if not options.no_browser:
            threading.Timer(.2, webbrowser.open, [url]).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            SERVICES.stop()


if __name__ == "__main__":
    main()
