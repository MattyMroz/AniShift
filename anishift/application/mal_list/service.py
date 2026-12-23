"""The owner's MyAnimeList list in the resident: its copy, its waiting changes and the one thread that talks to MAL."""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from concurrent.futures import Future
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Final

from anishift.application.mal_list.ids import Ids
from anishift.application.mal_list.local import LocalEntry, LocalTitles, local_titles
from anishift.application.mal_list.merge import Comparison, compared, rebased, rows
from anishift.application.mal_list.rules import added, edited, has_exactly, queued, same_fields, target, with_edit
from anishift.application.mal_list.store import KindCopy, ListCopy, MalListStore, Queue
from anishift.application.mal_list.texts import NOTIFICATION_TITLE, login_text, notice_text, other_account_text
from anishift.application.mal_list.types import (
    Attempt,
    Edit,
    EntryChange,
    EntryEdit,
    EntryKey,
    KindStatus,
    ListChanged,
    ListConnection,
    ListPage,
    ListRefusal,
    ListRow,
    ListStatus,
    LocalFacts,
    MalListError,
    Notice,
    NoticeCode,
    Pending,
)
from anishift.services.catalog import ArmCatalog, TitleCatalogError
from anishift.services.mal import (
    MalAnswer,
    MalChange,
    MalClient,
    MalEntry,
    MalError,
    MalKind,
    MalListed,
    MalLoginRequiredError,
    MalPausedError,
    MalRefusedError,
    MalSession,
    MalSignInError,
    MalStorageError,
    MalTitle,
    MalUnavailableError,
    MalUnconfirmedError,
)
from anishift.utils.logger import get_logger

__all__ = ["RETRY_S", "STALE_S", "MalList"]

logger = get_logger(__name__)

# ── Constants ─────────────────────────────────────────────────────────────────

STALE_S: Final[float] = 300.0
"""Age of a list copy after which a command or a panel reads it again."""

RETRY_S: Final[float] = 60.0
"""First wait after a failed send; every next failure doubles it."""

_RETRY_CEILING_S: Final[float] = 900.0
"""Longest wait between two attempts to send a waiting change."""

_FACTS_RETRY_S: Final[float] = 300.0
"""Wait after a failed question about a downloaded title."""

_KEY_WAIT_S: Final[float] = 4.0
"""Longest wait of one question asked by a key, because the owner looks at the screen meanwhile."""

_MAX_DOUBLINGS: Final[int] = 10
"""Doublings of the first wait, because an unlimited power overflows after days without a network."""

_WAIT_SLICE_S: Final[float] = 3600.0
"""Longest single sleep of the thread, because a wait of weeks overflows; a longer pause takes several."""

_LAST_MOMENT: Final[float] = datetime(3000, 1, 1, tzinfo=UTC).timestamp()
"""Latest shown end of a pause, because Windows converts no time after the year 3000."""

_NOT_FOUND: Final[int] = 404
"""Status with which MAL says that it does not have a title."""

_THREAD_NAME: Final[str] = "anishift-mal-list"
"""Name of the only thread that talks to MAL."""

_CLOSE_S: Final[float] = 5.0
"""Wait for a request in progress at the end of the resident; the queue on disk survives its loss."""

_BLOCKED: Final[frozenset[ListConnection]] = frozenset(
    {ListConnection.SIGNED_OUT, ListConnection.LOGIN_REQUIRED, ListConnection.OTHER_ACCOUNT}
)
"""Connections that only a new sign-in can change, so waiting changes do not wake the thread."""


# ── Types ─────────────────────────────────────────────────────────────────────


type _Fact = tuple[Callable[[int], None], int]
"""Question about one downloaded or followed title and the number it asks about."""


# ── List ──────────────────────────────────────────────────────────────────────


