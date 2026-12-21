from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Final

import httpx
import pytest

from anishift.application.cancellation import EventCancellationToken
from anishift.application.episode_selection import FranchiseGraph, LibraryGraph, franchise_traversal
from anishift.errors import ErrorCode, ExecutionError
from anishift.services.catalog.anilist import ANILIST_URL, MAX_COVER_BYTES, AniListCatalog
from anishift.services.catalog.errors import TitleCatalogError
from anishift.services.catalog.types import EpisodeAiring, PrequelEntry, SeasonAiring, TitleCandidate, TitleStatus


@pytest.mark.unit
@pytest.mark.parametrize("identifier", [101280, 116741, 106509, 151807, 387])
def test_franchise_fixture_replays_exact_frontiers_with_depth_three(identifier: int) -> None:
    fixture: Path = Path(__file__).parents[2] / f"fixtures/search/anilist__franchise__{identifier}.json"
    recorded: dict[str, Any] = json.loads(fixture.read_text(encoding="utf-8"))
    calls: list[list[int]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        body: dict[str, Any] = json.loads(request.content)
        saved: dict[str, Any] = recorded["requests"][len(calls)]
        assert str(request.url) == ANILIST_URL
        assert body["variables"] == {"ids": saved["ids"]}
        assert body["query"].count("relations {") == 3
        calls.append(body["variables"]["ids"])
        return httpx.Response(saved["status"], json=saved["body"])

    with httpx.Client(transport=httpx.MockTransport(respond)) as http:
        graph: FranchiseGraph = AniListCatalog(http).franchise(identifier)
    assert graph.complete
    assert graph.root_id == identifier
    assert 1 <= len(calls) <= 4
    assert len(calls) == len(recorded["requests"])
    assert graph.queried == frozenset(value for call in calls for value in call)
    assert all(node["type"] == "ANIME" for node in graph.nodes.values())
    if identifier == 101280:
        assert len(graph.nodes) == 25


@pytest.mark.unit
def test_franchise_four_requests_leave_unexpanded_frontier_incomplete() -> None:
    calls: list[int] = []

    def respond(request: httpx.Request) -> httpx.Response:
        identifier: int = json.loads(request.content)["variables"]["ids"][0]
        calls.append(identifier)
        child: dict[str, Any] = {"id": identifier + 1, "type": "ANIME", "format": "TV", "title": {"romaji": "Next"}}
        node: dict[str, Any] = {
            "id": identifier,
            "type": "ANIME",
            "format": "TV",
            "title": {"romaji": "Root"},
            "relations": {"edges": [{"relationType": "SEQUEL", "node": child}]},
        }
        return httpx.Response(200, json=_page([node]))

    with httpx.Client(transport=httpx.MockTransport(respond)) as http:
        graph: FranchiseGraph = AniListCatalog(http).franchise(1)
    assert calls == [1, 2, 3, 4]
    assert not graph.complete
    assert set(graph.nodes) == {1, 2, 3, 4, 5}


@pytest.mark.unit
def test_franchise_cancelled_after_the_first_request_sends_no_further_requests() -> None:
    calls: list[int] = []
    cancel: EventCancellationToken = EventCancellationToken()

    def respond(request: httpx.Request) -> httpx.Response:
        identifier: int = json.loads(request.content)["variables"]["ids"][0]
        calls.append(identifier)
        cancel.cancel()
        child: dict[str, Any] = {"id": identifier + 1, "type": "ANIME", "format": "TV", "title": {"romaji": "Next"}}
        node: dict[str, Any] = {
            "id": identifier,
            "type": "ANIME",
            "format": "TV",
            "title": {"romaji": "Root"},
            "relations": {"edges": [{"relationType": "SEQUEL", "node": child}]},
        }
        return httpx.Response(200, json=_page([node]))

    with httpx.Client(transport=httpx.MockTransport(respond)) as http, pytest.raises(ExecutionError):
        AniListCatalog(http).franchise(1, cancel=cancel)
    assert calls == [1]


@pytest.mark.unit
@pytest.mark.parametrize(
    "body",
    [
        {"data": {"Page": {"media": []}}},
        {"data": {"Page": {"media": [{"id": 1, "type": "ANIME"}]}}},
        {"errors": [{"message": "Failed"}]},
    ],
)
def test_franchise_invalid_body_is_catalog_failure(body: object) -> None:
    with (
        httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=body))) as http,
        pytest.raises(TitleCatalogError),
    ):
        AniListCatalog(http).franchise(1)


