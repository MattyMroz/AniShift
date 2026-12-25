from __future__ import annotations

import json
from datetime import UTC, date, datetime
from typing import Any

import httpx
import pytest

from anishift.errors import ErrorCode
from anishift.services.catalog.anilist import AniListCatalog
from anishift.services.catalog.errors import TitleCatalogError
from anishift.services.catalog.season import MAX_SEASON_PAGES
from anishift.services.catalog.types import BroadcastSeason, EpisodeAiring, SeasonName, SeasonTitle

_WINTER: BroadcastSeason = BroadcastSeason(2027, SeasonName.WINTER)


def _node(identifier: int, **changes: object) -> dict[str, Any]:
    node: dict[str, Any] = {
        "id": identifier,
        "title": {"romaji": f"Title {identifier}", "english": None, "native": "作品"},
        "synonyms": [],
        "seasonYear": 2027,
        "startDate": {"year": 2027, "month": 1, "day": 9},
        "season": "WINTER",
        "format": "TV",
        "episodes": 12,
        "status": "NOT_YET_RELEASED",
        "countryOfOrigin": "JP",
        "coverImage": {"extraLarge": f"https://s4.anilist.co/{identifier}.jpg"},
        "relations": {"edges": []},
        "idMal": identifier + 1000,
        "genres": ["Action", "Comedy"],
        "trailer": {"id": "dQw4w9WgXcQ", "site": "youtube"},
        "studios": {"nodes": [{"name": "Studio"}]},
        "nextAiringEpisode": {"airingAt": 1_799_500_000, "episode": 1},
    }
    node.update(changes)
    return node


def _page(nodes: list[Any], *, more: bool = False) -> dict[str, Any]:
    return {"data": {"Page": {"pageInfo": {"hasNextPage": more}, "media": nodes}}}


