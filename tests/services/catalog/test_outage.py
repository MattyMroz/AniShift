from __future__ import annotations

import threading
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Final

import httpx
import pytest
from anilist_support import FakeAniList, recorded_nodes
from loguru import logger as loguru_logger

from anishift.application.episode_selection import AniZipMapping, FranchiseGraph, LibraryGraph, identity_target
from anishift.errors import ErrorCode
from anishift.services.catalog.anilist import AniListCatalog
from anishift.services.catalog.errors import TitleCatalogError
from anishift.services.catalog.outage import OUTAGE_PAUSE_S, SavedAniListCatalog
from anishift.services.catalog.saved import SavedAnswer
from anishift.services.catalog.types import EpisodeAiring, PrequelEntry, SeasonAiring, TitleCandidate, TitleStatus
from anishift.services.http_requests import RequestControl, request_scope

pytestmark = pytest.mark.unit

_NOW: Final[float] = 1_790_000_000.0

_MOMENT: Final[datetime] = datetime.fromtimestamp(_NOW, UTC)

_S1: Final[int] = 101280

_S2_PART_2: Final[int] = 116742

_S4: Final[int] = 182205

_ROOTS: Final[tuple[int, ...]] = (101280, 116741, 106509, 151807, 387)


class _Clock:
    def __init__(self) -> None:
        self.now: float = _NOW

    def __call__(self) -> float:
        return self.now


class _World:
    def __init__(self, directory: Path, server: FakeAniList) -> None:
        self.directory: Path = directory
        self.server: FakeAniList = server
        self.clock: _Clock = _Clock()
        self.http: httpx.Client = httpx.Client(transport=httpx.MockTransport(server))

    def catalog(self) -> SavedAniListCatalog:
        return SavedAniListCatalog(self.http, self.directory, clock=self.clock)

    def restarted_in_an_outage(self, failure: int | type[httpx.TransportError] = 403) -> SavedAniListCatalog:
        self.server.failure = failure
        self.server.asked.clear()
        self.clock.now += 3600
        return self.catalog()


@pytest.fixture(name="world")
def world_fixture(tmp_path: Path) -> Iterator[_World]:
    world: _World = _World(tmp_path / "catalog", FakeAniList(recorded_nodes(*_ROOTS), [_schedule(_S4), _long(_S1)]))
    with world.http:
        yield world


@contextmanager
def _logged() -> Iterator[list[tuple[str, dict[str, Any]]]]:
    messages: list[tuple[str, dict[str, Any]]] = []
    handler: int = loguru_logger.add(
        lambda message: messages.append((message.record["message"], dict(message.record["extra"]))), level="INFO"
    )
    try:
        yield messages
    finally:
        loguru_logger.remove(handler)


def _schedule(identifier: int, count: int = 3) -> SeasonAiring:
    return SeasonAiring(
        identifier,
        TitleStatus.RELEASING,
        24,
        (
            *(EpisodeAiring(item, _MOMENT + timedelta(days=7 * item)) for item in range(1, count + 1)),
            EpisodeAiring(count + 1, None),
        ),
        date(2026, 4, 3),
    )


def _long(identifier: int) -> SeasonAiring:
    return _schedule(identifier, 60)


def _candidate(identifier: int, nodes: Mapping[int, Mapping[str, Any]]) -> TitleCandidate:
    edges: list[Any] = nodes[identifier]["relations"]["edges"]
    return TitleCandidate(
        identifier,
        nodes[identifier]["title"]["romaji"],
        None,
        None,
        (),
        None,
        None,
        "TV",
        None,
        TitleStatus.RELEASING,
        tuple(edge["node"]["id"] for edge in edges if edge["relationType"] == "PREQUEL"),
    )


@pytest.mark.parametrize("root", _ROOTS)
def test_the_saved_franchise_equals_the_live_one_down_to_the_node_order(world: _World, root: int) -> None:
    live: FranchiseGraph = world.catalog().franchise(root)
    saved: FranchiseGraph = world.restarted_in_an_outage().franchise(root)
    assert (live.as_of, saved.as_of) == (None, _MOMENT)
    assert list(saved.nodes) == list(live.nodes)
    assert (saved.nodes, saved.queried, saved.complete) == (live.nodes, live.queried, live.complete)
    mapping: AniZipMapping = AniZipMapping(None, None, None, (), (), None, {})
    assert identity_target(saved, root, mapping, 1, now=_MOMENT) == identity_target(live, root, mapping, 1, now=_MOMENT)


