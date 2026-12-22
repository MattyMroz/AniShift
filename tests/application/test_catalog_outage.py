from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
from anilist_support import FakeAniList, recorded_nodes
from loguru import logger as loguru_logger
from test_acquisition import (
    _BOOKWORM,
    _BOOKWORM_SYNONYMS,
    _S1,
    _S4,
    _blocked_control,
    _bookworm_graph,
    _Clock,
    _episode_service,
    _EpisodeCatalog,
    _numbered_mapping,
    _TitleCatalog,
)
from test_automation import _await
from test_episode_selection import _fixture_graph, _fixture_mapping
from test_subscription_owner import (
    _NOW,
    _active,
    _add,
    _airing,
    _ask,
    _checked,
    _followed,
    _following,
    _mapping,
    _migrated,
    _settled,
    _World,
)

from anishift.application.acquisition import AcquisitionService, ListingRead, SeasonContext, named_season
from anishift.application.automation import AutomationOwner
from anishift.application.catalog_outage import RECHECK_AFTER, CatalogOutage
from anishift.application.control import AutomationPolicy, WatchState
from anishift.application.control_views import decode_view, encode_view
from anishift.application.episode_selection import (
    EpisodeListing,
    EpisodeName,
    Franchise,
    FranchiseGraph,
    LibraryGraph,
)
from anishift.application.library import LibrarySeries, episode_file_stem, library_series
from anishift.application.subscription_targets import (
    PauseReason,
    SubscriptionRecord,
    SubscriptionTarget,
    TargetState,
    merge_listing,
)
from anishift.platform.local_control import ControlErrorCode, ControlResponse
from anishift.services.catalog import (
    EpisodeAiring,
    SavedAniListCatalog,
    SeasonAiring,
    TitleCandidate,
    TitleCatalogError,
    TitleStatus,
)

_S2: int = 108511

_S2_PART_2: int = 116742

_SAVED: datetime = _NOW - timedelta(hours=2)


@dataclass
class _Outage:
    server: FakeAniList
    http: httpx.Client
    world: _World
    directory: Path

    def restart(self) -> None:
        self.world.titles = cast(
            "_TitleCatalog", SavedAniListCatalog(self.http, self.directory, clock=self.world.clock)
        )

    def service(self, tmp_path: Path, **changes: Any) -> AcquisitionService:
        self.restart()
        return _episode_service(tmp_path, self.world.titles, clock=self.world.clock, **changes)


@pytest.fixture(name="outage")
def outage_fixture(tmp_path: Path) -> Iterator[_Outage]:
    schedules: list[SeasonAiring] = [replace(_airing(), anilist_id=item) for item in (_S1, _S2, _S2_PART_2, _S4)]
    server: FakeAniList = FakeAniList(recorded_nodes(_S1, 106509), schedules)
    world: _World = _World()
    world.clock.now = _SAVED.timestamp()
    with httpx.Client(transport=httpx.MockTransport(server)) as http:
        prepared: _Outage = _Outage(server, http, world, tmp_path / "catalog")
        prepared.restart()
        yield prepared


@contextmanager
def _logged() -> Iterator[list[tuple[str, dict[str, Any]]]]:
    messages: list[tuple[str, dict[str, Any]]] = []
    handler: int = loguru_logger.add(
        lambda message: messages.append((message.record["message"], dict(message.record["extra"])))
    )
    try:
        yield messages
    finally:
        loguru_logger.remove(handler)


def _named(messages: list[tuple[str, dict[str, Any]]], text: str) -> list[dict[str, Any]]:
    return [extra for message, extra in messages if message == text]


