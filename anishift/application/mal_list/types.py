"""Values of the owner's MyAnimeList list: waiting changes, rows, notices and refusals; titles stay out of ``repr``."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from types import MappingProxyType
from typing import Final

from anishift.errors import WorkflowError
from anishift.services.mal import MalChange, MalEntry, MalKind, MalListed, MalStatus, MalTitle

__all__ = [
    "Attempt",
    "Edit",
    "EntryChange",
    "EntryEdit",
    "EntryKey",
    "KindStatus",
    "ListChanged",
    "ListConnection",
    "ListPage",
    "ListRefusal",
    "ListRow",
    "ListStatus",
    "LocalFacts",
    "MalListError",
    "Notice",
    "NoticeCode",
    "Pending",
    "PendingAction",
    "SeenEntry",
]

type EntryKey = tuple[MalKind, int]
"""Identity of one entry; anime and manga numbers of MAL overlap."""


# ── Refusals ──────────────────────────────────────────────────────────────────


class ListRefusal(StrEnum):
    """Reason why one list command changed nothing."""

    INVALID_SCORE = "invalid_score"
    INVALID_PROGRESS = "invalid_progress"
    PROGRESS_ABOVE = "progress_above"
    COMPLETED_PARTIAL = "completed_partial"
    NO_VOLUMES = "no_volumes"
    NOT_ON_LIST = "not_on_list"
    ALREADY_ON_LIST = "already_on_list"
    UNKNOWN_TITLE = "unknown_title"
    CHANGED_ON_MAL = "changed_on_mal"
    REFUSED_BY_MAL = "refused_by_mal"
    SIGNED_OUT = "signed_out"
    LOGIN_REQUIRED = "login_required"
    LOGIN_RUNNING = "login_running"
    LOGIN_FAILED = "login_failed"
    OTHER_ACCOUNT = "other_account"
    CHANGES_WAITING = "changes_waiting"
    PAUSED = "paused"
    UNAVAILABLE = "unavailable"
    STORAGE = "storage"
    STOPPING = "stopping"
    NO_PAIR = "no_pair"
    PAIR_UNAVAILABLE = "pair_unavailable"
    NOT_COUNTED = "not_counted"


_REFUSAL_TEXTS: Final[Mapping[ListRefusal, str]] = MappingProxyType(
    {
        ListRefusal.INVALID_SCORE: "The score must be from 0 to 10, where 0 removes it",
        ListRefusal.INVALID_PROGRESS: "The progress cannot be negative",
        ListRefusal.PROGRESS_ABOVE: "The title does not have that many episodes, chapters or volumes",
        ListRefusal.COMPLETED_PARTIAL: "A completed title always has its full progress",
        ListRefusal.NO_VOLUMES: "An anime entry has no volumes",
        ListRefusal.NOT_ON_LIST: "The title is not on the list",
        ListRefusal.ALREADY_ON_LIST: "The title is already on the list",
        ListRefusal.UNKNOWN_TITLE: "MyAnimeList does not know this title",
        ListRefusal.CHANGED_ON_MAL: "The title was changed since, so the older change is not taken back",
        ListRefusal.REFUSED_BY_MAL: "MyAnimeList refused the request",
        ListRefusal.SIGNED_OUT: "Not signed in to MyAnimeList",
        ListRefusal.LOGIN_REQUIRED: "The MyAnimeList sign-in is no longer valid",
        ListRefusal.LOGIN_RUNNING: "A MyAnimeList sign-in is waiting for the browser",
        ListRefusal.LOGIN_FAILED: "The MyAnimeList sign-in failed",
        ListRefusal.OTHER_ACCOUNT: "Changes of another MyAnimeList account are waiting, so nothing is read or sent",
        ListRefusal.CHANGES_WAITING: "Changes are still waiting for MyAnimeList and would be lost",
        ListRefusal.PAUSED: "MyAnimeList paused the requests",
        ListRefusal.UNAVAILABLE: "MyAnimeList could not be reached",
        ListRefusal.STORAGE: "The MyAnimeList files on this computer could not be read or saved",
        ListRefusal.STOPPING: "The resident is shutting down",
        ListRefusal.NO_PAIR: "MyAnimeList and AniList have no common number for this title",
        ListRefusal.PAIR_UNAVAILABLE: "The common number of MyAnimeList and AniList could not be checked now",
        ListRefusal.NOT_COUNTED: "MyAnimeList counts episodes from 1",
    }
)
"""One sentence for every refusal."""


class MalListError(WorkflowError):
    """One list command was refused."""

    def __init__(self, reason: ListRefusal, **details: str | int) -> None:
        """Keep the *reason* and the facts a client needs to explain it."""
        self.reason: ListRefusal = reason
        self.details: Mapping[str, str | int] = details
        super().__init__(_REFUSAL_TEXTS[reason])


# ── Changes ───────────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class EntryEdit:
    """One edit asked by the owner; ``None`` leaves a field, and *step* moves the progress from its current value.

    *watched* only raises the progress to that number and leaves an entry that already has it.
    """

    status: MalStatus | None = None
    score: int | None = None
    progress: int | None = None
    volumes: int | None = None
    step: int = 0
    watched: int | None = None


@dataclass(frozen=True, slots=True)
class EntryChange:
    """One entry of a change of many entries, with its own edit."""

    mal_id: int
    edit: EntryEdit
    seen: MalListed | None = None
    """State left by the change that this one takes back; any other state refuses it."""


@dataclass(frozen=True, slots=True)
class SeenEntry:
    """State that the owner saw on an entry about to be removed again."""

    mal_id: int
    listed: MalListed


class PendingAction(StrEnum):
    """What a waiting change does to the entry on MAL."""

    CHANGE = "change"
    ADD = "add"
    REMOVE = "remove"


@dataclass(frozen=True, slots=True)
class Edit:
    """Fields set together by one edit; ``None`` removes the entry."""

    change: MalChange | None
    at: datetime
    """Moment of the edit by the clock of this computer."""
    at_least: int | None = None
    """Progress this edit only raises to; MAL with as much or more drops it whole."""
    guarded: bool = False
    """Whether another value on MAL than the owner saw, in the fields this edit writes, drops it."""


@dataclass(frozen=True, slots=True)
class Attempt:
    """Values already sent to MAL without a confirmed outcome; ``None`` stands for a removal."""

    target: MalChange | None
    sent_at: datetime
    """Moment just before the request by the clock of this computer."""


@dataclass(frozen=True, slots=True)
class Pending:
    """One entry whose change MAL has not confirmed yet."""

    revision: int
    """Grows with each edit of the waiting entry, so an accepted older edit does not close a newer one."""
    edits: tuple[Edit, ...]
    """Edits from the oldest to the newest, where every field stands only in the last edit that set it."""
    before: MalEntry
    """Entry as MAL last had it, with its own ``updated_at``; a title outside the list has no list state."""
    attempt: Attempt | None = None

    @property
    def key(self) -> EntryKey:
        """Identity of the changed entry."""
        return self.before.title.kind, self.before.title.mal_id

    @property
    def action(self) -> PendingAction:
        """Kind of the change, which follows from the last edit and the state on MAL."""
        if self.edits[-1].change is None:
            return PendingAction.REMOVE
        return PendingAction.ADD if self.before.listed is None else PendingAction.CHANGE


class NoticeCode(StrEnum):
    """Outcome of a change that differs from what the owner asked."""

    REFUSED = "refused"
    MAL_WON = "mal_won"
    PARTLY_LOST = "partly_lost"
    YOURS_WON = "yours_won"
    REMOVED_ON_MAL = "removed_on_mal"
    AHEAD = "ahead"
    CHANGED_ON_MAL = "changed_on_mal"
    ADJUSTED = "adjusted"
    QUEUE_DAMAGED = "queue_damaged"


@dataclass(frozen=True, slots=True)
class Notice:
    """One message about a change, kept until newer ones replace it."""

    code: NoticeCode
    at: datetime
    title: MalTitle | None = None
    number: int = 0
    """Grows with every notice, so a panel can say up to which one the owner has seen them."""
    progress: int = 0
    """Progress MAL had at that moment."""


# ── Views ─────────────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class LocalFacts:
    """What AniShift itself knows about one title."""

    downloaded: int | None = None
    """Highest episode number finished for the Library, also after its file was deleted."""
    subscribed: bool = False
    anilist_id: int | None = None
    """AniList entry that opens for this title, the one downloaded last when two share its number."""


@dataclass(frozen=True, slots=True)
class ListRow:
    """One title as the owner sees it, with its waiting change applied.

    A title without a list state is outside the list; the list shows it only when AniShift downloaded it.
    """

    title: MalTitle
    listed: MalListed | None
    waiting: bool = False
    local: LocalFacts | None = None


@dataclass(frozen=True, slots=True)
class ListPage:
    """The owner's list of one kind."""

    kind: MalKind
    revision: int
    read_at: datetime | None
    stale: bool
    entries: tuple[ListRow, ...] = field(repr=False)
    unpaired: int = 0
    """Number of downloaded titles that MyAnimeList has no number for, so they have no row."""