@pytest.mark.parametrize("identifier", [_S4, _S1])
def test_the_saved_schedule_equals_the_live_one_with_every_page(world: _World, identifier: int) -> None:
    live: SeasonAiring = world.catalog().airing_schedule(identifier)
    pages: int = len(world.server.asked)
    saved: SeasonAiring = world.restarted_in_an_outage().airing_schedule(identifier)
    assert live == world.server.schedules[identifier]
    assert (saved.episodes, saved.status, saved.episode_count) == (live.episodes, live.status, live.episode_count)
    assert (saved.start_date, live.as_of, saved.as_of) == (live.start_date, None, _MOMENT)
    assert pages == (1 if identifier == _S4 else 3)


def test_a_working_anilist_is_asked_every_time_and_the_newest_answer_is_saved(world: _World) -> None:
    catalog: SavedAniListCatalog = world.catalog()
    plain: AniListCatalog = AniListCatalog(world.http)
    plain.franchise(_S1)
    plain.airing_schedule(_S4)
    expected: list[dict[str, Any]] = list(world.server.asked)
    world.server.asked.clear()
    for _ in range(2):
        catalog.franchise(_S1)
        catalog.airing_schedule(_S4)
    assert world.server.asked == expected * 2
    world.server.schedules[_S4] = _schedule(_S4, 5)
    world.clock.now += 60
    catalog.airing_schedule(_S4)
    saved: SeasonAiring = world.restarted_in_an_outage().airing_schedule(_S4)
    assert (len(saved.episodes), saved.as_of) == (6, _MOMENT + timedelta(seconds=60))


@pytest.mark.parametrize("failure", [403, 500, httpx.ConnectTimeout])
def test_an_outage_without_a_saved_answer_raises_the_live_error(
    world: _World, failure: int | type[httpx.TransportError]
) -> None:
    catalog: SavedAniListCatalog = world.restarted_in_an_outage(failure)
    for read in (
        lambda: catalog.franchise(_S1),
        lambda: catalog.airing_schedule(_S1),
        lambda: catalog.library_graph((_S1, _S4)),
        lambda: catalog.search("slime"),
        lambda: catalog.prequel_episodes(_candidate(_S4, world.server.nodes)),
    ):
        with pytest.raises(TitleCatalogError) as raised:
            read()
        assert raised.value.context.code is ErrorCode.TITLE_CATALOG_FAILED
    assert len(world.server.asked) == 5


def test_an_entry_never_opened_is_read_from_a_saved_franchise_that_holds_its_whole_chain(world: _World) -> None:
    world.catalog().franchise(_S1)
    assert not (world.directory / f"franchise-{_S2_PART_2}.json").exists()
    graph: FranchiseGraph = world.restarted_in_an_outage().franchise(_S2_PART_2)
    assert (graph.root_id, graph.complete, graph.as_of) == (_S2_PART_2, True, _MOMENT)
    assert _S2_PART_2 in graph.nodes


def test_an_entry_whose_chain_the_saved_franchise_cuts_off_has_no_saved_answer(world: _World) -> None:
    assert _S4 in world.catalog().franchise(_S1).nodes
    for path in world.directory.iterdir():
        if path.name != f"franchise-{_S1}.json":
            path.unlink()
    with pytest.raises(TitleCatalogError):
        world.restarted_in_an_outage().franchise(_S4)


def test_a_search_in_an_outage_lists_saved_titles_with_the_exact_one_first(world: _World) -> None:
    world.catalog().franchise(_S1)
    found: tuple[TitleCandidate, ...] = world.restarted_in_an_outage().search("tensei shitara SLIME datta ken")
    assert found[0].anilist_id == _S1
    assert 1 < len(found) <= 7
    assert {item.as_of for item in found} == {_MOMENT}
    assert len({item.anilist_id for item in found}) == len(found)


@pytest.mark.parametrize("text", ["Haibane", "!!!", ""])
def test_a_search_in_an_outage_without_a_saved_match_raises_the_live_error(world: _World, text: str) -> None:
    world.catalog().franchise(_S1)
    with pytest.raises(TitleCatalogError):
        world.restarted_in_an_outage().search(text)


def test_a_search_asks_anilist_again_during_the_pause(world: _World) -> None:
    world.catalog().franchise(_S1)
    catalog: SavedAniListCatalog = world.restarted_in_an_outage()
    catalog.franchise(_S1)
    world.server.failure = None
    world.server.found = [387]
    assert [item.anilist_id for item in catalog.search("haibane")] == [387]


def test_prequels_in_an_outage_come_from_the_saved_franchise(world: _World) -> None:
    candidate: TitleCandidate = _candidate(_S4, world.server.nodes)
    live: tuple[PrequelEntry, ...] = world.catalog().prequel_episodes(candidate)
    world.catalog().franchise(_S4)
    assert world.restarted_in_an_outage().prequel_episodes(candidate) == live
    assert len(live) >= 3