@pytest.mark.parametrize("failure", [403, httpx.ConnectTimeout], ids=["disabled", "unreachable"])
def test_a_restarted_check_with_anilist_down_admits_the_episode_that_aired_in_the_outage(
    tmp_path: Path, outage: _Outage, failure: int | type[httpx.TransportError]
) -> None:
    with _following(tmp_path, _active(_followed()), outage.world) as (owner, store):
        waiting: SubscriptionRecord = _checked(owner, store)
    assert [(item.number, item.state) for item in waiting.targets] == [
        (23, TargetState.AWAITING_AIRING),
        (24, TargetState.AWAITING_AIRING),
    ]

    outage.server.failure = failure
    outage.world.clock.now = _NOW.timestamp()
    outage.restart()
    with _following(tmp_path, _active(_followed()), outage.world) as (owner, store):
        _ask(owner, "subscription_check", {"subscription_id": "a"}, "check")
        _settled(owner)
        saved: WatchState = owner._on_owner(store.load)
        listed: ControlResponse = _ask(owner, "subscriptions_list", command_id="list")

    record: SubscriptionRecord = saved.subscriptions[0]
    assert record.last_check is not None
    assert (record.last_check.outcome, record.checked_at) == ("proposed", _NOW.isoformat())
    assert [(item.number, item.state) for item in record.targets] == [
        (23, TargetState.ATTEMPTING),
        (24, TargetState.AWAITING_AIRING),
    ]
    assert [item.subscription_id for item in saved.acquisitions[0].assignments] == ["a"]
    assert listed.result["catalog_as_of"] == _SAVED.isoformat()


def test_an_outage_from_the_start_without_a_copy_keeps_failing_and_retrying_the_check(
    tmp_path: Path, outage: _Outage
) -> None:
    outage.server.failure = 403
    outage.world.clock.now = _NOW.timestamp()
    due: SubscriptionTarget = SubscriptionTarget(23, _NOW.isoformat(), TargetState.DUE)
    with _following(tmp_path, _active(_followed(targets=(due,))), outage.world) as (owner, store):
        record: SubscriptionRecord = _checked(owner, store)
        retry: tuple[int, datetime] | None = owner._on_owner(lambda: owner._subscription_retries.get("a"))
        listed: ControlResponse = _ask(owner, "subscriptions_list", command_id="list")

    assert record.last_check is not None
    assert (record.last_check.outcome, record.checked_at) == ("source_failed", None)
    assert retry == (1, _NOW + timedelta(seconds=60))
    assert listed.result["catalog_as_of"] is None


def test_an_outage_after_the_start_uses_saved_data_until_anilist_answers_again(tmp_path: Path, outage: _Outage) -> None:
    world: _World = outage.world
    moments: list[object] = []
    with _following(tmp_path, _active(_followed()), world, shadow=True) as (owner, store):
        _checked(owner, store)
        for step, failure in enumerate((403, 403, None)):
            outage.server.failure = failure
            world.clock.now += 600
            _ask(owner, "subscription_check", {"subscription_id": "a"}, f"check-{step}")
            _settled(owner)
            moments.append(_ask(owner, "subscriptions_list", command_id=f"list-{step}").result["catalog_as_of"])
            record: SubscriptionRecord = owner._on_owner(store.load).subscriptions[0]
            due: datetime | None = owner._on_owner(lambda: owner._subscription_due(record, world.now()))  # noqa: B023
            assert due == (world.now() + RECHECK_AFTER if failure else _NOW - timedelta(hours=1))

    assert moments == [_SAVED.isoformat(), _SAVED.isoformat(), None]


def test_a_paused_subscription_never_keeps_the_saved_data_row(tmp_path: Path, outage: _Outage) -> None:
    read: ListingRead = outage.service(tmp_path, episodes=_EpisodeCatalog({_S4: _mapping()})).read_listing(_S4)
    state: CatalogOutage = CatalogOutage()
    record: SubscriptionRecord = _followed()
    state.record("a", replace(read, listing=replace(read.listing, catalog_as_of=_SAVED)))
    state.record("a", None)
    assert state.oldest((record,)) == _SAVED
    assert state.oldest((replace(record, paused=True, pause_reason=PauseReason.USER),)) is None


