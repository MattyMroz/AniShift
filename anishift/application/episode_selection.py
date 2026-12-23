"""Project catalogue facts into E1 episode lists, H1 targets and owner-ranked stream offers without I/O."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from statistics import median
from typing import Any, Final

from anishift.application.discovery import VIDEO_SOURCE_SUFFIXES
from anishift.application.episode_confidence import confidence
from anishift.application.episode_identity import (
    FIRST_BRACKET,
    IdentityAssessment,
    IdentityEvidence,
    IdentityVerdict,
    classify_release_name,
    identity_evidence,
    is_conflict,
)
from anishift.application.episode_releases import (
    NAME_PRIORITY,
    EpisodeRelease,
    ReleaseFile,
    merge_releases,
    size_bytes,
)
from anishift.application.release_quality import (
    BlurayPreference,
    Origin,
    ReleaseTraits,
    ResolutionClass,
    SeedClass,
    class_key,
    low_transcode,
    order_tail,
    quality_score,
    release_traits,
    resolution_class,
    seed_class,
    untouched_bluray,
)

__all__ = [
    "OFFER_REASONS",
    "AniZipMapping",
    "CandidateNumbering",
    "EntryGroup",
    "EpisodeKey",
    "EpisodeListing",
    "EpisodeName",
    "EpisodeOffer",
    "Franchise",
    "FranchiseEntry",
    "FranchiseGraph",
    "FranchiseRelation",
    "IdentityAssessment",
    "IdentityVerdict",
    "JsonObject",
    "ListedEpisode",
    "ListedSpecial",
    "RankedCandidate",
    "SeasonDates",
    "StreamCandidate",
    "confidence_text",
    "continues_season_one",
    "entry_title",
    "episode_listing",
    "fill_episode_titles",
    "first_season_numbering",
    "franchise_traversal",
    "franchise_view",
    "identity_target",
    "lacks_english_title",
    "list_order",
    "local_episode",
    "numbering_gap",
    "own_season",
    "own_season_numbering",
    "premiere_order",
    "quality_text",
    "rank_candidates",
    "rank_offer",
    "representative",
    "season_dates",
    "streams_releases",
    "suggestion",
    "tvdb_show_id",
    "visible",
]

# ── Constants ─────────────────────────────────────────────────────────────────

type JsonObject = Mapping[str, Any]
"""Raw JSON object of a catalogue response, kept exactly as the provider returned it."""

type _Level = tuple[ResolutionClass, int]
"""Resolution class of a row with the distance of another known height from 1080 lines."""

_CHAIN_RELATIONS: Final[frozenset[str]] = frozenset({"PREQUEL", "SEQUEL"})
"""AniList relations that extend the identity chain of the selected entry."""

_LEAF_RELATIONS: Final[frozenset[str]] = frozenset({"SIDE_STORY", "SPIN_OFF", "ALTERNATIVE", "SUMMARY", "PARENT"})
"""AniList relations that attach an entry without expanding its own chain."""

_PARENT_RELATION: Final[str] = "PARENT"
"""Relation through which a directly selected extra reaches its parent chain."""

_SELF_RELATION: Final[str] = "SELF"
"""Relation label of the selected entry in its own franchise view."""

_ANIME_TYPE: Final[str] = "ANIME"
"""AniList media type of every node the franchise graph keeps."""

SEASON_FORMATS: Final[frozenset[str]] = frozenset({"TV", "TV_SHORT", "ONA"})
"""AniList formats that count as a season of the identity chain."""

_EXTRA_FORMATS: Final[frozenset[str]] = frozenset({"OVA", "SPECIAL"})
"""AniList formats shown as extras of a franchise."""

_UNKNOWN_YEAR: Final[int] = 9999
"""Sort year of a season without a start year, placing it after every dated season."""

_UNKNOWN_STATUS: Final[str] = "UNKNOWN"
"""Status value of an entry whose AniList status is absent."""

_YEAR_END_MONTH: Final[int] = 13
"""Sort month placing a premiere known only by its year after every full date of that year."""

_RELEASING: Final[str] = "RELEASING"
"""AniList status whose aired count comes from past schedule dates."""

MOVIE_FORMAT: Final[str] = "MOVIE"
"""AniList format of a film; its H1 target carries no airing years."""

_FINISHED: Final[str] = "FINISHED"
"""AniList status whose aired count is the AniList episode count."""

_EXTRA_PREFIX: Final[str] = "Extra: "
"""Prefix ani.zip puts before titles of extra episodes."""

_HIGH_RESOLUTIONS: Final[frozenset[int]] = frozenset({1080, 2160})
"""Heights whose matching candidate hides lower resolutions from the list (U-24)."""

_HIDDEN_MAX_HEIGHT: Final[int] = 720
"""Tallest known height hidden while a matching high-resolution candidate exists."""

SMALL_SHARE: Final[float] = 0.5
"""Share of the median seeded matching WEB original of one resolution below which an unmarked release is small."""

SIZE_GROUP_SHARE: Final[float] = 0.95
"""Share of the largest file of a size group down to which another file of its resolution ties on bitrate."""

_DUB_DECLARED: Final[re.Pattern[str]] = re.compile(r"(?i)(?<![a-z])(?:voice[ ._-]?over|MVO|dub(?:bed|bing)?)(?![a-z])")
"""Voice-over or dub a release name declares; without declared original audio it puts a preferred Blu-ray later."""

_CONTAINER: Final[re.Pattern[str]] = re.compile(r"[^/\\]\.([^\s./\\()\[\]{}]+)$")
"""Final suffix of the selected file name; a dot followed by spaces or brackets, as in ``(TrueHD 5.1)``, is not one."""

_EARLY: Final[timedelta] = timedelta(days=2)
"""Margin before an episode's air date within which a release may still be that episode."""

_MATCH_EARLY: Final[timedelta] = timedelta(days=30)
"""Margin before an episode's air date beyond which even a matching release is an older episode."""

_ECHO_BEFORE: Final[timedelta] = timedelta(days=1)
"""Earliest publication before a season episode aired that still counts as its weekly release."""

_ECHO_AFTER: Final[timedelta] = timedelta(days=3)
"""Latest publication after a season episode aired that still counts as its weekly release."""

_ECHO_GAP: Final[timedelta] = timedelta(days=14)
"""Shortest delay after the target aired for a weekly release of another episode number."""

_WEEKLY_MARGIN: Final[timedelta] = timedelta(days=14)
"""Margin before an unscheduled episode's weekly estimated air date."""

_ABSOLUTE_LATE: Final[timedelta] = timedelta(days=14)
"""Latest publication after the target aired at which a bare absolute number may still be the target."""

