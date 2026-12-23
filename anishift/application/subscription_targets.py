"""Persisted subscriptions, their episode targets and the pure rules that move them."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum
from typing import TYPE_CHECKING, Final

from anishift.application.episode_releases import info_hash_hex
from anishift.application.episode_selection import numbering_gap
from anishift.application.release_quality import ResolutionClass

if TYPE_CHECKING:
    from collections.abc import Iterable

    from anishift.application.acquisition import ListingRead
    from anishift.application.control import LegacyScope
    from anishift.application.episode_selection import (
        AniZipMapping,
        EpisodeListing,
        JsonObject,
        ListedEpisode,
    )

__all__ = [
    "AIRING_STATUSES",
    "ATTEMPT_ACTIVE",
    "ATTEMPT_SATISFIED",
    "LEGACY_ORDERED",
    "MAX_ATTEMPTS",
    "MAX_SUBSCRIPTIONS",
    "MAX_TRANSIENT_FAILURES",
    "OWNER_CANCELLED",
    "Blocker",
    "PauseReason",
    "PolishObservation",
    "PolishSkip",
    "PolishState",
    "ReleaseFailure",
    "SubscriptionCheck",
    "SubscriptionProblem",
    "SubscriptionRecord",
    "SubscriptionRow",
    "SubscriptionTarget",
    "TargetFacts",
    "TargetState",
    "after_close",
    "anilist_date",
    "completed",
    "cut_point",
    "display_order",
    "excluded",
    "is_target",
    "late",
    "merge_listing",
    "next_check_at",
    "next_search_at",
    "renumbered",
    "search_targets",
    "settle_target",
    "skip_active",
    "subscription_row",
]

# ── Constants ─────────────────────────────────────────────────────────────────

MAX_ATTEMPTS: Final[int] = 3
"""Attempts one target may consume before it is exhausted."""

MAX_SUBSCRIPTIONS: Final[int] = 100
"""Subscriptions the automation state may hold at once."""

MAX_TRANSIENT_FAILURES: Final[int] = 3
"""Transient TsukiHime read failures of one target and release before the release stops blocking."""

_HEX_HASH_LENGTH: Final[int] = 40
"""Length of a hexadecimal BTIH v1 info hash."""

_NUMBERING_FIELDS: Final[tuple[str, ...]] = ("seasonNumber", "episodeNumber", "absoluteEpisodeNumber")
"""Mapped episode fields the H1 target takes its numbering from, compared between list reads."""

_SEASON_FIELDS: Final[tuple[str, ...]] = ("seasonNumber",)
"""Mapped episode field whose change between list reads moves an episode to another season."""

_OPEN_STATES: Final[frozenset[str]] = frozenset({"awaiting_airing", "due", "attempting"})
"""Target states still waiting for a download, the ones that carry a deadline."""

_LAGGING_STATES: Final[frozenset[str]] = frozenset({"due", "attempting", "exhausted"})
"""Target states of an aired episode the subscription has not handed to processing yet."""

AIRING_STATUSES: Final[frozenset[str]] = frozenset({"RELEASING", "NOT_YET_RELEASED", "HIATUS"})
"""Catalogue statuses of an entry that still has future episodes, the only ones a subscription may follow."""

_ANNOUNCED: Final[str] = "NOT_YET_RELEASED"
"""Catalogue status of an announced entry, whose every episode is a target."""

_HIATUS: Final[str] = "HIATUS"
"""Catalogue status of a paused broadcast, refreshed only daily."""

_FINISHED: Final[str] = "FINISHED"
"""Catalogue status of a finished entry, the only one a subscription may close on."""

_FIRST_DAY: Final[timedelta] = timedelta(hours=24)
"""Age of a due target until which it is searched every quarter hour."""

_THIRD_DAY: Final[timedelta] = timedelta(hours=72)
"""Age of a due target until which it is searched hourly, and daily afterwards."""

_QUARTER_HOUR: Final[timedelta] = timedelta(minutes=15)
"""Search step of a target during its first day."""

_HOUR: Final[timedelta] = timedelta(hours=1)
"""Search step of a target until its third day."""

_DAY: Final[timedelta] = timedelta(hours=24)
"""Search step of an older target and the longest wait between two list refreshes."""

_LATE_AFTER: Final[timedelta] = timedelta(days=7)
"""Age of a due target without a release after which the user is told once."""

LEGACY_ORDERED: Final[str] = "legacy_ordered"
"""Reason of a target the former subscription file already ordered."""

OWNER_CANCELLED: Final[str] = "cancelled"
"""Reason of a target whose download the owner cancelled, so only an explicit order takes its episode again."""

ATTEMPT_ACTIVE: Final[str] = "active"
"""Fact of an attempt or manual order whose transfer is still working."""

ATTEMPT_SATISFIED: Final[str] = "satisfied"
"""Fact of an attempt or manual order whose episode set was handed to Auto."""


class TargetState(StrEnum):
    """Where one subscribed episode stands between airing and a confirmed download."""

    AWAITING_AIRING = "awaiting_airing"
    DUE = "due"
    ATTEMPTING = "attempting"
    SATISFIED = "satisfied"
    EXHAUSTED = "exhausted"
    MANUAL = "manual"


class PauseReason(StrEnum):
    """Why one subscription makes no attempts until the user resumes it."""

    USER = "user"
    MIGRATED_DUE = "migrated_due"
    MIGRATED_MISSING = "migrated_missing"


class SubscriptionProblem(StrEnum):
    """Problem of a whole subscription that stops its attempts."""

    SEASON_UNRECOGNIZED = "season_unrecognized"
    CATALOG_CONFLICT = "catalog_conflict"


class Blocker(StrEnum):
    """Why one due target admits nothing in this check, or NONE when it admits a release."""

    NONE = "none"
    NO_ADMISSIBLE = "no_admissible"
    WAITING_POLISH = "waiting_polish"
    THRESHOLD = "threshold"
    PENDING = "pending"


class PolishState(StrEnum):
    """What the last successful TsukiHime read said about Polish subtitles of one episode."""

    PRESENT = "present"
    ABSENT = "absent"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class PolishObservation:
    """Last successful TsukiHime observation of Polish subtitles for one target."""

    state: PolishState
    observed_at: str

    def __post_init__(self) -> None:
        if not isinstance(self.state, PolishState):
            msg: str = "A Polish observation names its state"
            raise TypeError(msg)
        _required(self.observed_at)


@dataclass(frozen=True, slots=True)
class PolishSkip:
    """User's request to stop waiting for Polish, bound to its deadline; *tried* marks a check that held it unserved."""

    due: str
    at: str
    settled: bool = False
    tried: bool = False

    def __post_init__(self) -> None:
        _required(self.due)
        _required(self.at)