def _recorded_media(*identifiers: int) -> dict[int, dict[str, Any]]:
    media: dict[int, dict[str, Any]] = {}
    for identifier in identifiers:
        fixture: Path = Path(__file__).parents[2] / f"fixtures/search/anilist__franchise__{identifier}.json"
        recorded: dict[str, Any] = json.loads(fixture.read_text(encoding="utf-8"))
        for saved in recorded["requests"]:
            media.update((node["id"], node) for node in saved["body"]["data"]["Page"]["media"])
    return media


@pytest.mark.unit
def test_library_graph_reads_fifty_ids_per_request() -> None:
    calls: list[list[int]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        body: dict[str, Any] = json.loads(request.content)
        assert "perPage: 50" in body["query"]
        calls.append(body["variables"]["ids"])
        media: list[dict[str, Any]] = [
            {"id": key, "type": "ANIME", "format": "TV", "title": {"romaji": f"T{key}"}, "relations": {"edges": []}}
            for key in body["variables"]["ids"]
        ]
        return httpx.Response(200, json=_page(media))

    with httpx.Client(transport=httpx.MockTransport(respond)) as http:
        graph: LibraryGraph = AniListCatalog(http).library_graph(range(1, 121))

    assert [len(call) for call in calls] == [50, 50, 20]
    assert set(graph.nodes) == set(range(1, 121))
    assert graph.queried == frozenset(range(1, 121))


@pytest.mark.unit
def test_library_graph_expands_missing_chain_nodes_within_the_request_bound() -> None:
    recorded: dict[int, dict[str, Any]] = _recorded_media(101280, 106509, 387)
    calls: list[list[int]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        ids: list[int] = json.loads(request.content)["variables"]["ids"]
        calls.append(ids)
        return httpx.Response(200, json=_page([recorded[key] for key in ids if key in recorded]))

    with httpx.Client(transport=httpx.MockTransport(respond)) as http:
        graph: LibraryGraph = AniListCatalog(http).library_graph((387, 182205, 106509))

    assert calls[0] == [387, 106509, 182205]
    assert 1 < len(calls) <= 4
    assert all(not franchise_traversal(key, graph.nodes, graph.queried)[2] for key in (387, 182205, 106509))


@pytest.mark.unit
def test_library_graph_stops_expanding_after_four_rounds() -> None:
    calls: list[list[int]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        ids: list[int] = json.loads(request.content)["variables"]["ids"]
        calls.append(ids)
        media: list[dict[str, Any]] = [
            {
                "id": key,
                "type": "ANIME",
                "format": "TV",
                "title": {"romaji": "Root"},
                "relations": {
                    "edges": [
                        {
                            "relationType": "SEQUEL",
                            "node": {"id": key + 1, "type": "ANIME", "format": "TV", "title": {"romaji": "Next"}},
                        }
                    ]
                },
            }
            for key in ids
        ]
        return httpx.Response(200, json=_page(media))

    with httpx.Client(transport=httpx.MockTransport(respond)) as http:
        graph: LibraryGraph = AniListCatalog(http).library_graph((1,))

    assert calls == [[1], [2], [3], [4]]
    assert set(graph.nodes) == {1, 2, 3, 4, 5}


@pytest.mark.unit
def test_library_graph_failure_is_a_catalog_error() -> None:
    with (
        httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(429))) as http,
        pytest.raises(TitleCatalogError),
    ):
        AniListCatalog(http).library_graph((1,))


_SOLO_LEVELING: Final[dict[str, Any]] = {
    "id": 176496,
    "title": {
        "romaji": "Ore dake Level Up na Ken Season 2: Arise from the Shadow",
        "english": "Solo Leveling Season 2: Arise from the Shadow",
        "native": "俺だけレベルアップな件 -Arise from the Shadow-",
    },
    "synonyms": ["Solo Leveling 2nd Season", "โซโลเลเวลลิ่ง", "", "solo leveling 2nd season"],
    "seasonYear": 2025,
    "season": "WINTER",
    "format": "TV",
    "episodes": 13,
    "status": "FINISHED",
    "relations": {
        "edges": [
            {"relationType": "PREQUEL", "node": {"id": 151807, "episodes": 12, "format": "TV"}},
            {"relationType": "PREQUEL", "node": {"id": 178025, "episodes": 1, "format": "MOVIE"}},
            {"relationType": "SEQUEL", "node": {"id": 200000, "episodes": None, "format": "TV"}},
        ]
    },
}

_MUSHOKU: Final[dict[str, Any]] = {
    "id": 166873,
    "title": {"romaji": "Mushoku Tensei III", "english": None, "native": "無職転生 III"},
    "synonyms": [],
    "seasonYear": 2026,
    "season": "SPRING",
    "format": "TV",
    "episodes": None,
    "status": "AIRING_SOON",
    "relations": {"edges": []},
}


def _page(media: list[dict[str, Any]]) -> dict[str, Any]:
    return {"data": {"Page": {"media": media}}}


def _catalog(handler: Callable[[httpx.Request], httpx.Response]) -> tuple[AniListCatalog, httpx.Client]:
    http: httpx.Client = httpx.Client(transport=httpx.MockTransport(handler))
    return AniListCatalog(http), http


def _searched(request: httpx.Request) -> str:
    body: Any = json.loads(request.content)
    return str(body["variables"]["search"])


def _schedule(nodes: list[dict[str, object]], *, page: int = 1, more: bool = False) -> dict[str, object]:
    return {
        "data": {
            "Media": {
                "id": 176496,
                "status": "RELEASING",
                "episodes": 13,
                "startDate": {"year": 2026, "month": 9, "day": None},
                "airingSchedule": {"pageInfo": {"currentPage": page, "hasNextPage": more}, "nodes": nodes},
            }
        }
    }


def test_schedule_reads_all_pages_and_keeps_unknown_dates() -> None:
    pages: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body: dict[str, Any] = json.loads(request.content)
        assert body["variables"]["id"] == 176496
        page: int = body["variables"]["page"]
        pages.append(page)
        nodes: list[dict[str, object]] = (
            [{"episode": 9, "airingAt": 1789290000}] if page == 1 else [{"episode": 10, "airingAt": None}]
        )
        return httpx.Response(200, json=_schedule(nodes, page=page, more=page == 1))

    catalog, http = _catalog(handler)
    with http:
        schedule: SeasonAiring = catalog.airing_schedule(176496)
    assert pages == [1, 2]
    assert schedule.status is TitleStatus.RELEASING
    assert schedule.episode_count == 13
    assert schedule.start_date is None
    assert schedule.episodes == (EpisodeAiring(9, datetime.fromtimestamp(1789290000, tz=UTC)), EpisodeAiring(10, None))


@pytest.mark.parametrize("problem", ["wrong_page", "empty_continuation", "invalid_date", "invalid_episode"])
def test_schedule_rejects_incomplete_or_invalid_pages(problem: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        node: dict[str, object] = {"episode": 9, "airingAt": 1789290000}
        if problem == "invalid_date":
            node["airingAt"] = "tomorrow"
        elif problem == "invalid_episode":
            node["episode"] = True
        return httpx.Response(
            200,
            json=_schedule(
                [] if problem == "empty_continuation" else [node],
                page=2 if problem == "wrong_page" else 1,
                more=problem == "empty_continuation",
            ),
        )

    catalog, http = _catalog(handler)
    with http, pytest.raises(TitleCatalogError):
        catalog.airing_schedule(176496)


def test_a_valid_empty_schedule_is_not_invented_from_the_episode_count() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_schedule([]))

    catalog, http = _catalog(handler)
    with http:
        assert catalog.airing_schedule(176496).episodes == ()


def test_graphql_errors_reject_partial_data_even_with_http_success() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        payload: dict[str, Any] = _page([_SOLO_LEVELING])
        payload["errors"] = [{"message": "Temporarily unavailable"}]
        return httpx.Response(200, json=payload)

    catalog, http = _catalog(handler)
    with http, pytest.raises(TitleCatalogError):
        catalog.search("solo leveling")


def test_search_reads_every_candidate_field() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url).startswith(ANILIST_URL)
        return httpx.Response(200, json=_page([_SOLO_LEVELING]))

    catalog, http = _catalog(handler)
    with http:
        candidates: tuple[TitleCandidate, ...] = catalog.search("solo leveling")

    first: TitleCandidate = candidates[0]
    assert first.anilist_id == 176496
    assert first.romaji == "Ore dake Level Up na Ken Season 2: Arise from the Shadow"
    assert first.english == "Solo Leveling Season 2: Arise from the Shadow"
    assert first.native == "俺だけレベルアップな件 -Arise from the Shadow-"
    assert first.synonyms == ("Solo Leveling 2nd Season", "โซโลเลเวลลิ่ง", "solo leveling 2nd season")
    assert first.year == 2025
    assert first.season == "WINTER"
    assert first.format == "TV"
    assert first.episodes == 13
    assert first.status is TitleStatus.FINISHED
    assert first.prequel_ids == (151807,)