_NUMBERING_REASONS: Final[frozenset[str]] = frozenset(
    {
        "A franchise alias does not identify this installment.",
        "Bare number is not the local episode; absolute numbering is not established.",
        "Mapped number equals the target absolute number; numbering is ambiguous.",
    }
)
"""H1 reasons that leave only the numbering system of a bare number unresolved."""

_CHECKSUM: Final[re.Pattern[str]] = re.compile(r"[\[(]([0-9A-Fa-f]{8})[\])]")
"""CRC32 of a file written in brackets or parentheses."""

_PUBLISHED_EARLY: Final[IdentityAssessment] = IdentityAssessment(
    IdentityVerdict.MISMATCH, "Published before the target episode aired."
)
"""Verdict of a release published more than the margin before the target episode aired."""

_ABSOLUTE_ONLY: Final[IdentityAssessment] = IdentityAssessment(
    IdentityVerdict.MATCH, "Bare number is the target absolute number; no local episode had that number yet."
)
"""Verdict of a bare absolute number published near the target air date that the season rules out as local."""

_WEEKLY_ECHO: Final[IdentityAssessment] = IdentityAssessment(
    IdentityVerdict.MISMATCH, "Published when the season episode with this number aired."
)
"""Verdict of another episode number published with that season episode, weeks after the target aired."""

_BEYOND_SEASON: Final[IdentityAssessment] = IdentityAssessment(
    IdentityVerdict.MISMATCH, "Bare number lies beyond the target season."
)
"""Verdict of a bare number above the last absolute number of the target season."""

_GROUP_NUMBERING: Final[IdentityAssessment] = IdentityAssessment(
    IdentityVerdict.MISMATCH, "Release group numbers this season from 1."
)
"""Verdict of a group's SxxEyy absolute-number echo published once that local episode aired, beside its local match."""

_GROUP_SEASON: Final[IdentityAssessment] = IdentityAssessment(
    IdentityVerdict.MISMATCH, "Release group marks the target season elsewhere in the offer."
)
"""Verdict of a group's unmarked franchise-alias local number once it marks the target season in a match."""

_CHECKSUM_REASON: Final[str] = "File checksum equals an assessed release."
"""Explain a verdict taken over from another row carrying the same CRC32."""

OFFER_REASONS: Final[frozenset[str]] = frozenset(
    {
        _PUBLISHED_EARLY.reason,
        _ABSOLUTE_ONLY.reason,
        _WEEKLY_ECHO.reason,
        _BEYOND_SEASON.reason,
        _GROUP_NUMBERING.reason,
        _GROUP_SEASON.reason,
        _CHECKSUM_REASON,
    }
)
"""Explanations the offer rules give beside the frozen H1 reasons."""


class EntryGroup(StrEnum):
    """Group of a franchise entry in the view, in display order."""

    SEASON = "season"
    EXTRA = "extra"
    OTHER = "other"


def entry_title(english: str | None, romaji: str) -> str:
    """Return the title every panel view shows for one AniList entry: English when known, else romaji."""
    return (english or "").strip() or romaji


@dataclass(frozen=True, slots=True)
class FranchiseEntry:
    """One AniList entry of a franchise view."""

    anilist_id: int
    romaji: str
    english: str | None
    native: str | None
    format: str | None
    status: str
    year: int | None
    start: date | None
    relation: str
    group: EntryGroup
    mal_id: int | None = None
    """MyAnimeList number of the same title."""


@dataclass(frozen=True, slots=True)
class FranchiseRelation:
    """One fetched AniList relation between two anime entries."""

    source_id: int
    target_id: int
    relation: str


@dataclass(frozen=True, slots=True)
class Franchise:
    """Franchise view of the selected entry with its real relations."""

    selected_id: int
    entries: tuple[FranchiseEntry, ...]
    relations: tuple[FranchiseRelation, ...]
    complete: bool
    as_of: datetime | None = None
    """Moment the saved answers were read from AniList, None for a live answer."""


@dataclass(frozen=True, slots=True)
class FranchiseGraph:
    """Every fetched franchise node as raw AniList JSON, internal to the service and the H1 target builder."""

    root_id: int
    nodes: Mapping[int, JsonObject]
    queried: frozenset[int]
    complete: bool
    as_of: datetime | None = None
    """Moment the saved answers were read from AniList, None for a live answer."""


@dataclass(frozen=True, slots=True)
class LibraryGraph:
    """Every fetched franchise node of several Library entries as raw AniList JSON."""

    nodes: Mapping[int, JsonObject]
    queried: frozenset[int]
    as_of: datetime | None = None
    """Moment the saved answers were read from AniList, None for a live answer."""


@dataclass(frozen=True, slots=True)
class ListedEpisode:
    """One numbered episode of an entry."""

    number: int
    title_en: str | None = None
    title_romaji: str | None = None
    airs_at: datetime | None = None
    season: int | None = None
    episode: int | None = None
    absolute: int | None = None
    aired: bool = False
    airs_at_fallback: bool = False

    @property
    def title(self) -> str | None:
        """Return the English title, else the romaji one."""
        return self.title_en or self.title_romaji


@dataclass(frozen=True, slots=True)
class EpisodeName:
    """Catalogue facts one downloaded episode set is named after: entry title, listed episode and film format."""

    title: str
    episode: ListedEpisode
    film: bool = False


@dataclass(frozen=True, slots=True)
class ListedSpecial:
    """One ani.zip special keyed ``S1``, ``S2`` and so on."""

    key: str
    title: str | None
    airs_on: date | None


@dataclass(frozen=True, slots=True)
class AniZipMapping:
    """Parsed ani.zip mapping of one entry together with its raw ``episodes`` object."""

    kitsu_id: int | None
    catalog_type: str | None
    episode_count: int | None
    episodes: tuple[ListedEpisode, ...]
    specials: tuple[ListedSpecial, ...]
    max_age_s: int | None
    raw_episodes: Mapping[str, JsonObject]


@dataclass(frozen=True, slots=True)
class EpisodeListing:
    """Episode list of one entry joined from ani.zip, the AniList schedule and the episode count."""

    anilist_id: int
    kitsu_id: int | None
    catalog_type: str | None
    status: str
    episode_count: int | None
    episodes: tuple[ListedEpisode, ...]
    specials: tuple[ListedSpecial, ...]
    aired: int | None
    schedule_warning: str | None
    schedule_retry_at: datetime | None
    catalog_as_of: datetime | None = None
    """Moment the saved AniList answers behind this list were read, None when AniList answered now."""