@dataclass(frozen=True, slots=True)
class ReleaseFailure:
    """TsukiHime read failures of one release for one target."""

    info_hash: str
    decisive: bool = False
    transient: int = 0

    def __post_init__(self) -> None:
        if info_hash_hex(self.info_hash) != self.info_hash or len(self.info_hash) != _HEX_HASH_LENGTH:
            msg: str = "A release failure names a lowercase hexadecimal info hash"
            raise ValueError(msg)
        if type(self.transient) is not int or not 0 <= self.transient <= MAX_TRANSIENT_FAILURES:
            msg = "A release failure counts between zero and MAX_TRANSIENT_FAILURES transient reads"
            raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class SubscriptionTarget:
    """One regular episode a subscription must obtain, with its deadline and spent attempts."""

    number: int
    due_at: str | None
    state: TargetState
    attempts: int = 0
    tried: tuple[str, ...] = ()
    admission_id: str | None = None
    reason: str | None = None
    notified_late: bool = False
    check_skipped: bool = False
    started: int = 0
    threshold: ResolutionClass | None = None
    failures: tuple[ReleaseFailure, ...] = ()
    polish: PolishObservation | None = None
    sources_down_since: str | None = None
    polish_skip: PolishSkip | None = None
    blocker: Blocker | None = None
    polish_buffer_min: int | None = None

    def __post_init__(self) -> None:
        if type(self.number) is not int or self.number < 1:
            msg: str = "A subscription target is a positive episode number"
            raise ValueError(msg)
        if type(self.attempts) is not int or not 0 <= self.attempts <= MAX_ATTEMPTS:
            msg = "A subscription target spends between zero and MAX_ATTEMPTS attempts"
            raise ValueError(msg)
        if type(self.started) is not int or self.started < self.attempts:
            msg = "A subscription target started at least as many attempts as it spent"
            raise ValueError(msg)
        if self.state is TargetState.ATTEMPTING and not self.admission_id:
            msg = "An attempting target names its admission"
            raise ValueError(msg)
        if self.state is TargetState.EXHAUSTED and self.attempts != MAX_ATTEMPTS:
            msg = "Only a target that spent every attempt is exhausted"
            raise ValueError(msg)
        if any(not item or item != item.casefold() for item in self.tried):
            msg = "A tried release file is a nonempty casefolded reference"
            raise ValueError(msg)
        self._check_choice_facts()
        _moment(self.due_at)
        _moment(self.sources_down_since)

    def _check_choice_facts(self) -> None:
        if self.threshold is not None and not isinstance(self.threshold, ResolutionClass):
            msg: str = "A target threshold is a resolution class"
            raise ValueError(msg)
        if self.blocker is not None and not isinstance(self.blocker, Blocker):
            msg = "A target blocker is a known blocker"
            raise ValueError(msg)
        if not _optional_whole(self.polish_buffer_min, 1):
            msg = "A target waited a positive number of minutes for Polish subtitles"
            raise ValueError(msg)
        hashes: tuple[str, ...] = tuple(item.info_hash for item in self.failures)
        if len(set(hashes)) != len(hashes):
            msg = "A target records the failures of every release at most once"
            raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class SubscriptionCheck:
    """What the last source check of one subscription saw, counted by identity verdict."""

    checked_at: str
    number: int | None
    matching: int
    uncertain: int
    mismatched: int
    outcome: str

    def __post_init__(self) -> None:
        if min(self.matching, self.uncertain, self.mismatched) < 0 or not self.outcome:
            msg: str = "A subscription check carries nonnegative counts and an outcome"
            raise ValueError(msg)
        _moment(self.checked_at)