@pytest.mark.unit
@pytest.mark.parametrize(("node", "country"), [({**_MUSHOKU, "countryOfOrigin": "CN"}, "CN"), (_MUSHOKU, None)])
def test_candidate_country_of_origin(node: dict[str, Any], country: str | None) -> None:
    queries: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        queries.append(json.loads(request.content)["query"])
        return httpx.Response(200, json=_page([node]))

    catalog, http = _catalog(handler)
    with http:
        candidate: TitleCandidate = catalog.search("mo dao zu shi")[0]

    assert "countryOfOrigin" in queries[0]
    assert candidate.country == country


@pytest.mark.unit
@pytest.mark.parametrize(
    ("image", "url"),
    [
        (
            {"extraLarge": "https://s4.anilist.co/file/anilistcdn/media/anime/cover/large/bx176496.jpg"},
            "https://s4.anilist.co/file/anilistcdn/media/anime/cover/large/bx176496.jpg",
        ),
        ({"extraLarge": None}, None),
        (None, None),
    ],
)
def test_search_reads_the_extra_large_cover_address(image: dict[str, object] | None, url: str | None) -> None:
    queries: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        queries.append(json.loads(request.content)["query"])
        return httpx.Response(200, json=_page([{**_SOLO_LEVELING, "coverImage": image}]))

    catalog, http = _catalog(handler)
    with http:
        candidate: TitleCandidate = catalog.search("solo leveling")[0]

    assert "coverImage { extraLarge }" in queries[0]
    assert candidate.cover_url == url