def test_one_round_in_an_outage_reports_it_once_and_fails_no_subscription(tmp_path: Path, outage: _Outage) -> None:
    entries: tuple[int, ...] = (_S1, _S2, _S2_PART_2)
    outage.world.episodes = _EpisodeCatalog(
        {item: replace(_fixture_mapping(_S1), kitsu_id=item, max_age_s=0) for item in entries}
    )
    records: list[SubscriptionRecord] = [
        _followed(str(item), anilist_id=item, kitsu_id=None, mapping=None) for item in entries
    ]
    with _following(tmp_path, _active(*records), outage.world, shadow=True) as (owner, store):
        for item in entries:
            _checked(owner, store, str(item))
    outage.server.failure = 403
    outage.server.asked.clear()
    outage.world.clock.now += 25 * 3600
    outage.restart()
    moment: str = outage.world.now().isoformat()
    with _logged() as messages, _following(tmp_path, _active(), outage.world, shadow=True) as (owner, store):
        assert _await(lambda: all(item.checked_at == moment for item in owner.state.subscriptions))
        _settled(owner)
        checked: tuple[SubscriptionRecord, ...] = owner._on_owner(store.load).subscriptions

    reports: list[dict[str, Any]] = _named(messages, "Subscriptions checked on saved AniList data")
    assert [(item["subscriptions"], item["checked"], item["saved_at"]) for item in reports] == [
        (3, 3, _SAVED.isoformat())
    ]
    library: dict[str, list[int]] = {"ids": sorted(entries)}
    assert library in outage.server.asked
    assert len([item for item in outage.server.asked if item != library]) <= 1
    assert len(_named(messages, "AniList request failed")) == len(outage.server.asked)
    assert _named(messages, "Subscription source failed") == []

    assert "source_failed" not in {item.last_check.outcome for item in checked if item.last_check is not None}


def test_a_new_subscription_on_saved_data_is_refused_without_a_write(tmp_path: Path, outage: _Outage) -> None:
    outage.service(tmp_path).read_listing(_S4)
    outage.server.failure = 403
    outage.world.clock.now = _NOW.timestamp()
    outage.restart()
    paused: WatchState = WatchState(policy=AutomationPolicy(auto_enabled=False))
    with _following(tmp_path, paused, outage.world) as (owner, store):
        refused: ControlResponse = _add(owner)
        saved: WatchState = owner._on_owner(store.load)
        outage.server.failure = None
        outage.world.clock.now += 61
        added: ControlResponse = _add(owner, "after")

    assert (refused.code, refused.reason) == (ControlErrorCode.REFUSED, "subscription_catalog_saved")
    assert saved.subscriptions == ()
    assert added.ok


def test_a_review_after_a_migration_waits_for_anilist_instead_of_ending_on_saved_data(
    tmp_path: Path, outage: _Outage
) -> None:
    outage.service(tmp_path).read_listing(_S4)
    outage.server.failure = 403
    outage.world.clock.now = _NOW.timestamp()
    outage.restart()
    record: SubscriptionRecord = _migrated()
    with _following(tmp_path, _active(record), outage.world) as (owner, store):
        _checked(owner, store)
        saved: SubscriptionRecord = owner._on_owner(store.load).subscriptions[0]
        retry: tuple[int, datetime] | None = owner._on_owner(lambda: owner._subscription_retries.get("a"))

    assert (saved.review_pending, saved.targets, saved.migrated_at) == (True, (), record.migrated_at)
    assert retry == (1, _NOW + timedelta(seconds=60))


@pytest.mark.parametrize("copied", [True, False])
def test_saved_data_never_withdraws_a_target_nor_rewrites_the_catalogue_facts(
    tmp_path: Path, outage: _Outage, *, copied: bool
) -> None:
    read: ListingRead = outage.service(tmp_path, episodes=_EpisodeCatalog({_S4: _mapping()})).read_listing(_S4)
    if copied:
        read = replace(read, listing=replace(read.listing, catalog_as_of=_SAVED))
    unlisted: SubscriptionTarget = SubscriptionTarget(40, None, TargetState.AWAITING_AIRING)
    record: SubscriptionRecord = _followed(targets=(unlisted,), catalog_status="HIATUS", episode_count=40)
    merged: SubscriptionRecord = merge_listing(record, read, _NOW)
    assert (unlisted in merged.targets) is copied
    assert (merged.catalog_status, merged.episode_count) == (("HIATUS", 40) if copied else ("RELEASING", 24))
    assert {23, 24} <= {item.number for item in merged.targets}