class ListConnection(StrEnum):
    """Whether changes can reach MAL now."""

    READY = "ready"
    OFFLINE = "offline"
    PAUSED = "paused"
    SIGNED_OUT = "signed_out"
    LOGIN_REQUIRED = "login_required"
    OTHER_ACCOUNT = "other_account"


@dataclass(frozen=True, slots=True)
class ListChanged:
    """Entries around one accepted command; a title is missing from the side on which the list did not show it."""

    before: tuple[ListRow, ...] = field(repr=False)
    entries: tuple[ListRow, ...] = field(repr=False)
    revision: int
    waiting: int


@dataclass(frozen=True, slots=True)
class KindStatus:
    """Age and size of the list of one kind."""

    kind: MalKind
    read_at: datetime | None
    stale: bool
    count: int


@dataclass(frozen=True, slots=True)
class ListStatus:
    """State of the connection, both lists and the waiting changes."""

    connection: ListConnection
    paused_until: datetime | None
    waiting: int
    revision: int
    reading: bool
    signing_in: bool
    lists: tuple[KindStatus, ...]
    notices: tuple[Notice, ...]
    unpaired: tuple[str, ...] = field(default=(), repr=False)
    """Names in AniShift of the downloaded titles that MyAnimeList has no number for."""
    account: int | None = field(default=None, repr=False)
    """MyAnimeList number of the account the list belongs to, so a panel notices another one."""