@pytest.mark.unit
@pytest.mark.parametrize("field", ["countryOfOrigin", "synonyms"])
def test_franchise_query_asks_for_the_country_of_origin_and_synonyms_at_every_depth(field: str) -> None:
    queries: list[str] = []
    root: dict[str, Any] = {"id": 1, "type": "ANIME", "format": "ONA", "title": {"romaji": "Root"}}

    def handler(request: httpx.Request) -> httpx.Response:
        queries.append(json.loads(request.content)["query"])
        return httpx.Response(200, json=_page([root]))

    catalog, http = _catalog(handler)
    with http:
        catalog.franchise(1)

    assert queries[0].count(field) == 4


def test_search_sends_the_requested_limit() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=_page([_SOLO_LEVELING]))

    catalog, http = _catalog(handler)
    with http:
        catalog.search("solo leveling", limit=3)

    assert json.loads(seen[0].content)["variables"]["limit"] == 3


@pytest.mark.parametrize(
    ("start", "year", "premiere"),
    [
        ({"year": 2024, "month": 12, "day": 28}, 2024, date(2024, 12, 28)),
        ({"year": 2026, "month": None, "day": None}, 2026, None),
        ({"year": 2024, "month": 2, "day": 30}, 2024, None),
        (None, 2025, None),
    ],
)
def test_search_takes_the_year_from_the_premiere_date_before_the_season_year(
    start: dict[str, object] | None, year: int, premiere: date | None
) -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content)["query"])
        return httpx.Response(200, json=_page([{**_SOLO_LEVELING, "startDate": start}]))

    catalog, http = _catalog(handler)
    with http:
        candidate: TitleCandidate = catalog.search("solo leveling")[0]

    assert "startDate { year month day }" in seen[0]
    assert (candidate.year, candidate.start) == (year, premiere)


