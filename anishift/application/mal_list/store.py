"""Files of the owner's MyAnimeList list: a copy that can be read from MAL again and a queue that cannot."""

from __future__ import annotations

import os
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Final, Literal

from anishift.application.control_views import cached_adapter
from anishift.application.mal_list.ids import Ids
from anishift.application.mal_list.types import EntryKey, Notice, Pending
from anishift.platform.private_dir import PrivateDirectoryError, restrict_directory
from anishift.services.mal import MalEntry, MalKind
from anishift.utils.logger import get_logger
from anishift.utils.safe_fs import safe_replace

__all__ = ["KindCopy", "ListCopy", "MalListStore", "Queue"]

logger = get_logger(__name__)

# ── Constants ─────────────────────────────────────────────────────────────────

_COPY_FILE: Final[str] = "list.json"
"""Entries of both lists as MAL last returned them."""

_QUEUE_FILE: Final[str] = "queue.json"
"""Changes MAL has not confirmed and the last notices."""

_IDS_FILE: Final[str] = "ids.json"
"""Pairs of MyAnimeList and AniList numbers and the downloaded titles outside the list."""

_NOTICE_LIMIT: Final[int] = 20
"""Notices kept for a panel that was closed when they appeared."""


# ── Types ─────────────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class KindCopy:
    """Complete list of one kind with the moment its reading began."""

    read_at: datetime
    entries: Mapping[int, MalEntry] = field(repr=False)


@dataclass(frozen=True, slots=True)
class ListCopy:
    """Every read list of one MAL account."""

    account: int
    lists: Mapping[MalKind, KindCopy]
    schema_version: Literal[2] = 2

    def entries(self, kind: MalKind) -> Mapping[int, MalEntry]:
        """Return the entries of *kind*, none before its first reading."""
        copy: KindCopy | None = self.lists.get(kind)
        return {} if copy is None else copy.entries

    def with_entry(self, entry: MalEntry) -> ListCopy:
        """Return the copy with one current *entry*; a list never read stays unread."""
        kind: MalKind = entry.title.kind
        copy: KindCopy | None = self.lists.get(kind)
        if copy is None:
            return self
        entries: dict[int, MalEntry] = dict(copy.entries)
        if entry.listed is None:
            entries.pop(entry.title.mal_id, None)
        else:
            entries[entry.title.mal_id] = entry
        return replace(self, lists={**self.lists, kind: replace(copy, entries=entries)})


@dataclass(frozen=True, slots=True)
class Queue:
    """Waiting changes of one MAL account, at most one for each entry, and the last notices."""

    account: int | None = None
    items: tuple[Pending, ...] = ()
    notices: tuple[Notice, ...] = ()
    schema_version: Literal[1] = 1

    def find(self, key: EntryKey) -> Pending | None:
        """Return the waiting change of one entry."""
        return next((item for item in self.items if item.key == key), None)

    def with_items(self, items: Iterable[Pending]) -> Queue:
        """Return the queue with each of *items* in the place of the waiting change of the same entry."""
        merged: dict[EntryKey, Pending] = {item.key: item for item in self.items}
        merged |= {item.key: item for item in items}
        return replace(self, items=tuple(merged.values()))

    def without(self, keys: Collection[EntryKey]) -> Queue:
        """Return the queue without the changes of *keys*."""
        return replace(self, items=tuple(item for item in self.items if item.key not in keys))

    def with_notice(self, notice: Notice) -> Queue:
        """Return the queue with one more notice, dropping the oldest above the limit."""
        # The moment keeps the numbers growing after a cleared or damaged queue, which forgets the last one.
        moment: int = int(notice.at.timestamp() * 1000)
        number: int = max(moment, *(other.number + 1 for other in self.notices), 1)
        return replace(self, notices=(*self.notices, replace(notice, number=number))[-_NOTICE_LIMIT:])

    def seen(self, number: int) -> Queue:
        """Return the queue without the notices up to *number*."""
        return replace(self, notices=tuple(notice for notice in self.notices if notice.number > number))


# ── Files ─────────────────────────────────────────────────────────────────────


class MalListStore:
    """Keep the copy and the queue in one private *directory*; every failed read or write is an ``OSError``."""

    def __init__(self, directory: Path) -> None:
        self._directory: Path = directory

    def load_copy(self) -> ListCopy | None:
        """Return the stored copy, or ``None`` when there is none to use and MAL has to be read again."""
        try:
            return cached_adapter(ListCopy).validate_json((self._directory / _COPY_FILE).read_bytes(), strict=True)
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as error:
            logger.warning("The copy of the MAL list is unusable", reason=type(error).__name__)
            return None

    def load_queue(self) -> Queue | None:
        """Return the stored queue, or ``None`` when its damaged file was set aside under another name."""
        path: Path = self._directory / _QUEUE_FILE
        try:
            data: bytes = path.read_bytes()
        except FileNotFoundError:
            return Queue()
        try:
            return cached_adapter(Queue).validate_json(data, strict=True)
        except ValueError:
            logger.error("The MAL change queue is damaged and was set aside")  # noqa: TRY400 - the cause quotes titles
        safe_replace(path, path.with_name(f"queue-damaged-{path.stat().st_mtime_ns}.json"))
        return None

    def load_ids(self) -> Ids:
        """Return the stored numbers, or none when the file is unusable; only the hidden titles are lost for good."""
        try:
            return cached_adapter(Ids).validate_json((self._directory / _IDS_FILE).read_bytes(), strict=True)
        except FileNotFoundError:
            return Ids()
        except (OSError, ValueError) as error:
            logger.warning("The numbers of downloaded titles are unusable", reason=type(error).__name__)
            return Ids()

    def save_copy(self, copy: ListCopy) -> None:
        """Replace the copy in one step."""
        self._write(_COPY_FILE, cached_adapter(ListCopy).dump_json(copy))

    def save_queue(self, queue: Queue) -> None:
        """Replace the queue in one step."""
        self._write(_QUEUE_FILE, cached_adapter(Queue).dump_json(queue))

    def save_ids(self, ids: Ids) -> None:
        """Replace the numbers in one step."""
        self._write(_IDS_FILE, cached_adapter(Ids).dump_json(ids))

    def clear(self) -> None:
        """Remove the queue, the copy and the numbers."""
        for name in (_QUEUE_FILE, _COPY_FILE, _IDS_FILE):
            (self._directory / name).unlink(missing_ok=True)

    def _write(self, name: str, data: bytes) -> None:
        path: Path = self._directory / name
        if not self._directory.is_dir():
            self._directory.mkdir(parents=True)
            try:
                restrict_directory(self._directory)
            except PrivateDirectoryError as error:
                self._directory.rmdir()
                message: str = "The MAL directory could not be restricted"
                raise OSError(message) from error
        temporary: Path = path.with_name(f"{name}.tmp")
        with temporary.open("wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        safe_replace(temporary, path)