class MalList:
    """Answer every list command from memory and send the changes from one own thread."""

    def __init__(  # noqa: PLR0913 - one parameter for each neighbor of the list
        self,
        client: MalClient,
        session: MalSession,
        store: MalListStore,
        arm: ArmCatalog,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        retry_s: float = RETRY_S,
    ) -> None:
        self._client: MalClient = client
        self._session: MalSession = session
        self._store: MalListStore = store
        self._arm: ArmCatalog = arm
        self._clock: Callable[[], datetime] = clock
        self._retry_s: float = retry_s
        self._publish: Callable[[int], None] = lambda _: None
        self._notify: Callable[[str, str], None] = lambda _title, _message: None
        self._wake: threading.Condition = threading.Condition()
        self._thread: threading.Thread | None = None
        self._jobs: deque[Callable[[], None]] = deque()
        self._stopping: bool = False
        self._loaded: bool = False
        self._copy: ListCopy | None = None
        self._queue: Queue = Queue()
        self._account: int | None = None
        self._seen: dict[EntryKey, MalEntry] = {}
        self._entries: tuple[LocalEntry, ...] = ()
        self._ids: Ids = Ids()
        self._local: LocalTitles = LocalTitles()
        self._facts_at: float = 0.0
        self._failed_facts: dict[_Fact, int] = {}
        self._connection: ListConnection = ListConnection.SIGNED_OUT
        self._paused_until: datetime | None = None
        self._told: ListConnection | None = None
        self._clock_error: timedelta = timedelta()
        self._failures: int = 0
        self._send_at: float = 0.0
        self._revision: int = 0
        self._reading: bool = False
        self._sign_in_cancel: threading.Event | None = None

    def start(self, publish: Callable[[int], None], notify: Callable[[str, str], None]) -> None:
        """Start the thread; *publish* gets each new revision, *notify* the title and text of a notification."""
        self._publish = publish
        self._notify = notify
        self._thread = threading.Thread(target=self._run, name=_THREAD_NAME, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Refuse new commands, cancel a sign-in and let the thread end after its current request."""
        with self._wake:
            self._stopping = True
            if self._sign_in_cancel is not None:
                self._sign_in_cancel.set()
            self._wake.notify_all()

    def close(self) -> None:
        """Stop and wait a bounded time for the thread."""
        self.stop()
        if self._thread is None:
            self._run()
            return
        self._thread.join(_CLOSE_S)
        if self._thread.is_alive():
            logger.warning("The MAL list closed during a request")

    # ── Reads ─────────────────────────────────────────────────────────────────

    @property
    def revision(self) -> int:
        """Number that grows with every visible change."""
        return self._revision

    @property
    def waiting(self) -> int:
        """Number of changes MAL has not confirmed."""
        return len(self._queue.items)

    @property
    def connection(self) -> ListConnection:
        """Last known answer to whether changes can reach MAL."""
        return self._connection

    def status(self) -> ListStatus:
        """Return the state of the connection, both lists and the waiting changes."""
        with self._wake:
            self._load()
            now: datetime = self._clock()
            paused: bool = self._paused_until is not None and self._paused_until > now
            connection: ListConnection = self._connection
            if connection is ListConnection.PAUSED and not paused:
                connection = ListConnection.READY
            return ListStatus(
                connection=connection,
                paused_until=self._paused_until if connection is ListConnection.PAUSED else None,
                waiting=len(self._queue.items),
                revision=self._revision,
                reading=self._reading,
                signing_in=self._sign_in_cancel is not None,
                lists=tuple(
                    KindStatus(kind, self._read_at(kind), self._stale(kind), len(self._rows(kind))) for kind in MalKind
                ),
                notices=self._queue.notices,
                unpaired=self._local.unpaired,
                account=self._copy.account if self._account is None and self._copy is not None else self._account,
            )

    def show(self, kind: MalKind) -> ListPage:
        """Return the list of *kind* with every waiting change applied, and the downloaded anime outside it."""
        with self._wake:
            self._load()
            unpaired: int = len(self._local.unpaired) if kind is MalKind.ANIME else 0
            return ListPage(
                kind, self._revision, self._read_at(kind), self._stale(kind), self._visible_rows(kind), unpaired
            )

    def refresh(self, kinds: tuple[MalKind, ...]) -> None:
        """Read the lists of *kinds* from MAL and wait for the end; a failed read changes nothing."""
        self._submit(partial(self._read_lists, kinds))

    def find(self, kind: MalKind, text: str) -> tuple[ListRow, ...]:
        """Search MAL for titles, each with its list state."""
        return self._submit(partial(self._search, kind, text))

    # ── AniShift ──────────────────────────────────────────────────────────────

    def follow(self, entries: tuple[LocalEntry, ...]) -> None:
        """Take what AniShift downloaded and follows; it only shows on the list and never changes it."""
        with self._wake:
            if entries == self._entries:
                return
            self._entries = entries
            self._local = local_titles(entries, self._ids)
            self._changed()
            self._wake.notify_all()

    def anilist_id(self, mal_id: int) -> int:
        """Return the AniList entry of one title, asked for at once when it is not known."""
        with self._wake:
            self._load()
            local: LocalFacts | None = self._local.facts.get(mal_id)
            known: int | None = self._ids.anilist_id(mal_id) if local is None else local.anilist_id
            asks: bool = known is None and self._ids.asks_title(mal_id, self._clock())
        if asks:
            known = _bridged(partial(self._arm.anilist_id, mal_id, deadline_s=_KEY_WAIT_S))
            with self._wake:
                now: datetime = self._clock()
                self._know(
                    self._ids.without_entry(mal_id, now) if known is None else self._ids.with_pair(known, mal_id, now)
                )
        if known is None:
            raise MalListError(ListRefusal.NO_PAIR)
        return known

    def _mal_id(self, anilist_id: int) -> int:
        with self._wake:
            known: int | None = self._ids.mal_id(anilist_id)
            asks: bool = known is None and self._ids.asks_entry(anilist_id, self._clock())
        if asks:
            known = _bridged(partial(self._arm.mal_id, anilist_id, deadline_s=_KEY_WAIT_S))
            with self._wake:
                self._know(self._ids.with_pair(anilist_id, known, self._clock()))
        if known is None:
            raise MalListError(ListRefusal.NO_PAIR)
        return known

    def watched(self, anilist_id: int, episode: int) -> ListChanged:
        """Raise the progress of one AniList entry to *episode*, adding a title outside the list as watched now."""
        if episode < 1:
            raise MalListError(ListRefusal.NOT_COUNTED)
        with self._wake:
            self._check_changes()
            if self._connection is ListConnection.SIGNED_OUT:
                raise MalListError(ListRefusal.SIGNED_OUT)
        key: EntryKey = (MalKind.ANIME, self._mal_id(anilist_id))
        with self._wake:
            unknown: bool = self._known(key) is None
        if unknown:
            self._submit(partial(self._look_up, key), timeout_s=_KEY_WAIT_S)
        with self._wake:
            self._check_changes()
            entry: MalEntry | None = self._known(key)
            if entry is None:
                raise MalListError(ListRefusal.UNKNOWN_TITLE, mal_id=key[1])
            return self._raise(key, entry, EntryEdit(watched=episode))

    def _raise(self, key: EntryKey, entry: MalEntry, edit: EntryEdit) -> ListChanged:
        before: ListRow | None = self._visible(key) or (None if entry.listed is None else self._with_local(entry))
        change: MalChange = (
            _named(key[1], added, entry.title, edit) if entry.listed is None else _named(key[1], edited, entry, edit)
        )
        if change != MalChange():
            item: Pending | None = self._queue.find(key)
            queued_edit: Edit = queued(edit, change, self._clock())
            self._enqueue(self._queue, (self._pending(entry if item is None else item.before, queued_edit),))
            self._know(self._ids.with_shown((key[1],)))
        return ListChanged(
            () if before is None else (before,),
            (self._visible(key) or self._with_local(entry),),
            self._revision,
            len(self._queue.items),
        )

    # ── Changes ───────────────────────────────────────────────────────────────

    def change(self, key: EntryKey, edit: EntryEdit) -> ListRow:
        """Apply *edit* to the current values of one entry, save it in the queue and return the entry."""
        return self.change_many(key[0], (EntryChange(key[1], edit),)).entries[0]

    def change_many(self, kind: MalKind, changes: Sequence[EntryChange]) -> ListChanged:
        """Apply each edit to the current values of its entry in one saved step; one refused edit changes nothing."""
        with self._wake:
            self._check_changes()
            before: list[ListRow] = []
            items: list[Pending] = []
            for asked in changes:
                key: EntryKey = (kind, asked.mal_id)
                row: ListRow = self._present(key)
                change: MalChange = _named(asked.mal_id, edited, MalEntry(row.title, row.listed), asked.edit)
                if asked.seen is not None and not same_fields(change, row.listed, asked.seen):
                    raise MalListError(ListRefusal.CHANGED_ON_MAL, mal_id=asked.mal_id)
                before.append(row)
                if change != MalChange():
                    edit: Edit = queued(asked.edit, change, self._clock(), undoing=asked.seen is not None)
                    items.append(self._pending(self._before(key, row), edit))
            self._enqueue(self._queue, items)
            return self._result(kind, before, [asked.mal_id for asked in changes])

    def add(self, key: EntryKey, edit: EntryEdit) -> ListRow:
        """Add one title, read from MAL when it is not known yet, and return its entry."""
        return self.add_many(key[0], (EntryChange(key[1], edit),)).entries[0]

    def add_many(self, kind: MalKind, additions: Sequence[EntryChange]) -> ListChanged:
        """Add every title in one saved step, reading from MAL only the unknown ones; one refusal adds nothing."""
        with self._wake:
            self._check_changes()
            unknown: list[EntryKey] = [
                (kind, asked.mal_id) for asked in additions if self._addable((kind, asked.mal_id)) is None
            ]
        for key in unknown:
            self._submit(partial(self._look_up, key))
        with self._wake:
            self._check_changes()
            before: tuple[ListRow, ...] = self._visible_many(kind, [asked.mal_id for asked in additions])
            items: list[Pending] = []
            for asked in additions:
                title: MalEntry | None = self._addable((kind, asked.mal_id))
                if title is None:
                    raise MalListError(ListRefusal.UNKNOWN_TITLE, mal_id=asked.mal_id)
                change: MalChange = _named(asked.mal_id, added, title.title, asked.edit)
                items.append(self._pending(title, queued(asked.edit, change, self._clock(), adding=True)))
            self._enqueue(self._queue, items)
            if kind is MalKind.ANIME:
                self._know(self._ids.with_shown(asked.mal_id for asked in additions))
            return self._result(kind, before, [asked.mal_id for asked in additions])

    def remove(self, key: EntryKey) -> None:
        """Remove one entry; a title added a moment ago and never sent only leaves the queue."""
        self.remove_many(key[0], (key[1],))

    def remove_many(
        self,
        kind: MalKind,
        mal_ids: Sequence[int],
        *,
        seen: Mapping[int, MalListed] | None = None,
        outside: Collection[int] = (),
        hide: bool = True,
    ) -> ListChanged:
        """Remove every entry in one saved step; one unknown title or one not as *seen* leaves all of them.

        A downloaded title stays visible outside the list unless *hide* keeps it out of the tab as well. A title the
        owner saw *outside* the list is only hidden, so one that is on it by now refuses the step.
        """
        with self._wake:
            self._check_changes()
            before: list[ListRow] = []
            never_sent: set[EntryKey] = set()
            items: list[Pending] = []
            for mal_id in mal_ids:
                key: EntryKey = (kind, mal_id)
                if mal_id in outside and self._row(key) is not None:
                    raise MalListError(ListRefusal.ALREADY_ON_LIST, mal_id=mal_id)
                if kind is MalKind.ANIME and mal_id in self._local.finished and self._row(key) is None:
                    before.extend(self._visible_many(kind, (mal_id,)))
                    continue
                row: ListRow = self._present(key)
                if seen is not None and not same_fields(None, row.listed, seen.get(mal_id)):
                    raise MalListError(ListRefusal.CHANGED_ON_MAL, mal_id=mal_id)
                before.append(row)
                item: Pending | None = self._queue.find(key)
                if item is not None and item.before.listed is None and item.attempt is None:
                    never_sent.add(key)
                else:
                    edit: Edit = Edit(None, self._clock(), guarded=seen is not None)
                    items.append(self._pending(self._before(key, row), edit))
            self._enqueue(self._queue.without(never_sent), items)
            # A removed title stays known, so putting it back needs no network.
            self._seen |= {(kind, row.title.mal_id): MalEntry(row.title, None) for row in before}
            if kind is MalKind.ANIME:
                self._know(self._ids.with_hidden(mal_ids) if hide else self._ids.with_shown(mal_ids))
            return self._result(kind, before, mal_ids)

    def notices_seen(self, number: int) -> None:
        """Forget the notices up to *number*, which a panel has shown to the owner."""
        with self._wake:
            self._load()
            queue: Queue = self._queue.seen(number)
            if queue != self._queue:
                self._save(queue)

    # ── Account ───────────────────────────────────────────────────────────────

    def sign_in(self) -> None:
        """Open the MAL page in the browser and wait for the owner's answer."""
        cancel: threading.Event = threading.Event()
        with self._wake:
            if self._sign_in_cancel is not None:
                raise MalListError(ListRefusal.LOGIN_RUNNING)
            self._sign_in_cancel = cancel
        try:
            self._submit(partial(self._sign_in, cancel), signing_in=True)
        finally:
            with self._wake:
                self._sign_in_cancel = None
                self._changed()

    def cancel_sign_in(self) -> None:
        """End a sign-in that still waits for the browser."""
        with self._wake:
            if self._sign_in_cancel is not None:
                self._sign_in_cancel.set()

    def sign_out(self, discard: int) -> None:
        """Forget the sign-in and the list, when no more than the *discard* changes the owner agreed to lose wait."""
        self._submit(partial(self._sign_out, discard))

    # ── State ─────────────────────────────────────────────────────────────────
    # Every method of this part runs with the lock held.

    def _load(self) -> None:
        if self._loaded:
            return
        try:
            signed_in: bool = self._session.signed_in()
            queue: Queue | None = self._store.load_queue()
        except (OSError, MalStorageError) as error:
            logger.warning("The MAL list files could not be read", reason=type(error).__name__)
            raise MalListError(ListRefusal.STORAGE) from error
        self._copy = self._store.load_copy()
        self._join(self._store.load_ids())
        self._connection = ListConnection.READY if signed_in else ListConnection.SIGNED_OUT
        self._loaded = True
        if queue is not None:
            self._queue = queue
            self._tell_blocked()
            return
        damaged: Notice = Notice(NoticeCode.QUEUE_DAMAGED, self._clock())
        self._queue = Queue(notices=(damaged,))
        self._notify(NOTIFICATION_TITLE, notice_text(damaged))
        try:
            self._store.save_queue(self._queue)
        except OSError as error:
            logger.warning("The notice of a damaged MAL queue was not saved", reason=type(error).__name__)

    def _check_changes(self) -> None:
        self._load()
        if self._stopping:
            raise MalListError(ListRefusal.STOPPING)
        if self._connection is ListConnection.OTHER_ACCOUNT:
            raise MalListError(ListRefusal.OTHER_ACCOUNT, waiting=len(self._queue.items))

    def _present(self, key: EntryKey) -> ListRow:
        row: ListRow | None = self._row(key)
        if row is None:
            signed_out: bool = self._connection is ListConnection.SIGNED_OUT
            raise MalListError(ListRefusal.SIGNED_OUT if signed_out else ListRefusal.NOT_ON_LIST, mal_id=key[1])
        return row

    def _result(self, kind: MalKind, before: Sequence[ListRow], mal_ids: Sequence[int]) -> ListChanged:
        return ListChanged(tuple(before), self._visible_many(kind, mal_ids), self._revision, len(self._queue.items))

    def _rows(self, kind: MalKind) -> tuple[ListRow, ...]:
        return rows({} if self._copy is None else self._copy.entries(kind), self._queue.items, kind)

    def _row(self, key: EntryKey) -> ListRow | None:
        entry: MalEntry | None = self._copied(key)
        item: Pending | None = self._queue.find(key)
        known: dict[int, MalEntry] = {} if entry is None else {key[1]: entry}
        row: ListRow | None = next(iter(rows(known, () if item is None else (item,), key[0])), None)
        return None if row is None else replace(row, local=self._facts(key))

    def _facts(self, key: EntryKey) -> LocalFacts | None:
        return self._local.facts.get(key[1]) if key[0] is MalKind.ANIME else None

    def _with_local(self, entry: MalEntry) -> ListRow:
        return ListRow(entry.title, entry.listed, local=self._facts((entry.title.kind, entry.title.mal_id)))

    def _visible(self, key: EntryKey) -> ListRow | None:
        """Return the row the list shows for one title, also a downloaded one outside the list."""
        return self._row(key) or self._outside(key)

    def _visible_many(self, kind: MalKind, mal_ids: Iterable[int]) -> tuple[ListRow, ...]:
        return tuple(row for mal_id in mal_ids if (row := self._visible((kind, mal_id))) is not None)

    def _visible_rows(self, kind: MalKind) -> tuple[ListRow, ...]:
        listed: tuple[ListRow, ...] = self._rows(kind)
        if kind is not MalKind.ANIME or not self._local.facts:
            return listed
        facts: Mapping[int, LocalFacts] = self._local.facts
        outside: set[int] = self._local.finished.keys() - {row.title.mal_id for row in listed}
        return (
            *(replace(row, local=facts[row.title.mal_id]) if row.title.mal_id in facts else row for row in listed),
            *self._visible_many(kind, sorted(outside)),
        )

    def _outside(self, key: EntryKey) -> ListRow | None:
        # Before the first reading every downloaded title would look like one missing from the list.
        name: str | None = self._local.finished.get(key[1])
        if name is None or key[0] is not MalKind.ANIME or key[1] in self._ids.hidden or self._read_at(key[0]) is None:
            return None
        title: MalTitle = self._ids.titles.get(key[1]) or MalTitle(MalKind.ANIME, key[1], name)
        return ListRow(title, None, local=self._facts(key))

    def _known(self, key: EntryKey) -> MalEntry | None:
        """Return the entry a change can start from without a network, with its list state when it has one."""
        row: ListRow | None = self._row(key)
        if row is not None:
            return MalEntry(row.title, row.listed)
        item: Pending | None = self._queue.find(key)
        if item is not None:
            return MalEntry(item.before.title, None)
        seen: MalEntry | None = self._seen.get(key)
        if seen is not None or self._read_at(key[0]) is None:
            return seen
        title: MalTitle | None = self._ids.titles.get(key[1]) if key[0] is MalKind.ANIME else None
        return None if title is None else MalEntry(title, None)

    def _join(self, ids: Ids) -> None:
        self._ids = ids
        self._local = local_titles(self._entries, ids)

    def _know(self, ids: Ids) -> None:
        if ids != self._ids:
            self._join(ids)
            self._save_ids()

    def _save_ids(self) -> None:
        self._changed()
        try:
            self._store.save_ids(self._ids)
        except OSError as error:
            logger.warning("The numbers of downloaded titles were not saved", reason=type(error).__name__)

    def _copied(self, key: EntryKey) -> MalEntry | None:
        return None if self._copy is None else self._copy.entries(key[0]).get(key[1])

    def _before(self, key: EntryKey, row: ListRow) -> MalEntry:
        item: Pending | None = self._queue.find(key)
        return MalEntry(row.title, row.listed) if item is None else item.before

    def _addable(self, key: EntryKey) -> MalEntry | None:
        if self._row(key) is not None:
            raise MalListError(ListRefusal.ALREADY_ON_LIST, mal_id=key[1])
        item: Pending | None = self._queue.find(key)
        if item is not None:
            return item.before
        known: MalEntry | None = self._seen.get(key)
        if known is not None and known.listed is not None:
            raise MalListError(ListRefusal.ALREADY_ON_LIST, mal_id=key[1])
        return known or self._known(key)

    def _read_at(self, kind: MalKind) -> datetime | None:
        copy: KindCopy | None = None if self._copy is None else self._copy.lists.get(kind)
        return None if copy is None else copy.read_at

    def _stale(self, kind: MalKind) -> bool:
        read_at: datetime | None = self._read_at(kind)
        return read_at is None or not timedelta() <= self._clock() - read_at <= timedelta(seconds=STALE_S)

    def _pending(self, before: MalEntry, edit: Edit) -> Pending:
        older: Pending | None = self._queue.find((before.title.kind, before.title.mal_id))
        return Pending(
            revision=1 if older is None else older.revision + 1,
            edits=with_edit(() if older is None else older.edits, edit),
            before=before,
            attempt=None if older is None else older.attempt,
        )

    def _enqueue(self, queue: Queue, items: Iterable[Pending]) -> None:
        account: int | None = self._queue.account if self._queue.items else self._account
        if account is None and self._copy is not None:
            account = self._copy.account
        changed: Queue = replace(queue, account=account).with_items(items)
        if changed.items == self._queue.items:
            return
        self._save(changed)
        self._send_at = 0.0
        self._wake.notify_all()

    def _save(self, queue: Queue) -> None:
        try:
            self._commit(queue)
        except OSError as error:
            logger.warning("A MAL list change was not saved", reason=type(error).__name__)
            raise MalListError(ListRefusal.STORAGE) from error

    def _commit(self, queue: Queue, *notices: Notice) -> None:
        for notice in notices:
            queue = queue.with_notice(notice)
        self._store.save_queue(queue)
        self._queue = queue
        for notice in notices:
            logger.warning("A MAL list change ended differently than asked", outcome=notice.code)
            self._notify(NOTIFICATION_TITLE, notice_text(notice))
        self._tell_blocked()
        self._changed()

    def _tell_blocked(self) -> None:
        waiting: int = len(self._queue.items)
        # A check of another account passes through READY, so only a recovered sign-in allows the same words again.
        recovered: bool = self._connection is ListConnection.READY and self._told is ListConnection.LOGIN_REQUIRED
        if not waiting or recovered:
            self._told = None
        elif self._connection in _BLOCKED and self._connection is not self._told:
            self._told = self._connection
            other: bool = self._connection is ListConnection.OTHER_ACCOUNT
            self._notify(NOTIFICATION_TITLE, other_account_text(waiting) if other else login_text(waiting))

    def _changed(self) -> None:
        self._revision += 1
        self._publish(self._revision)

    def _connect(self, connection: ListConnection, paused_until: datetime | None = None) -> None:
        if (connection, paused_until) == (self._connection, self._paused_until):
            return
        self._connection, self._paused_until = connection, paused_until
        logger.info("MAL list connection changed", connection=connection)
        self._tell_blocked()
        self._changed()

    # ── Thread ────────────────────────────────────────────────────────────────

    def _submit[T](self, work: Callable[[], T], *, signing_in: bool = False, timeout_s: float | None = None) -> T:
        future: Future[T] = Future()
        with self._wake:
            self._load()
            if self._stopping:
                raise MalListError(ListRefusal.STOPPING)
            if self._sign_in_cancel is not None and not signing_in:
                raise MalListError(ListRefusal.LOGIN_RUNNING)
            self._jobs.append(partial(self._perform, work, future))
            self._wake.notify_all()
        try:
            return future.result(timeout_s)
        except TimeoutError as error:
            raise MalListError(ListRefusal.UNAVAILABLE) from error

    def _run(self) -> None:
        while (job := self._next()) is not None:
            job()
        with self._wake:
            abandoned: tuple[Callable[[], None], ...] = tuple(self._jobs)
            self._jobs.clear()
        for job in abandoned:
            job()

    def _next(self) -> Callable[[], None] | None:
        with self._wake:
            while not self._stopping:
                if self._jobs:
                    return self._jobs.popleft()
                delay: float | None = self._send_delay()
                if delay is not None and delay <= 0:
                    return partial(self._perform, self._send_next, Future())
                facts: float | None = None if self._wanted_fact() is None else self._facts_at - time.monotonic()
                if facts is not None and facts <= 0:
                    return partial(self._perform, self._read_facts, Future())
                waits: list[float] = [wait for wait in (delay, facts) if wait is not None]
                self._wake.wait(min(*waits, _WAIT_SLICE_S) if waits else None)
            return None

    def _send_delay(self) -> float | None:
        if self._loaded and (not self._queue.items or self._connection in _BLOCKED):
            return None
        return self._send_at - time.monotonic()

    def _perform[T](self, work: Callable[[], T], future: Future[T]) -> None:
        if self._stopping:
            future.set_exception(MalListError(ListRefusal.STOPPING))
            return
        try:
            result: T = work()
        except MalError as error:
            future.set_exception(_refusal(error))
        except MalListError as error:
            future.set_exception(error)
        except OSError as error:
            logger.warning("The MAL list files could not be saved", reason=type(error).__name__)
            future.set_exception(MalListError(ListRefusal.STORAGE))
        except Exception as error:  # noqa: BLE001 - the only list thread must survive one faulty operation
            logger.error("A MAL list operation failed", error_class=type(error).__name__)  # noqa: TRY400
            with self._wake:
                self._postpone(error)
            future.set_exception(error)
        else:
            future.set_result(result)

    def _ask[T](self, request: Callable[[], T]) -> T:
        try:
            try:
                answer: T = request()
            except MalLoginRequiredError:
                logger.info("MAL asked for a sign-in; asking once more")
                answer = request()
        except MalError as error:
            self._record_failure(error)
            raise
        with self._wake:
            self._connect(ListConnection.READY)
        return answer

    def _record_failure(self, error: MalError) -> None:
        with self._wake:
            match _source(error):
                case MalPausedError(until=until):
                    self._connect(ListConnection.PAUSED, _moment(until))
                case MalUnavailableError():
                    self._connect(ListConnection.OFFLINE)
                case MalLoginRequiredError() if not isinstance(error, MalUnconfirmedError):
                    self._connect(ListConnection.LOGIN_REQUIRED)

    def _postpone(self, error: Exception) -> None:
        # The failed entry goes last, so one that MAL keeps failing on does not hold back the others.
        self._queue = replace(self._queue, items=(*self._queue.items[1:], *self._queue.items[:1]))
        delay: float = min(self._retry_s * 2 ** min(self._failures, _MAX_DOUBLINGS), _RETRY_CEILING_S)
        self._failures += 1
        source: BaseException = _source(error)
        if isinstance(source, MalPausedError):
            delay = max(0.0, source.until - self._clock().timestamp())
        self._send_at = time.monotonic() + delay
        logger.info("Waiting MAL changes postponed", count=len(self._queue.items), delay_s=round(delay))

    def _reset_retries(self) -> None:
        with self._wake:
            self._failures = 0
            self._send_at = 0.0

    # ── Sending ───────────────────────────────────────────────────────────────

    def _send_next(self) -> None:
        try:
            with self._wake:
                self._load()
                item: Pending | None = next(iter(self._queue.items), None)
            if item is None:
                return
            self._verify_account()
            self._send(item)
        except (MalError, OSError, MalListError) as error:
            with self._wake:
                self._postpone(error)
            return
        self._reset_retries()

    def _send(self, item: Pending) -> None:
        key: EntryKey = item.key
        try:
            answer: MalAnswer[MalEntry] = self._ask(lambda: self._client.entry(*key))
            self._measure_clock(answer.server_time)
            self._keep(answer.value)
            sent: Pending | None = self._begin(key, answer.value)
            if sent is None:
                return
            item = sent
            current: MalEntry = self._ask(partial(self._write, sent))
        except MalRefusedError:
            self._reject(item)
            return
        self._keep(current)
        self._confirm(item, current)

    def _begin(self, key: EntryKey, current: MalEntry) -> Pending | None:
        with self._wake:
            item: Pending | None = self._queue.find(key)
            if item is None:
                return None
            result: Comparison = compared(item, current, self._clock_error)
            notices: tuple[Notice, ...] = self._notices(result, current)
            if result.item is None:
                self._commit(self._queue.without({key}), *notices)
                if result.notice is NoticeCode.REMOVED_ON_MAL:
                    self._hide_gone({key})
                return None
            # The attempt is on disk before the request, so after a crash the entry found on MAL is known as our own.
            item = replace(result.item, attempt=Attempt(target(result.item), self._clock()))
            self._commit(self._queue.with_items((item,)), *notices)
            return item

    def _write(self, item: Pending) -> MalEntry:
        kind, mal_id = item.key
        change: MalChange | None = target(item)
        if change is None:
            self._client.delete(kind, mal_id)
            return replace(item.before, listed=None)
        answer: MalAnswer[MalEntry] = self._client.save(kind, mal_id, change)
        self._measure_clock(answer.server_time)
        return answer.value

    def _confirm(self, sent: Pending, current: MalEntry) -> None:
        with self._wake:
            item: Pending | None = self._queue.find(sent.key)
            if item is None:
                return
            if item.revision != sent.revision:
                self._commit(self._queue.with_items((rebased(item, current),)))
                return
            change: MalChange | None = target(sent)
            exact: bool = change is None or has_exactly(change, current)
            notices: tuple[Notice, ...] = () if exact else (self._notice(NoticeCode.ADJUSTED, current),)
            self._commit(self._queue.without({sent.key}), *notices)

    def _reject(self, sent: Pending) -> None:
        self._keep(sent.before)
        with self._wake:
            item: Pending | None = self._queue.find(sent.key)
            if item is None:
                return
            if item.revision != sent.revision:
                self._commit(self._queue.with_items((replace(item, attempt=None),)))
                return
            self._commit(self._queue.without({sent.key}), self._notice(NoticeCode.REFUSED, sent.before))

    def _keep(self, entry: MalEntry) -> None:
        key: EntryKey = (entry.title.kind, entry.title.mal_id)
        copy: ListCopy | None = self._copy
        if copy is not None and copy.entries(key[0]).get(key[1]) != (entry if entry.listed is not None else None):
            copy = copy.with_entry(entry)
            self._store.save_copy(copy)
        with self._wake:
            self._copy = copy
            self._seen[key] = entry

    def _learn(self, entries: tuple[MalEntry, ...]) -> None:
        copy: ListCopy | None = self._copy
        gone: set[EntryKey] = set()
        if copy is not None:
            for entry in entries:
                key: EntryKey = (entry.title.kind, entry.title.mal_id)
                if entry.listed is None and self._copied(key) is not None:
                    gone.add(key)
                copy = copy.with_entry(entry)
            if copy != self._copy:
                self._store.save_copy(copy)
        with self._wake:
            self._seen |= {(entry.title.kind, entry.title.mal_id): entry for entry in entries}
            self._copy = copy
            self._hide_gone(gone)
            self._changed()

    def _hide_gone(self, keys: Iterable[EntryKey]) -> None:
        """Keep entries removed on MyAnimeList out of the tab, where a download would bring them back."""
        self._know(self._ids.with_hidden(mal_id for kind, mal_id in keys if kind is MalKind.ANIME))

    def _notices(self, result: Comparison, entry: MalEntry) -> tuple[Notice, ...]:
        return () if result.notice is None else (self._notice(result.notice, entry),)

    def _notice(self, code: NoticeCode, entry: MalEntry) -> Notice:
        listed: MalListed = entry.listed or MalListed()
        return Notice(code, self._clock(), entry.title, progress=listed.progress or 0)

    def _measure_clock(self, server_time: datetime | None) -> None:
        if server_time is not None:
            self._clock_error = server_time - self._clock()

    # ── Reading ───────────────────────────────────────────────────────────────

    def _verify_account(self) -> None:
        if self._connection is ListConnection.SIGNED_OUT:
            raise MalListError(ListRefusal.SIGNED_OUT)
        if self._account is not None:
            return
        account: int = self._ask(self._client.account_id)
        with self._wake:
            if self._queue.items and self._queue.account not in {None, account}:
                self._connect(ListConnection.OTHER_ACCOUNT)
                raise MalListError(ListRefusal.OTHER_ACCOUNT, waiting=len(self._queue.items))
            if self._copy is not None and self._copy.account != account:
                logger.info("The copy and the hidden titles of another MAL account were dropped")
                self._copy = None
                self._know(self._ids.with_shown(self._ids.hidden))
                self._changed()
            self._account = account

    def _read_lists(self, kinds: tuple[MalKind, ...]) -> None:
        self._verify_account()
        self._mark_reading(reading=True)
        try:
            for kind in kinds:
                self._read_list(kind)
        finally:
            self._mark_reading(reading=False)
        self._reset_retries()

    def _mark_reading(self, *, reading: bool) -> None:
        with self._wake:
            self._reading = reading
            self._changed()

    def _read_list(self, kind: MalKind) -> None:
        read_at: datetime = self._clock()
        answer: MalAnswer[tuple[MalEntry, ...]] = self._ask(lambda: self._client.entries(kind))
        self._measure_clock(answer.server_time)
        entries: dict[int, MalEntry] = {entry.title.mal_id: entry for entry in answer.value}
        for mal_id in self._missing(kind, entries):
            if self._stopping:
                raise MalListError(ListRefusal.STOPPING)
            current: MalEntry | None = self._entry_or_none((kind, mal_id))
            if current is not None and current.listed is not None:
                entries[mal_id] = current
        self._take_list(kind, KindCopy(read_at, entries))

    def _missing(self, kind: MalKind, entries: dict[int, MalEntry]) -> tuple[int, ...]:
        with self._wake:
            known: set[int] = set() if self._copy is None else set(self._copy.entries(kind))
            for item in self._queue.items:
                if item.key[0] is kind and item.before.listed is not None:
                    known.add(item.key[1])
            return tuple(sorted(known - set(entries)))

    def _entry_or_none(self, key: EntryKey) -> MalEntry | None:
        try:
            return self._ask(lambda: self._client.entry(*key)).value
        except MalRefusedError as error:
            if error.status != _NOT_FOUND:
                raise
            return None

    def _take_list(self, kind: MalKind, read: KindCopy) -> None:
        if self._account is None:
            raise MalListError(ListRefusal.SIGNED_OUT)
        copy: ListCopy = ListCopy(self._account, {**({} if self._copy is None else self._copy.lists), kind: read})
        self._store.save_copy(copy)
        with self._wake:
            older: Mapping[int, MalEntry] = {} if self._copy is None else self._copy.entries(kind)
            self._copy = copy
            self._hide_gone({(kind, mal_id) for mal_id in older.keys() - read.entries.keys()})
            # The complete list says that every other known title of this kind is outside it.
            self._seen = {
                key: known if key[0] is not kind else MalEntry(known.title, None) for key, known in self._seen.items()
            }
            queue: Queue = self._queue
            notices: list[Notice] = []
            for item in queue.items:
                if item.key[0] is not kind:
                    continue
                current: MalEntry = read.entries.get(item.key[1]) or replace(item.before, listed=None)
                result: Comparison = compared(item, current, self._clock_error)
                queue = queue.without({item.key}) if result.item is None else queue.with_items((result.item,))
                notices.extend(self._notices(result, current))
            self._commit(queue, *notices)

    def _search(self, kind: MalKind, text: str) -> tuple[ListRow, ...]:
        self._verify_account()
        found: tuple[MalEntry, ...] = self._ask(lambda: self._client.search(kind, text))
        self._learn(found)
        with self._wake:
            result: list[ListRow] = []
            for entry in found:
                key: EntryKey = (kind, entry.title.mal_id)
                if self._queue.find(key) is None:
                    result.append(ListRow(entry.title, entry.listed))
                else:
                    result.append(self._row(key) or ListRow(entry.title, None, waiting=True))
            return tuple(result)

    def _look_up(self, key: EntryKey) -> None:
        self._verify_account()
        entry: MalEntry | None = self._entry_or_none(key)
        if entry is None:
            raise MalListError(ListRefusal.UNKNOWN_TITLE)
        self._learn((entry,))

    # ── Facts about downloads ─────────────────────────────────────────────────

    def _wanted_fact(self) -> _Fact | None:
        """Return the next question: new pairs, old pairs, titles outside the list, and last what failed before."""
        if not self._loaded or self._connection in _BLOCKED:
            return None
        now: datetime = self._clock()
        unknown: list[int] = [item.anilist_id for item in self._entries if self._ids.asks_entry(item.anilist_id, now)]
        unread: list[int] = [
            mal_id
            for mal_id in self._local.finished
            if mal_id not in self._ids.titles and self._row((MalKind.ANIME, mal_id)) is None
            if self._outside((MalKind.ANIME, mal_id)) is not None
        ]
        wanted: list[_Fact] = [
            *((self._read_pair, anilist_id) for anilist_id in (*unknown, *self._ids.old_pairs(now))),
            *((self._read_title, mal_id) for mal_id in unread),
        ]
        return min(wanted, key=lambda fact: self._failed_facts.get(fact, 0), default=None)

    def _next_fact(self) -> _Fact | None:
        with self._wake:
            delay: float | None = self._send_delay()
            busy: bool = self._stopping or bool(self._jobs) or (delay is not None and delay <= 0)
            return None if busy else self._wanted_fact()

    def _read_facts(self) -> None:
        with self._wake:
            before: Ids = self._ids
            self._facts_at = time.monotonic() + _FACTS_RETRY_S
        fact: _Fact | None = None
        try:
            while (fact := self._next_fact()) is not None:
                ask, number = fact
                ask(number)
                self._failed_facts.pop(fact, None)
            self._facts_at = 0.0
        except (MalError, MalListError, TitleCatalogError) as error:
            logger.info("Questions about downloaded titles postponed", error_class=type(error).__name__)
            if fact is not None:
                # The failed question goes last, so one that keeps failing does not hold back the others.
                self._failed_facts[fact] = max(self._failed_facts.values(), default=0) + 1
        with self._wake:
            # One announcement for all answers, because the panel reads the whole list after each.
            if self._ids != before:
                self._save_ids()

    def _read_pair(self, anilist_id: int) -> None:
        mal_id: int | None = self._arm.mal_id(anilist_id)
        if mal_id is None:
            logger.info("A downloaded or followed entry has no MAL number", provider="arm")
        with self._wake:
            older: int | None = self._ids.mal_id(anilist_id)
            if older is not None and older != mal_id:
                logger.warning("The MAL number of an entry changed", provider="arm", anilist_id=anilist_id)
            self._join(self._ids.with_pair(anilist_id, mal_id, self._clock()))

    def _read_title(self, mal_id: int) -> None:
        self._verify_account()
        entry: MalEntry | None = self._entry_or_none((MalKind.ANIME, mal_id))
        if entry is not None and entry.listed is not None:
            self._keep(entry)
        with self._wake:
            if entry is None:
                logger.info("MAL does not have the title of a downloaded entry")
                self._join(self._ids.without_title(mal_id, self._clock()))
            else:
                self._join(self._ids.with_title(entry.title))

    # ── Sign-in ───────────────────────────────────────────────────────────────

    def _sign_in(self, cancel: threading.Event) -> None:
        self._session.sign_in(cancel)
        with self._wake:
            self._account = None
            self._seen.clear()
            self._told = None
            self._connect(ListConnection.READY)
        self._reset_retries()
        try:
            self._verify_account()
        except MalError as error:
            logger.warning("The signed-in MAL account is not known yet", code=error.context.code)

    def _sign_out(self, discard: int) -> None:
        with self._wake:
            waiting: int = len(self._queue.items)
            if waiting > discard:
                raise MalListError(ListRefusal.CHANGES_WAITING, waiting=waiting)
            self._session.sign_out()
            self._told = ListConnection.SIGNED_OUT
            self._connect(ListConnection.SIGNED_OUT)
            self._store.clear()
            self._queue, self._copy, self._account = Queue(), None, None
            self._join(Ids())
            self._seen.clear()
            logger.info("MAL list forgotten", discarded=waiting)
            self._changed()


# ── Failures ──────────────────────────────────────────────────────────────────


def _named[T](mal_id: int, rule: Callable[..., T], *arguments: object) -> T:
    try:
        return rule(*arguments)
    except MalListError as error:
        raise MalListError(error.reason, mal_id=mal_id, **error.details) from error


def _bridged(question: Callable[[], int | None]) -> int | None:
    try:
        return question()
    except TitleCatalogError as error:
        raise MalListError(ListRefusal.PAIR_UNAVAILABLE) from error


def _source(error: Exception) -> BaseException:
    return error.__cause__ or error if isinstance(error, MalUnconfirmedError) else error


def _moment(until: float) -> datetime:
    return datetime.fromtimestamp(min(until, _LAST_MOMENT), UTC)


def _refusal(error: MalError) -> MalListError:
    match error:
        case MalPausedError(until=until):
            refusal: MalListError = MalListError(ListRefusal.PAUSED, until=_moment(until).isoformat())
        case MalLoginRequiredError():
            refusal = MalListError(ListRefusal.LOGIN_REQUIRED)
        case MalRefusedError(status=status):
            refusal = MalListError(ListRefusal.REFUSED_BY_MAL, status=status)
        case MalSignInError(reason=reason):
            refusal = MalListError(ListRefusal.LOGIN_FAILED, cause=reason.value)
        case MalStorageError():
            refusal = MalListError(ListRefusal.STORAGE)
        case _:
            refusal = MalListError(ListRefusal.UNAVAILABLE)
    refusal.__cause__ = error
    return refusal
