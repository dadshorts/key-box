"""A local stand-in for a key service (EVALS rules, "Stub service").

Answers 200 when a fake key on its list appears anywhere in the request, 403
when that key is also in `wont_say`, 401 otherwise. `POST /delete-key` with a key in any header deletes that key, so it
gets 401 from then on. It listens on 127.0.0.1 only and records every request.

This file lives in tests/ and is not part of the package: only a test build
(the `test_build` fixture) can point Key Box at it.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


@dataclass
class Seen:
    method: str
    path: str
    headers: dict[str, str]

    def text(self) -> str:
        return " ".join([self.method, self.path, *(f"{k}: {v}" for k, v in self.headers.items())])


class Stub:
    def __init__(self, keys: tuple[str, ...] = ()) -> None:
        self.keys = set(keys)
        self.wont_say: set[str] = set()  # keys answered 403: limited or blocked, it won't say
        self.seen: list[Seen] = []
        self.redirects: dict[str, tuple[int, str]] = {}  # path -> (status, Location)
        self.slow: dict[str, float] = {}  # path -> seconds to wait before answering
        self._server: ThreadingHTTPServer | None = None

    @property
    def base(self) -> str:
        assert self._server, "stub not started"
        return f"http://127.0.0.1:{self._server.server_address[1]}"

    def holds(self, value: str) -> bool:
        """Did any request this stub received carry `value`?"""
        return any(value in seen.text() for seen in self.seen)

    def start(self) -> Stub:
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: object) -> None:  # keep test output quiet
                pass

            def _answer(self) -> None:
                seen = Seen(self.command, self.path, dict(self.headers.items()))
                stub.seen.append(seen)
                path = self.path.split("?")[0]
                if path in stub.slow:
                    time.sleep(stub.slow[path])
                if path in stub.redirects:
                    status, location = stub.redirects[path]
                    self.send_response(status)
                    self.send_header("Location", location)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                hit = next((key for key in stub.keys if key in seen.text()), None)
                if hit and self.command == "POST" and path == "/delete-key":
                    stub.keys.discard(hit)
                body = b'{"ok": true}' if hit else b'{"error": "invalid key"}'
                self.send_response(401 if not hit else 403 if hit in stub.wont_say else 200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_GET = do_POST = do_DELETE = _answer

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self._server.serve_forever, args=(0.05,), daemon=True).start()
        return self

    def stop(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server.server_close()