@dataclass(frozen=True, slots=True)
class StreamCandidate:
    """One release stream as its source returned it, with the language declarations that source made."""

    info_hash: str
    name: str | None
    file_index: int | None
    file_name: str | None
    release: str
    path: str | None
    seeders: int | None
    size_text: str | None
    provider: str | None
    tags: tuple[str, ...]
    trackers: tuple[str, ...]
    source: str = "torrentio"
    subtitle_languages: tuple[str, ...] = ()
    audio_languages: tuple[str, ...] = ()
    language_tags: tuple[str, ...] = ()
    file_count: int | None = None
    torrent_id: int | None = None
    file_size: int | None = None
    published: datetime | None = None


@dataclass(frozen=True, slots=True)
class SeasonDates:
    """Air dates of the season's local episodes, its AniList episode count and whether AniList schedules it."""

    aired: Mapping[int, datetime]
    episodes: int | None
    scheduled: bool


@dataclass(frozen=True, slots=True)
class EpisodeKey:
    """One episode of one AniList entry."""

    anilist_id: int
    number: int


@dataclass(frozen=True, slots=True)
class CandidateNumbering:
    """Expose only the parsed and target numbers needed to explain a release row."""

    mode: str
    season: int | None
    number: Decimal | None
    part: int | None
    local: int | None
    episode: int | None
    absolute: int | None
    target_season: int | None
    named_season: int | None
    target_part: int | None


@dataclass(frozen=True, slots=True)
class RankedCandidate:
    """One release row assessed on its representative file; *other_episode* says its name prints another number."""

    stream: StreamCandidate
    identity: IdentityAssessment
    traits: ReleaseTraits
    quality: float
    confidence: float | None
    conflict: bool
    ambiguous: bool
    release_name_only: bool
    supported: bool | None
    files: tuple[str, ...]
    numbering: CandidateNumbering | None = None
    pack: bool = False
    other_episode: bool = False


@dataclass(frozen=True, slots=True)
class EpisodeOffer:
    """Ranked streams of one episode with the suggested index; derived numbering suggests only a match."""

    key: EpisodeKey
    candidates: tuple[RankedCandidate, ...]
    suggestion: int | None
    checked_at: datetime
    counts: dict[str, int]
    numbering: bool = True
    source_lines: tuple[str, ...] = ()
    status: str | None = None
    pending: tuple[str, ...] = ()
    derived_numbering: bool = False


def franchise_traversal(
    selected_id: int, nodes: Mapping[int, JsonObject], queried: frozenset[int]
) -> tuple[frozenset[int], frozenset[int], frozenset[int]]:
    """Return the identity chain, the displayed entries and the unexpanded chain nodes of *selected_id*."""
    chain, attached, missing = _walk(selected_id, nodes, queried)
    return frozenset(chain), frozenset(attached), missing


def franchise_view(graph: FranchiseGraph, selected_id: int) -> Franchise:
    """Project the franchise view of *selected_id* from the fetched graph."""
    chain, attached, missing = _walk(selected_id, graph.nodes, graph.queried)
    members: frozenset[int] = frozenset(chain)
    entries: list[FranchiseEntry] = [
        _entry(graph.nodes[identifier], relation, in_chain=identifier in members)
        for identifier, relation in attached.items()
    ]
    entries.sort(key=_entry_order, reverse=True)
    return Franchise(
        selected_id=selected_id,
        entries=tuple(entries),
        relations=_relations(graph.nodes),
        complete=not missing,
        as_of=graph.as_of,
    )


def identity_target(  # noqa: PLR0913 - the airing clock and the numbering stay explicit call-site facts
    graph: FranchiseGraph,
    selected_id: int,
    mapping: AniZipMapping,
    number: int,
    *,
    now: datetime,
    numbering: bool = True,
    short_titles: Sequence[str] = (),
) -> dict[str, object]:
    """Build one episode's H1 target; a releasing entry airs until *now*, no *numbering* leaves episodes empty.

    Titles of *short_titles* join the aliases unless another series of the graph carries them.
    """
    nodes: Mapping[int, JsonObject] = graph.nodes
    chain, _, missing = _walk(selected_id, nodes, graph.queried)
    members: frozenset[int] = frozenset(chain)
    titles: list[str] = _titles(nodes[selected_id], sort_keys=True)
    first_season: JsonObject | None = None if missing else _first_season(chain, nodes)
    if first_season is not None:
        titles.extend(_titles(first_season))
    key: str = str(number)
    episode: JsonObject = (mapping.raw_episodes.get(key) or {}) if numbering else {}
    selected: JsonObject = nodes[selected_id]
    earlier: list[JsonObject] = [
        selected,
        *(
            nodes[item]
            for item in chain
            if nodes[item]["format"] in SEASON_FORMATS and _debut(nodes[item]) <= _debut(selected)
        ),
    ]
    years: set[int] = (
        set()
        if selected["format"] == MOVIE_FORMAT
        else {year for node in earlier for year in _airing_years(node, now.year)}
    )
    other_series: list[str] = list(
        dict.fromkeys(
            title for identifier, node in nodes.items() if identifier not in members for title in _titles(node)
        )
    )
    taken: frozenset[str] = frozenset(title.casefold() for title in other_series)
    titles.extend(title for title in short_titles if title.casefold() not in taken)
    return {
        "aliases": list(dict.fromkeys(titles)),
        "years": sorted(years),
        "type": nodes[selected_id]["format"],
        "local_episode": number,
        "episodes": nodes[selected_id].get("episodes"),
        "season": episode.get("seasonNumber"),
        "episode": episode.get("episodeNumber"),
        "absolute": episode.get("absoluteEpisodeNumber"),
        "episode_title": _episode_title(episode),
        "other_series": other_series,
        "other_episode_titles": [
            title for other, value in mapping.raw_episodes.items() if other != key and (title := _episode_title(value))
        ],
    }


def first_season_numbering(mapping: AniZipMapping, number: int) -> AniZipMapping:
    """Return *mapping* numbering local episode *number* as season one with the same episode and absolute number."""
    key: str = str(number)
    episode: dict[str, object] = {
        **(mapping.raw_episodes.get(key) or {}),
        "seasonNumber": 1,
        "episodeNumber": number,
        "absoluteEpisodeNumber": number,
    }
    return replace(mapping, raw_episodes={**mapping.raw_episodes, key: episode})


def continues_season_one(season: int | None, episode: int | Decimal | None, number: int) -> bool:
    """Return whether local episode *number* is counted on inside season one after the entries before it."""
    return season == 1 and episode is not None and episode > number


def own_season(mapping: AniZipMapping, named: int | None) -> int | None:
    """Return the season *named* of an entry whose every mapped regular episode continues season one, else None."""
    regular: list[ListedEpisode] = [
        episode for episode in mapping.episodes if episode.season and episode.episode is not None
    ]
    continued: bool = all(continues_season_one(item.season, item.episode, item.number) for item in regular)
    return named if regular and continued else None


