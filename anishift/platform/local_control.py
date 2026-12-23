"""Authenticated local control channel between the resident and its panel or CLI clients."""

from __future__ import annotations

import json
import multiprocessing.connection as ipc
import os
import subprocess
import sys
import threading
import time
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass, replace
from enum import StrEnum
from hashlib import sha256
from multiprocessing import AuthenticationError
from pathlib import Path
from queue import Empty, Full, Queue, SimpleQueue
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Final

from anishift.errors import AniShiftError, ErrorCode, ErrorContext
from anishift.platform.binaries import is_windows
from anishift.utils.logger import get_logger
from anishift.utils.safe_fs import safe_replace

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

__all__ = [
    "HANDSHAKE_TIMEOUT_S",
    "INSTANCE_FILE_NAME",
    "KEY_FILE_NAME",
    "MAX_FRAME_BYTES",
    "MAX_OUTBOX_EVENTS",
    "PROTOCOL_VERSION",
    "SOCKET_FILE_NAME",
    "TOO_MANY_CONNECTIONS",
    "ControlClient",
    "ControlError",
    "ControlErrorCode",
    "ControlRequest",
    "ControlResponse",
    "ControlServer",
    "InstanceRecord",
    "clear_endpoint",
    "connect",
    "connect_or_start",
    "control_endpoint",
    "ensure_authkey",
    "read_instance",
    "remove_instance",
    "write_instance",
]

logger = get_logger(__name__)

if sys.platform == "win32":
    type ChannelConnection = ipc.Connection[Any, Any] | ipc.PipeConnection[Any, Any]
    """One accepted or opened end of the channel, a named pipe on this platform."""
else:
    type ChannelConnection = ipc.Connection[Any, Any]
    """One accepted or opened end of the channel, a Unix socket on this platform."""


# ── Constants ─────────────────────────────────────────────────────────────────

PROTOCOL_VERSION: Final[int] = 1
"""Version every request, response and event frame of this channel carries."""

MAX_FRAME_BYTES: Final[int] = 1_048_576
"""Largest accepted frame; a larger answer crosses the channel in several of them."""

MAX_OUTBOX_EVENTS: Final[int] = 512
"""Events held for one subscriber before the oldest unfinished one is dropped."""

INSTANCE_FILE_NAME: Final[str] = "instance.json"
"""File naming the running resident; its presence alone proves nothing."""

KEY_FILE_NAME: Final[str] = "control.key"
"""File holding the shared key, readable by the current account only."""

SOCKET_FILE_NAME: Final[str] = "control.sock"
"""Endpoint of the channel outside Windows, beside the other state files."""

DEFAULT_TIMEOUT_S: Final[float] = 30.0
"""Wait for one answer before a client gives up on the resident."""

HANDSHAKE_TIMEOUT_S: Final[float] = 5.0
"""Budget for one side to prove the shared key before its connection is dropped."""

_AUTHKEY_BYTES: Final[int] = 32
"""Length of the random key both sides prove knowledge of before any frame."""

_WINDOWS_PIPE_PREFIX: Final[str] = "\\\\.\\pipe\\"
"""Only endpoint prefix accepted on Windows, which keeps the pipe on this machine."""

_ENDPOINT_DIGEST_CHARS: Final[int] = 12
"""Digest characters of the state directory that make one pipe name unique."""

_CONNECT_POLL_S: Final[float] = 0.1
"""Wait between two attempts to reach a resident that is still starting."""

_ICACLS_TIMEOUT_S: Final[float] = 10.0
"""Budget for the one ``icacls`` call restricting the key file."""

_SHARED_ACCOUNT_SIDS: Final[tuple[str, ...]] = ("*S-1-5-18", "*S-1-5-32-544", "*S-1-5-32-545", "*S-1-5-11", "*S-1-1-0")
"""SYSTEM, Administrators, Users, Authenticated Users and Everyone, removed even when granted explicitly."""

_TEMPORARY_SUFFIX: Final[str] = ".tmp"
"""Ending of the file an instance record is written to before it replaces the record."""

TOO_MANY_CONNECTIONS: Final[str] = "too_many_connections"
"""Reason returned to a client the server has no connection slot for."""

_MAX_CONNECTIONS: Final[int] = 32
"""Clients served at once; one open panel holds 3 connections and takes up to 3 more while it works."""

_UNREADABLE_FRAME: Final[str] = "The frame is not a valid control request"
"""Reason returned for a frame that is not the documented request document."""

_REMOTE_ENDPOINT: Final[str] = "A control endpoint must name a pipe on this machine"
"""Refusal raised for an endpoint pointing at another computer."""

