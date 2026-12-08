"""Pépite over HTTP, on 127.0.0.1 only: the page, its API, and the footage it plays.

Every route is a line in ROUTES. Names in URLs are checked by the route's pattern, never unquoted, so a
request can only reach session files, thumbnails, clips and the page's own files.
"""

import json
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .desk import Desk
from .store import NAME, NotFound

WEB = Path(__file__).resolve().parent / "web"
TYPES = {".m3u8": "application/vnd.apple.mpegurl", ".m4s": "video/iso.segment", ".mp4": "video/mp4",
         ".js": "text/javascript", ".css": "text/css", ".html": "text/html; charset=utf-8", ".jpg": "image/jpeg"}
DAY = "max-age=86400"


def page(h, q):
    h.send_file(WEB / "index.html")


def asset(h, q, file):
    h.send_file(WEB / file, DAY if file == "hls.min.js" else "no-store")


def state(h, q):
    h.send_json(h.desk.state())


def games(h, q):
    h.send_json(h.desk.games())


def part(h, q):
    h.send_json(h.desk.part(q.get("name", ""), int(q.get("part", 0))))


def timeline(h, q):
    h.send_json(h.desk.timeline(q.get("name", ""), int(q.get("part", 0))))


def session_file(h, q, name):
    h.send_file(h.desk.store.get(name).path)


def playlist(h, q, name, index):
    s = h.desk.store.get(name)
    h.send_body(s.playlist(s.part(int(index))).encode(), TYPES[".m3u8"])


def piece(h, q, name, file):
    h.send_file(h.desk.store.get(name).path / file, DAY)


def thumb(h, q, name, n):
    h.send_file(h.desk.store.get(name).thumb(int(n)), DAY)


def clip(h, q, file):
    h.send_file(h.desk.inbox.clip(file))


def split(h, req):
    h.send_json(h.desk.split())


def tag(h, req):
    h.send_json(h.desk.tag())


def export(h, req):
    start, end = float(req["start"]), float(req["end"])
    if end - start < 0.5:
        return h.send_json({"error": "the clip is shorter than half a second"}, 400)
    h.send_json(h.desk.export(str(req.get("name", "")), int(req.get("part", 0)), start, end,
                              str(req.get("label", "")), str(req.get("note", ""))))


def keep(h, req):
    start, end = float(req["start"]), float(req["end"])
    if end - start < 0.5:
        return h.send_json({"error": "the clip is shorter than half a second"}, 400)
    h.send_json(h.desk.keep(str(req.get("name", "")), int(req.get("part", 0)), start, end))


def unkeep(h, req):
    h.send_json(h.desk.unkeep(str(req.get("name", ""))))


ROUTES = [(method, re.compile(f"^{pattern}$"), handler) for method, pattern, handler in [
    ("GET", r"/", page),
    ("GET", r"/([\w.-]+\.(?:js|css))", asset),
    ("GET", r"/api/state", state),
    ("GET", r"/api/games", games),
    ("GET", r"/api/part", part),
    ("GET", r"/api/timeline", timeline),
    ("GET", rf"/s/({NAME}\.mp4)", session_file),
    ("GET", rf"/s/({NAME})/part(\d+)\.m3u8", playlist),
    ("GET", rf"/s/({NAME})/(init\.mp4|seg\d+\.m4s)", piece),
    ("GET", rf"/t/({NAME}(?:\.mp4)?)/(\d+)\.jpg", thumb),
    ("GET", r"/clip/([\w.-]+\.mp4)", clip),
    ("POST", r"/api/split", split),
    ("POST", r"/api/tag", tag),
    ("POST", r"/api/export", export),
    ("POST", r"/api/keep", keep),
    ("POST", r"/api/unkeep", unkeep),
]]


class Handler(BaseHTTPRequestHandler):
    desk: Desk

    def log_message(self, *a):
        pass

    def route(self, method: str, path: str):
        for m, pattern, handler in ROUTES:
            if m == method and (match := pattern.match(path)):
                return handler, match.groups()
        return None, ()

    def do_GET(self):
        path, _, query = self.path.partition("?")
        handler, args = self.route("GET", path)
        if not handler:
            return self.send_error(404)
        try:
            handler(self, dict(x.split("=", 1) for x in query.split("&") if "=" in x), *args)
        except (NotFound, FileNotFoundError, ValueError):
            self.send_error(404)

    def do_POST(self):
        handler, args = self.route("POST", self.path)
        if not handler:
            return self.send_json({"error": "unknown endpoint"}, 404)
        try:
            handler(self, json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}"), *args)
        except NotFound as e:
            self.send_json({"error": str(e)}, 404)
        except Exception as e:  # report every failure to the page
            self.send_json({"error": str(e)}, 500)

    def send_json(self, obj, code=200):
        self.send_body(json.dumps(obj).encode(), "application/json", code)

    def send_body(self, body: bytes, ctype: str, code=200):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def send_file(self, p: Path, cache: str | None = None):
        """A file from disk, whole or the byte range asked for (the player seeks with ranges)."""
        try:
            f = p.open("rb")
        except OSError:
            return self.send_error(404)
        with f:
            size = os.fstat(f.fileno()).st_size
            start, end = 0, size - 1
            m = re.match(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
            if m and (m[1] or m[2]) and size:
                if m[1]:
                    start = min(int(m[1]), size - 1)
                    end = min(int(m[2]), size - 1) if m[2] else size - 1
                else:
                    start = max(0, size - int(m[2]))
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            else:
                self.send_response(200)
            self.send_header("Content-Type", TYPES.get(p.suffix, "application/octet-stream"))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(max(0, end - start + 1)))
            if cache or p.suffix == ".html":
                self.send_header("Cache-Control", cache or "no-store")
            self.end_headers()
            f.seek(start)
            left = end - start + 1
            try:
                while left > 0:
                    chunk = f.read(min(1 << 20, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass


def serve(desk: Desk) -> None:
    handler = type("Handler", (Handler,), {"desk": desk})
    ThreadingHTTPServer(("127.0.0.1", desk.cfg.port), handler).serve_forever()