@dataclass(frozen=True, slots=True)
class SubscriptionRecord:
    """One followed catalogue season, owned and persisted by the automation state."""

    subscription_id: str
    anilist_id: int | None
    title: str
    subscribed_at: str
    cut: int | None
    kitsu_id: int | None = None
    mapping: AniZipMapping | None = None
    paused: bool = False
    pause_reason: PauseReason | None = None
    migrated_at: str | None = None
    review_pending: bool = False
    merged_from: tuple[str, ...] = ()
    problem: SubscriptionProblem | None = None
    catalog_status: str | None = None
    episode_count: int | None = None
    refreshed_at: str | None = None
    checked_at: str | None = None
    last_check: SubscriptionCheck | None = None
    targets: tuple[SubscriptionTarget, ...] = ()
    migrated_from: str | None = None
    tsukihime_id: int | None = None
    mapping_tvdb_season: int | None = None

    def __post_init__(self) -> None:
        if not self.subscription_id or not self.title.strip():
            msg: str = "A subscription requires its identity and a title"
            raise ValueError(msg)
        if self.anilist_id is None and (self.problem is not SubscriptionProblem.SEASON_UNRECOGNIZED or self.targets):
            msg = "Only an unrecognized season subscription has no catalogue entry, and it has no targets"
            raise ValueError(msg)
        if self.anilist_id is not None and (type(self.anilist_id) is not int or self.anilist_id < 1):
            msg = "A subscription follows a positive catalogue entry"
            raise ValueError(msg)
        if (self.review_pending or self.cut is None) and self.migrated_at is None:
            msg = "Only a migrated subscription waits for review or lacks a cut point"
            raise ValueError(msg)
        if self.cut is not None and (type(self.cut) is not int or self.cut < 0):
            msg = "A subscription cut point is a nonnegative episode count"
            raise ValueError(msg)
        if self.kitsu_id is not None and self.mapping is None:
            msg = "A subscription knows its mapping identity only beside its episode mapping"
            raise ValueError(msg)
        if not _optional_whole(self.tsukihime_id, 1) or not _optional_whole(self.mapping_tvdb_season, 0):
            msg = "A subscription remembers a positive TsukiHime title and a nonnegative TVDB season"
            raise ValueError(msg)
        if self.paused != (self.pause_reason is not None):
            msg = "A paused subscription names why it is paused"
            raise ValueError(msg)
        numbers: tuple[int, ...] = tuple(item.number for item in self.targets)
        if len(set(numbers)) != len(numbers):
            msg = "A subscription targets every episode at most once"
            raise ValueError(msg)
        if any(not item for item in self.merged_from):
            msg = "A merged subscription names every identity it absorbed"
            raise ValueError(msg)
        for value in (self.subscribed_at, self.migrated_at, self.refreshed_at, self.checked_at):
            _moment(value)