_SUBSCRIBE_KIND: Final[str] = "subscribe"
"""Command turning the connection that sent it into an event stream."""

_HANDLER_FAILED: Final[str] = "The resident could not complete the command"
"""Reason returned when the owner of the state raised instead of answering."""

_PARTS_FIELD: Final[str] = "parts"
"""Field of the frame that announces how many following frames together hold one answer."""

_UNREADABLE_ANSWER: Final[str] = "The resident answered with an unreadable frame"
"""Reason raised when an answer is not the documented response document."""

_REQUEST_TOO_LARGE_REASON: Final[str] = "request_too_large"
"""Machine-readable reason of a request refused before it was sent."""

_ACCEPT_JOIN_S: Final[float] = 5.0
"""Wait for the accept thread to notice that the server is closing."""

_FLUSH_JOIN_S: Final[float] = 2.0
"""Wait for a connection in the middle of an answer before the server drops it."""

_NO_CONNECTION: Final[str] = "The resident did not accept a connection in time"
"""Reason raised when the endpoint never opened within the client's budget."""

_NO_HANDSHAKE: Final[str] = "The resident did not complete the key exchange"
"""Reason raised when the shared key was never proved on a fresh connection."""

_COMMAND_ID_BYTES: Final[int] = 8
"""Random bytes making one client-generated command identifier unique."""

_NO_RESULT: Final[Mapping[str, object]] = MappingProxyType({})
"""Result of a command that answers with nothing but its acceptance."""

_RESIDENT_CHECK: Final[str] = "Check the resident, History and log before retrying; the command may have executed"
"""Recovery hint when the channel cannot confirm the command outcome."""


class ControlErrorCode(StrEnum):
    """Reason one control command was refused, carried by every failed response."""

    STALE_INSTANCE = "stale_instance"
    UNKNOWN_COMMAND = "unknown_command"
    INVALID_PAYLOAD = "invalid_payload"
    STALE_PREVIEW = "stale_preview"
    CONFLICT = "conflict"
    ALREADY_PROCESSING = "already_processing"
    REFUSED = "refused"
    INTERNAL = "internal"


class ControlError(AniShiftError):
    """Raised when the local control channel cannot deliver or complete a command."""

    def __init__(
        self,
        message: str,
        *,
        code: ControlErrorCode = ControlErrorCode.INTERNAL,
        reason: str = "",
        answered: bool = False,
        details: Mapping[str, object] | None = None,
    ) -> None:
        """Carry the protocol reason and whether the channel received an answer."""
        super().__init__(
            context=ErrorContext(
                code=ErrorCode.IO_ERROR,
                message=message,
                suggestion="" if answered else _RESIDENT_CHECK,
                details=dict(details or {}),
            )
        )
        self.code: ControlErrorCode = code
        self.reason: str = reason
        self.answered: bool = answered

    @property
    def connection_lost(self) -> bool:
        """Whether the connection that raised this error can no longer carry another command."""
        if self.reason == TOO_MANY_CONNECTIONS:
            return True
        return not self.answered and self.reason != _REQUEST_TOO_LARGE_REASON


@dataclass(frozen=True, slots=True)
class ControlRequest:
    """One validated command a client asked the resident to perform."""

    command_id: str
    kind: str
    payload: Mapping[str, object]
    instance_id: str | None = None
    session_id: str | None = None


@dataclass(frozen=True, slots=True)
class ControlResponse:
    """Outcome the resident returns for exactly one request."""

    ok: bool
    result: Mapping[str, object] = _NO_RESULT
    code: ControlErrorCode | None = None
    message: str = ""
    reason: str = ""
    details: Mapping[str, object] = _NO_RESULT

    @classmethod
    def succeeded(cls, result: Mapping[str, object] | None = None) -> ControlResponse:
        """Return an accepted response carrying *result*."""
        return cls(ok=True, result=result if result is not None else _NO_RESULT)

    @classmethod
    def refused(
        cls, code: ControlErrorCode, message: str, reason: str = "", *, details: Mapping[str, object] | None = None
    ) -> ControlResponse:
        """Return a refused response naming why the command was not performed."""
        return cls(
            ok=False, result=_NO_RESULT, code=code, message=message, reason=reason, details=details or _NO_RESULT
        )


@dataclass(frozen=True, slots=True)
class InstanceRecord:
    """Identity of the resident that last took the lock on one state directory."""

    instance_id: str
    pid: int
    endpoint: str
    started_at: str


