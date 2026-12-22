"""Keep the last raw AniList answers of one kind on disk, one file per entry."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import threading
import time
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from anishift.utils.logger import get_logger

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

__all__ = ["SAVED_ANSWERS", "SavedAnswer", "SavedAnswers"]

logger = get_logger(__name__)

# ── Constants ─────────────────────────────────────────────────────────────────

SAVED_ANSWERS: Final[int] = 256
"""Most entries kept of one kind; the ones saved longest ago are deleted first."""

_PROVIDER: Final[str] = "saved_catalog"
"""Provider name of the copy in diagnostics."""

_ABANDONED_AFTER_S: Final[float] = 60.0
"""Age of a temporary file no live process still writes, because one write takes milliseconds."""


# ── Types ─────────────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class SavedAnswer:
    """One raw answer and the moment it was saved."""

    value: Any
    saved_at: datetime


# ── Answers ───────────────────────────────────────────────────────────────────


class SavedAnswers:
    """Files of one answer kind; a failed write or an unreadable file is logged and never raised."""

    def __init__(
        self,
        directory: Path,
        kind: str,
        query: str,
        *,
        limit: int = SAVED_ANSWERS,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """Bind one kind to *directory* and delete abandoned writes; an answer to another *query* counts as absent."""
        self._directory: Path = directory
        self._kind: str = kind
        self._query: str = hashlib.sha256(query.encode()).hexdigest()[:16]
        self._limit: int = limit
        self._clock: Callable[[], float] = clock
        self._name: re.Pattern[str] = re.compile(rf"{re.escape(kind)}-([1-9]\d*)\.json")
        self._lock: threading.Lock = threading.Lock()
        self._sweep()

    def save(self, answers: Mapping[int, object]) -> None:
        """Replace the saved answers of the given entries, then delete the oldest files over the limit."""
        moment: str = datetime.fromtimestamp(self._clock(), UTC).isoformat()
        failures: list[str] = []
        with self._lock:
            for anilist_id, answer in answers.items():
                document: dict[str, object] = {"query": self._query, "saved_at": moment, "answer": answer}
                try:
                    self._write(anilist_id, document)
                except (OSError, ValueError, TypeError, RecursionError) as error:
                    failures.append(type(error).__name__)
            failures.extend(self._prune())
        if failures:
            logger.warning(
                "AniList answers not saved",
                provider=_PROVIDER,
                kind=self._kind,
                failed=len(failures),
                error_classes=sorted(set(failures)),
            )

    def read(self, anilist_id: int) -> SavedAnswer | None:
        """Return the saved answer of one entry, or None when it is absent or unreadable."""
        raw: bytes | None = self._bytes(anilist_id)
        return None if raw is None else self._decoded(raw)

    def absent(self, anilist_id: int) -> bool:
        """Return whether no usable answer of one entry exists, False for a file that only cannot be opened now."""
        try:
            with self._lock:
                raw: bytes = self._path(anilist_id).read_bytes()
        except FileNotFoundError:
            return True
        except OSError as error:
            self._unreadable(error)
            return False
        return self._decoded(raw) is None

    def ids(self, mentioning: int | None = None) -> tuple[int, ...]:
        """Return the saved entries in ascending order, only those whose answer holds the node *mentioning*."""
        found: list[int] = sorted(self._files())
        if mentioning is None:
            return tuple(found)
        node: re.Pattern[bytes] = re.compile(rb'"id":%d[,}]' % mentioning)
        return tuple(item for item in found if (raw := self._bytes(item)) is not None and node.search(raw))

    def _path(self, anilist_id: int) -> Path:
        return self._directory / f"{self._kind}-{anilist_id}.json"

    def _files(self) -> dict[int, Path]:
        try:
            return {
                int(match.group(1)): path
                for path in self._directory.iterdir()
                if (match := self._name.fullmatch(path.name)) is not None
            }
        except FileNotFoundError:
            return {}
        except OSError as error:
            self._unreadable(error)
            return {}

    def _bytes(self, anilist_id: int) -> bytes | None:
        try:
            with self._lock:
                return self._path(anilist_id).read_bytes()
        except FileNotFoundError:
            return None
        except OSError as error:
            self._unreadable(error)
            return None

    def _decoded(self, raw: bytes) -> SavedAnswer | None:
        try:
            document: Any = json.loads(raw)
            query: object = document["query"]
            answer: SavedAnswer = SavedAnswer(
                document["answer"], datetime.fromisoformat(document["saved_at"]).astimezone(UTC)
            )
        except (ValueError, KeyError, TypeError, OverflowError, RecursionError) as error:
            self._unreadable(error)
            return None
        return answer if query == self._query else None

    def _unreadable(self, error: Exception) -> None:
        logger.warning(
            "Saved AniList answer unreadable", provider=_PROVIDER, kind=self._kind, error_class=type(error).__name__
        )

    def _write(self, anilist_id: int, document: Mapping[str, object]) -> None:
        self._directory.mkdir(parents=True, exist_ok=True)
        body: bytes = json.dumps(document, separators=(",", ":")).encode()
        descriptor, name = tempfile.mkstemp(prefix=f"{self._kind}-{anilist_id}.", suffix=".tmp", dir=self._directory)
        temporary: Path = Path(name)
        try:
            with os.fdopen(descriptor, "wb") as file:
                file.write(body)
            temporary.replace(self._path(anilist_id))
        except OSError:
            # The write already failed with the error the caller logs; a leftover file is never read.
            with suppress(OSError):
                temporary.unlink(missing_ok=True)
            raise

    def _sweep(self) -> None:
        name: re.Pattern[str] = re.compile(rf"{re.escape(self._kind)}-[1-9]\d*\.\w+\.tmp")
        failures: list[str] = []
        try:
            written: list[Path] = [path for path in self._directory.iterdir() if name.fullmatch(path.name)]
        except FileNotFoundError:
            return
        except OSError as error:
            self._unreadable(error)
            return
        for path in written:
            try:
                if time.time() - path.stat().st_mtime > _ABANDONED_AFTER_S:
                    path.unlink()
            except FileNotFoundError:
                # Another process finished or deleted this file after the listing.
                continue
            except OSError as error:
                failures.append(type(error).__name__)
        if failures:
            logger.warning(
                "Abandoned AniList answers not deleted",
                provider=_PROVIDER,
                kind=self._kind,
                failed=len(failures),
                error_classes=sorted(set(failures)),
            )

    def _prune(self) -> list[str]:
        files: dict[int, Path] = self._files()
        if len(files) <= self._limit:
            return []
        failures: list[str] = []
        ages: list[tuple[int, Path]] = []
        for path in files.values():
            try:
                ages.append((path.stat().st_mtime_ns, path))
            except FileNotFoundError:
                # Another process prunes the same directory, so the file is already gone.
                continue
            except OSError as error:
                failures.append(type(error).__name__)
        for _, path in sorted(ages)[: max(0, len(ages) - self._limit)]:
            try:
                path.unlink(missing_ok=True)
            except OSError as error:
                failures.append(type(error).__name__)
        return failures