def test_a_list_on_saved_data_has_its_dates_and_moment_and_no_missing_dates_warning(
    tmp_path: Path, outage: _Outage
) -> None:
    live: EpisodeListing = outage.service(tmp_path).episodes(_S4)
    outage.server.failure = 403
    outage.world.clock.now += 600
    service: AcquisitionService = outage.service(tmp_path)
    saved: EpisodeListing = service.episodes(_S4)
    franchise: Franchise = service.franchise(_S4)
    assert (live.catalog_as_of, live.schedule_warning) == (None, None)
    assert saved == replace(live, catalog_as_of=_SAVED)
    assert franchise.as_of == _SAVED
    assert decode_view(EpisodeListing, encode_view(saved)) == saved
    assert decode_view(Franchise, encode_view(franchise)) == franchise


def test_a_list_without_a_saved_schedule_keeps_the_warning_and_the_status_of_the_saved_franchise(
    tmp_path: Path, outage: _Outage
) -> None:
    outage.service(tmp_path).franchise(_S4)
    outage.server.failure = 403
    listing: EpisodeListing = outage.service(tmp_path).episodes(_S4)
    assert (listing.schedule_warning, listing.catalog_as_of) == ("TITLE_CATALOG_FAILED", _SAVED)
    assert listing.status == outage.server.nodes[_S4]["status"]


def test_an_entry_removed_from_a_working_anilist_has_no_saved_data_in_its_list(tmp_path: Path, outage: _Outage) -> None:
    outage.service(tmp_path).read_listing(_S4)
    del outage.server.schedules[_S4]
    gone: AcquisitionService = outage.service(tmp_path)
    listing: EpisodeListing = gone.episodes(_S4)
    assert (listing.schedule_warning, listing.catalog_as_of) == ("TITLE_CATALOG_FAILED", None)
    del outage.server.nodes[_S4]
    removed: AcquisitionService = outage.service(tmp_path)
    assert removed.episodes(_S4).catalog_as_of is None
    with pytest.raises(TitleCatalogError):
        removed.franchise(_S4)


def test_an_incomplete_live_franchise_replaces_the_saved_one_in_memory(tmp_path: Path) -> None:
    graph: FranchiseGraph = _fixture_graph(_S1)
    titles: _TitleCatalog = _TitleCatalog(graphs={_S1: replace(graph, as_of=_SAVED)})
    clock: _Clock = _Clock()
    service: AcquisitionService = _episode_service(tmp_path, titles, clock=clock)
    assert service.franchise(_S1).as_of == _SAVED
    titles.graphs[_S1] = replace(graph, complete=False)
    moments: list[datetime | None] = []
    for _ in range(2):
        clock.now += 60
        moments.append(service.franchise(_S1).as_of)
    assert moments == [None, None]
    assert titles.franchised == [_S1, _S1]


def test_library_series_read_from_saved_data_are_read_again_after_the_outage(tmp_path: Path, outage: _Outage) -> None:
    def titled(owner: AutomationOwner) -> str | None:
        known: LibrarySeries | None = owner._on_owner(lambda: owner._series.get(_S4))
        return None if known is None else known.entry_title

    outage.service(tmp_path).library_graph((_S4,))
    outage.server.failure = 403
    outage.restart()
    with _following(tmp_path, _active(_followed()), outage.world, shadow=True) as (owner, _):
        assert _await(lambda: titled(owner) is not None)
        former: str | None = titled(owner)
        retry: float | None = owner._on_owner(lambda: getattr(owner, "_series_retry_at", None))
        node: Mapping[str, Any] = outage.server.nodes[_S4]
        outage.server.nodes[_S4] = {**node, "title": {**node["title"], "english": "Slime Renamed"}}
        owner._on_owner(lambda: setattr(owner, "_series_retry_at", 0.0))
        assert _await(lambda: owner._on_owner(lambda: (getattr(owner, "_series_retry_at", 0.0) or 0.0) > 0.0))
        during: str | None = titled(owner)
        outage.server.failure = None
        owner._on_owner(lambda: setattr(owner, "_series_retry_at", 0.0))
        assert _await(lambda: titled(owner) == "Slime Renamed")
        assert _await(lambda: owner._on_owner(lambda: owner._series_retry_at is None))

    assert retry is not None
    assert during == former