def test_the_library_graph_in_an_outage_joins_the_saved_entries_and_leaves_out_the_others(world: _World) -> None:
    live: LibraryGraph = world.catalog().library_graph((_S1, _S4))
    saved: LibraryGraph = world.restarted_in_an_outage().library_graph((_S1, _S4, 387))
    assert {item: node["title"] for item, node in saved.nodes.items()} == {
        item: node["title"] for item, node in live.nodes.items()
    }
    assert 387 not in saved.nodes


def test_the_library_read_serves_the_franchise_of_each_entry(world: _World) -> None:
    world.catalog().library_graph((_S1, 387))
    assert world.restarted_in_an_outage().franchise(387).complete


def test_one_failed_request_pauses_reads_with_saved_answers_for_a_minute(world: _World) -> None:
    catalog: SavedAniListCatalog = world.catalog()
    for item in (_S1, _S4, 387):
        catalog.franchise(item)
        if item in world.server.schedules:
            catalog.airing_schedule(item)
    world.server.failure = 403
    world.server.asked.clear()
    for item in (_S1, _S4, 387):
        assert catalog.franchise(item).as_of == _MOMENT
    assert catalog.airing_schedule(_S1).as_of == _MOMENT
    assert len(world.server.asked) == 1
    world.server.failure = None
    world.clock.now += OUTAGE_PAUSE_S - 1
    assert catalog.franchise(_S1).as_of == _MOMENT
    world.clock.now += 1
    assert catalog.franchise(_S1).as_of is None
    assert catalog.airing_schedule(_S4).as_of is None


def test_an_entry_without_a_saved_answer_asks_anilist_during_the_pause_and_ends_it(world: _World) -> None:
    catalog: SavedAniListCatalog = world.catalog()
    catalog.franchise(_S1)
    world.server.failure = 403
    catalog.franchise(_S1)
    world.server.failure = None
    assert catalog.franchise(387).as_of is None
    assert catalog.franchise(_S1).as_of is None


def test_an_unknown_entry_never_pauses_the_reads_of_the_others(world: _World) -> None:
    catalog: SavedAniListCatalog = world.catalog()
    catalog.franchise(_S1)
    with pytest.raises(TitleCatalogError):
        catalog.airing_schedule(5)
    assert catalog.franchise(_S1).as_of is None


@pytest.mark.parametrize("refusal", ["cooldown", "budget"])
def test_a_request_that_was_not_sent_uses_the_saved_answer_without_a_pause_or_a_failure_log(
    tmp_path: Path, refusal: str
) -> None:
    server: FakeAniList = FakeAniList(recorded_nodes(_S1), [_schedule(_S1)])
    clock: _Clock = _Clock()
    control: RequestControl = RequestControl(
        httpx.MockTransport(server), clock=clock, sleep=lambda delay: setattr(clock, "now", clock.now + delay)
    )
    with httpx.Client(transport=control) as http, _logged() as messages:
        catalog: SavedAniListCatalog = SavedAniListCatalog(http, tmp_path, clock=clock)
        catalog.airing_schedule(_S1)
        if refusal == "cooldown":
            control.restore({"anilist": clock.now + 30}, lambda provider, until: None)
        with request_scope("user", {"anilist": 0}) if refusal == "budget" else request_scope("user", {}):
            assert catalog.airing_schedule(_S1).as_of is not None
        clock.now += 31
        assert catalog.airing_schedule(_S1).as_of is None
    assert "AniList request failed" not in [message for message, _ in messages]


@pytest.mark.parametrize("name", [f"franchise-{_S1}.json", f"schedule-{_S1}.json"])
@pytest.mark.parametrize("answer", ["{", "[]", '{"id":1}', '[{"Media":{"id":101280}}]'])
def test_a_damaged_copy_behaves_like_an_absent_one(world: _World, name: str, answer: str) -> None:
    catalog: SavedAniListCatalog = world.catalog()
    catalog.franchise(_S1)
    catalog.airing_schedule(_S1)
    path: Path = world.directory / name
    head: str = path.read_text(encoding="utf-8").split('"answer":')[0]
    path.write_text(f'{head}"answer":{answer}}}', encoding="utf-8")
    outage: SavedAniListCatalog = world.restarted_in_an_outage()
    if name.startswith("schedule"):
        with pytest.raises(TitleCatalogError):
            outage.airing_schedule(_S1)
        assert outage.franchise(_S1).as_of == _MOMENT
        return
    with pytest.raises(TitleCatalogError):
        outage.franchise(_S1)
    assert outage.airing_schedule(_S1).as_of == _MOMENT