@dataclass(frozen=True, slots=True)
class SubscriptionRow:
    """Compact list projection of one subscription: aired and ready counts and the earliest unfinished target."""

    subscription_id: str
    anilist_id: int | None
    title: str
    due_at: str | None
    paused: bool
    pause_reason: str | None
    problem: str | None
    review_pending: bool
    due_number: int | None = None
    catalog_status: str | None = None
    episode_count: int | None = None
    ready: int = 0
    checking_number: int | None = None
    aired: int = 0
    due_state: str | None = None
    due_reason: str | None = None
    due_pending: bool = False


@dataclass(frozen=True, slots=True)
class TargetFacts:
    """What the transfers of one target episode prove, projected by the owner from its state."""

    attempt: str | None = None
    manual: str | None = None
    legacy_complete: bool = False
    check_skipped: bool = False
    refunded: bool = False
    dead: ResolutionClass | None = None
    cancelled: bool = False


def settle_target(target: SubscriptionTarget, facts: TargetFacts, now: datetime) -> SubscriptionTarget:
    """Return *target* after the transfers of its episode moved, never satisfied by an order alone."""
    settled: SubscriptionTarget = _settle(target, facts, now)
    if settled.state is TargetState.DUE or (settled.sources_down_since is None and settled.blocker is None):
        return settled
    return replace(settled, sources_down_since=None, blocker=None)


def _settle(target: SubscriptionTarget, facts: TargetFacts, now: datetime) -> SubscriptionTarget:
    if target.state is TargetState.SATISFIED:
        return target
    settled: SubscriptionTarget = replace(target, check_skipped=target.check_skipped or facts.check_skipped)
    if facts.manual == ATTEMPT_SATISFIED or (
        target.state is TargetState.ATTEMPTING and facts.manual is None and facts.attempt == ATTEMPT_SATISFIED
    ):
        return replace(settled, state=TargetState.SATISFIED, reason=None)
    if facts.manual == ATTEMPT_ACTIVE:
        reason: str | None = target.reason if target.state is TargetState.MANUAL else None
        return replace(settled, state=TargetState.MANUAL, reason=reason)
    if target.state is TargetState.ATTEMPTING and facts.attempt not in {ATTEMPT_ACTIVE, ATTEMPT_SATISFIED}:
        threshold: ResolutionClass | None = settled.threshold
        if facts.dead is not None:
            threshold = facts.dead if threshold is None else min(threshold, facts.dead)
        closing: SubscriptionTarget = replace(
            settled, attempts=settled.attempts - int(facts.refunded), threshold=threshold
        )
        return replace(after_close(closing, now), reason=facts.attempt)
    return _released_manual(settled, facts, now) if target.state is TargetState.MANUAL else settled


def _released_manual(target: SubscriptionTarget, facts: TargetFacts, now: datetime) -> SubscriptionTarget:
    if target.reason != LEGACY_ORDERED:
        return after_close(replace(target, reason=OWNER_CANCELLED if facts.cancelled else None), now)
    return replace(target, state=TargetState.SATISFIED, reason=None) if facts.legacy_complete else target


def late(target: SubscriptionTarget, now: datetime) -> bool:
    """Whether *target* still waits for a release a week after it aired and nobody was told yet."""
    due: datetime | None = _moment(target.due_at)
    if target.state is not TargetState.DUE or target.reason == OWNER_CANCELLED or due is None:
        return False
    return not target.notified_late and now - due >= _LATE_AFTER


def after_close(target: SubscriptionTarget, now: datetime, n_max: int = MAX_ATTEMPTS) -> SubscriptionTarget:
    """Return *target* after its attempt closed without a download, keeping its admission reference."""
    if target.attempts >= n_max:
        return replace(target, state=TargetState.EXHAUSTED)
    due: datetime | None = _moment(target.due_at)
    if due is None or now < due:
        return replace(target, state=TargetState.AWAITING_AIRING)
    return replace(target, state=TargetState.DUE)