def test_search_maps_an_unknown_status_and_missing_fields() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_page([_MUSHOKU]))

    catalog, http = _catalog(handler)
    with http:
        candidate: TitleCandidate = catalog.search("mushoku tensei")[0]

    assert candidate.status is TitleStatus.UNKNOWN
    assert candidate.english is None
    assert candidate.episodes is None
    assert candidate.prequel_ids == ()


def test_search_skips_nodes_without_an_id_or_a_romaji_title() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        broken: list[dict[str, Any]] = [
            {"id": None, "title": {"romaji": "No Id"}},
            {"id": 7, "title": {"romaji": ""}},
            _MUSHOKU,
        ]
        return httpx.Response(200, json=_page(broken))

    catalog, http = _catalog(handler)
    with http:
        candidates = catalog.search("mushoku")

    assert [candidate.anilist_id for candidate in candidates] == [166873]


def test_search_retries_once_with_shortened_words_when_nothing_is_found() -> None:
    searched: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        searched.append(_searched(request))
        if len(searched) == 1:
            return httpx.Response(200, json=_page([]))
        return httpx.Response(200, json=_page([_SOLO_LEVELING]))

    catalog, http = _catalog(handler)
    with http:
        candidates = catalog.search("solo levelling")

    assert searched == ["solo levelling", "sol level"]
    assert len(candidates) == 1


def test_search_does_not_retry_when_no_word_can_be_shortened() -> None:
    searched: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        searched.append(_searched(request))
        return httpx.Response(200, json=_page([]))

    catalog, http = _catalog(handler)
    with http:
        assert catalog.search("one") == ()

    assert searched == ["one"]


def _aliased(hits: Callable[[str], bool]) -> Callable[[dict[str, Any]], httpx.Response]:
    def answer(body: dict[str, Any]) -> httpx.Response:
        searched: dict[str, str] = {key: value for key, value in body["variables"].items() if key != "limit"}
        return httpx.Response(
            200,
            json={
                "data": {
                    f"t{key.removeprefix('s')}": {"media": [_SOLO_LEVELING] if hits(text) else []}
                    for key, text in searched.items()
                }
            },
        )

    return answer


@pytest.mark.unit
def test_search_many_spends_at_most_fifteen_aliases_with_shortened_retries_and_leaves_the_rest_out() -> None:
    bodies: list[dict[str, Any]] = []
    answer: Callable[[dict[str, Any]], httpx.Response] = _aliased(lambda text: text == "sol level")

    def handler(request: httpx.Request) -> httpx.Response:
        body: dict[str, Any] = json.loads(request.content)
        bodies.append(body)
        return answer(body)

    catalog, http = _catalog(handler)
    texts: list[str] = [*(f"x{index}" for index in range(12)), "solo levelling", "one", "x99"]
    with http:
        found: dict[str, tuple[TitleCandidate, ...]] = catalog.search_many(texts)

    assert [len(body["variables"]) - 1 for body in bodies] == [14, 1]
    assert bodies[1]["variables"]["s0"] == "sol level"
    assert all("t0: Page(perPage: $limit)" in body["query"] for body in bodies)
    assert bodies[0]["variables"]["limit"] == 7
    assert [len(found[text]) for text in texts[:-1]] == [0] * 12 + [1, 0]
    assert "x99" not in found