def local_episode(episode: ListedEpisode, season: int) -> ListedEpisode:
    """Return *episode* numbered locally in *season*; a special keeps its mapped number."""
    return episode if episode.season == 0 else replace(episode, season=season, episode=episode.number)


def own_season_numbering(mapping: AniZipMapping, number: int, season: int | None) -> AniZipMapping:
    """Return *mapping* numbering local episode *number* inside its own *season*, with its absolute number kept."""
    key: str = str(number)
    episode: JsonObject = mapping.raw_episodes.get(key) or {}
    pair: tuple[int, int] | None = _season_episode(episode)
    if season is None or pair is None or pair[0] == 0:
        return mapping
    numbered: dict[str, object] = {**episode, "seasonNumber": season, "episodeNumber": number}
    return replace(mapping, raw_episodes={**mapping.raw_episodes, key: numbered})


def numbering_gap(mapping: AniZipMapping, number: int, tvdb_season: int | None, *, movie: bool) -> str | None:
    """Return why local episode *number* lacks target numbering: ``none``, ``duplicate`` or ``tvdb_season``."""
    if movie:
        return None
    pair: tuple[int, int] | None = _season_episode(mapping.raw_episodes.get(str(number)))
    if pair is None:
        return "none"
    if any(
        key.isascii() and key.isdecimal() and int(key) < number and _season_episode(value) == pair
        for key, value in mapping.raw_episodes.items()
    ):
        return "duplicate"
    if tvdb_season is not None and pair[0] != tvdb_season:
        return "tvdb_season"
    return None


def tvdb_show_id(mapping: AniZipMapping) -> int | None:
    """Return the only TheTVDB series ID of the numbered ani.zip episodes, ``None`` for none or several."""
    shows: set[int] = {
        show
        for key, value in mapping.raw_episodes.items()
        if key.isascii() and key.isdecimal() and type(show := value.get("tvdbShowId")) is int and show > 0
    }
    return next(iter(shows)) if len(shows) == 1 else None


def lacks_english_title(mapping: AniZipMapping, episode: ListedEpisode, tvdb_season: int | None) -> bool:
    """Return whether *episode* has no English title but a certain ``(season, episode)`` pair to look one up."""
    return episode.title_en is None and numbering_gap(mapping, episode.number, tvdb_season, movie=False) is None


def fill_episode_titles(
    listing: EpisodeListing,
    mapping: AniZipMapping,
    titles: Mapping[tuple[int, int], str],
    tvdb_season: int | None,
) -> EpisodeListing:
    """Return *listing* with English titles from *titles* where an episode lacks one and its numbering is certain."""
    return replace(
        listing, episodes=tuple(_titled(episode, mapping, titles, tvdb_season) for episode in listing.episodes)
    )


def _titled(
    episode: ListedEpisode, mapping: AniZipMapping, titles: Mapping[tuple[int, int], str], tvdb_season: int | None
) -> ListedEpisode:
    pair: tuple[int, int] | None = _season_episode(mapping.raw_episodes.get(str(episode.number)))
    if pair is None or not lacks_english_title(mapping, episode, tvdb_season):
        return episode
    title: str | None = titles.get(pair)
    return episode if title is None else replace(episode, title_en=title)


def _season_episode(episode: JsonObject | None) -> tuple[int, int] | None:
    if episode is None:
        return None
    season: object = episode.get("seasonNumber")
    number: object = episode.get("episodeNumber")
    return (season, number) if type(season) is int and type(number) is int else None


def episode_listing(  # noqa: PLR0913, PLR0917
    anilist_id: int,
    mapping: AniZipMapping,
    status: str,
    episode_count: int | None,
    schedule: Sequence[ListedEpisode],
    now: datetime,
    *,
    schedule_warning: str | None = None,
    schedule_retry_at: datetime | None = None,
    catalog_as_of: datetime | None = None,
) -> EpisodeListing:
    """Join ani.zip episodes with the AniList schedule and fill numbers up to the known episode count."""
    count: int | None = episode_count
    if count is None and mapping.episode_count is not None:
        count = max((mapping.episode_count, *(planned.number for planned in schedule)))
    aired: int | None = _aired(status, episode_count, schedule, now)
    dated: dict[int, datetime] = {
        planned.number: planned.airs_at for planned in schedule if planned.airs_at is not None
    }
    listed: dict[int, ListedEpisode] = {episode.number: episode for episode in mapping.episodes}
    for planned in schedule:
        known: ListedEpisode | None = listed.get(planned.number)
        listed[planned.number] = planned if known is None else replace(known, airs_at=planned.airs_at or known.airs_at)
    for number in range(1, (count or 0) + 1):
        listed.setdefault(number, ListedEpisode(number=number))
    return EpisodeListing(
        anilist_id=anilist_id,
        kitsu_id=mapping.kitsu_id,
        catalog_type=mapping.catalog_type,
        status=status,
        episode_count=count,
        episodes=tuple(
            replace(
                listed[number],
                aired=_episode_aired(number, dated.get(number), aired, now),
                airs_at_fallback=listed[number].airs_at is not None and number not in dated,
            )
            for number in sorted(listed)
        ),
        specials=mapping.specials,
        aired=aired,
        schedule_warning=schedule_warning,
        schedule_retry_at=schedule_retry_at,
        catalog_as_of=catalog_as_of,
    )


def season_dates(listing: EpisodeListing, episodes: int | None) -> SeasonDates:
    """Return the dated local episodes of *listing*, the AniList count *episodes* and whether AniList dates any."""
    return SeasonDates(
        aired={episode.number: episode.airs_at for episode in listing.episodes if episode.airs_at is not None},
        episodes=episodes,
        scheduled=any(episode.airs_at is not None and not episode.airs_at_fallback for episode in listing.episodes),
    )


def streams_releases(
    streams: Sequence[StreamCandidate], *, pack_name: Callable[[str], bool]
) -> tuple[EpisodeRelease, ...]:
    """Merge source streams without file inventories into releases for ranking."""
    return merge_releases(streams, {}, pack_name=pack_name)


def representative(
    assessed: Sequence[tuple[ReleaseFile, IdentityEvidence]],
) -> tuple[ReleaseFile, IdentityEvidence]:
    """Return the file best matching the target: match, uncertain, conflict, then confidence, then path."""
    return min(
        assessed,
        key=lambda item: (_identity_rank(item[1].assessment), -confidence(item[1]), item[0].scope or ""),
    )


