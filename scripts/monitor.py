"""Optional, read-only desktop companion for a running local game."""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import json

import httpx

HERE = Path(__file__).resolve().parent
ADDRESS = "127.0.0.1:8787"
URL = "http://" + ADDRESS
SERVICE = "http://127.0.0.1:8765"


def snapshot(client, file, profile):
    # Capture one file identity for the entire refresh, including a concurrent menu switch.
    current = client.get("/v1/saves/current", params={"profile_id": profile}).raise_for_status().json()
    last = current["turn"]

    def read(name, **query):
        response = client.get("/v1/" + name, params=dict(profile_id=profile, **query),
                              headers={"X-Yining-Save": current["id"]})
        response.raise_for_status()
        return response.json()
    trace = {}
    if last:
        try:
            trace = read("trace/" + last)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 404:
                raise
            # The save may have been reset between the two reads.
            last = None
    state = read("state")
    date = read("dates")
    records = read("memories", history=True)["items"]
    items = []
    labels = {"preference": "偏好", "episode": "亲历", "note": "生活", "relationship": "关系"}
    events = {"promise": "作出约定", "fulfillment": "履行约定", "breach": "失约", "apology": "道歉",
              "betrayal": "背叛", "care": "关心或示爱", "mistake": "记错", "attraction": "可能对他人心动（待确认）",
              "dismissal": "轻视", "forgot": "遗忘", "denial": "否认", "clarification": "澄清"}
    props = {"book_01": "第一本书", "book_02": "第二本书", "tea_oolong": "乌龙茶", "tea_black": "红茶",
             "water": "水", "comic": "手绘漫画", "lamp_01": "台灯"}
    actions = {"inspect": "查看", "point_at": "指向", "look_at": "注视", "toggle": "开关", "read_pages": "翻阅"}
    addressed = {ref for m in records if m["status"] == "active" for ref in m.get("related_event_ids",[])}
    for m in records:
        kind, flag = m["kind"], m["status"]
        if m["source_kind"] == "date" or m["value"] == "overnight":
            continue
        if flag not in ("active", "superseded") or kind not in labels:
            continue
        binding = m.get("binding") or {}
        observation = m.get("observation") or {}
        if kind == "episode" and not observation:
            continue
        if kind == "note" and not binding:
            continue
        title = binding.get("subject", "玩家") + " · " + binding.get("attribute", m["key"])
        entry = m.get("entry") or {}
        value = entry.get("value", binding.get("literal", m["value"]))
        if kind == "preference":
            title = "玩家 · "+{"drink": "饮料偏好", "book": "阅读偏好", "music": "音乐偏好"}.get(m["key"], "偏好")
        if kind == "relationship":
            title = "已关联后续事件" if m["id"] in addressed else "玩家与以宁"
            value = events.get(value, value)
        if observation:
            pair = set(observation.get("participants",[]))
            title = ("共同" if {"player", "yining"} <= pair else "单方") + " · " + actions.get(m["key"], m["key"])
            value = " / ".join(props.get(o, o) for o in m.get("object_ids",[]))
        items.append(dict(kind=labels[kind], title=title[:47], value=str(value)[:56], day=m.get("day"),
                          used=m["id"] in trace.get("retrieved",[]), active=flag == "active"))
    info = dict(insight=read("state/insight"), day=date["day"], traits=state["traits"],
                memory=sorted(items, key=lambda r: not r["used"])[:18], total=len(items),
                key=last[:10] if last else "")
    for field in ("elapsed_ms", "story_event", "results", "fact_results", "error", "repairs"):
        info[field] = trace.get(field)
    info["linked_event"] = bool(trace.get("linked_event"))
    return info


def serve(file, profile="local_demo"):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args): pass

        def do_GET(self):
            if (self.headers.get("Host") != ADDRESS or self.path not in ("/", "/state")
                    or self.headers.get("Origin", URL) != URL
                    or self.headers.get("Sec-Fetch-Site", "none") not in ("none", "same-origin")):
                return self.send_error(403)
            if self.path == "/":
                raw = (HERE/"monitor.html").read_bytes()
                mime = "text/html"
            else:
                try:
                    with httpx.Client(base_url=SERVICE, trust_env=False, timeout=2) as client:
                        raw = json.dumps(snapshot(client, file, profile)).encode()
                except (httpx.HTTPError, ValueError, KeyError, TypeError):
                    raw = b"{}"
                mime = "application/json"
            self.send_response(200)
            self.send_header("Content-Type", mime+"; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
    return ThreadingHTTPServer(("127.0.0.1", 8787), Handler)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--legacy", action="store_true", help="Use the older desktop save selected in the launcher")
    options = parser.parse_args()
    path = HERE.parent / "runtime" / ("local.sqlite3" if options.legacy else "chat.sqlite3")
    if not path.is_file():
        parser.error(f"Start the game first. Save {path.name} is missing.")
    with serve(path) as server:
        print(f"Open {URL} on this computer. Press Ctrl+C to stop.", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