def _read(*answers: dict[str, Any] | int, asked: list[dict[str, Any]] | None = None) -> tuple[SeasonTitle, ...]:
    sent: list[dict[str, Any]] = [] if asked is None else asked

    def respond(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        answer: dict[str, Any] | int = answers[len(sent) - 1]
        return httpx.Response(answer) if isinstance(answer, int) else httpx.Response(200, json=answer)

    with httpx.Client(transport=httpx.MockTransport(respond)) as http:
        return AniListCatalog(http).season_titles(_WINTER)


@pytest.mark.unit
def test_season_titles_two_pages_reads_every_title_with_its_fields() -> None:
    asked: list[dict[str, Any]] = []
    titles: tuple[SeasonTitle, ...] = _read(
        _page([_node(number) for number in range(1, 51)], more=True), _page([_node(51)]), asked=asked
    )

    assert [title.candidate.anilist_id for title in titles] == list(range(1, 52))
    assert [body["variables"] for body in asked] == [
        {"page": 1, "season": "WINTER", "year": 2027},
        {"page": 2, "season": "WINTER", "year": 2027},
    ]
    assert "isAdult: false, sort: POPULARITY_DESC" in asked[0]["query"]
    assert "Page(page: $page, perPage: 50)" in asked[0]["query"]
    first: SeasonTitle = titles[0]
    assert first.candidate.romaji == "Title 1"
    assert first.candidate.start == date(2027, 1, 9)
    assert first.candidate.cover_url == "https://s4.anilist.co/1.jpg"
    assert first.candidate.mal_id == 1001
    assert first.genres == ("Action", "Comedy")
    assert first.studios == ("Studio",)
    assert first.next_airing == EpisodeAiring(1, datetime.fromtimestamp(1_799_500_000, tz=UTC))
    assert first.trailer_url() == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    assert first.start_month == 1


@pytest.mark.unit
@pytest.mark.parametrize(
    ("raw", "month"),
    [({"year": 2027, "month": 2, "day": None}, 2), ({"year": 2027, "month": None, "day": None}, None)]
    + [({"year": 2027, "month": bad, "day": None}, None) for bad in (0, 13, "2", True)]
    + [(None, None)],
)
def test_season_titles_start_without_a_day_keeps_its_month(raw: object, month: int | None) -> None:
    (title,) = _read(_page([_node(1, startDate=raw)]))

    assert title.candidate.start is None
    assert title.start_month == month


@pytest.mark.unit
@pytest.mark.parametrize(
    "empty",
    [
        {
            "format": None,
            "startDate": {"year": 2027, "month": 1, "day": None},
            "idMal": None,
            "genres": [],
            "trailer": None,
            "studios": {"nodes": []},
            "nextAiringEpisode": None,
        },
        {
            "format": None,
            "startDate": None,
            "idMal": None,
            "genres": None,
            "trailer": None,
            "studios": None,
            "nextAiringEpisode": None,
        },
    ],
)
def test_season_titles_empty_fields_keeps_the_title(empty: dict[str, object]) -> None:
    (title,) = _read(_page([_node(1, **empty)]))

    assert title.candidate.format is None
    assert title.candidate.start is None
    assert title.candidate.mal_id is None
    assert title.genres == ()
    assert title.studios == ()
    assert title.next_airing is None
    assert title.trailer_id is None
    assert title.trailer_url() is None


@pytest.mark.unit
@pytest.mark.parametrize(
    "trailer",
    [
        {"id": "dQw4w9WgXcQ", "site": "dailymotion"},
        {"id": "dQw4w9WgXc", "site": "youtube"},
        {"id": "dQw4w9WgXcQQ", "site": "youtube"},
        {"id": "dQw4w9&gXcQ", "site": "youtube"},
        {"id": "dQw4w9WgXcQ\n", "site": "youtube"},
        {"id": None, "site": "youtube"},
        {"id": "https://evil", "site": "youtube"},
        "dQw4w9WgXcQ",
    ],
)
def test_season_titles_unusable_trailer_has_no_trailer(trailer: object) -> None:
    (title,) = _read(_page([_node(1, trailer=trailer)]))

    assert title.trailer_id is None
    assert title.trailer_url() is None


@pytest.mark.unit
@pytest.mark.parametrize(
    "second",
    [
        500,
        429,
        {"errors": [{"message": "no"}], "data": None},
        {"data": {"Page": None}},
        {"data": {"Page": {"media": [_node(2)]}}},
        {"data": {"Page": {"pageInfo": {"hasNextPage": None}, "media": [_node(2)]}}},
        {"data": {"Page": {"pageInfo": {"hasNextPage": False}, "media": None}}},
        _page(["broken"]),
        _page([], more=True),
    ],
)
def test_season_titles_unusable_second_page_fails_the_whole_season(second: dict[str, Any] | int) -> None:
    with pytest.raises(TitleCatalogError) as raised:
        _read(_page([_node(1)], more=True), second)

    assert raised.value.context.code == ErrorCode.TITLE_CATALOG_FAILED


@pytest.mark.unit
def test_season_titles_repeated_id_counts_once() -> None:
    titles: tuple[SeasonTitle, ...] = _read(
        _page([_node(1), _node(2)], more=True), _page([_node(2, idMal=None), _node(3)])
    )

    assert [(title.candidate.anilist_id, title.candidate.mal_id) for title in titles] == [
        (1, 1001),
        (2, 1002),
        (3, 1003),
    ]


@pytest.mark.unit
def test_season_titles_entry_without_a_romaji_title_is_skipped() -> None:
    titles: tuple[SeasonTitle, ...] = _read(_page([_node(1, title={"romaji": None}), _node(2)]))

    assert [title.candidate.anilist_id for title in titles] == [2]


@pytest.mark.unit
def test_season_titles_past_the_page_limit_fails_instead_of_cutting() -> None:
    asked: list[dict[str, Any]] = []

    with pytest.raises(TitleCatalogError):
        _read(*(_page([_node(number)], more=True) for number in range(1, MAX_SEASON_PAGES + 2)), asked=asked)

    assert len(asked) == MAX_SEASON_PAGES


@pytest.mark.unit
@pytest.mark.parametrize(
    ("day", "season"),
    [
        (date(2026, 12, 31), BroadcastSeason(2026, SeasonName.FALL)),
        (date(2027, 1, 1), BroadcastSeason(2027, SeasonName.WINTER)),
        (date(2027, 3, 31), BroadcastSeason(2027, SeasonName.WINTER)),
        (date(2027, 4, 1), BroadcastSeason(2027, SeasonName.SPRING)),
        (date(2027, 7, 1), BroadcastSeason(2027, SeasonName.SUMMER)),
        (date(2027, 10, 1), BroadcastSeason(2027, SeasonName.FALL)),
    ],
)
def test_broadcast_season_of_date_follows_calendar_quarters(day: date, season: BroadcastSeason) -> None:
    assert BroadcastSeason.of(day) == season


@pytest.mark.unit
def test_broadcast_season_steps_cross_the_year_both_ways() -> None:
    fall: BroadcastSeason = BroadcastSeason(2026, SeasonName.FALL)

    assert fall.following() == _WINTER
    assert _WINTER.previous() == fall
    assert _WINTER.following() == BroadcastSeason(2027, SeasonName.SPRING)
    assert fall.previous() == BroadcastSeason(2026, SeasonName.SUMMER)


@pytest.mark.network
def test_season_titles_read_two_whole_seasons_from_anilist() -> None:
    with httpx.Client() as http:
        catalog: AniListCatalog = AniListCatalog(http)
        winter: tuple[SeasonTitle, ...] = catalog.season_titles(_WINTER)
        fall: tuple[SeasonTitle, ...] = catalog.season_titles(_WINTER.previous())

    assert 80 <= len(winter) <= 200
    assert 100 <= len(fall) <= 200
    assert sum(title.trailer_id is not None for title in winter) > len(winter) // 2
    assert all(title.candidate.cover_url for title in winter)
