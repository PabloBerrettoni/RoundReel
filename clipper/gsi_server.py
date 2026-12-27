"""Local HTTP endpoint that receives CS2 Game State Integration payloads."""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .util import log


class GsiServer:
    def __init__(self, host: str, port: int, token: str, on_payload):
        self.host = host
        self.port = int(port)
        self.token = token or ""
        self.on_payload = on_payload
        self.httpd: ThreadingHTTPServer | None = None
        self.thread: threading.Thread | None = None
        self.last_error: str | None = None
        self.payload_count = 0
        self._warned_no_auth = False

    def start(self) -> bool:
        outer = self
        token = self.token

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt, *args):  # silence default stderr logging
                pass

            def _send(self, code: int, body: bytes = b"ok", ctype: str = "text/plain"):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                try:
                    self.wfile.write(body)
                except Exception:
                    pass

            def do_GET(self):
                self._send(200, b"RoundReel GSI endpoint")

            def do_POST(self):
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                    raw = self.rfile.read(length) if length > 0 else b""
                    if len(raw) > 8 * 1024 * 1024:
                        self._send(413, b"too large")
                        return
                    payload = json.loads(raw.decode("utf-8", "replace"))
                    if not isinstance(payload, dict):
                        self._send(400, b"bad payload")
                        return
                    if token:
                        auth = payload.get("auth")
                        got = auth.get("token") if isinstance(auth, dict) else None
                        if got is None:
                            # Some builds/configs omit the auth echo; accept but warn once.
                            if not outer._warned_no_auth:
                                outer._warned_no_auth = True
                                log.warning("GSI payload without auth token (accepted; token still required if present)")
                        elif got != token:
                            self._send(403, b"forbidden")
                            return
                    outer.payload_count += 1
                    self._send(200, b"ok")
                    try:
                        outer.on_payload(payload, time.time())
                    except Exception:
                        log.exception("Error handling GSI payload")
                except Exception:
                    try:
                        self._send(400, b"bad request")
                    except Exception:
                        pass

        try:
            self.httpd = ThreadingHTTPServer((self.host, self.port), Handler)
            self.httpd.daemon_threads = True
            self.thread = threading.Thread(target=self.httpd.serve_forever,
                                           kwargs={"poll_interval": 0.2}, name="gsi-server", daemon=True)
            self.thread.start()
            log.info("GSI listener on http://%s:%s", self.host, self.port)
            return True
        except OSError as e:
            self.last_error = str(e)
            self.httpd = None
            log.error("Could not start GSI listener on %s:%s: %s", self.host, self.port, e)
            return False

    def stop(self) -> None:
        if self.httpd is not None:
            try:
                self.httpd.shutdown()
                self.httpd.server_close()
            except Exception:
                pass
            self.httpd = None