def rank_candidates(
    target: Mapping[str, object],
    releases: Sequence[EpisodeRelease],
    *,
    donghua: bool,
    dates: SeasonDates | None = None,
    single: Callable[[str], Decimal | None] | None = None,
) -> tuple[RankedCandidate, ...]:
    """Assess every release, apply the offer rules, size each file, order; *single* reads a one-episode name."""
    assessed: tuple[tuple[RankedCandidate, IdentityEvidence], ...] = tuple(
        _ranked(target, release, donghua=donghua) for release in releases
    )
    marking: frozenset[str] = frozenset(
        group for row, evidence in assessed if _marks_season(row, evidence) and (group := _release_group(row))
    )
    local: frozenset[str] = frozenset(
        group for row, evidence in assessed if _local_match(row, evidence) and (group := _release_group(row))
    )
    ruled: tuple[RankedCandidate, ...] = tuple(
        replace(
            _offer_rule(row, evidence, dates, marking=marking, local=local),
            other_episode=_other_episode(row, evidence, single),
        )
        for row, evidence in assessed
    )
    return list_order(_sized(_same_checksum(ruled), single))


def rank_offer(offer: EpisodeOffer, *, bluray: bool) -> EpisodeOffer:
    """Re-rank an offer with or without the owner's Blu-ray preference and suggest its new first row."""
    candidates: tuple[RankedCandidate, ...] = list_order(
        tuple(_bluray_row(candidate, preferred=bluray) for candidate in offer.candidates)
    )
    index: int | None = suggestion(candidates, numbering=offer.numbering, match_only=offer.derived_numbering)[0]
    return replace(offer, candidates=candidates, suggestion=index)


def list_order(candidates: Sequence[RankedCandidate]) -> tuple[RankedCandidate, ...]:
    """Order rows by group, classes, match, a small file last, rounded quality, bitrate, release group, seeds, hash."""
    return tuple(sorted(candidates, key=_list_key))


def quality_text(candidate: RankedCandidate) -> str:
    """Return the quality exactly as the release list shows it."""
    return f"{candidate.quality:.0f}"


def confidence_text(candidate: RankedCandidate) -> str | None:
    """Return the confidence exactly as the release list shows it, or None when it is unknown."""
    return None if candidate.confidence is None else f"{candidate.confidence:.0%}"


def _bluray_row(candidate: RankedCandidate, *, preferred: bool) -> RankedCandidate:
    traits: ReleaseTraits = replace(
        candidate.traits, bluray_preference=_bluray_preference(candidate, preferred=preferred)
    )
    return replace(candidate, traits=traits, quality=quality_score(traits))


def _bluray_preference(candidate: RankedCandidate, *, preferred: bool) -> BlurayPreference:
    if not preferred or not untouched_bluray(candidate.traits):
        return BlurayPreference.NONE
    names: str = " ".join((candidate.stream.release, candidate.stream.file_name or "", candidate.stream.path or ""))
    original: bool = bool(candidate.traits.audio_languages) and not candidate.traits.dub_only
    dubbed: bool = _DUB_DECLARED.search(names) is not None and not original
    return BlurayPreference.LATER if candidate.pack or dubbed else BlurayPreference.FIRST


def _suggestible(candidate: RankedCandidate) -> bool:
    return (
        not candidate.conflict
        and not candidate.traits.dub_only
        and candidate.supported is not False
        and not low_transcode(candidate.traits)
    )


def visible(candidates: Sequence[RankedCandidate], keep: int | None = None) -> tuple[RankedCandidate, ...]:
    """Hide mismatches, low or shadowed transcodes, unseeded rows, others beside a live match and low beside high."""
    shown: frozenset[int] = _shown_positions(candidates, keep)
    return tuple(candidate for index, candidate in enumerate(candidates) if index in shown)


def suggestion(
    candidates: Sequence[RankedCandidate], *, numbering: bool, match_only: bool = False
) -> tuple[int | None, bool]:
    """Return the first seeded usable shown row, a match first and never another episode, and whether uncertain."""
    shadowed: frozenset[int] = _shadowed(candidates)
    usable: list[tuple[int, RankedCandidate]] = [
        (position, candidate)
        for position, candidate in enumerate(candidates)
        if _suggestible(candidate) and candidate.traits.seeders != 0 and position not in shadowed
    ]
    matches: list[int] = [position for position, item in usable if item.identity.verdict is IdentityVerdict.MATCH]
    pool: list[int] = (
        matches if match_only or matches else [position for position, item in usable if not item.other_episode]
    )
    index: int | None = _full_first(candidates, pool)
    if not numbering or index is None:
        return None, False
    return index, candidates[index].identity.verdict is not IdentityVerdict.MATCH


def _walk(
    selected_id: int, nodes: Mapping[int, JsonObject], queried: frozenset[int]
) -> tuple[tuple[int, ...], dict[int, str], frozenset[int]]:
    pending: list[int] = [selected_id]
    chain: dict[int, None] = {}
    attached: dict[int, str] = {selected_id: _SELF_RELATION}
    missing: set[int] = set()
    while pending:
        identifier: int = pending.pop()
        if identifier in chain:
            continue
        chain[identifier] = None
        node: JsonObject = nodes[identifier]
        if "relations" not in node or (not node["relations"]["edges"] and identifier not in queried):
            missing.add(identifier)
            continue
        parent_entry: bool = identifier == selected_id and node["format"] in _EXTRA_FORMATS
        edges: list[tuple[str, int]] = list(_followed_edges(node))
        for relation, target_id in edges:
            attached.setdefault(target_id, relation)
        pending.extend(
            target_id
            for relation, target_id in edges
            if relation in _CHAIN_RELATIONS or (parent_entry and relation == _PARENT_RELATION)
        )
    return tuple(chain), attached, frozenset(missing)


def _followed_edges(node: JsonObject) -> Iterator[tuple[str, int]]:
    for edge in node["relations"]["edges"]:
        relation: str = edge["relationType"]
        if edge["node"]["type"] == _ANIME_TYPE and relation in _CHAIN_RELATIONS | _LEAF_RELATIONS:
            yield relation, edge["node"]["id"]


def _anime_edges(node: JsonObject) -> Iterator[tuple[str, int]]:
    for edge in (node.get("relations") or {}).get("edges") or ():
        if edge["node"]["type"] == _ANIME_TYPE:
            yield edge["relationType"], edge["node"]["id"]


def _relations(nodes: Mapping[int, JsonObject]) -> tuple[FranchiseRelation, ...]:
    edges: set[tuple[int, int, str]] = {
        (identifier, target_id, relation)
        for identifier, node in nodes.items()
        for relation, target_id in _anime_edges(node)
    }
    return tuple(FranchiseRelation(source, target, relation) for source, target, relation in sorted(edges))