@pytest.mark.parametrize("read", ["franchise", "library"])
def test_an_answer_without_the_asked_entries_never_replaces_their_copies(world: _World, read: str) -> None:
    catalog: SavedAniListCatalog = world.catalog()
    live: dict[int, FranchiseGraph] = {item: catalog.franchise(item) for item in (_S1, _S4)}
    world.server.withheld = set(world.server.nodes)
    world.clock.now += 100
    if read == "library":
        assert catalog.library_graph((_S1, _S4)).nodes == {}
    else:
        assert [catalog.franchise(item).nodes for item in (_S1, _S4)] == [live[item].nodes for item in (_S1, _S4)]
    outage: SavedAniListCatalog = world.restarted_in_an_outage()
    for item, graph in live.items():
        saved: FranchiseGraph = outage.franchise(item)
        assert (saved.nodes, saved.as_of) == (graph.nodes, _MOMENT)


def test_a_node_without_its_relations_never_replaces_the_copy(world: _World) -> None:
    catalog: SavedAniListCatalog = world.catalog()
    live: FranchiseGraph = catalog.franchise(387)
    node: dict[str, Any] = {key: value for key, value in world.server.nodes[387].items() if key != "relations"}
    bare: httpx.MockTransport = httpx.MockTransport(
        lambda request: httpx.Response(200, json={"data": {"Page": {"media": [node]}}})
    )
    with httpx.Client(transport=bare) as http:
        SavedAniListCatalog(http, world.directory, clock=world.clock).library_graph((387,))
    assert world.restarted_in_an_outage().franchise(387).nodes == live.nodes


def test_an_entry_anilist_does_not_list_is_saved_as_absent_only_without_a_copy(world: _World) -> None:
    catalog: SavedAniListCatalog = world.catalog()
    catalog.library_graph((5, 387))
    absent: SavedAnswer | None = catalog._nodes.read(5)
    assert absent is not None
    assert absent.value is None
    world.server.withheld = {387}
    catalog.library_graph((5, 387))
    kept: SavedAnswer | None = catalog._nodes.read(387)
    assert kept is not None
    assert kept.value["id"] == 387


def test_an_empty_live_schedule_is_returned_but_never_replaces_saved_dates(world: _World) -> None:
    catalog: SavedAniListCatalog = world.catalog()
    dated: SeasonAiring = catalog.airing_schedule(_S4)
    world.server.schedules[_S4] = replace(dated, episodes=())
    assert catalog.airing_schedule(_S4).episodes == ()
    assert world.restarted_in_an_outage().airing_schedule(_S4).episodes == dated.episodes