def control_endpoint(state_dir: Path) -> str:
    """Return the endpoint the resident owning *state_dir* listens on."""
    digest: str = sha256(str(state_dir.resolve()).casefold().encode("utf-8")).hexdigest()
    if is_windows():
        return f"{_WINDOWS_PIPE_PREFIX}anishift-{digest[:_ENDPOINT_DIGEST_CHARS]}"
    return str(state_dir / SOCKET_FILE_NAME)


def ensure_authkey(state_dir: Path) -> bytes:
    """Return the shared key of *state_dir*, creating it for this account when absent."""
    path: Path = state_dir / KEY_FILE_NAME
    state_dir.mkdir(parents=True, exist_ok=True)
    try:
        descriptor: int = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        return _read_authkey(path)
    key: bytes = os.urandom(_AUTHKEY_BYTES)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(key)
    _restrict_to_current_user(path)
    return key


def write_instance(state_dir: Path, record: InstanceRecord) -> None:
    """Record the running resident atomically beside its lock."""
    state_dir.mkdir(parents=True, exist_ok=True)
    path: Path = state_dir / INSTANCE_FILE_NAME
    temporary: Path = path.with_name(f"{path.name}{_TEMPORARY_SUFFIX}")
    document: dict[str, object] = {
        "instance_id": record.instance_id,
        "pid": record.pid,
        "endpoint": record.endpoint,
        "started_at": record.started_at,
    }
    temporary.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8", newline="\n")
    safe_replace(temporary, path)


def read_instance(state_dir: Path) -> InstanceRecord | None:
    """Return the recorded resident, or ``None`` when nothing readable was recorded."""
    try:
        document: object = json.loads((state_dir / INSTANCE_FILE_NAME).read_text(encoding="utf-8"))
    except OSError, UnicodeDecodeError, json.JSONDecodeError:
        return None
    if not isinstance(document, dict):
        return None
    instance_id: object = document.get("instance_id")
    pid: object = document.get("pid")
    endpoint: object = document.get("endpoint")
    started_at: object = document.get("started_at")
    if not isinstance(instance_id, str) or not isinstance(endpoint, str):
        return None
    if not isinstance(pid, int) or isinstance(pid, bool) or not isinstance(started_at, str):
        return None
    return InstanceRecord(instance_id=instance_id, pid=pid, endpoint=endpoint, started_at=started_at)


def remove_instance(state_dir: Path) -> None:
    """Drop the instance record, so a stopped resident stops naming itself."""
    try:
        (state_dir / INSTANCE_FILE_NAME).unlink(missing_ok=True)
    except OSError:
        logger.debug("Could not remove the control instance record")


def connect(state_dir: Path, *, timeout_s: float = DEFAULT_TIMEOUT_S) -> ControlClient | None:
    """Return a client of the resident owning *state_dir*, or ``None`` when none answers."""
    record: InstanceRecord | None = read_instance(state_dir)
    if record is None:
        return None
    key_path: Path = state_dir / KEY_FILE_NAME
    if not key_path.is_file():
        return None
    try:
        return ControlClient(record.endpoint, _read_authkey(key_path), timeout_s=timeout_s)
    except OSError, AuthenticationError, ControlError:
        return None


