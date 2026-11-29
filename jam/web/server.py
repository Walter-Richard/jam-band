"""Local web server for the browser UI. Standard library only.

GET  /                 the page (static/index.html, app.js, style.css)
GET  /api/options      keys, forms, sounds, scale names
GET  /api/state        one status snapshot
GET  /api/events       Server-Sent Events: a status snapshot ~20x a second
GET  /api/chart        the current chart: bars, chords and the scales for each
POST /api/settings     {"key": "E", "tempo": 96, "form": "blues12", "feel": null,
                        "keys_sound": "rhodes", "bass_sound": "fingered",
                        "volumes": {"keys": 100}}
POST /api/start | stop | ending | push | layout | calibrate | cancel_calibration

Binds to 127.0.0.1 only: the band, the mic and the controls stay on this Mac.
"""

from __future__ import annotations

import json
import mimetypes
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from jam.engine import Engine

STATIC = Path(__file__).parent / "static"
ACTIONS = {"start", "stop", "ending", "push", "layout", "calibrate", "cancel_calibration", "record"}


class JamServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, engine: Engine):
        super().__init__(addr, Handler)
        self.engine = engine
        self.closing = threading.Event()


class Handler(BaseHTTPRequestHandler):
    server: JamServer

    def log_message(self, fmt, *args):  # keep the terminal quiet
        pass

    # -- helpers ------------------------------------------------------------------

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code: int = 200) -> None:
        self._send(code, json.dumps(obj).encode(), "application/json")

    def _error(self, msg: str, code: int = 400) -> None:
        self._json({"error": msg}, code)

    # -- routes -------------------------------------------------------------------

    def do_GET(self):
        e = self.server.engine
        path = self.path.split("?", 1)[0]
        if path == "/api/state":
            return self._json(e.status())
        if path == "/api/chart":
            with e.lock:
                return self._json(e.chart_payload())
        if path == "/api/options":
            return self._json(Engine.options())
        if path == "/api/events":
            return self._events()
        name = "index.html" if path in ("/", "") else path.lstrip("/")
        f = (STATIC / name).resolve()
        if STATIC.resolve() not in f.parents or not f.is_file():
            return self._error("not found", 404)
        ctype = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype.endswith("javascript"):
            ctype += "; charset=utf-8"
        self._send(200, f.read_bytes(), ctype)

    def do_POST(self):
        e = self.server.engine
        path = self.path.split("?", 1)[0]
        length = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(length) or b"{}") if length else {}
        except json.JSONDecodeError:
            return self._error("bad JSON")
        try:
            if path == "/api/settings":
                e.update_settings(body)
            elif path.startswith("/api/") and path[5:] in ACTIONS:
                getattr(e, path[5:])()
            else:
                return self._error("not found", 404)
        except (ValueError, FileNotFoundError, RuntimeError) as exc:
            return self._error(str(exc))
        self._json(e.status())

    def _events(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        e = self.server.engine
        try:
            while not self.server.closing.is_set():
                data = json.dumps(e.status())
                self.wfile.write(f"data: {data}\n\n".encode())
                self.wfile.flush()
                time.sleep(0.05)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass


def serve(engine: Engine, port: int = 8765, open_browser: bool = True,
          host: str = "127.0.0.1") -> int:
    engine.open()
    try:
        httpd = JamServer((host, port), engine)
    except OSError as exc:
        engine.close()
        raise ValueError(f"Port {port} is busy ({exc.strerror}). Try --port {port + 1}.") from exc
    url = f"http://localhost:{port}/"
    print(f"Jam is running at {url}  (Ctrl+C to stop)")
    if engine.sim:
        print("Using the simulated player (no mic).")
    if open_browser:
        threading.Timer(0.4, webbrowser.open, args=(url,)).start()
    try:
        httpd.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        print("\nStopping...")
    finally:
        httpd.closing.set()
        httpd.server_close()
        engine.close()
    return 0