def test_a_blocked_anilist_gives_the_saved_schedule_without_asking_the_catalog(tmp_path: Path, outage: _Outage) -> None:
    outage.service(tmp_path).airing_schedule(_S4)
    catalog: SavedAniListCatalog = cast("SavedAniListCatalog", outage.world.titles)
    service: AcquisitionService = outage.service(
        tmp_path, request_control=_blocked_control(outage.world.clock.now + 60)
    )
    service._saved_schedule = catalog.saved_schedule
    outage.server.asked.clear()
    listing: EpisodeListing = service.episodes(_S4)
    assert (listing.schedule_warning, listing.catalog_as_of) == (None, _SAVED)
    assert [item for item in outage.server.asked if "page" in item] == []


def test_the_first_read_after_the_outage_returns_live_data_within_a_minute(tmp_path: Path, outage: _Outage) -> None:
    outage.service(tmp_path).read_listing(_S4)
    outage.server.failure = 403
    service: AcquisitionService = outage.service(tmp_path)
    assert service.episodes(_S4).catalog_as_of == _SAVED
    outage.server.failure = None
    outage.world.clock.now += 60
    assert service.episodes(_S4).catalog_as_of is None
    assert service.franchise(_S4).as_of is None


def test_titles_and_the_season_context_in_an_outage_come_from_saved_franchises(tmp_path: Path, outage: _Outage) -> None:
    answering: AcquisitionService = outage.service(tmp_path)
    answering.franchise(_S1)
    outage.server.failure = 403
    service: AcquisitionService = outage.service(tmp_path)
    found: tuple[TitleCandidate, ...] = service.find_titles("tensei shitara slime datta ken 4th season")
    context: SeasonContext = service.season_context(found[0])
    outage.server.failure = None
    assert (found[0].anilist_id, found[0].as_of) == (_S4, _SAVED)
    assert context == answering.season_context(found[0])
    assert context.index > 1


@pytest.mark.parametrize(
    ("synonyms", "ending"), [(_BOOKWORM_SYNONYMS, "S04E09"), ((), "S01E45")], ids=["own-season", "mapped-season"]
)
def test_a_later_season_downloaded_in_an_outage_gets_the_same_file_name_and_library_season(
    tmp_path: Path, synonyms: tuple[str, ...], ending: str
) -> None:
    nodes: Mapping[int, Mapping[str, Any]] = _bookworm_graph(synonyms=synonyms).nodes
    aired: datetime = _SAVED - timedelta(days=1)
    schedule: SeasonAiring = SeasonAiring(_BOOKWORM, TitleStatus.RELEASING, 24, (EpisodeAiring(9, aired),))
    server: FakeAniList = FakeAniList(nodes, [schedule])
    clock: _Clock = _Clock(_SAVED.timestamp())
    names: list[EpisodeName] = []
    series: list[dict[int, LibrarySeries]] = []
    seasons: list[int | None] = []
    with httpx.Client(transport=httpx.MockTransport(server)) as http:
        for failure in (None, 403):
            server.failure = failure
            service: AcquisitionService = _episode_service(
                tmp_path,
                cast("_TitleCatalog", SavedAniListCatalog(http, tmp_path / "catalog", clock=clock)),
                _EpisodeCatalog({_BOOKWORM: _numbered_mapping(24, shift=36)}),
                clock=clock,
            )
            names.append(service.episode_name(_BOOKWORM, 9))
            graph: LibraryGraph = service.library_graph((_BOOKWORM,))
            series.append(library_series(graph, (_BOOKWORM,)))
            seasons.append(named_season(graph, _BOOKWORM))
            clock.now += 3600

    assert names[0] == names[1]
    assert episode_file_stem(names[1]).endswith(ending)
    assert series[0] == series[1] != {}
    assert seasons == ([4, 4] if synonyms else [None, None])