def test_a_copy_that_cannot_be_opened_now_is_never_replaced_by_missing_data(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    catalog: SavedAniListCatalog = world.catalog()
    catalog.franchise(387)
    dated: SeasonAiring = catalog.airing_schedule(_S4)

    def refuse(self: Path) -> bytes:
        raise PermissionError(13, "held")

    world.server.withheld = {387}
    world.server.schedules[_S4] = replace(dated, episodes=())
    with monkeypatch.context() as patched:
        patched.setattr(Path, "read_bytes", refuse)
        catalog.library_graph((387,))
        catalog.airing_schedule(_S4)
    outage: SavedAniListCatalog = world.restarted_in_an_outage()
    assert outage.franchise(387).as_of == _MOMENT
    assert outage.airing_schedule(_S4).episodes == dated.episodes


def test_an_empty_live_schedule_is_saved_when_no_dates_are(world: _World) -> None:
    world.server.schedules[387] = SeasonAiring(387, TitleStatus.FINISHED, 13, ())
    world.catalog().airing_schedule(387)
    assert world.restarted_in_an_outage().airing_schedule(387).status is TitleStatus.FINISHED


@pytest.mark.parametrize("read", ["schedule", "prequels", "franchise"])
def test_an_entry_removed_from_a_working_anilist_fails_as_without_a_copy(world: _World, read: str) -> None:
    catalog: SavedAniListCatalog = world.catalog()
    candidate: TitleCandidate = _candidate(_S4, world.server.nodes)
    reads: dict[str, Callable[[], object]] = {
        "schedule": lambda: catalog.airing_schedule(_S4),
        "prequels": lambda: catalog.prequel_episodes(candidate),
        "franchise": lambda: catalog.franchise(_S4),
    }
    catalog.franchise(_S4)
    catalog.airing_schedule(_S4)
    del world.server.schedules[_S4]
    if read == "franchise":
        del world.server.nodes[_S4]
    if read == "prequels":
        del world.server.nodes[candidate.prequel_ids[0]]
    with pytest.raises(TitleCatalogError):
        reads[read]()
    assert catalog.franchise(_S1).as_of is None


def test_a_404_that_names_no_entry_is_an_outage(world: _World) -> None:
    world.catalog().airing_schedule(_S4)
    catalog: SavedAniListCatalog = world.restarted_in_an_outage(404)
    assert catalog.airing_schedule(_S4).as_of == _MOMENT
    assert catalog.airing_schedule(_S4).as_of == _MOMENT
    assert len(world.server.asked) == 1


def test_an_unknown_entry_ends_the_pause_because_anilist_answered(world: _World) -> None:
    catalog: SavedAniListCatalog = world.catalog()
    catalog.franchise(_S1)
    world.server.failure = 403
    assert catalog.franchise(_S1).as_of == _MOMENT
    world.server.failure = None
    with pytest.raises(TitleCatalogError):
        catalog.airing_schedule(5)
    assert catalog.franchise(_S1).as_of is None


def test_a_title_the_disk_encoding_refuses_reaches_the_caller_and_the_copy(tmp_path: Path) -> None:
    body: str = (
        '{"data":{"Page":{"media":[{"id":7,"type":"ANIME","format":"TV",'
        '"title":{"romaji":"\\ud800"},"relations":{"edges":[]}}]}}}'
    )
    answers: list[httpx.Response] = [httpx.Response(200, text=body), httpx.Response(403)]
    with httpx.Client(transport=httpx.MockTransport(lambda request: answers.pop(0))) as http:
        live: FranchiseGraph = SavedAniListCatalog(http, tmp_path).franchise(7)
        saved: FranchiseGraph = SavedAniListCatalog(http, tmp_path).franchise(7)
    assert live.nodes == saved.nodes


def test_a_malformed_live_answer_keeps_the_saved_one(world: _World) -> None:
    catalog: SavedAniListCatalog = world.catalog()
    catalog.franchise(387)
    world.server.nodes[387] = {"id": 387, "type": "ANIME", "format": "TV"}
    assert catalog.franchise(387).as_of == _MOMENT


@pytest.mark.parametrize(
    ("failure", "reason", "status"),
    [(403, "rejected", 403), (200, "rejected", 200), (httpx.ConnectError, "unreachable", None)],
)
def test_a_failed_request_is_logged_with_its_reason_and_status_and_a_used_copy_with_its_age(
    world: _World, failure: int | type[httpx.TransportError], reason: str, status: int | None
) -> None:
    world.catalog().airing_schedule(_S4)
    catalog: SavedAniListCatalog = world.restarted_in_an_outage(failure)
    with _logged() as messages:
        catalog.airing_schedule(_S4)
        with pytest.raises(TitleCatalogError):
            catalog.search("secret phrase")
    failed: list[dict[str, Any]] = [extra for message, extra in messages if message == "AniList request failed"]
    used: list[dict[str, Any]] = [extra for message, extra in messages if message == "Saved AniList answer used"]
    assert [(item["reason"], item["status"]) for item in failed] == [(reason, status)] * 2
    assert [(item["kind"], item["anilist_id"], item["age_s"]) for item in used] == [("schedule", _S4, 3600)]
    assert "secret" not in str(messages)
    assert str(world.directory) not in str(messages)


def test_an_unreadable_body_is_logged_as_malformed(tmp_path: Path) -> None:
    transport: httpx.MockTransport = httpx.MockTransport(lambda request: httpx.Response(200, text="<html>"))
    with httpx.Client(transport=transport) as http, _logged() as messages, pytest.raises(TitleCatalogError):
        SavedAniListCatalog(http, tmp_path).franchise(_S1)
    assert ("malformed", 200) in [(extra.get("reason"), extra.get("status")) for _, extra in messages]


def test_parallel_reads_through_an_outage_all_get_the_saved_answers(world: _World) -> None:
    catalog: SavedAniListCatalog = world.catalog()
    catalog.franchise(_S1)
    catalog.airing_schedule(_S1)
    barrier: threading.Barrier = threading.Barrier(6)
    moments: list[datetime | None] = []

    def read(index: int) -> None:
        barrier.wait()
        if index % 2:
            moments.append(catalog.franchise(_S1).as_of)
        else:
            moments.append(catalog.airing_schedule(_S1).as_of)

    world.server.failure = httpx.ConnectError
    threads: list[threading.Thread] = [threading.Thread(target=read, args=(index,)) for index in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert moments == [_MOMENT] * 6