@pytest.mark.unit
def test_search_many_in_minute_cycles_finds_forty_titles_without_crossing_thirty_points_a_minute() -> None:
    texts: list[str] = [f"long title number{index}" if index % 3 == 0 else f"t{index}" for index in range(40)]
    points: list[int] = [0]
    rejected: list[int] = []
    answer: Callable[[dict[str, Any]], httpx.Response] = _aliased(
        lambda text: text.startswith("t") or text.startswith("lon tit")
    )

    def handler(request: httpx.Request) -> httpx.Response:
        body: dict[str, Any] = json.loads(request.content)
        points[-1] += len(body["variables"]) - 1
        if points[-1] > 30:
            rejected.append(points[-1])
            return httpx.Response(429, json={"errors": [{"message": "Too Many Requests"}]})
        return answer(body)

    catalog, http = _catalog(handler)
    found: dict[str, tuple[TitleCandidate, ...]] = {}
    with http:
        while len(found) < len(texts) and len(points) <= 10:
            found.update(catalog.search_many([text for text in texts if text not in found]))
            points.append(0)

    assert rejected == []
    assert all(found[text] for text in texts)
    assert max(points) <= 15


@pytest.mark.unit
def test_search_many_keeps_the_first_request_answers_when_the_shortened_retry_fails() -> None:
    answer: Callable[[dict[str, Any]], httpx.Response] = _aliased(lambda text: text == "found")
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        if len(calls) > 1:
            return httpx.Response(429, json={"errors": [{"message": "Too Many Requests"}]})
        return answer(json.loads(request.content))

    catalog, http = _catalog(handler)
    with http:
        found: dict[str, tuple[TitleCandidate, ...]] = catalog.search_many(["found", "solo levelling", "zz"])

    assert len(calls) == 2
    assert {text: len(candidates) for text, candidates in found.items()} == {"found": 1, "zz": 0}


def test_search_rejects_a_rate_limited_answer() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"errors": [{"message": "Too Many Requests"}]})

    catalog, http = _catalog(handler)
    with http, pytest.raises(TitleCatalogError) as error:
        catalog.search("solo leveling")

    assert error.value.context.code is ErrorCode.TITLE_CATALOG_FAILED
    assert error.value.context.message == "AniList rejected the request"
    assert error.value.context.suggestion == "Search again in a minute or type the title exactly"


def test_search_rejects_a_body_without_media() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": {"Page": {}}})

    catalog, http = _catalog(handler)
    with http, pytest.raises(TitleCatalogError) as error:
        catalog.search("solo leveling")

    assert error.value.context.message == "AniList returned an unreadable answer"


def test_search_rejects_a_body_without_data() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"errors": [{"message": "Internal Error"}]})

    catalog, http = _catalog(handler)
    with http, pytest.raises(TitleCatalogError) as error:
        catalog.search("solo leveling")

    assert error.value.context.code is ErrorCode.TITLE_CATALOG_FAILED


def test_search_maps_a_transport_failure() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route")

    catalog, http = _catalog(handler)
    with http, pytest.raises(TitleCatalogError) as error:
        catalog.search("solo leveling")

    assert error.value.context.message == "AniList could not be reached"


def test_aliases_keep_latin_names_without_repeats() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_page([_SOLO_LEVELING]))

    catalog, http = _catalog(handler)
    with http:
        candidate: TitleCandidate = catalog.search("solo leveling")[0]

    assert candidate.aliases() == (
        "Ore dake Level Up na Ken Season 2: Arise from the Shadow",
        "Solo Leveling Season 2: Arise from the Shadow",
        "Solo Leveling 2nd Season",
    )