def connect_or_start(
    state_dir: Path,
    *,
    spawn: Callable[[], None],
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> ControlClient:
    """Reach the resident of *state_dir*, starting exactly one when none answers."""
    running: ControlClient | None = connect(state_dir, timeout_s=timeout_s)
    if running is not None:
        return running
    spawn()
    deadline: float = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        started: ControlClient | None = connect(state_dir, timeout_s=timeout_s)
        if started is not None:
            return started
        time.sleep(_CONNECT_POLL_S)
    msg = "The resident did not answer after it was started"
    raise ControlError(msg, code=ControlErrorCode.REFUSED)


class ControlServer:
    """Accepts authenticated local clients and answers their validated JSON frames."""

    def __init__(  # noqa: PLR0913
        self,
        endpoint: str,
        authkey: bytes,
        handler: Callable[[ControlRequest], ControlResponse],
        *,
        max_connections: int = _MAX_CONNECTIONS,
        handshake_timeout_s: float = HANDSHAKE_TIMEOUT_S,
        on_disconnect: Callable[[str], None] | None = None,
    ) -> None:
        """Bind *endpoint* for this account and start accepting clients."""
        _require_local_endpoint(endpoint)
        self._endpoint: str = endpoint
        self._authkey: bytes = authkey
        self._handler: Callable[[ControlRequest], ControlResponse] = handler
        self._max_connections: int = max_connections
        self._handshake_timeout_s: float = handshake_timeout_s
        self._on_disconnect: Callable[[str], None] | None = on_disconnect
        self._lock: threading.Lock = threading.Lock()
        self._served: list[_ServedConnection] = []
        self._closing: threading.Event = threading.Event()
        self._listener: ipc.Listener = ipc.Listener(endpoint)
        self._accepting: threading.Thread = threading.Thread(
            target=self._accept_loop,
            name="anishift-control",
            daemon=True,
        )
        self._accepting.start()

    def broadcast(self, event: Mapping[str, object], terminal: bool = False) -> None:
        """Hand one event to every subscriber, keeping a terminal one through an overflow."""
        frame: dict[str, object] = {"v": PROTOCOL_VERSION, **event}
        with self._lock:
            subscribers: tuple[_ServedConnection, ...] = tuple(item for item in self._served if item.subscribed)
        for subscriber in subscribers:
            subscriber.publish(frame, terminal)

    def close(self) -> None:
        """Stop accepting, drop every connection and join the channel's threads."""
        if self._closing.is_set():
            return
        self._closing.set()
        self._wake_accept()
        self._accepting.join(timeout=_ACCEPT_JOIN_S)
        with self._lock:
            served: tuple[_ServedConnection, ...] = tuple(self._served)
            self._served.clear()
        for item in served:
            item.settle(_FLUSH_JOIN_S)
            item.close()
        try:
            self._listener.close()
        except OSError:
            logger.debug("Control listener was already closed")

    def _accept_loop(self) -> None:
        while not self._closing.is_set():
            try:
                accepted: ChannelConnection = self._listener.accept()
            except OSError:
                if self._closing.is_set():
                    return
                logger.warning("The control listener refused one client")
                continue
            if self._closing.is_set():
                accepted.close()
                return
            threading.Thread(
                target=self._greet,
                args=(accepted,),
                name="anishift-control-client",
                daemon=True,
            ).start()

    def _greet(self, accepted: ChannelConnection) -> None:
        try:
            _prove_key(accepted, self._authkey, self._handshake_timeout_s, listening=True)
        except AuthenticationError:
            logger.warning("Refused a control client that proved no key")
            _close_quietly(accepted)
            return
        except EOFError, OSError:
            logger.debug("A control client left before it proved the shared key")
            _close_quietly(accepted)
            return
        self._admit(accepted)

    def _admit(self, accepted: ChannelConnection) -> None:
        served = _ServedConnection(accepted)
        with self._lock:
            admitted: bool = len(self._served) < self._max_connections
            if admitted:
                self._served.append(served)
        if not admitted:
            logger.warning("Refused a control client over the connection limit")
            message: str = "The resident already serves its maximum number of clients"
            served.send(_error_frame("", ControlErrorCode.REFUSED, message, TOO_MANY_CONNECTIONS))
            served.close()
            return
        self._serve(served)

    def _serve(self, served: _ServedConnection) -> None:
        try:
            while not self._closing.is_set():
                raw: bytes | None = served.receive()
                if raw is None:
                    return
                if not self._answer(served, raw):
                    return
        finally:
            self._forget(served)
            served.close()

    def _answer(self, served: _ServedConnection, raw: bytes) -> bool:
        request: ControlRequest | None = _decode_request(raw)
        if request is None:
            return served.answer(lambda: _error_frame("", ControlErrorCode.INVALID_PAYLOAD, _UNREADABLE_FRAME))
        if request.kind == _SUBSCRIBE_KIND:
            return served.subscribe(_result_frame(request.command_id, {"subscribed": True}))
        authenticated: ControlRequest = replace(request, session_id=served.session_id)
        return served.start_answer(lambda: self._respond(authenticated))

    def _respond(self, request: ControlRequest) -> Mapping[str, object]:
        try:
            response: ControlResponse = self._handler(request)
        except Exception as problem:  # noqa: BLE001 - one boundary keeping a faulty command off the channel
            logger.warning(
                "A control handler failed",
                command_kind=request.kind,
                command_id=request.command_id,
                error_class=type(problem).__name__,
                reason=ControlErrorCode.INTERNAL.value,
            )
            return _error_frame(request.command_id, ControlErrorCode.INTERNAL, _HANDLER_FAILED)
        return _response_frame(request.command_id, response)

    def _forget(self, served: _ServedConnection) -> None:
        with self._lock:
            if served in self._served:
                self._served.remove(served)
        if self._on_disconnect is not None:
            self._on_disconnect(served.session_id)

    def _wake_accept(self) -> None:
        try:
            waker: ChannelConnection = _connected(self._endpoint, _ACCEPT_JOIN_S)
        except OSError, ControlError:
            return
        _close_quietly(waker)


class ControlClient:
    """One client connection to a resident, used for commands or for its event stream."""

    def __init__(self, endpoint: str, authkey: bytes, *, timeout_s: float = DEFAULT_TIMEOUT_S) -> None:
        """Connect to *endpoint*, proving knowledge of *authkey* before the first frame."""
        _require_local_endpoint(endpoint)
        self._timeout_s: float = timeout_s
        self._connection: ChannelConnection = _connected(endpoint, timeout_s)
        self._subscribed: bool = False
        self._close_lock: threading.Lock = threading.Lock()
        try:
            _prove_key(self._connection, authkey, timeout_s, listening=False)
        except (EOFError, OSError) as problem:
            _close_quietly(self._connection)
            raise ControlError(_NO_HANDSHAKE, code=ControlErrorCode.REFUSED) from problem
        except AuthenticationError:
            _close_quietly(self._connection)
            raise

    def call(
        self,
        kind: str,
        payload: Mapping[str, object] | None = None,
        *,
        command_id: str | None = None,
        instance_id: str | None = None,
        timeout_s: float | None = None,
    ) -> Mapping[str, object]:
        """Send one command and return its result; a lost answer closes this connection for good."""
        if self._subscribed:
            msg = "A subscribed connection carries events, not commands"
            raise ControlError(msg, code=ControlErrorCode.REFUSED)
        identity: str = command_id if command_id is not None else _new_command_id()
        try:
            self._send(
                {
                    "v": PROTOCOL_VERSION,
                    "command_id": identity,
                    "instance_id": instance_id,
                    "kind": kind,
                    "payload": dict(payload) if payload is not None else {},
                }
            )
            return _accepted_result(self._receive(timeout_s), identity)
        except ControlError as problem:
            if problem.connection_lost:
                self.close()
            raise

    def subscribe(self) -> None:
        """Turn this connection into the event stream of the resident."""
        self.call(_SUBSCRIBE_KIND)
        self._subscribed = True

    def events(self) -> Iterator[Mapping[str, object]]:
        """Yield every event frame until the resident or this client closes the stream."""
        if not self._subscribed:
            msg = "Only a subscribed connection carries events"
            raise ControlError(msg, code=ControlErrorCode.REFUSED)
        while True:
            try:
                raw: bytes = self._connection.recv_bytes(maxlength=MAX_FRAME_BYTES)
            except EOFError, OSError, TypeError:
                return
            frame: Mapping[str, object] | None = _decode_frame(raw)
            if frame is not None and "event" in frame:
                yield frame

    def close(self) -> None:
        """Close the connection once, including concurrent calls."""
        with self._close_lock:
            _close_quietly(self._connection)

    def _send(self, frame: Mapping[str, object]) -> None:
        encoded: bytes = _encode_frame(frame)
        if len(encoded) > MAX_FRAME_BYTES:
            message: str = "The request exceeds the frame limit"
            raise ControlError(message, code=ControlErrorCode.REFUSED, reason=_REQUEST_TOO_LARGE_REASON)
        try:
            self._connection.send_bytes(encoded)
        except (OSError, TypeError, ValueError) as problem:
            self._raise_farewell()
            msg = "The resident closed the control connection"
            raise ControlError(msg, code=ControlErrorCode.REFUSED) from problem

    def _raise_farewell(self) -> None:
        try:
            raw: bytes = self._connection.recv_bytes(maxlength=MAX_FRAME_BYTES) if self._connection.poll() else b""
        except EOFError, OSError, TypeError:
            return
        frame: Mapping[str, object] | None = _decode_frame(raw)
        if frame is not None and frame.get("ok") is False:
            _accepted_result(frame, "")

    def _receive(self, timeout_s: float | None = None) -> Mapping[str, object]:
        frame: Mapping[str, object] = _readable_frame(self._receive_bytes(timeout_s))
        if _PARTS_FIELD not in frame:
            return frame
        parts: object = frame[_PARTS_FIELD]
        if not isinstance(parts, int):
            raise ControlError(_UNREADABLE_ANSWER, code=ControlErrorCode.INVALID_PAYLOAD)
        return _readable_frame(b"".join(self._receive_bytes(timeout_s) for _ in range(parts)))

    def _receive_bytes(self, timeout_s: float | None) -> bytes:
        try:
            if not self._connection.poll(self._timeout_s if timeout_s is None else timeout_s):
                msg = "The resident did not answer in time"
                raise ControlError(msg, code=ControlErrorCode.INTERNAL)
            return self._connection.recv_bytes(maxlength=MAX_FRAME_BYTES)
        except (EOFError, OSError, TypeError) as problem:
            msg = "The resident closed the control connection"
            raise ControlError(msg, code=ControlErrorCode.REFUSED) from problem


class _ServedConnection:
    """One accepted connection, its send lock and the bounded outbox of its events."""

    def __init__(self, connection: ChannelConnection) -> None:
        self.session_id: str = os.urandom(16).hex()
        self._connection: ChannelConnection = connection
        self._send_lock: threading.Lock = threading.Lock()
        self._close_lock: threading.Lock = threading.Lock()
        self._outbox: _EventOutbox = _EventOutbox(MAX_OUTBOX_EVENTS)
        self._pending: threading.Event = threading.Event()
        self._closed: threading.Event = threading.Event()
        self._idle: threading.Event = threading.Event()
        self._idle.set()
        self._writer: threading.Thread | None = None
        self._answers: Queue[Callable[[], Mapping[str, object]] | None] = Queue(maxsize=1)
        self._responder: threading.Thread | None = None

    @property
    def subscribed(self) -> bool:
        """Whether this connection was turned into an event stream."""
        return self._writer is not None

    def subscribe(self, acknowledgement: Mapping[str, object]) -> bool:
        """Acknowledge the subscription and only then start publishing events here."""
        if self._writer is not None:
            return self.answer(lambda: acknowledgement)
        self._writer = threading.Thread(target=self._publish_loop, name="anishift-control-events", daemon=True)
        if not self.answer(lambda: acknowledgement):
            return False
        self._writer.start()
        return True

    def answer(self, produce: Callable[[], Mapping[str, object]]) -> bool:
        """Produce one answer and send it, so a closing server does not cut it short."""
        self._idle.clear()
        try:
            return self.send(produce())
        finally:
            self._idle.set()

    def start_answer(self, produce: Callable[[], Mapping[str, object]]) -> bool:
        """Answer one command while the reader monitors the connection for disconnection."""
        try:
            self._answers.put_nowait(produce)
        except Full:
            return False
        self._idle.clear()
        if self._responder is None:
            self._responder = threading.Thread(target=self._answer_loop, daemon=True)
            self._responder.start()
        return True

    def _answer_loop(self) -> None:
        while not self._closed.is_set():
            produce: Callable[[], Mapping[str, object]] | None = self._answers.get()
            if produce is None:
                return
            self.answer(produce)

    def settle(self, timeout_s: float) -> None:
        """Wait until this connection is no longer in the middle of an answer."""
        self._idle.wait(timeout_s)

    def publish(self, frame: Mapping[str, object], terminal: bool) -> None:
        """Queue one event, replacing the pending event of the same task or state."""
        if len(_encode_frame(frame)) > MAX_FRAME_BYTES:
            logger.warning("A control event passed the frame limit")
            frame = {
                "v": PROTOCOL_VERSION,
                "event": "control_problem",
                "payload": {"reason": "event_too_large", "refresh_required": True},
            }
            terminal = True
        self._outbox.put(frame, terminal=terminal)
        self._pending.set()

    def send(self, frame: Mapping[str, object]) -> bool:
        """Write one frame, split when it passes the limit, reporting whether the connection is still usable."""
        messages: tuple[bytes, ...] = _split_frame(_encode_frame(frame))
        with self._send_lock:
            try:
                for message in messages:
                    self._connection.send_bytes(message)
            except OSError, TypeError, ValueError:
                return False
        return True

    def receive(self) -> bytes | None:
        """Read one frame, returning ``None`` when the connection ended or overflowed."""
        try:
            return self._connection.recv_bytes(maxlength=MAX_FRAME_BYTES)
        except EOFError, TypeError:
            return None
        except OSError:
            logger.warning("Dropped a control connection whose frame passed the size limit")
            return None

    def close(self) -> None:
        """Close the connection and let its event writer end."""
        self._closed.set()
        self._pending.set()
        with suppress(Full):
            self._answers.put_nowait(None)
        with self._close_lock:
            _close_quietly(self._connection)

    def _publish_loop(self) -> None:
        while not self._closed.is_set():
            self._pending.wait()
            self._pending.clear()
            for frame in self._outbox.drain():
                if self._closed.is_set() or not self.send(frame):
                    return


class _EventOutbox:
    """Latest event per task, run and state change, bounded so no client grows the queue."""

    def __init__(self, limit: int) -> None:
        self._limit: int = limit
        self._lock: threading.Lock = threading.Lock()
        self._pending: dict[tuple[str, str, str], tuple[Mapping[str, object], bool]] = {}

    def put(self, frame: Mapping[str, object], *, terminal: bool) -> None:
        """Store *frame*, replacing the pending event of the same task, run or state."""
        with self._lock:
            key: tuple[str, str, str] = _event_key(frame)
            if key not in self._pending and len(self._pending) >= self._limit:
                self._drop_expendable()
            self._pending[key] = (frame, terminal)

    def drain(self) -> tuple[Mapping[str, object], ...]:
        """Take everything queued so far, in the order the events were first seen."""
        with self._lock:
            drained: tuple[Mapping[str, object], ...] = tuple(frame for frame, _ in self._pending.values())
            self._pending.clear()
        return drained

    def _drop_expendable(self) -> None:
        oldest_progress: tuple[str, str, str] | None = next(
            (key for key, (_, terminal) in self._pending.items() if not terminal),
            None,
        )
        self._pending.pop(oldest_progress if oldest_progress is not None else next(iter(self._pending)))


def clear_endpoint(endpoint: str) -> None:
    """Remove the socket file a stopped resident left behind; a Windows pipe leaves none."""
    if is_windows() or endpoint.startswith(_WINDOWS_PIPE_PREFIX):
        return
    try:
        Path(endpoint).unlink(missing_ok=True)
    except OSError:
        logger.debug("Could not remove the control socket of a stopped resident")


def _prove_key(connection: ChannelConnection, authkey: bytes, timeout_s: float, *, listening: bool) -> None:
    guard: threading.Timer = threading.Timer(timeout_s, _close_quietly, args=(connection,))
    guard.start()
    try:
        if listening:
            ipc.deliver_challenge(connection, authkey)
            ipc.answer_challenge(connection, authkey)
        else:
            ipc.answer_challenge(connection, authkey)
            ipc.deliver_challenge(connection, authkey)
    finally:
        guard.cancel()
        guard.join()


def _connected(endpoint: str, timeout_s: float) -> ChannelConnection:
    answers: SimpleQueue[ChannelConnection | OSError] = SimpleQueue()
    abandoned: threading.Event = threading.Event()
    threading.Thread(target=_dial, args=(endpoint, answers, abandoned), daemon=True).start()
    try:
        answer: ChannelConnection | OSError = answers.get(timeout=timeout_s)
    except Empty:
        abandoned.set()
        raise ControlError(_NO_CONNECTION, code=ControlErrorCode.REFUSED) from None
    if isinstance(answer, OSError):
        raise answer
    return answer


def _dial(endpoint: str, answers: SimpleQueue[ChannelConnection | OSError], abandoned: threading.Event) -> None:
    try:
        connection: ChannelConnection = ipc.Client(endpoint)
    except OSError as problem:
        answers.put(problem)
        return
    if abandoned.is_set():
        _close_quietly(connection)
        return
    answers.put(connection)


def _close_quietly(connection: ChannelConnection) -> None:
    try:
        connection.close()
    except OSError:
        logger.debug("A control connection was already closed")


def _event_key(frame: Mapping[str, object]) -> tuple[str, str, str]:
    payload: object = frame.get("payload")
    fields: Mapping[str, object] = payload if isinstance(payload, Mapping) else {}
    if frame.get("event") == "episode_offer_partial":
        return ("episode_offer_partial", _key_text(fields.get("offer_id")), "")
    if frame.get("event") in {"episode_searching", "episode_result", "episode_batch"}:
        return (_key_text(frame.get("event")), _key_text(fields.get("command_id")), str(fields.get("key", "")))
    subject: str = _key_text(fields.get("task_id")) or _key_text(fields.get("group_id"))
    return (_key_text(frame.get("event")), _key_text(fields.get("run_id")), subject)


def _key_text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _encode_frame(frame: Mapping[str, object]) -> bytes:
    return json.dumps(frame, ensure_ascii=False).encode("utf-8")


def _split_frame(encoded: bytes) -> tuple[bytes, ...]:
    if len(encoded) <= MAX_FRAME_BYTES:
        return (encoded,)
    parts: tuple[bytes, ...] = tuple(
        encoded[start : start + MAX_FRAME_BYTES] for start in range(0, len(encoded), MAX_FRAME_BYTES)
    )
    return (_encode_frame({"v": PROTOCOL_VERSION, _PARTS_FIELD: len(parts)}), *parts)


def _readable_frame(raw: bytes) -> Mapping[str, object]:
    frame: Mapping[str, object] | None = _decode_frame(raw)
    if frame is None:
        raise ControlError(_UNREADABLE_ANSWER, code=ControlErrorCode.INVALID_PAYLOAD)
    return frame


def _decode_frame(raw: bytes) -> Mapping[str, object] | None:
    try:
        document: object = json.loads(raw.decode("utf-8"))
    except UnicodeDecodeError, json.JSONDecodeError:
        return None
    if not isinstance(document, dict) or document.get("v") != PROTOCOL_VERSION:
        return None
    return document


def _decode_request(raw: bytes) -> ControlRequest | None:
    frame: Mapping[str, object] | None = _decode_frame(raw)
    if frame is None:
        return None
    command_id: object = frame.get("command_id")
    kind: object = frame.get("kind")
    payload: object = frame.get("payload", {})
    instance_id: object = frame.get("instance_id")
    if not isinstance(command_id, str) or not command_id or not isinstance(kind, str) or not kind:
        return None
    if not isinstance(payload, dict) or not all(isinstance(key, str) for key in payload):
        return None
    if instance_id is not None and not isinstance(instance_id, str):
        return None
    return ControlRequest(command_id=command_id, kind=kind, payload=payload, instance_id=instance_id)


def _response_frame(command_id: str, response: ControlResponse) -> dict[str, object]:
    if response.ok:
        return _result_frame(command_id, response.result)
    code: ControlErrorCode = response.code if response.code is not None else ControlErrorCode.INTERNAL
    frame: dict[str, object] = _error_frame(command_id, code, response.message, response.reason)
    if response.details:
        frame["details"] = dict(response.details)
    return frame


def _result_frame(command_id: str, result: Mapping[str, object]) -> dict[str, object]:
    return {"v": PROTOCOL_VERSION, "command_id": command_id, "ok": True, "result": dict(result)}


def _error_frame(command_id: str, code: ControlErrorCode, message: str, reason: str = "") -> dict[str, object]:
    return {
        "v": PROTOCOL_VERSION,
        "command_id": command_id,
        "ok": False,
        "error": {"code": code.value, "message": message, "reason": reason},
    }


def _accepted_result(frame: Mapping[str, object], command_id: str) -> Mapping[str, object]:
    answered_id: object = frame.get("command_id")
    if answered_id != command_id and not (answered_id == "" and frame.get("ok") is False):
        msg = "The resident answered a different command"
        raise ControlError(msg, code=ControlErrorCode.INVALID_PAYLOAD)
    if frame.get("ok") is not True:
        error: object = frame.get("error")
        code: str = error.get("code", "") if isinstance(error, dict) else ""
        message: str = error.get("message", "") if isinstance(error, dict) else ""
        reason: object = error.get("reason", "") if isinstance(error, dict) else ""
        details: object = frame.get("details")
        raise ControlError(
            message or "The resident refused the command",
            code=_error_code(code),
            reason=reason if isinstance(reason, str) else "",
            answered=True,
            details=details if isinstance(details, dict) else None,
        )
    result: object = frame.get("result")
    if not isinstance(result, dict):
        msg = "The resident answered without a result document"
        raise ControlError(msg, code=ControlErrorCode.INVALID_PAYLOAD, answered=True)
    return result


def _error_code(value: str) -> ControlErrorCode:
    try:
        return ControlErrorCode(value)
    except ValueError:
        return ControlErrorCode.INTERNAL


def _new_command_id() -> str:
    return f"cmd-{os.urandom(_COMMAND_ID_BYTES).hex()}"


def _require_local_endpoint(endpoint: str) -> None:
    if is_windows() and not endpoint.startswith(_WINDOWS_PIPE_PREFIX):
        raise ControlError(_REMOTE_ENDPOINT, code=ControlErrorCode.REFUSED)


def _read_authkey(path: Path) -> bytes:
    try:
        key: bytes = path.read_bytes()
    except OSError as problem:
        msg = "The control key file cannot be read"
        raise ControlError(msg, code=ControlErrorCode.INTERNAL) from problem
    if len(key) != _AUTHKEY_BYTES:
        msg = "The control key file does not hold a complete key"
        raise ControlError(msg, code=ControlErrorCode.INTERNAL)
    return key


def _restrict_to_current_user(path: Path) -> None:
    if not is_windows():
        return
    account: str | None = os.environ.get("USERNAME")
    if not account:
        logger.warning("Left the control key with inherited permissions; no account name was set")
        return
    command: list[str] = [
        "icacls",
        str(path),
        "/inheritance:r",
        "/grant:r",
        f"{account}:F",
        "/remove:g",
        *_SHARED_ACCOUNT_SIDS,
    ]
    try:
        completed: subprocess.CompletedProcess[bytes] = subprocess.run(  # noqa: S603 - argv built here
            command,
            capture_output=True,
            timeout=_ICACLS_TIMEOUT_S,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError, subprocess.SubprocessError:
        logger.warning("Could not restrict the control key to the current account")
        return
    if completed.returncode != 0:
        logger.warning("Restricting the control key reported a failure", exit_code=completed.returncode)