def _entry(node: JsonObject, relation: str, *, in_chain: bool) -> FranchiseEntry:
    title: JsonObject = node.get("title") or {}
    start: JsonObject = node.get("startDate") or {}
    status: object = node.get("status")
    return FranchiseEntry(
        anilist_id=node["id"],
        romaji=str(title.get("romaji") or ""),
        english=title.get("english"),
        native=title.get("native"),
        format=node.get("format"),
        status=status if isinstance(status, str) else _UNKNOWN_STATUS,
        year=start.get("year") or node.get("seasonYear"),
        start=_start_date(start),
        relation=relation,
        group=_group(node.get("format"), in_chain=in_chain),
        mal_id=node.get("idMal"),
    )


def _group(media_format: str | None, *, in_chain: bool) -> EntryGroup:
    if media_format in _EXTRA_FORMATS:
        return EntryGroup.EXTRA
    if media_format in SEASON_FORMATS and in_chain:
        return EntryGroup.SEASON
    return EntryGroup.OTHER


def _start_date(start: JsonObject) -> date | None:
    parts: tuple[object, ...] = (start.get("year"), start.get("month"), start.get("day"))
    if not all(isinstance(part, int) for part in parts):
        return None
    return date(start["year"], start["month"], start["day"])


def premiere_order(year: int | None, start: date | None) -> tuple[bool, int, int, int]:
    """Order premieres ascending with undated announcements as the newest; a bare year closes its year."""
    if year is None:
        return True, 0, 0, 0
    if start is None:
        return False, year, _YEAR_END_MONTH, 0
    return False, year, start.month, start.day


def _entry_order(entry: FranchiseEntry) -> tuple[bool, int, int, int, int]:
    return *premiere_order(entry.year, entry.start), entry.anilist_id


def _titles(node: JsonObject, *, sort_keys: bool = False) -> list[str]:
    title: JsonObject = node.get("title") or {}
    keys: list[str] = sorted(title) if sort_keys else list(title)
    return [title[key] for key in keys if title[key]]


def _first_season(chain: Sequence[int], nodes: Mapping[int, JsonObject]) -> JsonObject | None:
    seasons: list[JsonObject] = [
        nodes[identifier]
        for identifier in chain
        if identifier in nodes and nodes[identifier]["format"] in SEASON_FORMATS
    ]
    return min(seasons, key=_season_order, default=None)


def _debut(node: JsonObject) -> tuple[bool, int, int, int]:
    start: JsonObject = node.get("startDate") or {}
    return premiere_order(start.get("year") or node.get("seasonYear"), _start_date(start))


def _airing_years(node: JsonObject, current: int) -> range:
    start: int | None = (node.get("startDate") or {}).get("year") or node.get("seasonYear")
    if start is None:
        return range(0)
    end: int | None = (node.get("endDate") or {}).get("year")
    if end is None:
        end = current if node.get("status") == _RELEASING else start
    return range(start, max(start, end) + 1)


def _season_order(node: JsonObject) -> tuple[int, int]:
    return (node.get("startDate") or {}).get("year") or _UNKNOWN_YEAR, node["id"]


def _episode_title(episode: JsonObject) -> str | None:
    value: object = episode.get("title")
    if isinstance(value, Mapping):
        value = value.get("en") or value.get("x-jat")
    return value.removeprefix(_EXTRA_PREFIX).replace("`", "'") if isinstance(value, str) and value else None


def _aired(status: str, episode_count: int | None, schedule: Sequence[ListedEpisode], now: datetime) -> int | None:
    if status == _FINISHED:
        return episode_count
    if status != _RELEASING or not schedule:
        return None
    return sum(1 for planned in schedule if planned.airs_at is not None and planned.airs_at <= now)


def _episode_aired(number: int, anilist_date: datetime | None, aired: int | None, now: datetime) -> bool:
    if anilist_date is not None:
        return anilist_date <= now
    return aired is not None and number <= aired


def _container(file_name: str | None) -> str | None:
    found: re.Match[str] | None = _CONTAINER.search(file_name or "")
    return f".{found.group(1).casefold()}" if found else None


def _identity_rank(assessment: IdentityAssessment) -> int:
    if assessment.verdict is IdentityVerdict.MATCH:
        return 0
    return 2 if is_conflict(assessment) else 1


def _ranked(
    target: Mapping[str, object], release: EpisodeRelease, *, donghua: bool
) -> tuple[RankedCandidate, IdentityEvidence]:
    assessed: tuple[tuple[ReleaseFile, IdentityEvidence], ...] = tuple(
        (file, identity_evidence(target, file.identity_candidate(release.name))) for file in release.files
    )
    file: ReleaseFile | None = None
    identity: IdentityAssessment
    evidence: IdentityEvidence
    if assessed:
        file, evidence = representative(assessed)
        identity = evidence.assessment
    else:
        identity = classify_release_name(target, release.name)
        evidence = identity_evidence(target, {"release": release.name})
    traits: ReleaseTraits = release_traits(
        release.names,
        release.tags,
        release.declarations,
        file=None if file is None else file.scope,
        pack=release.pack,
        donghua=donghua,
        seeders=release.seeders,
        file_names=() if file is None else file.names,
    )
    container: str | None = _container(None if file is None else file.filename or file.path)
    conflict: bool = is_conflict(identity)
    row: RankedCandidate = RankedCandidate(
        stream=_row_stream(release, file),
        identity=identity,
        traits=traits,
        quality=quality_score(traits),
        confidence=None if conflict else confidence(evidence),
        conflict=conflict,
        ambiguous=sum(1 for _, item in assessed if item.assessment.verdict is IdentityVerdict.MATCH) > 1,
        release_name_only=not assessed,
        supported=None if container is None else container in VIDEO_SOURCE_SUFFIXES,
        files=tuple(scope for item in release.files if (scope := item.scope) is not None),
        numbering=CandidateNumbering(
            mode=evidence.mode,
            season=evidence.season,
            number=evidence.number,
            part=evidence.part,
            local=evidence.local,
            episode=evidence.episode,
            absolute=evidence.absolute,
            target_season=evidence.target_season,
            named_season=evidence.named_season,
            target_part=evidence.target_part,
        ),
        pack=release.pack,
    )
    return row, evidence


def _other_episode(
    row: RankedCandidate, evidence: IdentityEvidence, single: Callable[[str], Decimal | None] | None
) -> bool:
    if not evidence.target_season or evidence.episode is None or (row.release_name_only and row.pack):
        return False
    anchored: Decimal | None = evidence.number if evidence.anchor else None
    printed: Decimal | None = single(row.stream.file_name) if single and row.stream.file_name else None
    bare: Decimal | None = evidence.number if evidence.residual_ok else None
    released: Decimal | None = single(row.stream.release) if single and not row.pack else None
    number: Decimal | None = next((found for found in (anchored, printed, bare, released) if found is not None), None)
    return number is not None and number not in (evidence.local, evidence.episode, evidence.absolute)


