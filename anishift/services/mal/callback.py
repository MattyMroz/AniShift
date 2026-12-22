"""Local receiver of the single answer with which MyAnimeList ends a browser sign-in."""

from __future__ import annotations

import queue
import secrets
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Final
from urllib.parse import SplitResult, parse_qsl, urlsplit

from anishift.services.mal.errors import MalSignInError, SignInFailure
from anishift.utils.logger import get_logger

__all__ = ["CALLBACK_URL", "SignInCallback"]

logger = get_logger(__name__)

# ── Constants ─────────────────────────────────────────────────────────────────

_HOST: Final[str] = "127.0.0.1"
"""Only address on which the answer is accepted."""

_PORT: Final[int] = 47821
"""Port registered for the MAL application."""

_PATH: Final[str] = "/callback"
"""Path registered for the MAL application."""

CALLBACK_URL: Final[str] = f"http://{_HOST}:{_PORT}{_PATH}"
"""Redirect address, which MAL compares with the registered one character by character."""

_POLL_S: Final[float] = 0.2
"""Longest wait before a cancellation or the deadline is noticed."""

_CONNECTION_TIMEOUT_S: Final[float] = 5.0
"""Longest silence of one connection; browsers open spare connections that never send a request."""

_ACCEPTED_TEXT: Final[str] = "AniShift odebrał zgodę. Możesz zamknąć tę kartę."
"""Page shown after the owner agreed."""

_DENIED_TEXT: Final[str] = "Logowanie przerwane, AniShift nie dostał zgody. Możesz zamknąć tę kartę."
"""Page shown after the owner refused."""

_REJECTED_TEXT: Final[str] = "Ta odpowiedź nie należy do trwającego logowania. Możesz zamknąć tę kartę."
"""Page shown for a foreign, incomplete or repeated answer."""


# ── Receiver ──────────────────────────────────────────────────────────────────


class SignInCallback(ThreadingHTTPServer):
    """Hold the registered port alone and accept the first answer that carries *state*."""

    allow_reuse_address = False
    timeout = _POLL_S

    def __init__(self, state: str) -> None:
        self._state: bytes = state.encode()
        self._claim: threading.Lock = threading.Lock()
        self._codes: queue.SimpleQueue[str | None] = queue.SimpleQueue()
        super().__init__((_HOST, _PORT), _CallbackHandler)

    def handle_error(self, request: object, client_address: object) -> None:
        """Record a broken connection without its address or request line."""
        del request, client_address
        logger.debug("MAL sign-in connection failed")

    def claims(self, state: str) -> bool:
        """Return whether this answer belongs to the sign-in and is the first such answer."""
        return secrets.compare_digest(state.encode(), self._state) and self._claim.acquire(blocking=False)

    def finish(self, code: str | None) -> None:
        """Hand over the authorization *code*, or ``None`` when the owner refused."""
        self._codes.put(code)

    def wait(self, cancelled: threading.Event, timeout_s: float) -> str:
        """Return the authorization code; raise after a refusal, a cancellation or *timeout_s*."""
        deadline: float = time.monotonic() + timeout_s
        while True:
            if cancelled.is_set():
                raise MalSignInError(SignInFailure.CANCELLED)
            try:
                code: str | None = self._codes.get_nowait()
            except queue.Empty:
                if time.monotonic() >= deadline:
                    raise MalSignInError(SignInFailure.TIMED_OUT) from None
                self.handle_request()
                continue
            if code is None:
                raise MalSignInError(SignInFailure.DENIED)
            return code


class _CallbackHandler(BaseHTTPRequestHandler):
    server: SignInCallback
    timeout = _CONNECTION_TIMEOUT_S

    def do_GET(self) -> None:
        address: SplitResult = urlsplit(self.path)
        if address.path != _PATH:
            self._reply(HTTPStatus.NOT_FOUND, _REJECTED_TEXT)
            return
        answer: dict[str, str] = dict(parse_qsl(address.query))
        code: str | None = answer.get("code")
        if (code is None and "error" not in answer) or not self.server.claims(answer.get("state", "")):
            logger.warning("Foreign or repeated MAL sign-in answer rejected")
            self._reply(HTTPStatus.BAD_REQUEST, _REJECTED_TEXT)
            return
        try:
            self._reply(HTTPStatus.OK, _DENIED_TEXT if code is None else _ACCEPTED_TEXT)
        finally:
            self.server.finish(code)

    def log_message(self, format: str, *args: object) -> None:
        del format, args

    def _reply(self, status: HTTPStatus, text: str) -> None:
        page: bytes = (
            '<!doctype html><html lang="pl"><head><meta charset="utf-8"><title>AniShift</title></head>'
            f"<body><h2>{text}</h2></body></html>"
        ).encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(page)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(page)
