"""What AniShift downloaded and follows, first by AniList entry and then by the title of the MyAnimeList list."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from anishift.application.control import WatchState
from anishift.application.library import LibrarySeries, downloaded_episodes, library_entries, library_label
from anishift.application.mal_list.ids import Ids
from anishift.application.mal_list.types import LocalFacts

__all__ = ["LocalEntry", "LocalTitles", "local_entries", "local_titles"]


# ── Entries ───────────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class LocalEntry:
    """One AniList entry AniShift ordered, downloaded or follows."""

    anilist_id: int
    name: str = field(default="", repr=False)
    """Name of the entry in AniShift, empty while only an order knows it."""
    finished: bool = False
    """Whether any episode was put ready into the Library, also when its file is gone."""
    downloaded: int | None = None
    """Highest finished episode number inside the entry, ``None`` when no finished file has one."""
    subscribed: bool = False


def local_entries(state: WatchState, series: Mapping[int, LibrarySeries]) -> tuple[LocalEntry, ...]:
    """Return every known entry; the finished ones go last in the order of their newest download."""
    followed: dict[int, str] = {item.anilist_id: item.title for item in state.subscriptions if item.anilist_id}
    stems: dict[str, str] = {record.set_id: record.stem for record in state.ready_groups}
    finished: dict[int, LocalEntry] = {}
    for set_id, episode in downloaded_episodes(state).items():
        anilist_id: int = episode.anilist_id
        older: LocalEntry | None = finished.pop(anilist_id, None)
        numbers: tuple[int, ...] = tuple(
            number for number in (episode.number, None if older is None else older.downloaded) if number is not None
        )
        name: str = _name(anilist_id, series, followed) or library_label(stems[set_id]).title
        finished[anilist_id] = LocalEntry(
            anilist_id, name, finished=True, downloaded=max(numbers, default=None), subscribed=anilist_id in followed
        )
    waiting: list[LocalEntry] = [
        LocalEntry(anilist_id, _name(anilist_id, series, followed), subscribed=anilist_id in followed)
        for anilist_id in sorted(library_entries(state) - finished.keys())
    ]
    return (*waiting, *finished.values())


def _name(anilist_id: int, series: Mapping[int, LibrarySeries], followed: Mapping[int, str]) -> str:
    known: LibrarySeries | None = series.get(anilist_id)
    return known.entry_title if known is not None else followed.get(anilist_id, "")


# ── Titles ────────────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class LocalTitles:
    """The entries joined by their MyAnimeList numbers."""

    facts: Mapping[int, LocalFacts] = field(default_factory=dict)
    finished: Mapping[int, str] = field(default_factory=dict, repr=False)
    """Name in AniShift of every title with a finished episode."""
    unpaired: tuple[str, ...] = field(default=(), repr=False)
    """Names of finished entries MyAnimeList has no number for."""


def local_titles(entries: tuple[LocalEntry, ...], ids: Ids) -> LocalTitles:
    """Join *entries* by the numbers of *ids*; of two entries with one number the later one is opened."""
    facts: dict[int, LocalFacts] = {}
    finished: dict[int, str] = {}
    unpaired: list[str] = []
    for entry in entries:
        mal_id: int | None = ids.mal_id(entry.anilist_id)
        if mal_id is None:
            if entry.finished and entry.anilist_id in ids.entries:
                unpaired.append(entry.name)
            continue
        other: LocalFacts = facts.get(mal_id, LocalFacts())
        numbers: tuple[int, ...] = tuple(
            number for number in (other.downloaded, entry.downloaded) if number is not None
        )
        facts[mal_id] = LocalFacts(
            downloaded=max(numbers, default=None),
            subscribed=other.subscribed or entry.subscribed,
            anilist_id=entry.anilist_id,
        )
        if entry.finished:
            finished[mal_id] = entry.name
    return LocalTitles(facts, finished, tuple(unpaired))
