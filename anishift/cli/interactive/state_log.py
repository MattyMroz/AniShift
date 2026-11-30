"""Last entries of the JSON application log, styled like the logger's console output."""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Callable
from datetime import datetime
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, BinaryIO, Final

from anishift.utils.logger.handlers.console import _build_message

if TYPE_CHECKING:
    from pathlib import Path

    from rich.text import Text

__all__ = ["LOG_EMPTY", "LOG_UNREADABLE", "LogTail"]

# ── Constants ─────────────────────────────────────────────────────────────────

_TAIL_BYTES: Final[int] = 512 * 1024
"""Most bytes read from the end of the log, so a large file costs as much as a small one."""

_TAIL_ENTRIES: Final[int] = 500
"""Most entries the log view keeps, newest last."""

_POLL_S: Final[float] = 0.5
"""Pause between two checks of the log size."""

LOG_EMPTY: Final[str] = "Log jest pusty"
"""Only line of the log view when the file is missing or has no readable entry."""

LOG_UNREADABLE: Final[str] = "Nie mogę odczytać logu"
"""Only line of the log view when the file exists but cannot be read."""

# ── Entries ───────────────────────────────────────────────────────────────────


def _tail_entries(file: BinaryIO, size: int) -> tuple[Text, ...]:
    start: int = max(size - _TAIL_BYTES, 0)
    file.seek(start)
    lines: list[bytes] = [line for line in file.read(size - start).split(b"\n")[1 if start else 0 :] if line.strip()]
    return tuple(entry for line in lines[-_TAIL_ENTRIES:] if (entry := _entry(line)) is not None)


def _entry(line: bytes) -> Text | None:
    try:
        payload: object = json.loads(line)
    except ValueError:
        return None
    record: object = payload.get("record") if isinstance(payload, dict) else None
    console: dict[str, Any] | None = _console_record(record) if isinstance(record, dict) else None
    return None if console is None else _build_message(console)


def _console_record(record: dict[str, Any]) -> dict[str, Any] | None:
    time: object = record.get("time")
    level: object = record.get("level")
    extra: object = record.get("extra", {})
    stamp: object = time.get("repr") if isinstance(time, dict) else None
    if not isinstance(stamp, str) or not isinstance(level, dict) or not isinstance(level.get("name"), str):
        return None
    if not isinstance(record.get("message"), str) or not isinstance(extra, dict):
        return None
    if not isinstance(extra.get("logger_name", ""), str):
        return None
    try:
        moment: datetime = datetime.fromisoformat(stamp)
    except ValueError:
        return None
    return {**record, "time": moment, "level": SimpleNamespace(**level)}


# ── Follower ──────────────────────────────────────────────────────────────────


class LogTail:
    """Reread the end of the log on its own thread whenever its size changes, and ask the panel to repaint."""

    def __init__(self, path: Path, changed: Callable[[], None]) -> None:
        self._path: Path = path
        self._changed: Callable[[], None] = changed
        self._lock: threading.Lock = threading.Lock()
        self._stop: threading.Event = threading.Event()
        self._seen: tuple[int, str] | None = None
        self._entries: tuple[Text, ...] | None = None
        threading.Thread(target=self._follow, name="anishift-log", daemon=True).start()

    def close(self) -> None:
        """Stop following the file."""
        self._stop.set()

    def entries(self) -> tuple[Text, ...] | None:
        """Return the last read entries, oldest first, or ``None`` before the first read."""
        with self._lock:
            return self._entries

    def problem(self) -> str:
        """Return why the last read failed, or an empty string."""
        with self._lock:
            return "" if self._seen is None else self._seen[1]

    def _follow(self) -> None:
        while not self._stop.is_set():
            self._read()
            self._stop.wait(_POLL_S)

    def _read(self) -> None:
        seen: tuple[int, str] = (0, "")
        entries: tuple[Text, ...] = ()
        try:
            with self._path.open("rb") as file:
                seen = (file.seek(0, os.SEEK_END), "")
                if seen != self._seen:
                    entries = _tail_entries(file, seen[0])
        except FileNotFoundError:
            seen = (0, "")
        except OSError:
            seen = (0, LOG_UNREADABLE)
        if seen == self._seen or self._stop.is_set():
            return
        with self._lock:
            self._seen, self._entries = seen, entries
        self._changed()