def subscription_row(record: SubscriptionRecord) -> SubscriptionRow:
    """Project *record* into the compact row the subscription list shows, before the owner counts its files."""
    nearest: SubscriptionTarget | None = _lagging(record) or _nearest(record)
    return SubscriptionRow(
        subscription_id=record.subscription_id,
        anilist_id=record.anilist_id,
        title=record.title,
        due_at=None if nearest is None else nearest.due_at,
        paused=record.paused,
        pause_reason=None if record.pause_reason is None else record.pause_reason.value,
        problem=None if record.problem is None else record.problem.value,
        review_pending=record.review_pending,
        due_number=None if nearest is None else nearest.number,
        catalog_status=record.catalog_status,
        episode_count=None
        if record.episode_count is None
        else max(record.episode_count, max((item.number for item in record.targets), default=0)),
        aired=(record.cut or 0) + sum(item.state is not TargetState.AWAITING_AIRING for item in record.targets),
        due_pending=nearest is not None and nearest.blocker is Blocker.PENDING,
    )


def display_order(records: Iterable[SubscriptionRecord]) -> tuple[SubscriptionRecord, ...]:
    """Order subscriptions as problem, nearest deadline, no deadline, paused, ties by title."""
    return tuple(sorted(records, key=_display_key))


def anilist_date(episode: ListedEpisode) -> datetime | None:
    """Return the AniList airing time of *episode*, never an ani.zip fallback date."""
    return None if episode.airs_at_fallback else episode.airs_at


def cut_point(listing: EpisodeListing, now: datetime) -> int | None:
    """Count the episodes AniList dates show aired by *now*, or nothing when that count is unknowable."""
    if listing.status == _ANNOUNCED:
        return 0
    if listing.status not in AIRING_STATUSES or listing.schedule_warning is not None:
        return None
    dates: list[datetime] = [moment for item in listing.episodes if (moment := anilist_date(item)) is not None]
    if not dates:
        return None
    return sum(1 for moment in dates if moment <= now)


def is_target(episode: ListedEpisode, subscribed_at: datetime, cut: int | None) -> bool:
    """Whether a subscription made at *subscribed_at* with cut point *cut* follows *episode*."""
    moment: datetime | None = anilist_date(episode)
    if moment is not None:
        return moment > subscribed_at
    return cut is not None and episode.number > cut


def merge_listing(
    record: SubscriptionRecord, read: ListingRead, now: datetime, legacy: Iterable[LegacyScope] = ()
) -> SubscriptionRecord:
    """Return *record* after one list read: new, moved and withdrawn targets, catalogue conflict and review."""
    mapping: AniZipMapping = read.mapping
    if read.live and _catalog_changed(record, read):
        return replace(record, problem=SubscriptionProblem.CATALOG_CONFLICT)
    reviewing: bool = record.review_pending
    answered: bool = read.listing.schedule_warning is None and read.listing.catalog_as_of is None
    if record.anilist_id is None or (reviewing and not (read.live and answered)):
        return record
    scopes: tuple[LegacyScope, ...] = tuple(legacy) if reviewing else ()
    known: dict[int, SubscriptionTarget] = {item.number: item for item in record.targets}
    listed: frozenset[int] = frozenset(episode.number for episode in read.listing.episodes)
    trusted: bool = read.live and answered and bool(listed)
    targets: dict[int, SubscriptionTarget] = {
        number: item for number, item in known.items() if not (trusted and number not in listed and _untouched(item))
    }
    subscribed: datetime = _required(record.subscribed_at)
    for episode in read.listing.episodes:
        current: SubscriptionTarget | None = known.get(episode.number)
        if current is not None:
            targets[episode.number] = _moved(current, episode, now)
        elif is_target(episode, subscribed, record.cut):
            targets[episode.number] = _new_target(record, episode, now, scopes)
    updated: SubscriptionRecord = replace(record, targets=tuple(targets[number] for number in sorted(targets)))
    if answered:
        updated = replace(updated, catalog_status=read.listing.status, episode_count=read.listing.episode_count)
    if read.live:
        updated = replace(
            updated,
            kitsu_id=mapping.kitsu_id,
            mapping=replace(mapping, max_age_s=None),
            mapping_tvdb_season=read.tvdb_season,
            refreshed_at=now.isoformat(),
            problem=None if record.problem is SubscriptionProblem.CATALOG_CONFLICT else record.problem,
        )
    return _reviewed(updated) if reviewing else updated