def _release_group(row: RankedCandidate) -> str | None:
    found: re.Match[str] | None = FIRST_BRACKET.match(row.stream.release)
    return found.group(1).strip().casefold() if found else None


def _offer_rule(
    row: RankedCandidate,
    evidence: IdentityEvidence,
    dates: SeasonDates | None,
    *,
    marking: frozenset[str],
    local: frozenset[str],
) -> RankedCandidate:
    if row.identity.verdict is IdentityVerdict.MATCH:
        return _ruled(row, _PUBLISHED_EARLY) if _published_early(row, evidence, dates, _MATCH_EARLY) else row
    if row.identity.verdict is not IdentityVerdict.INSUFFICIENT:
        return row
    assessment: IdentityAssessment | None = None
    if dates is not None and _beyond_season(evidence, dates):
        assessment = _BEYOND_SEASON
    elif _published_early(row, evidence, dates, _EARLY):
        assessment = _PUBLISHED_EARLY
    elif dates is not None and _absolute_only(row, evidence, dates):
        assessment = _ABSOLUTE_ONLY
    elif dates is not None and _weekly_echo(row, evidence, dates):
        assessment = _WEEKLY_ECHO
    elif dates is not None and _release_group(row) in local and _group_echo(row, evidence, dates):
        assessment = _GROUP_NUMBERING
    elif _release_group(row) in marking and _unmarked_local(row, evidence):
        assessment = _GROUP_SEASON
    return row if assessment is None else _ruled(row, assessment)


def _ruled(row: RankedCandidate, assessment: IdentityAssessment) -> RankedCandidate:
    if assessment.verdict is IdentityVerdict.MATCH:
        return replace(row, identity=assessment, conflict=False)
    return replace(row, identity=assessment, conflict=True, confidence=None)


def _bare(evidence: IdentityEvidence) -> bool:
    return evidence.mode == "plain" and evidence.season is None


def _season_marked(evidence: IdentityEvidence) -> bool:
    return evidence.season is not None and evidence.season in (evidence.target_season, evidence.named_season)


def _whole(number: Decimal | None) -> int | None:
    return int(number) if number is not None and number == int(number) else None


def _published_early(
    row: RankedCandidate, evidence: IdentityEvidence, dates: SeasonDates | None, margin: timedelta
) -> bool:
    published: datetime | None = row.stream.published
    aired: datetime | None = None if dates is None or evidence.local is None else dates.aired.get(evidence.local)
    return published is not None and aired is not None and published < aired - margin


def _beyond_season(evidence: IdentityEvidence, dates: SeasonDates) -> bool:
    number: int | None = _whole(evidence.number)
    return (
        _bare(evidence)
        and number is not None
        and dates.episodes is not None
        and evidence.absolute is not None
        and evidence.local is not None
        and number > evidence.absolute - evidence.local + dates.episodes
    )


def _absolute_only(row: RankedCandidate, evidence: IdentityEvidence, dates: SeasonDates) -> bool:
    return (
        not row.conflict
        and row.identity.reason in _NUMBERING_REASONS
        and _bare(evidence)
        and evidence.local is not None
        and evidence.number is not None
        and evidence.number == evidence.absolute
        and evidence.number != evidence.local
        and evidence.residual_ok
        and evidence.year_ok
        and not evidence.multiple_works
        and _local_impossible(row.stream.published, int(evidence.number), evidence.local, dates)
    )


def _local_impossible(published: datetime | None, number: int, local: int, dates: SeasonDates) -> bool:
    target: datetime | None = dates.aired.get(local)
    if published is None or target is None or published > target + _ABSOLUTE_LATE:
        return False
    if dates.episodes is not None and number > dates.episodes:
        return True
    aired: datetime | None = dates.aired.get(number)
    if aired is not None:
        return published < aired - _EARLY
    return dates.scheduled and published < target + timedelta(weeks=number - local) - _WEEKLY_MARGIN


def _weekly_echo(row: RankedCandidate, evidence: IdentityEvidence, dates: SeasonDates) -> bool:
    number: int | None = _whole(evidence.number)
    published: datetime | None = row.stream.published
    if number is None or evidence.local is None or published is None or number == evidence.local:
        return False
    aired: datetime | None = dates.aired.get(number)
    target: datetime | None = dates.aired.get(evidence.local)
    return (
        (_bare(evidence) or _season_marked(evidence))
        and not evidence.episode_anchor
        and aired is not None
        and target is not None
        and aired - _ECHO_BEFORE <= published <= aired + _ECHO_AFTER
        and published > target + _ECHO_GAP
    )


def _local_match(row: RankedCandidate, evidence: IdentityEvidence) -> bool:
    return (
        row.identity.verdict is IdentityVerdict.MATCH
        and evidence.number is not None
        and evidence.number == evidence.local
    )


def _group_echo(row: RankedCandidate, evidence: IdentityEvidence, dates: SeasonDates) -> bool:
    number: int | None = _whole(evidence.number)
    published: datetime | None = row.stream.published
    aired: datetime | None = None if number is None else dates.aired.get(number)
    return (
        not row.conflict
        and evidence.mode == "mapped"
        and _season_marked(evidence)
        and number is not None
        and number == evidence.absolute
        and number != evidence.local
        and not evidence.episode_anchor
        and published is not None
        and aired is not None
        and published >= aired - _ECHO_BEFORE
    )


def _marks_season(row: RankedCandidate, evidence: IdentityEvidence) -> bool:
    return row.identity.verdict is IdentityVerdict.MATCH and (
        _season_marked(evidence) or (evidence.anchor and not evidence.broad)
    )


def _unmarked_local(row: RankedCandidate, evidence: IdentityEvidence) -> bool:
    return (
        not row.conflict
        and _bare(evidence)
        and evidence.broad
        and evidence.number is not None
        and evidence.number == evidence.local
        and evidence.absolute is not None
        and evidence.absolute != evidence.local
    )


def _checksum(row: RankedCandidate) -> str | None:
    for text in (row.stream.file_name or "", row.stream.release):
        found: list[str] = _CHECKSUM.findall(text)
        if found:
            return found[-1].upper()
    return None


def _same_checksum(rows: tuple[RankedCandidate, ...]) -> tuple[RankedCandidate, ...]:
    decided: dict[str, set[IdentityVerdict]] = {}
    for row in rows:
        checksum: str | None = _checksum(row)
        if checksum is not None and row.identity.verdict is not IdentityVerdict.INSUFFICIENT:
            decided.setdefault(checksum, set()).add(row.identity.verdict)
    return tuple(_checksum_verdict(row, decided) for row in rows)