def test_episode_offset_sums_the_prequel_chain_and_ignores_movies_and_cycles() -> None:
    relations: dict[int, dict[str, Any]] = {
        151807: {
            "id": 151807,
            "episodes": 12,
            "format": "TV",
            "relations": {
                "edges": [
                    {"relationType": "PREQUEL", "node": {"id": 140501, "episodes": 11, "format": "TV"}},
                    {"relationType": "PREQUEL", "node": {"id": 178025, "episodes": 1, "format": "MOVIE"}},
                ]
            },
        },
        140501: {
            "id": 140501,
            "episodes": 11,
            "format": "TV",
            "relations": {
                "edges": [{"relationType": "PREQUEL", "node": {"id": 151807, "episodes": 12, "format": "TV"}}]
            },
        },
    }
    asked: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body: Any = json.loads(request.content)
        variables: dict[str, Any] = body["variables"]
        if "search" in variables:
            return httpx.Response(200, json=_page([_SOLO_LEVELING]))
        asked.append(int(variables["id"]))
        return httpx.Response(200, json={"data": {"Media": relations[int(variables["id"])]}})

    catalog, http = _catalog(handler)
    with http:
        candidate: TitleCandidate = catalog.search("solo leveling")[0]
        per_hop: tuple[PrequelEntry, ...] = catalog.prequel_episodes(candidate)
        offset: int = catalog.episode_offset(candidate)

    assert per_hop == (PrequelEntry(episodes=12, cour=False), PrequelEntry(episodes=11, cour=False))
    assert offset == 23
    assert asked == [151807, 140501, 151807, 140501]


def test_episode_offset_counts_an_unknown_episode_count_as_zero() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body: Any = json.loads(request.content)
        if "search" in body["variables"]:
            return httpx.Response(200, json=_page([_SOLO_LEVELING]))
        media: dict[str, Any] = {"id": 151807, "episodes": None, "format": "TV", "relations": {"edges": []}}
        return httpx.Response(200, json={"data": {"Media": media}})

    catalog, http = _catalog(handler)
    with http:
        candidate: TitleCandidate = catalog.search("solo leveling")[0]
        assert catalog.episode_offset(candidate) == 0


def test_episode_offset_is_zero_without_a_prequel() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_page([_MUSHOKU]))

    catalog, http = _catalog(handler)
    with http:
        candidate: TitleCandidate = catalog.search("mushoku tensei")[0]
        assert catalog.episode_offset(candidate) == 0


def test_prequel_episodes_is_empty_without_a_prequel() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_page([_MUSHOKU]))

    catalog, http = _catalog(handler)
    with http:
        candidate: TitleCandidate = catalog.search("mushoku tensei")[0]
        assert catalog.prequel_episodes(candidate) == ()


def test_prequel_episodes_marks_an_entry_whose_title_names_a_cour() -> None:
    relations: dict[int, dict[str, Any]] = {
        151807: {
            "id": 151807,
            "episodes": 12,
            "format": "TV",
            "title": {"romaji": "Mushoku Tensei II: Isekai Ittara Honki Dasu Part 2", "english": None},
            "relations": {
                "edges": [{"relationType": "PREQUEL", "node": {"id": 140501, "episodes": 12, "format": "TV"}}]
            },
        },
        140501: {
            "id": 140501,
            "episodes": 12,
            "format": "TV",
            "title": {"romaji": "Mushoku Tensei II: Isekai Ittara Honki Dasu", "english": None},
            "relations": {"edges": []},
        },
    }

    def handler(request: httpx.Request) -> httpx.Response:
        variables: dict[str, Any] = json.loads(request.content)["variables"]
        if "search" in variables:
            return httpx.Response(200, json=_page([_SOLO_LEVELING]))
        return httpx.Response(200, json={"data": {"Media": relations[int(variables["id"])]}})

    catalog, http = _catalog(handler)
    with http:
        candidate: TitleCandidate = catalog.search("mushoku tensei")[0]
        entries: tuple[PrequelEntry, ...] = catalog.prequel_episodes(candidate)
        offset: int = catalog.episode_offset(candidate)

    assert entries == (PrequelEntry(episodes=12, cour=True), PrequelEntry(episodes=12, cour=False))
    assert offset == 24


_ONE_PIECE_COVER: Final[str] = "https://s4.anilist.co/file/anilistcdn/media/anime/cover/large/bx21-ELSYx3yMPcKM.jpg"