def skip_active(target: SubscriptionTarget) -> bool:
    """Whether the user's request to stop waiting for Polish still binds the current deadline of *target*."""
    return target.polish_skip is not None and target.polish_skip.due == target.due_at


def next_search_at(target: SubscriptionTarget, checked_at: datetime | None) -> datetime | None:
    """Return the next search of a due *target* after *checked_at*: its grid, 15 min while reads pend, or its skip."""
    due: datetime | None = _moment(target.due_at)
    if target.state is not TargetState.DUE or due is None or target.reason == OWNER_CANCELLED:
        return None
    skip: PolishSkip | None = target.polish_skip
    if skip is not None and skip_active(target) and not skip.settled and not skip.tried:
        return _required(skip.at)
    if checked_at is None or checked_at < due:
        return due
    if target.blocker is Blocker.PENDING:
        return checked_at + _QUARTER_HOUR
    age: timedelta = checked_at - due
    start: timedelta
    step: timedelta
    start, step = (
        (timedelta(0), _QUARTER_HOUR)
        if age < _FIRST_DAY
        else (_FIRST_DAY, _HOUR)
        if age < _THIRD_DAY
        else (_THIRD_DAY, _DAY)
    )
    return due + start + ((age - start) // step + 1) * step


def search_targets(record: SubscriptionRecord, now: datetime, *, manual: bool) -> tuple[SubscriptionTarget, ...]:
    """Return the due targets one check searches: every one on a manual check, otherwise those whose time came."""
    checked: datetime | None = _moment(record.checked_at)
    return tuple(
        item
        for item in record.targets
        if (moment := next_search_at(item, checked)) is not None and (manual or moment <= now)
    )


def next_check_at(record: SubscriptionRecord, now: datetime) -> datetime | None:
    """Return when *record* needs its next check, before any retry delay the owner keeps in memory."""
    if record.anilist_id is None or record.problem is SubscriptionProblem.SEASON_UNRECOGNIZED:
        return None
    if record.review_pending:
        return now
    if record.paused:
        return None
    if record.problem is SubscriptionProblem.CATALOG_CONFLICT:
        return now
    checked: datetime | None = _moment(record.checked_at)
    moments: list[datetime] = [now if checked is None else checked + _DAY]
    if record.catalog_status != _HIATUS:
        moments.extend(
            moment
            for item in record.targets
            if item.state is TargetState.AWAITING_AIRING and (moment := _moment(item.due_at)) is not None
        )
    moments.extend(moment for item in record.targets if (moment := next_search_at(item, checked)) is not None)
    return min(moments)


def excluded(target: SubscriptionTarget) -> frozenset[str]:
    """Return the info hashes *target* excludes, reading former ``hash:fileIdx`` entries as their hash."""
    return frozenset(item.partition(":")[0] for item in target.tried)


def completed(record: SubscriptionRecord) -> bool:
    """Whether a finished season has every target satisfied and, with a known cut, every episode after it."""
    count: int | None = record.episode_count
    if record.catalog_status != _FINISHED or count is None:
        return False
    numbers: set[int] = {item.number for item in record.targets}
    if any(item.state is not TargetState.SATISFIED for item in record.targets):
        return False
    return record.cut is None or set(range(record.cut + 1, count + 1)) <= numbers


def renumbered(record: SubscriptionRecord, read: ListingRead) -> bool:
    """Whether a live *read* shifts the saved episode numbers of *record* within their seasons, which it accepts."""
    return read.live and not _catalog_changed(record, read) and _numbering_changed(record, read, _NUMBERING_FIELDS)


def _catalog_changed(record: SubscriptionRecord, read: ListingRead) -> bool:
    current: AniZipMapping = read.mapping
    if record.kitsu_id is not None and current.kitsu_id is not None and current.kitsu_id != record.kitsu_id:
        return True
    return _numbering_changed(record, read, _SEASON_FIELDS)


def _numbering_changed(record: SubscriptionRecord, read: ListingRead, fields: tuple[str, ...]) -> bool:
    saved: AniZipMapping | None = record.mapping
    if saved is None:
        return False
    return any(
        _differs(value, read.mapping.raw_episodes.get(key), fields)
        for key, value in saved.raw_episodes.items()
        if key.isascii()
        and key.isdecimal()
        and numbering_gap(saved, int(key), record.mapping_tvdb_season, movie=read.movie) is None
    )


def _differs(saved: JsonObject, current: JsonObject | None, fields: tuple[str, ...]) -> bool:
    fresh: JsonObject = current or {}
    return any(saved.get(key) is not None and fresh.get(key) != saved.get(key) for key in fields)


def _new_target(
    record: SubscriptionRecord, episode: ListedEpisode, now: datetime, scopes: tuple[LegacyScope, ...]
) -> SubscriptionTarget:
    due: str | None = _due_at(episode, None, now)
    moment: datetime | None = _moment(due)
    migrated: datetime | None = _moment(record.migrated_at)
    if (
        record.anilist_id is not None
        and migrated is not None
        and moment is not None
        and moment < migrated
        and any(scope.covers(record.anilist_id, episode.number) for scope in scopes)
    ):
        return SubscriptionTarget(episode.number, due, TargetState.MANUAL, reason=LEGACY_ORDERED)
    return SubscriptionTarget(episode.number, due, _open_state(moment, now))


def _untouched(target: SubscriptionTarget) -> bool:
    return (
        target.state in {TargetState.AWAITING_AIRING, TargetState.DUE}
        and target.attempts == 0
        and target.started == 0
        and not target.tried
        and not target.failures
        and target.admission_id is None
        and target.polish_skip is None
    )


def _moved(target: SubscriptionTarget, episode: ListedEpisode, now: datetime) -> SubscriptionTarget:
    if target.state not in {TargetState.AWAITING_AIRING, TargetState.DUE}:
        return target
    due: str | None = _due_at(episode, target.due_at, now)
    return replace(target, due_at=due, state=_open_state(_moment(due), now))


def _due_at(episode: ListedEpisode, current: str | None, now: datetime) -> str | None:
    moment: datetime | None = anilist_date(episode)
    if moment is not None:
        return moment.isoformat()
    if current is not None:
        return current
    return now.isoformat() if episode.aired else None


def _open_state(due: datetime | None, now: datetime) -> TargetState:
    return TargetState.DUE if due is not None and due <= now else TargetState.AWAITING_AIRING


def _reviewed(record: SubscriptionRecord) -> SubscriptionRecord:
    migrated: datetime | None = _moment(record.migrated_at)
    late: bool = migrated is not None and any(
        item.state in {TargetState.AWAITING_AIRING, TargetState.DUE}
        and (moment := _moment(item.due_at)) is not None
        and moment < migrated
        for item in record.targets
    )
    if late and not record.paused:
        return replace(record, review_pending=False, paused=True, pause_reason=PauseReason.MIGRATED_DUE)
    return replace(record, review_pending=False)


def _required(value: str) -> datetime:
    moment: datetime | None = _moment(value)
    if moment is None:
        msg: str = "A subscription time is required"
        raise ValueError(msg)
    return moment


def _display_key(record: SubscriptionRecord) -> tuple[int, float, str, str]:
    nearest: SubscriptionTarget | None = _nearest(record)
    due: datetime | None = None if nearest is None else _moment(nearest.due_at)
    bucket: int = 0 if record.problem is not None else 3 if record.paused else 1 if due is not None else 2
    deadline: float = due.timestamp() if bucket == 1 and due is not None else 0.0
    return bucket, deadline, record.title.casefold(), record.subscription_id


def _lagging(record: SubscriptionRecord) -> SubscriptionTarget | None:
    lagging: list[SubscriptionTarget] = [
        item for item in record.targets if item.state in _LAGGING_STATES and item.reason != OWNER_CANCELLED
    ]
    return min(lagging, key=lambda item: item.number) if lagging else None


def _nearest(record: SubscriptionRecord) -> SubscriptionTarget | None:
    dated: list[tuple[datetime, int, SubscriptionTarget]] = [
        (moment, item.number, item)
        for item in record.targets
        if item.state in _OPEN_STATES
        and item.reason != OWNER_CANCELLED
        and (moment := _moment(item.due_at)) is not None
    ]
    return min(dated, key=lambda entry: entry[:2])[2] if dated else None


def _optional_whole(value: int | None, least: int) -> bool:
    return value is None or (type(value) is int and value >= least)


def _moment(value: str | None) -> datetime | None:
    if value is None:
        return None
    moment: datetime = datetime.fromisoformat(value)
    if moment.tzinfo is None:
        msg: str = "A subscription time carries its timezone"
        raise ValueError(msg)
    return moment