def _checksum_verdict(row: RankedCandidate, decided: Mapping[str, set[IdentityVerdict]]) -> RankedCandidate:
    checksum: str | None = _checksum(row)
    verdicts: set[IdentityVerdict] = decided.get(checksum, set()) if checksum is not None else set()
    if row.identity.verdict is not IdentityVerdict.INSUFFICIENT or len(verdicts) != 1:
        return row
    return _ruled(row, IdentityAssessment(next(iter(verdicts)), _CHECKSUM_REASON))


def _row_stream(release: EpisodeRelease, file: ReleaseFile | None) -> StreamCandidate:
    return StreamCandidate(
        info_hash=release.info_hash,
        name=None,
        file_index=release.file_hint if file is None else file.file_index,
        file_name=None if file is None else file.filename,
        release=release.name,
        path=None if file is None else file.path,
        seeders=release.seeders,
        size_text=release.size_text,
        provider=None,
        tags=release.tags,
        trackers=release.trackers,
        source=next(source for source in NAME_PRIORITY if source in release.sources),
        torrent_id=release.torrent_id,
        file_size=None if file is None else file.size,
        published=release.published,
    )


def _list_key(candidate: RankedCandidate) -> tuple[int | str, ...]:
    return (
        *_class_prefix(candidate),
        _identity_rank(candidate.identity),
        *order_tail(candidate.traits, candidate.quality),
        candidate.stream.info_hash,
    )


def _class_prefix(candidate: RankedCandidate) -> tuple[int, ...]:
    group: int = 2 if candidate.conflict else int(candidate.traits.dub_only)
    return group, int(candidate.supported is False), *class_key(candidate.traits)


def _live_match(candidates: Sequence[RankedCandidate]) -> bool:
    return any(
        candidate.identity.verdict is IdentityVerdict.MATCH
        and candidate.traits.seeders != 0
        and not low_transcode(candidate.traits)
        for candidate in candidates
    )


def _shown_positions(candidates: Sequence[RankedCandidate], keep: int | None = None) -> frozenset[int]:
    matched: bool = _live_match(candidates)
    high: bool = any(
        candidate.identity.verdict is IdentityVerdict.MATCH
        and candidate.traits.resolution in _HIGH_RESOLUTIONS
        and candidate.traits.seeders != 0
        and _suggestible(candidate)
        for candidate in candidates
    )
    shadowed: frozenset[int] = _shadowed(candidates)
    return frozenset(
        index
        for index, candidate in enumerate(candidates)
        if candidate.identity.verdict is not IdentityVerdict.MISMATCH
        and not low_transcode(candidate.traits)
        and (index == keep or _shown(candidate, matched=matched, high=high, shadowed=index in shadowed))
    )


def _shown(candidate: RankedCandidate, *, matched: bool, high: bool, shadowed: bool) -> bool:
    return (
        candidate.traits.seeders != 0
        and not shadowed
        and (not matched or candidate.identity.verdict is IdentityVerdict.MATCH)
        and (not high or candidate.traits.resolution is None or candidate.traits.resolution > _HIDDEN_MAX_HEIGHT)
    )


def _shadowed(candidates: Sequence[RankedCandidate]) -> frozenset[int]:
    matched: bool = _live_match(candidates)
    covered: frozenset[_Level] = frozenset(
        resolution_class(candidate.traits.resolution)
        for candidate in candidates
        if candidate.traits.origin is not Origin.TRANSCODE
        and candidate.traits.seeders != 0
        and _suggestible(candidate)
        and (not matched or candidate.identity.verdict is IdentityVerdict.MATCH)
    )
    return frozenset(
        index
        for index, candidate in enumerate(candidates)
        if candidate.traits.origin is Origin.TRANSCODE and resolution_class(candidate.traits.resolution) in covered
    )


def _full_first(candidates: Sequence[RankedCandidate], pool: Sequence[int]) -> int | None:
    if not pool:
        return None
    prefix: tuple[int, ...] = _class_prefix(candidates[pool[0]])
    return next(
        (
            position
            for position in pool
            if _class_prefix(candidates[position]) == prefix and not candidates[position].traits.small
        ),
        pool[0],
    )


def _sized(
    rows: Sequence[RankedCandidate], single: Callable[[str], Decimal | None] | None
) -> tuple[RankedCandidate, ...]:
    sizes: list[int | None] = [_episode_bytes(row, single) for row in rows]
    levels: list[_Level] = [resolution_class(row.traits.resolution) for row in rows]
    shown: frozenset[int] = _shown_positions(rows)
    groups: list[tuple[_Level, bool]] = [(level, index in shown) for index, level in enumerate(levels)]
    known: dict[tuple[_Level, bool], list[int]] = {}
    originals: dict[_Level, list[int]] = {}
    for row, size, level, group in zip(rows, sizes, levels, groups, strict=True):
        if size is None:
            continue
        known.setdefault(group, []).append(size)
        if _web_original(row):
            originals.setdefault(level, []).append(size)
    anchors: dict[tuple[_Level, bool], list[int]] = {group: _size_anchors(values) for group, values in known.items()}
    floors: dict[_Level, float] = {level: SMALL_SHARE * median(values) for level, values in originals.items()}
    return tuple(
        row
        if size is None
        else replace(
            row,
            traits=replace(
                row.traits,
                small=row.traits.origin is Origin.UNMARKED and size < floors.get(level, 0.0),
                size_rank=sum(anchor >= size for anchor in anchors[group]) - 1,
            ),
        )
        for row, size, level, group in zip(rows, sizes, levels, groups, strict=True)
    )


def _web_original(row: RankedCandidate) -> bool:
    return (
        row.identity.verdict is IdentityVerdict.MATCH
        and row.traits.origin is not Origin.TRANSCODE
        and not row.traits.bluray
        and seed_class(row.traits.seeders) is SeedClass.SEEDED
    )


def _size_anchors(sizes: Sequence[int]) -> list[int]:
    anchors: list[int] = []
    for size in sorted(sizes, reverse=True):
        if not anchors or size < SIZE_GROUP_SHARE * anchors[-1]:
            anchors.append(size)
    return anchors


def _episode_bytes(row: RankedCandidate, single: Callable[[str], Decimal | None] | None) -> int | None:
    if row.stream.file_size is not None:
        return row.stream.file_size
    if single is None or row.pack or single(row.stream.release or row.stream.file_name or "") is None:
        return None
    return size_bytes(row.stream.size_text or "")