def _covers_page() -> dict[str, Any]:
    return _page(
        [
            {
                "id": 21,
                "title": {"romaji": "ONE PIECE", "english": "ONE PIECE"},
                "coverImage": {
                    "extraLarge": _ONE_PIECE_COVER,
                    "large": "https://s4.anilist.co/file/anilistcdn/media/anime/cover/medium/bx21-ELSYx3yMPcKM.jpg",
                    "medium": "https://s4.anilist.co/file/anilistcdn/media/anime/cover/small/bx21-ELSYx3yMPcKM.jpg",
                    "color": "#e49335",
                },
            },
            {
                "id": 1535,
                "coverImage": {
                    "extraLarge": "https://s4.anilist.co/file/anilistcdn/media/anime/cover/large/bx1535.jpg",
                    "color": None,
                },
            },
            {"id": 16498, "coverImage": None},
            {"id": 30, "coverImage": {"extraLarge": None}},
        ]
    )


@pytest.mark.unit
def test_cover_urls_read_extra_large_by_id() -> None:
    sent: list[dict[str, Any]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200, json=_covers_page())

    with httpx.Client(transport=httpx.MockTransport(respond)) as http:
        urls: dict[int, str] = AniListCatalog(http).cover_urls((1535, 21, 999999999))

    assert urls[21] == _ONE_PIECE_COVER
    assert urls[1535].endswith("/bx1535.jpg")
    assert sent[0]["variables"] == {"ids": [21, 1535, 999999999]}
    assert "coverImage { extraLarge }" in sent[0]["query"]


@pytest.mark.unit
def test_missing_or_null_cover_is_skipped() -> None:
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=_covers_page()))) as http:
        urls: dict[int, str] = AniListCatalog(http).cover_urls((16498, 30, 999999999))

    assert 16498 not in urls
    assert 30 not in urls
    assert 999999999 not in urls


def _cover_client(response: httpx.Response, seen: list[httpx.Request]) -> httpx.Client:
    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return response

    return httpx.Client(transport=httpx.MockTransport(respond))


@pytest.mark.unit
def test_cover_downloads_the_file_from_the_cdn() -> None:
    seen: list[httpx.Request] = []
    with _cover_client(httpx.Response(200, content=b"jpeg"), seen) as http:
        assert AniListCatalog(http).cover(_ONE_PIECE_COVER) == b"jpeg"
    assert [str(item.url) for item in seen] == [_ONE_PIECE_COVER]


@pytest.mark.unit
@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/file/anilistcdn/media/anime/cover/large/bx21.jpg",
        "https://s4.anilist.co.example.com/bx21.jpg",
    ],
)
def test_cover_refuses_another_host(url: str) -> None:
    seen: list[httpx.Request] = []
    with _cover_client(httpx.Response(200, content=b"jpeg"), seen) as http, pytest.raises(TitleCatalogError):
        AniListCatalog(http).cover(url)
    assert seen == []


@pytest.mark.unit
def test_cover_refuses_plain_http() -> None:
    seen: list[httpx.Request] = []
    with _cover_client(httpx.Response(200, content=b"jpeg"), seen) as http, pytest.raises(TitleCatalogError):
        AniListCatalog(http).cover(_ONE_PIECE_COVER.replace("https://", "http://"))
    assert seen == []


@pytest.mark.unit
def test_cover_refuses_a_redirect() -> None:
    seen: list[httpx.Request] = []
    moved: httpx.Response = httpx.Response(301, headers={"Location": "https://example.com/other.jpg"})
    with _cover_client(moved, seen) as http, pytest.raises(TitleCatalogError):
        AniListCatalog(http).cover(_ONE_PIECE_COVER)
    assert len(seen) == 1


@pytest.mark.unit
def test_cover_refuses_more_than_two_megabytes() -> None:
    seen: list[httpx.Request] = []
    large: httpx.Response = httpx.Response(200, content=b"x" * (MAX_COVER_BYTES + 1))
    with _cover_client(large, seen) as http, pytest.raises(TitleCatalogError):
        AniListCatalog(http).cover(_ONE_PIECE_COVER)
