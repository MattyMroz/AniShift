from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Final

from conftest import HANG_GUARD_S

type Reply = Callable[[BaseHTTPRequestHandler], None]

_ENDLESS_BYTES: Final[int] = 1 << 40


class DownloadHost:
    def __init__(self) -> None:
        self.url: str = ""
        self.requests: int = 0
        self._open: int = 0
        self._change: threading.Condition = threading.Condition()

    def answer(self, handler: BaseHTTPRequestHandler, replies: tuple[Reply, ...]) -> None:
        with self._change:
            self.requests += 1
            self._open += 1
            reply: Reply = replies[min(self.requests, len(replies)) - 1]
        try:
            reply(handler)
        except ConnectionError:
            pass
        finally:
            with self._change:
                self._open -= 1
                self._change.notify_all()

    def everyone_left(self) -> bool:
        with self._change:
            return self._change.wait_for(lambda: self._open == 0, timeout=HANG_GUARD_S)


@contextmanager
def serving(*replies: Reply) -> Iterator[DownloadHost]:
    host: DownloadHost = DownloadHost()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            host.answer(self, replies)

        def log_message(self, *_: object) -> None:
            return

    server: ThreadingHTTPServer = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    host.url = f"http://127.0.0.1:{server.server_port}"
    thread: threading.Thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield host
    finally:
        server.shutdown()
        server.server_close()
        thread.join(HANG_GUARD_S)


def whole(payload: bytes) -> Reply:
    return lambda handler: _send(handler, 200, len(payload), payload)


def status(code: int) -> Reply:
    return lambda handler: _send(handler, code, 0, b"")


def broken_halfway(payload: bytes) -> Reply:
    return lambda handler: _send(handler, 200, len(payload), payload[: len(payload) // 2])


def silent(handler: BaseHTTPRequestHandler) -> None:
    while handler.connection.recv(1024):
        pass


def dripping(handler: BaseHTTPRequestHandler) -> None:
    _send(handler, 200, _ENDLESS_BYTES, b"")
    while True:
        handler.wfile.write(b"x")
        time.sleep(0.01)


def _send(handler: BaseHTTPRequestHandler, code: int, length: int, body: bytes) -> None:
    handler.send_response(code)
    handler.send_header("Content-Length", str(length))
    handler.end_headers()
    handler.wfile.write(body)
    handler.wfile.flush()
