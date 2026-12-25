"""Read every anime of one AniList season, page by page."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from time import perf_counter
from typing import Any, Final

from anishift.services.catalog.anilist import _SEARCH_FIELDS, _catalog_error, _CatalogFailure, candidate_from_node
from anishift.services.catalog.types import BroadcastSeason, EpisodeAiring, SeasonTitle, TitleCandidate
from anishift.utils.logger import get_logger

logger = get_logger(__name__)

# ── Constants ─────────────────────────────────────────────────────────────────

SEASON_QUERY: Final[str] = (
    "query ($page: Int!, $season: MediaSeason!, $year: Int!) { Page(page: $page, perPage: 50) {"
    " pageInfo { hasNextPage }"
    " media(type: ANIME, season: $season, seasonYear: $year, isAdult: false, sort: POPULARITY_DESC) {"
    f" {_SEARCH_FIELDS} genres trailer {{ id site }} studios(isMain: true) {{ nodes {{ name }} }}"
    " nextAiringEpisode { airingAt episode } } } }"
)
"""Request of one page of the titles of one season."""

MAX_SEASON_PAGES: Final[int] = 10
"""Bound of one season read; 500 titles, about four times the 122 of the largest season measured."""

_MONTHS: Final[int] = 12
"""Months of a year, the bound of a start month AniList knows without the day."""

_TRAILER_SITE: Final[str] = "youtube"
"""Only trailer host whose video ID is accepted."""

_TRAILER_ID_RE: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9_-]{11}")
"""Shape of a YouTube video ID; the value comes from outside and ends up in an address."""


# ── Seasons ───────────────────────────────────────────────────────────────────


def read_season(
    season: BroadcastSeason, post: Callable[[str, Mapping[str, object]], Mapping[str, Any]]
) -> tuple[SeasonTitle, ...]:
    """Return every title of *season* through *post*, each AniList ID once, or raise when a page is unusable."""
    started: float = perf_counter()
    titles: dict[int, SeasonTitle] = {}
    skipped: int = 0
    for page in range(1, MAX_SEASON_PAGES + 1):
        data: Mapping[str, Any] = post(SEASON_QUERY, {"page": page, "season": season.name.value, "year": season.year})
        nodes: list[Mapping[str, Any]]
        more: bool
        nodes, more = _season_page(data.get("Page"))
        for node in nodes:
            title: SeasonTitle | None = _season_title(node)
            if title is None:
                skipped += 1
            else:
                titles.setdefault(title.candidate.anilist_id, title)
        if not more:
            if skipped:
                logger.warning("Season entries without an ID or title skipped", provider="anilist", count=skipped)
            logger.info(
                "Season read", provider="anilist", count=len(titles), pages=page, elapsed_s=perf_counter() - started
            )
            return tuple(titles.values())
    logger.warning("Season exceeds the page limit", provider="anilist", pages=MAX_SEASON_PAGES)
    raise _catalog_error(_CatalogFailure.MALFORMED)


def _season_page(page: object) -> tuple[list[Mapping[str, Any]], bool]:
    info: object = page.get("pageInfo") if isinstance(page, Mapping) else None
    media: object = page.get("media") if isinstance(page, Mapping) else None
    more: object = info.get("hasNextPage") if isinstance(info, Mapping) else None
    if (
        not isinstance(media, list)
        or not isinstance(more, bool)
        or (more and not media)
        or not all(isinstance(node, Mapping) for node in media)
    ):
        logger.warning("Season page is unreadable", provider="anilist")
        raise _catalog_error(_CatalogFailure.MALFORMED)
    return media, more


def _season_title(node: Mapping[str, Any]) -> SeasonTitle | None:
    candidate: TitleCandidate | None = candidate_from_node(node)
    if candidate is None:
        return None
    genres: object = node.get("genres")
    return SeasonTitle(
        candidate=candidate,
        genres=tuple(genre for genre in genres if isinstance(genre, str) and genre) if isinstance(genres, list) else (),
        studios=_studios(node.get("studios")),
        next_airing=_next_airing(node.get("nextAiringEpisode")),
        trailer_id=_trailer_id(node.get("trailer")),
        start_month=_start_month(node.get("startDate")),
    )


def _start_month(raw: object) -> int | None:
    month: object = raw.get("month") if isinstance(raw, Mapping) else None
    return month if type(month) is int and 1 <= month <= _MONTHS else None


def _studios(raw: object) -> tuple[str, ...]:
    nodes: object = raw.get("nodes") if isinstance(raw, Mapping) else None
    if not isinstance(nodes, list):
        return ()
    names: list[object] = [node.get("name") for node in nodes if isinstance(node, Mapping)]
    return tuple(name for name in names if isinstance(name, str) and name)


def _next_airing(raw: object) -> EpisodeAiring | None:
    if not isinstance(raw, Mapping):
        return None
    episode: object = raw.get("episode")
    timestamp: object = raw.get("airingAt")
    if type(episode) is not int or episode < 1 or type(timestamp) is not int or timestamp <= 0:
        return None
    try:
        return EpisodeAiring(episode, datetime.fromtimestamp(timestamp, tz=UTC))
    except ValueError, OverflowError, OSError:
        return None


def _trailer_id(raw: object) -> str | None:
    if not isinstance(raw, Mapping) or raw.get("site") != _TRAILER_SITE:
        return None
    identifier: object = raw.get("id")
    if not isinstance(identifier, str) or _TRAILER_ID_RE.fullmatch(identifier) is None:
        return None
    return identifier
