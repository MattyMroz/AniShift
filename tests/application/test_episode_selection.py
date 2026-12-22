from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Final

import pytest

from anishift.application.episode_confidence import confidence
from anishift.application.episode_identity import IdentityEvidence, IdentityVerdict, classify, identity_evidence
from anishift.application.episode_releases import (
    EpisodeRelease,
    ListedFile,
    ReleaseFile,
    TsukiHimeFiles,
    merge_releases,
    size_bytes,
)
from anishift.application.episode_selection import (
    _ABSOLUTE_ONLY,
    _BEYOND_SEASON,
    _CHECKSUM_REASON,
    _GROUP_NUMBERING,
    _GROUP_SEASON,
    _PUBLISHED_EARLY,
    _WEEKLY_ECHO,
    AniZipMapping,
    EntryGroup,
    EpisodeKey,
    EpisodeListing,
    EpisodeOffer,
    FranchiseEntry,
    FranchiseGraph,
    ListedEpisode,
    ListedSpecial,
    RankedCandidate,
    SeasonDates,
    StreamCandidate,
    episode_listing,
    fill_episode_titles,
    franchise_traversal,
    franchise_view,
    identity_target,
    list_order,
    numbering_gap,
    premiere_order,
    quality_text,
    rank_candidates,
    rank_offer,
    representative,
    season_dates,
    streams_releases,
    suggestion,
    tvdb_show_id,
    visible,
)
from anishift.application.release_quality import Origin, ReleaseTraits
from anishift.application.subscription_choice import ChoiceCandidate, choice_candidate, choose
from anishift.services.catalog.anilist import parse_franchise_page
from anishift.services.catalog.anizip import parse_mapping
from anishift.services.torrents.names import parse_release_name, single_episode
from anishift.services.torrents.torrentio import parse_streams

pytestmark = pytest.mark.unit

_FIXTURES: Final[Path] = Path(__file__).parents[1] / "fixtures"

_SEARCH: Final[Path] = _FIXTURES / "search"

_REGRESSIONS: Final[Path] = _FIXTURES / "acquisition" / "identity-regressions.json"

_NOW: Final[datetime] = datetime(2026, 9, 29, 12, tzinfo=UTC)

_TARGET_KEYS: Final[frozenset[str]] = frozenset(
    {
        "absolute",
        "aliases",
        "episode",
        "episode_title",
        "episodes",
        "local_episode",
        "other_episode_titles",
        "other_series",
        "season",
        "type",
        "years",
    }
)

_SLIME_S1: Final[int] = 101280

_SLIME_S4: Final[int] = 182205

_SLIME_DIARIES: Final[int] = 116741

_SLIME_OAD: Final[int] = 106509

_SLIME_NEIGHBOR_FILES: Final[frozenset[str]] = frozenset(
    {
        "[Trix] Tensura Nikki Tensei Shitara Slime Datta Ken - S01E04 (BD 1080p AV1).mkv",
        "The Slime Diaries That Time I Got Reincarnated as a Slime - S01E04 - "
        "(BD 1080p NVENC AV1 10-bit Dual Audio TrueHD 5.1)-Anon.mkv",
        "[Yameii] The Slime Diaries - That Time I Got Reincarnated as a Slime - 04 "
        "[English Dub] [WEB-DL 720p] [F2BF84B5].mkv",
        "[Asakura] Tensei Shitara Slime Datta Ken OAD 04 [BDRip 1920x1080 x265 10bit FLAC] [4BC5BF28].mkv",
        "Tensei Shitara Slime Datta Ken - OAD 04.mkv",
        "[JAM_CLUB]_Tensei_Shitara_Slime_Datta_Ken_OVA_04_[1080p][RUS][DUB].mp4",
        "[Erai-raws] Tensei shitara Slime Datta Ken - 04 [1080p][Multiple Subtitle][10319520].mkv",
        "[Erai-raws] Tensei shitara Slime Datta Ken - 04 [480p][Multiple Subtitle][52043081].mkv",
    }
)


def _read(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _fixture_graph(root_id: int) -> FranchiseGraph:
    recorded: dict[str, Any] = _read(_SEARCH / f"anilist__franchise__{root_id}.json")
    graph: FranchiseGraph = FranchiseGraph(root_id, {}, frozenset(), False)
    for request in recorded["requests"]:
        graph = parse_franchise_page(request["body"]["data"], root_id, frozenset(request["ids"]), graph)
    return graph


def _mapping(raw_episodes: dict[str, Any], *, episodes: tuple[ListedEpisode, ...] = ()) -> AniZipMapping:
    return AniZipMapping(
        kitsu_id=None,
        catalog_type=None,
        episode_count=None,
        episodes=episodes,
        specials=(),
        max_age_s=None,
        raw_episodes=raw_episodes,
    )


def _fixture_mapping(anilist_id: int) -> AniZipMapping:
    return parse_mapping(_read(_SEARCH / f"anizip__{anilist_id}.json"))


def _fixture_streams(name: str) -> list[StreamCandidate]:
    return list(parse_streams(_read(_SEARCH / name)))


def _stream(file_name: str | None = "Star Garden - 05.mkv", **changes: Any) -> StreamCandidate:
    stream: StreamCandidate = StreamCandidate(
        info_hash=hashlib.sha256(repr((file_name, sorted(changes.items()))).encode()).hexdigest()[:40],
        name=None,
        file_index=None,
        file_name=file_name,
        release="",
        path=None,
        seeders=None,
        size_text=None,
        provider=None,
        tags=(),
        trackers=(),
    )
    return replace(stream, **changes)


def _target(**changes: Any) -> dict[str, object]:
    target: dict[str, object] = {
        "aliases": ["Star Garden"],
        "type": "TV",
        "season": 1,
        "episode": 5,
        "local_episode": 5,
        "absolute": 5,
        "episode_title": "A Journey Through Clouds",
        "other_episode_titles": ["The Silent Winter Night"],
        "other_series": [],
    }
    target.update(changes)
    return target


def _edge(relation: str, target_id: int, media_type: str = "ANIME") -> dict[str, Any]:
    return {"relationType": relation, "node": {"id": target_id, "type": media_type}}


def _node(
    identifier: int,
    media_format: str,
    title: dict[str, str | None],
    *,
    year: int | None = None,
    edges: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    node: dict[str, Any] = {
        "id": identifier,
        "type": "ANIME",
        "format": media_format,
        "status": "FINISHED",
        "seasonYear": year,
        "startDate": {"year": year, "month": 1, "day": 1} if year is not None else {},
        "title": title,
    }
    if edges is not None:
        node["relations"] = {"edges": edges}
    return node


def _graph(*nodes: Mapping[str, Any], root_id: int = 1) -> FranchiseGraph:
    by_id: dict[int, Mapping[str, Any]] = {node["id"]: node for node in nodes}
    queried: frozenset[int] = frozenset(identifier for identifier, node in by_id.items() if "relations" in node)
    _, _, missing = franchise_traversal(root_id, by_id, queried)
    return FranchiseGraph(root_id=root_id, nodes=by_id, queried=queried, complete=not missing)


def _star_garden_graph(*, s1_expanded: bool = True) -> FranchiseGraph:
    s1_edges: list[dict[str, Any]] | None = [_edge("SEQUEL", 2)] if s1_expanded else None
    return _graph(
        _node(
            2,
            "TV",
            {"romaji": "Hoshi no Niwa 2", "english": "Star Garden Season 2", "native": "星の庭 2"},
            year=2020,
            edges=[_edge("PREQUEL", 1), _edge("SIDE_STORY", 3), _edge("SPIN_OFF", 4), _edge("ADAPTATION", 9, "MANGA")],
        ),
        _node(
            1,
            "TV",
            {"romaji": "Hoshi no Niwa", "english": "Star Garden", "native": "星の庭"},
            year=2018,
            edges=s1_edges,
        ),
        _node(3, "OVA", {"romaji": "Hoshi no Niwa OVA", "english": None, "native": None}, year=2019),
        _node(4, "TV", {"romaji": "Hoshi no Niwa Nikki", "english": "Star Garden Diaries", "native": None}, year=2021),
        root_id=2,
    )


def _pack_name(name: str) -> bool:
    return parse_release_name(name).is_pack


def _rank(target: dict[str, object], streams: list[StreamCandidate]) -> tuple[RankedCandidate, ...]:
    return rank_candidates(
        target, streams_releases(streams, pack_name=_pack_name), donghua=False, single=single_episode
    )


def _ranked(target: dict[str, object], streams: list[StreamCandidate]) -> list[StreamCandidate]:
    return [candidate.stream for candidate in _rank(target, streams)]


def _regression_cases() -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = _read(_REGRESSIONS)
    return cases


def _solo_leveling_s2e1() -> dict[str, object]:
    target: dict[str, object] = next(
        case["target"]
        for case in _regression_cases()
        if "Solo Leveling" in case["target"]["aliases"] and case["target"].get("other_episode_titles")
    )
    return target


def test_identity_target_slime_s1e4_has_exactly_the_corpus_keys_and_mapping_values() -> None:
    target: dict[str, object] = identity_target(
        _fixture_graph(_SLIME_S1), _SLIME_S1, _fixture_mapping(_SLIME_S1), 4, now=_NOW
    )
    assert set(target) == _TARGET_KEYS
    assert target["aliases"] == [
        "That Time I Got Reincarnated as a Slime",
        "転生したらスライムだった件",
        "Tensei Shitara Slime Datta Ken",
    ]
    assert (target["type"], target["local_episode"], target["season"], target["episode"], target["absolute"]) == (
        "TV",
        4,
        1,
        4,
        4,
    )
    assert target["episode_title"] == "In the Kingdom of the Dwarves"
    assert target["episodes"] is None
    other_titles: object = target["other_episode_titles"]
    assert isinstance(other_titles, list)
    assert "In the Kingdom of the Dwarves" not in other_titles
    assert "Tales: Veldora's Journal" in other_titles
    other_series: object = target["other_series"]
    assert isinstance(other_series, list)
    assert "The Slime Diaries" in other_series
    assert "Attack on Titan" in other_series


def test_identity_target_carries_the_anilist_episode_count_of_the_selected_entry() -> None:
    graph: FranchiseGraph = _star_garden_graph()
    nodes: dict[int, Mapping[str, Any]] = {**graph.nodes, 2: {**graph.nodes[2], "episodes": 12}}
    assert identity_target(replace(graph, nodes=nodes), 2, _mapping({}), 5, now=_NOW)["episodes"] == 12


def test_identity_target_later_season_inherits_first_season_after_own_sorted_titles() -> None:
    target: dict[str, object] = identity_target(_star_garden_graph(), 2, _mapping({}), 5, now=_NOW)
    assert target["aliases"] == [
        "Star Garden Season 2",
        "星の庭 2",
        "Hoshi no Niwa 2",
        "Hoshi no Niwa",
        "Star Garden",
        "星の庭",
    ]
    assert target["other_series"] == ["Hoshi no Niwa OVA", "Hoshi no Niwa Nikki", "Star Garden Diaries"]


def test_identity_target_incomplete_chain_keeps_only_own_aliases() -> None:
    target: dict[str, object] = identity_target(_star_garden_graph(s1_expanded=False), 2, _mapping({}), 5, now=_NOW)
    assert target["aliases"] == ["Star Garden Season 2", "星の庭 2", "Hoshi no Niwa 2"]


def test_identity_target_complete_root_with_incomplete_selected_leaf_keeps_only_leaf_aliases() -> None:
    root: dict[str, Any] = _node(10, "TV", {"romaji": "Hoshi Gaiden"}, year=2024, edges=[_edge("SPIN_OFF", 2)])
    graph: FranchiseGraph = _graph(root, *_star_garden_graph(s1_expanded=False).nodes.values(), root_id=10)
    assert graph.complete
    assert not franchise_view(graph, 2).complete
    target: dict[str, object] = identity_target(graph, 2, _mapping({}), 5, now=_NOW)
    assert target["aliases"] == ["Star Garden Season 2", "星の庭 2", "Hoshi no Niwa 2"]
    other_series: object = target["other_series"]
    assert isinstance(other_series, list)
    assert "Hoshi Gaiden" in other_series


def test_identity_target_missing_mapping_entry_leaves_episode_fields_empty() -> None:
    raw: dict[str, Any] = {
        "1": {"seasonNumber": 1, "episodeNumber": 1, "title": {"en": "First Light"}},
        "S1": {"seasonNumber": 0, "episodeNumber": 1, "title": {"x-jat": "Extra: Recap `One`"}},
        "2": {"title": {"en": ""}},
    }
    target: dict[str, object] = identity_target(_star_garden_graph(), 2, _mapping(raw), 3, now=_NOW)
    assert (target["season"], target["episode"], target["absolute"], target["episode_title"]) == (
        None,
        None,
        None,
        None,
    )
    assert target["other_episode_titles"] == ["First Light", "Recap 'One'"]


def test_identity_target_without_numbering() -> None:
    raw: dict[str, Any] = {
        "1": {"seasonNumber": 2, "episodeNumber": 1, "absoluteEpisodeNumber": 13, "title": {"en": "First Light"}},
        "2": {"seasonNumber": 2, "episodeNumber": 2, "absoluteEpisodeNumber": 14, "title": {"en": "Second Light"}},
    }
    numbered: dict[str, object] = identity_target(_star_garden_graph(), 2, _mapping(raw), 1, now=_NOW)
    target: dict[str, object] = identity_target(_star_garden_graph(), 2, _mapping(raw), 1, now=_NOW, numbering=False)
    assert numbered["episode_title"] == "First Light"
    assert target == numbered | {"season": None, "episode": None, "absolute": None, "episode_title": None}
    assert target["other_episode_titles"] == ["Second Light"]


def test_numbering_gap_missing_key() -> None:
    mapping: AniZipMapping = _mapping({"1": {"seasonNumber": 1, "episodeNumber": 1}})
    assert numbering_gap(mapping, 2, None, movie=False) == "none"
    assert numbering_gap(mapping, 1, None, movie=False) is None


def test_numbering_gap_without_season_episode() -> None:
    mapping: AniZipMapping = _mapping({"1": {"title": {"en": "Episode 1"}}, "2": {"seasonNumber": 1}})
    assert numbering_gap(mapping, 1, 2, movie=False) == "none"
    assert numbering_gap(mapping, 2, 2, movie=False) == "none"


def test_numbering_gap_duplicate_keeps_lowest() -> None:
    mapping: AniZipMapping = _mapping(
        {
            "1": {"seasonNumber": 2, "episodeNumber": 1, "absoluteEpisodeNumber": 13},
            "2": {"seasonNumber": 2, "episodeNumber": 1, "absoluteEpisodeNumber": 13},
            "3": {"seasonNumber": 2, "episodeNumber": 2, "absoluteEpisodeNumber": 14},
        }
    )
    assert [numbering_gap(mapping, number, None, movie=False) for number in (1, 2, 3)] == [None, "duplicate", None]


def test_numbering_gap_tvdb_season() -> None:
    mapping: AniZipMapping = _mapping({"1": {"seasonNumber": 1, "episodeNumber": 1}})
    assert numbering_gap(mapping, 1, 2, movie=False) == "tvdb_season"
    assert numbering_gap(mapping, 1, 1, movie=False) is None
    assert numbering_gap(mapping, 1, None, movie=False) is None


def test_numbering_gap_skips_movie() -> None:
    mapping: AniZipMapping = _mapping({"1": {"title": {"en": "Complete Movie"}}, "S1": {"title": {"en": "Making of"}}})
    assert numbering_gap(mapping, 1, None, movie=True) is None
    assert numbering_gap(mapping, 1, None, movie=False) == "none"


@pytest.mark.parametrize(
    ("shows", "expected"),
    [
        ({"1": 478752, "2": 478752, "S1": 999}, 478752),
        ({"1": 478752, "2": None}, 478752),
        ({"1": 478752, "2": 478753}, None),
        ({"1": None, "S1": 478752}, None),
        ({"1": "478752", "2": 0}, None),
    ],
)
def test_tvdb_show_id_needs_exactly_one_series_among_numbered_episodes(
    shows: dict[str, object], expected: int | None
) -> None:
    assert tvdb_show_id(_mapping({key: {"tvdbShowId": show} for key, show in shows.items()})) == expected


def test_listed_episode_title_prefers_english_over_romaji() -> None:
    assert ListedEpisode(1, title_en="English", title_romaji="Romaji").title == "English"
    assert ListedEpisode(1, title_romaji="Romaji").title == "Romaji"
    assert ListedEpisode(1).title is None


def _titled_listing(*episodes: ListedEpisode) -> EpisodeListing:
    return EpisodeListing(1, None, "TV", "RELEASING", len(episodes), episodes, (), None, None, None)


def test_fill_episode_titles_adds_english_only_where_it_is_missing_and_the_numbering_is_certain() -> None:
    mapping: AniZipMapping = _mapping(
        {
            "1": {"seasonNumber": 2, "episodeNumber": 1},
            "2": {"seasonNumber": 2, "episodeNumber": 2},
            "3": {"seasonNumber": 2, "episodeNumber": 3},
            "4": {"seasonNumber": 2, "episodeNumber": 3},
            "5": {},
            "6": {"seasonNumber": 2, "episodeNumber": 6},
        }
    )
    listing: EpisodeListing = _titled_listing(
        ListedEpisode(1, title_en="Kept", season=2, episode=1),
        ListedEpisode(2, title_romaji="Romaji", season=2, episode=2),
        ListedEpisode(3, season=2, episode=3),
        ListedEpisode(4, season=2, episode=3),
        ListedEpisode(5),
        ListedEpisode(6, season=2, episode=6),
        ListedEpisode(7),
    )
    titles: dict[tuple[int, int], str] = {(2, number): f"TVmaze {number}" for number in range(1, 8)}
    filled: EpisodeListing = fill_episode_titles(listing, mapping, titles, 2)
    assert [(episode.title_en, episode.title_romaji) for episode in filled.episodes] == [
        ("Kept", None),
        ("TVmaze 2", "Romaji"),
        ("TVmaze 3", None),
        (None, None),
        (None, None),
        ("TVmaze 6", None),
        (None, None),
    ]
    assert replace(filled, episodes=listing.episodes) == listing
    assert all(episode.title_en is None for episode in fill_episode_titles(listing, mapping, titles, 1).episodes[1:])
    assert fill_episode_titles(listing, mapping, {}, 2) == listing


def test_identity_target_special_key_is_excluded_only_for_its_own_number() -> None:
    raw: dict[str, Any] = {
        "1": {"seasonNumber": 1, "episodeNumber": 1, "absoluteEpisodeNumber": 13, "title": {"en": "First Light"}},
        "S1": {"title": {"en": "Recap"}},
    }
    target: dict[str, object] = identity_target(_star_garden_graph(), 2, _mapping(raw), 1, now=_NOW)
    assert (target["season"], target["episode"], target["absolute"], target["episode_title"]) == (
        1,
        1,
        13,
        "First Light",
    )
    assert target["other_episode_titles"] == ["Recap"]


def test_identity_target_movie_uses_first_local_episode_and_movie_type() -> None:
    graph: FranchiseGraph = _graph(
        _node(7, "MOVIE", {"romaji": "Hoshi no Niwa Gekijouban", "english": "Star Garden Movie"}, year=2022, edges=[]),
        root_id=7,
    )
    target: dict[str, object] = identity_target(
        graph, 7, _mapping({"1": {"title": {"en": "Star Garden Movie"}}}), 1, now=_NOW
    )
    assert (target["type"], target["local_episode"], target["aliases"]) == (
        "MOVIE",
        1,
        ["Star Garden Movie", "Hoshi no Niwa Gekijouban"],
    )


def test_identity_target_does_not_depend_on_graph_root_or_root_completeness() -> None:
    graph: FranchiseGraph = _fixture_graph(_SLIME_S1)
    mapping: AniZipMapping = _fixture_mapping(_SLIME_S1)
    expected: dict[str, object] = identity_target(graph, _SLIME_DIARIES, mapping, 4, now=_NOW)
    for root_id in (_SLIME_DIARIES, _SLIME_OAD):
        moved: FranchiseGraph = replace(graph, root_id=root_id, complete=False)
        assert identity_target(moved, _SLIME_DIARIES, mapping, 4, now=_NOW) == expected


def test_identity_target_returns_a_new_json_object_per_call() -> None:
    graph: FranchiseGraph = _star_garden_graph()
    first: dict[str, object] = identity_target(graph, 2, _mapping({}), 5, now=_NOW)
    aliases: object = first["aliases"]
    assert isinstance(aliases, list)
    aliases.clear()
    assert identity_target(graph, 2, _mapping({}), 5, now=_NOW)["aliases"]


@pytest.mark.parametrize(
    ("selected", "status", "end", "year", "matches"),
    [
        (1, "FINISHED", None, 2018, True),
        (2, "FINISHED", None, 2018, True),
        (2, "FINISHED", None, 2020, True),
        (1, "FINISHED", None, 2020, False),
        (1, "FINISHED", 2019, 2019, True),
        (1, "FINISHED", None, 2019, False),
        (1, "FINISHED", 2019, 2024, False),
        (2, "RELEASING", None, 2026, True),
        (2, "RELEASING", None, 2027, False),
    ],
)
def test_a_year_in_the_file_name_matches_only_inside_the_airing_years(
    selected: int, status: str, end: int | None, year: int, *, matches: bool
) -> None:
    filename: str = f"Star.Garden.{year}.S0{selected}E05.1080p.CR.WEB-DL.AAC2.0.H.264-AnoZu.mkv"
    candidate: dict[str, str | None] = {"release": filename[:-4], "path": filename, "filename": filename}
    target: dict[str, object] = _aired_target(selected, status, end)
    assert (classify(target, candidate).verdict is IdentityVerdict.MATCH) is matches


@pytest.mark.parametrize(("years", "matches"), [("2018-2024", True), ("2021-2024", False)])
def test_a_complete_series_pack_matches_when_its_years_meet_the_airing_years(years: str, *, matches: bool) -> None:
    candidate: dict[str, str | None] = {
        "release": f"Star Garden ({years}) Complete Series [BD 1080p]",
        "path": "Star Garden - 05.mkv",
        "filename": "Star Garden - 05.mkv",
    }
    target: dict[str, object] = _aired_target(1, "FINISHED", 2019)
    assert (classify(target, candidate).verdict is IdentityVerdict.MATCH) is matches


@pytest.mark.parametrize(("year", "matches"), [(2018, True), (2019, True), (2024, False)])
def test_a_season_batch_named_with_its_end_year_matches(year: int, *, matches: bool) -> None:
    candidate: dict[str, str | None] = {
        "release": f"[EMBER] Star Garden ({year}) (Season 1) [BDRip] [1080p] (Batch)",
        "path": "S01E05 [32366A0C].mkv",
        "filename": "S01E05 [32366A0C].mkv",
    }
    target: dict[str, object] = _aired_target(1, "FINISHED", 2019)
    assert (classify(target, candidate).verdict is IdentityVerdict.MATCH) is matches


@pytest.mark.parametrize(("year", "matches"), [(2022, True), (2023, False)])
def test_a_sequel_that_started_later_in_the_same_year_lends_no_years(year: int, *, matches: bool) -> None:
    graph: FranchiseGraph = _star_garden_graph()
    nodes: dict[int, Any] = {
        **graph.nodes,
        1: {**graph.nodes[1], "seasonYear": 2022, "startDate": {"year": 2022, "month": 4, "day": 1}},
        2: {
            **graph.nodes[2],
            "seasonYear": 2022,
            "startDate": {"year": 2022, "month": 10, "day": 1},
            "endDate": {"year": 2023, "month": 3, "day": 20},
        },
    }
    mapping: AniZipMapping = _mapping({"5": {"seasonNumber": 1, "episodeNumber": 5, "absoluteEpisodeNumber": 5}})
    target: dict[str, object] = identity_target(replace(graph, nodes=nodes), 1, mapping, 5, now=_NOW)
    filename: str = f"[Grp] Star Garden ({year}) - 05.mkv"
    candidate: dict[str, str | None] = {"release": filename[:-4], "path": filename, "filename": filename}
    assert (classify(target, candidate).verdict is IdentityVerdict.MATCH) is matches


def test_a_movie_target_carries_no_airing_years() -> None:
    graph: FranchiseGraph = _graph(
        _node(7, "MOVIE", {"romaji": "Hoshi no Niwa Gekijouban"}, year=2022, edges=[_edge("PREQUEL", 1)]),
        _node(1, "TV", {"romaji": "Hoshi no Niwa"}, year=2018, edges=[_edge("SEQUEL", 7)]),
        root_id=7,
    )
    target: dict[str, object] = identity_target(graph, 7, _mapping({}), 1, now=_NOW)
    assert target["years"] == []
    candidate: dict[str, str | None] = {
        "release": None,
        "path": None,
        "filename": "Hoshi no Niwa Gekijouban (2023).mkv",
    }
    assert classify(target, candidate).verdict is IdentityVerdict.MATCH


def _aired_target(selected: int, status: str, end: int | None) -> dict[str, object]:
    graph: FranchiseGraph = _star_garden_graph()
    ended: dict[str, int | None] = {"year": end, "month": end and 3, "day": end and 22}
    nodes: dict[int, Any] = {**graph.nodes, selected: {**graph.nodes[selected], "status": status, "endDate": ended}}
    episode: dict[str, int] = {"seasonNumber": selected, "episodeNumber": 5, "absoluteEpisodeNumber": 5}
    mapping: AniZipMapping = _mapping({"5": episode})
    return identity_target(replace(graph, nodes=nodes), selected, mapping, 5, now=_NOW)


def test_identity_target_node_outside_view_joins_other_series_and_changes_verdict() -> None:
    mapping: AniZipMapping = _mapping(
        {"5": {"seasonNumber": 1, "episodeNumber": 5, "absoluteEpisodeNumber": 5, "title": {"en": "Clouds"}}}
    )
    selected: dict[str, Any] = _node(1, "TV", {"romaji": "Star Garden"}, year=2018, edges=[_edge("SPIN_OFF", 2)])
    leaf: dict[str, Any] = _node(2, "TV", {"romaji": "Star Garden Moon"}, year=2020, edges=[_edge("CHARACTER", 3)])
    hidden: dict[str, Any] = _node(3, "TV", {"romaji": "Star Garden Zero"}, year=2022)
    with_hidden: FranchiseGraph = _graph(selected, leaf, hidden)
    without_hidden: FranchiseGraph = _graph(selected, leaf)
    assert 3 not in {entry.anilist_id for entry in franchise_view(with_hidden, 1).entries}
    target: dict[str, object] = identity_target(with_hidden, 1, mapping, 5, now=_NOW)
    assert target["other_series"] == ["Star Garden Moon", "Star Garden Zero"]
    candidate: dict[str, str | None] = {"release": "Star Garden Zero", "path": None, "filename": "Star Garden - 05.mkv"}
    assert (
        classify(identity_target(without_hidden, 1, mapping, 5, now=_NOW), candidate).verdict is IdentityVerdict.MATCH
    )
    assert classify(target, candidate).verdict is not IdentityVerdict.MATCH


def test_franchise_view_slime_projects_ten_entries_from_twenty_five_nodes() -> None:
    graph: FranchiseGraph = _fixture_graph(_SLIME_S1)
    view = franchise_view(graph, _SLIME_S1)
    assert (len(graph.nodes), len(view.entries), view.complete) == (25, 10, True)
    assert view.entries[0].anilist_id == _SLIME_S4
    assert next(entry for entry in view.entries if entry.anilist_id == _SLIME_S1).relation == "SELF"
    starts: list[tuple[bool, int, int, int]] = [premiere_order(entry.year, entry.start) for entry in view.entries]
    assert starts == sorted(starts, reverse=True)
    by_id: dict[int, EntryGroup] = {entry.anilist_id: entry.group for entry in view.entries}
    assert (by_id[_SLIME_S4], by_id[_SLIME_OAD], by_id[_SLIME_DIARIES]) == (
        EntryGroup.SEASON,
        EntryGroup.EXTRA,
        EntryGroup.OTHER,
    )


def test_franchise_view_diaries_projects_two_entries_from_eight_nodes() -> None:
    graph: FranchiseGraph = _fixture_graph(_SLIME_DIARIES)
    assert (len(graph.nodes), len(franchise_view(graph, _SLIME_DIARIES).entries)) == (8, 2)


def test_franchise_view_orders_every_entry_newest_first_and_keeps_every_anime_relation() -> None:
    view = franchise_view(_star_garden_graph(), 2)
    entries: dict[int, FranchiseEntry] = {entry.anilist_id: entry for entry in view.entries}
    assert [(entry.anilist_id, entry.group, entry.relation) for entry in view.entries] == sorted(
        [
            (1, EntryGroup.SEASON, "PREQUEL"),
            (2, EntryGroup.SEASON, "SELF"),
            (3, EntryGroup.EXTRA, "SIDE_STORY"),
            (4, EntryGroup.OTHER, "SPIN_OFF"),
        ],
        key=lambda item: (premiere_order(entries[item[0]].year, entries[item[0]].start), item[0]),
        reverse=True,
    )
    assert entries[2].start == date(2020, 1, 1)
    assert entries[2].year == 2020
    assert [(relation.source_id, relation.target_id, relation.relation) for relation in view.relations] == [
        (1, 2, "SEQUEL"),
        (2, 1, "PREQUEL"),
        (2, 3, "SIDE_STORY"),
        (2, 4, "SPIN_OFF"),
    ]
    assert view.complete


def test_franchise_view_undated_entry_leads_and_newest_premiere_follows() -> None:
    year_only: dict[str, Any] = {**_node(4, "OVA", {"romaji": "D"}, year=2030), "startDate": {"year": 2030}}
    graph: FranchiseGraph = _graph(
        _node(
            1,
            "TV",
            {"romaji": "A"},
            year=2018,
            edges=[_edge("SIDE_STORY", 2), _edge("SIDE_STORY", 3), _edge("SIDE_STORY", 4), _edge("SIDE_STORY", 5)],
        ),
        _node(2, "OVA", {"romaji": "B"}),
        _node(3, "OVA", {"romaji": "C"}, year=2030),
        year_only,
        {**_node(5, "OVA", {"romaji": "E"}), "startDate": {"year": 2031, "month": 2, "day": 3}, "seasonYear": 2030},
    )
    entries: tuple[FranchiseEntry, ...] = franchise_view(graph, 1).entries
    assert [entry.anilist_id for entry in entries] == [2, 5, 4, 3, 1]
    assert entries[0].status == "FINISHED"
    assert (entries[2].year, entries[2].start, entries[1].year) == (2030, None, 2031)


def test_franchise_view_unexpanded_chain_is_incomplete() -> None:
    assert not franchise_view(_star_garden_graph(s1_expanded=False), 2).complete


def test_episode_listing_known_count_without_sources_lists_bare_numbers() -> None:
    upcoming = episode_listing(5, _mapping({}), "NOT_YET_RELEASED", 12, (), _NOW)
    assert upcoming.episodes == tuple(ListedEpisode(number=number) for number in range(1, 13))
    assert upcoming.aired is None
    finished = episode_listing(5, _mapping({}), "FINISHED", 12, (), _NOW)
    assert finished.aired == 12
    assert all(episode.aired for episode in finished.episodes)


def _aired_numbers(status: str, count: int | None, schedule: tuple[ListedEpisode, ...]) -> list[int]:
    past: datetime = datetime(2026, 1, 1, tzinfo=UTC)
    mapping: AniZipMapping = _mapping({}, episodes=tuple(ListedEpisode(n, airs_at=past) for n in range(1, 7)))
    listing = episode_listing(5, mapping, status, count, schedule, _NOW)
    return [episode.number for episode in listing.episodes if episode.aired]


def test_hiatus_episode_with_a_past_anilist_date_is_aired_while_undated_numbers_are_not() -> None:
    schedule: tuple[ListedEpisode, ...] = (ListedEpisode(1, airs_at=datetime(2026, 1, 1, tzinfo=UTC)),)
    assert _aired_numbers("HIATUS", 6, schedule) == [1]


def test_schedule_gap_airs_its_dated_episode_and_confirms_undated_numbers_only_up_to_the_aired_count() -> None:
    schedule: tuple[ListedEpisode, ...] = (ListedEpisode(5, airs_at=datetime(2026, 1, 1, tzinfo=UTC)),)
    assert _aired_numbers("RELEASING", 6, schedule) == [1, 5]


def test_future_anilist_date_blocks_its_episode_even_below_the_aired_count() -> None:
    schedule: tuple[ListedEpisode, ...] = (
        ListedEpisode(1, airs_at=datetime(2026, 12, 1, tzinfo=UTC)),
        ListedEpisode(2, airs_at=datetime(2026, 1, 1, tzinfo=UTC)),
    )
    assert _aired_numbers("RELEASING", 6, schedule) == [2]


@pytest.mark.parametrize("status", ["UNKNOWN", "RELEASING", "FINISHED", "HIATUS"])
def test_past_ani_zip_dates_never_confirm_airing_without_anilist_schedule_or_count(status: str) -> None:
    assert _aired_numbers(status, None, ()) == []


def test_episode_listing_partial_sources_fill_gaps_without_losing_metadata() -> None:
    mapping: AniZipMapping = _mapping(
        {},
        episodes=(
            ListedEpisode(
                1, title_en="First", airs_at=datetime(2026, 1, 1, tzinfo=UTC), season=1, episode=1, absolute=1
            ),
            ListedEpisode(
                2, title_romaji="Second", airs_at=datetime(2026, 1, 8, tzinfo=UTC), season=1, episode=2, absolute=2
            ),
        ),
    )
    schedule: tuple[ListedEpisode, ...] = (
        ListedEpisode(2, airs_at=datetime(2026, 1, 9, tzinfo=UTC)),
        ListedEpisode(3, airs_at=datetime(2026, 1, 16, tzinfo=UTC)),
        ListedEpisode(1),
    )
    listing = episode_listing(5, mapping, "RELEASING", 4, schedule, _NOW)
    assert listing.episodes == (
        ListedEpisode(
            1,
            title_en="First",
            airs_at=datetime(2026, 1, 1, tzinfo=UTC),
            season=1,
            episode=1,
            absolute=1,
            aired=True,
            airs_at_fallback=True,
        ),
        ListedEpisode(
            2,
            title_romaji="Second",
            airs_at=datetime(2026, 1, 9, tzinfo=UTC),
            season=1,
            episode=2,
            absolute=2,
            aired=True,
        ),
        ListedEpisode(3, airs_at=datetime(2026, 1, 16, tzinfo=UTC), aired=True),
        ListedEpisode(4),
    )
    assert listing.aired == 2


def test_valid_empty_schedule_marks_every_ani_zip_date_as_fallback() -> None:
    mapping: AniZipMapping = _mapping(
        {}, episodes=(ListedEpisode(1, airs_at=datetime(2026, 1, 1, tzinfo=UTC)), ListedEpisode(2))
    )
    listing = episode_listing(5, mapping, "FINISHED", 2, (), _NOW)
    assert listing.schedule_warning is None
    assert [episode.airs_at_fallback for episode in listing.episodes] == [True, False]


def test_episode_listing_unknown_count_and_empty_sources_invent_nothing() -> None:
    listing = episode_listing(5, _mapping({}), "UNKNOWN", None, (), _NOW)
    assert (listing.episodes, listing.episode_count, listing.aired) == ((), None, None)


def test_episode_listing_unknown_count_keeps_only_four_scheduled_rows_out_of_twelve() -> None:
    schedule: tuple[ListedEpisode, ...] = tuple(ListedEpisode(number, airs_at=_NOW) for number in (1, 2, 11, 12))
    listing: EpisodeListing = episode_listing(5, _mapping({}), "RELEASING", None, schedule, _NOW)
    assert listing.episode_count is None
    assert [episode.number for episode in listing.episodes] == [1, 2, 11, 12]
    assert all(episode.title is None and episode.airs_at == _NOW for episode in listing.episodes)


def test_episode_listing_falls_back_to_mapping_count_and_keeps_source_fields() -> None:
    special: ListedSpecial = ListedSpecial("S1", "Recap", date(2026, 2, 1))
    mapping: AniZipMapping = replace(
        _mapping({}), kitsu_id=41024, catalog_type="TV", episode_count=3, specials=(special,)
    )
    retry_at: datetime = datetime(2026, 9, 29, 12, 5, tzinfo=UTC)
    listing = episode_listing(
        5, mapping, "RELEASING", None, (), _NOW, schedule_warning="TITLE_CATALOG_FAILED", schedule_retry_at=retry_at
    )
    assert [episode.number for episode in listing.episodes] == [1, 2, 3]
    assert (listing.anilist_id, listing.kitsu_id, listing.catalog_type, listing.episode_count) == (5, 41024, "TV", 3)
    assert (listing.specials, listing.aired) == ((special,), None)
    assert (listing.schedule_warning, listing.schedule_retry_at) == ("TITLE_CATALOG_FAILED", retry_at)


@pytest.mark.parametrize(("anilist", "expected"), [(None, 12), (13, 13)], ids=["unknown", "anilist-wins"])
def test_a_stale_mapping_count_grows_to_the_anilist_schedule_but_never_overrides_the_anilist_count(
    anilist: int | None, expected: int
) -> None:
    mapping: AniZipMapping = replace(_mapping({}), episode_count=4)
    schedule: tuple[ListedEpisode, ...] = tuple(ListedEpisode(number, airs_at=_NOW) for number in range(1, 13))

    listing: EpisodeListing = episode_listing(5, mapping, "RELEASING", anilist, schedule, _NOW)

    assert listing.episode_count == expected
    assert [episode.number for episode in listing.episodes] == list(range(1, expected + 1))


@pytest.mark.parametrize(
    ("file_name", "supported"),
    [
        ("Star Garden - 05.mkv", True),
        ("Star Garden - 05.MP4", True),
        ("Star Garden - 05.avi", False),
        ("Star Garden - 05.ts", False),
        ("Star Garden - 05.mpegts", False),
        ("Star Garden - 05.x", False),
        ("Star Garden - 05.123", False),
        ("Star Garden - 05 (TrueHD 5.1)", None),
        ("Star Garden - 05. Final", None),
        (".mkv", None),
        (None, None),
        ("Star Garden - 05", None),
    ],
)
def test_rank_container_support_leaves_unknown_containers_unpenalized(
    file_name: str | None, supported: bool | None
) -> None:
    assert _rank(_target(), [_stream(file_name)])[0].supported is supported


def test_rank_container_falls_back_to_the_path_but_never_reads_the_release() -> None:
    stream: StreamCandidate = _stream(None, release="Star Garden - 05 AAC 5.1", path="Star Garden/Star Garden - 05.avi")
    assert _rank(_target(), [stream])[0].supported is False
    assert _rank(_target(), [_stream(None, release="Star Garden - 05.avi")])[0].supported is None


def test_rank_container_prefers_the_file_name_over_the_path() -> None:
    stream: StreamCandidate = _stream("Star Garden - 05.mkv", path="Star Garden/Star Garden - 05.avi")
    assert _rank(_target(), [stream])[0].supported is True


@pytest.mark.parametrize(("path", "supported"), [("Star Garden - 05.avi", False), ("Star Garden - 05.ts", False)])
def test_rank_listed_file_without_torrentio_hint_knows_its_container(path: str, supported: bool) -> None:
    stream: StreamCandidate = _stream(None, release="Star Garden - 05")
    releases: tuple[EpisodeRelease, ...] = merge_releases(
        (stream,), {stream.info_hash: TsukiHimeFiles((ListedFile(path, 100),))}, pack_name=_pack_name
    )
    ranked: tuple[RankedCandidate, ...] = rank_candidates(_target(), releases, donghua=False)
    assert ranked[0].stream.file_name is None
    assert ranked[0].supported is supported
    assert suggestion(ranked, numbering=True) == (None, False)


def test_rank_traits_read_both_the_file_name_and_the_path() -> None:
    stream: StreamCandidate = _stream(
        "Star Garden - 05 [1080p] [English Dub] [CR WEB-DL] [BluRay] [HardSub].mkv",
        release="Star Garden",
        path="Star Garden - 05.mkv",
    )
    traits: ReleaseTraits = _rank(_target(), [stream])[0].traits
    assert traits.resolution == 1080
    assert traits.dub_only
    assert traits.origin is Origin.SOURCE
    assert traits.bluray
    assert traits.hardsub
    assert suggestion(_rank(_target(), [stream]), numbering=True) == (None, False)


def test_rank_traits_of_a_pack_file_ignore_the_names_of_other_files() -> None:
    stream: StreamCandidate = _stream(None, release="Star Garden S01 [Batch]")
    listing: TsukiHimeFiles = TsukiHimeFiles(
        (ListedFile("Star Garden - 04 [720p] [English Dub].mkv", 100), ListedFile("Star Garden - 05 [1080p].mkv", 100))
    )
    releases: tuple[EpisodeRelease, ...] = merge_releases((stream,), {stream.info_hash: listing}, pack_name=_pack_name)
    ranked: tuple[RankedCandidate, ...] = rank_candidates(_target(), releases, donghua=False)
    assert ranked[0].stream.path == "Star Garden - 05 [1080p].mkv"
    assert ranked[0].traits.resolution == 1080
    assert not ranked[0].traits.dub_only


def test_rank_pack_row_carries_the_size_of_its_representative_file_not_of_the_pack() -> None:
    stream: StreamCandidate = replace(_stream(None, release="Star Garden S01 [Batch]"), size_text="16.80 GB")
    listing: TsukiHimeFiles = TsukiHimeFiles(
        (
            ListedFile("Star Garden - 04 [1080p].mkv", 1_300_000_000),
            ListedFile("Star Garden - 05 [1080p].mkv", 1_400_000_000),
        )
    )
    listed: tuple[EpisodeRelease, ...] = merge_releases((stream,), {stream.info_hash: listing}, pack_name=_pack_name)
    ranked: RankedCandidate = rank_candidates(_target(), listed, donghua=False)[0]
    unlisted: RankedCandidate = _rank(_target(), [stream])[0]
    assert ranked.stream.path == "Star Garden - 05 [1080p].mkv"
    assert ranked.stream.file_size == 1_400_000_000
    assert ranked.stream.size_text == "16.80 GB"
    assert unlisted.stream.file_size is None


def test_rank_torrentio_equivalent_to_conf_model() -> None:
    target: dict[str, object] = identity_target(
        _fixture_graph(_SLIME_S1), _SLIME_S1, _fixture_mapping(_SLIME_S1), 4, now=_NOW
    )
    streams: list[StreamCandidate] = _fixture_streams("torrentio__kitsu-41024-4.json")
    renamed: int = next(
        index
        for index, stream in enumerate(streams)
        if stream.path is not None and sum(item.info_hash == stream.info_hash for item in streams) == 1
    )
    original: StreamCandidate = streams[renamed]
    streams[renamed] = replace(original, file_name="[Trix] Tensei Shitara Slime Datta Ken - 04.mkv")
    by_file: dict[tuple[str, int | None, str | None, str | None], StreamCandidate] = {
        (stream.info_hash, stream.file_index, stream.file_name, stream.path): stream for stream in streams
    }
    ranked: tuple[RankedCandidate, ...] = _rank(target, streams)
    assert len(ranked) == len({stream.info_hash for stream in streams})
    for row in ranked:
        source: StreamCandidate = by_file[
            row.stream.info_hash, row.stream.file_index, row.stream.file_name, row.stream.path
        ]
        candidate: dict[str, object] = {"release": source.release, "path": source.path, "filename": source.file_name}
        assert row.identity == classify(target, candidate)
        assert row.confidence == (None if row.conflict else confidence(identity_evidence(target, candidate)))
    renamed_row: RankedCandidate = next(
        row
        for row in ranked
        if row.stream.file_name == "[Trix] Tensei Shitara Slime Datta Ken - 04.mkv"
        and row.stream.path == streams[renamed].path
    )
    assert replace(renamed_row.traits, size_rank=None) == replace(_rank(target, [original])[0].traits, size_rank=None)
    assert renamed_row.traits.resolution == 1080


def test_list_order_puts_dub_only_rows_then_conflicts_after_the_other_rows() -> None:
    good: StreamCandidate = _stream("Star Garden - 05 [720p].mkv")
    uncertain: StreamCandidate = _stream("Moon Garden - 05 [1080p].mkv", seeders=9999)
    dubbed: StreamCandidate = _stream("Star Garden - 05 [1080p].mkv", tags=("Dubbed",))
    bad: StreamCandidate = _stream("Star Garden - 05 [1080p].rar", tags=("\U0001f1f5\U0001f1f1",))
    ranked: tuple[RankedCandidate, ...] = _rank(_target(), [bad, dubbed, uncertain, good])
    assert [candidate.stream for candidate in ranked] == [uncertain, good, dubbed, bad]
    assert [(candidate.conflict, candidate.traits.dub_only) for candidate in ranked] == [
        (False, False),
        (False, False),
        (False, True),
        (True, False),
    ]
    assert ranked[3].confidence is None
    assert list_order(tuple(reversed(ranked))) == ranked
    assert _rank(_target(), []) == ()


def test_rank_candidates_context_conflicts_follow_every_other_row() -> None:
    good: StreamCandidate = _stream("Star Garden - 05 [720p].mkv")
    for context in ("Star Garden Season 2", "극장판"):
        bad: StreamCandidate = _stream("Star Garden - 05 [1080p].mkv", release=context, seeders=9999)
        ranked: tuple[RankedCandidate, ...] = _rank(_target(), [bad, good])
        assert [candidate.stream for candidate in ranked] == [good, bad]
        assert ranked[1].conflict


def test_rank_candidates_resolution_classes_follow_owner_order() -> None:
    heights: list[str] = [
        "",
        " [480p]",
        " [576p]",
        " [720p]",
        " [2160p]",
        " [1080p]",
        " [1440x1080]",
        " [1440p]",
    ]
    streams: list[StreamCandidate] = [_stream(f"Star Garden - 05{height}.mkv") for height in heights]
    streams.append(_stream("Star Garden - 05.mkv", release="Star Garden - 05 [1440×1080]"))
    assert [candidate.traits.resolution for candidate in _rank(_target(), streams)] == [
        1080,
        1080,
        1080,
        2160,
        720,
        1440,
        576,
        480,
        None,
    ]


def test_list_order_class_precedes_quality() -> None:
    base: StreamCandidate = _stream("Star Garden - 05 [1080p].mkv")
    polish_720: StreamCandidate = _stream("Star Garden - 05 [720p].mkv", tags=("\U0001f1f5\U0001f1f1",))
    polish: StreamCandidate = _stream("Star Garden - 05 [1080p].mkv", tags=("\U0001f1f5\U0001f1f1",))
    english: StreamCandidate = _stream("Star Garden - 05 [1080p][Multi-Subs].mkv")
    dubbed: StreamCandidate = _stream("Star Garden - 05 [1080p].mkv", tags=("Dubbed",))
    streams: list[StreamCandidate] = [dubbed, polish_720, base, english, polish]
    assert _ranked(_target(), streams) == [polish, english, base, polish_720, dubbed]


def test_list_order_seed_points_then_hash_break_ties() -> None:
    unknown: StreamCandidate = _stream()
    zero: StreamCandidate = _stream(seeders=0)
    two: StreamCandidate = _stream(seeders=2)
    assert _ranked(_target(), [zero, two, unknown]) == [unknown, two, zero]
    first: StreamCandidate = _stream(info_hash="1" * 40)
    second: StreamCandidate = _stream(info_hash="2" * 40)
    assert _ranked(_target(), [second, first]) == [first, second]


def _row(
    digit: str,
    *,
    quality: float,
    certainty: float | None,
    seeders: int | None,
    verdict: IdentityVerdict = IdentityVerdict.MATCH,
) -> RankedCandidate:
    base: RankedCandidate = _rank(_target(), [_stream()])[0]
    return replace(
        base,
        stream=replace(base.stream, info_hash=digit * 40),
        traits=replace(base.traits, seeders=seeders),
        quality=quality,
        confidence=certainty,
        identity=replace(base.identity, verdict=verdict),
    )


def test_list_order_ignores_confidence() -> None:
    surer: RankedCandidate = _row("1", quality=75.0, certainty=0.99, seeders=40)
    seeded: RankedCandidate = _row("2", quality=75.0, certainty=0.60, seeders=500)
    assert list_order((surer, seeded)) == (seeded, surer)
    assert suggestion(list_order((surer, seeded)), numbering=True) == (0, False)


def test_list_order_puts_a_match_before_an_uncertain_row_of_higher_quality() -> None:
    uncertain: RankedCandidate = _row(
        "1", quality=46.0, certainty=1.0, seeders=500, verdict=IdentityVerdict.INSUFFICIENT
    )
    match: RankedCandidate = _row("2", quality=35.0, certainty=0.5, seeders=40)
    ranked: tuple[RankedCandidate, ...] = list_order((uncertain, match))
    assert ranked == (match, uncertain)
    assert suggestion(ranked, numbering=True) == (0, False)


def test_list_order_compares_quality_rounded_as_shown() -> None:
    lower: RankedCandidate = _row("1", quality=39.6, certainty=None, seeders=60)
    higher: RankedCandidate = _row("2", quality=40.4, certainty=None, seeders=50)
    better: RankedCandidate = _row("3", quality=40.6, certainty=None, seeders=40)
    assert quality_text(lower) == quality_text(higher)
    assert list_order((lower, higher, better)) == (better, lower, higher)


def test_list_order_unknown_seeds_count_as_seeded_and_few_seeds_as_weak() -> None:
    unknown: RankedCandidate = _row("1", quality=20.0, certainty=0.99, seeders=None)
    weak: RankedCandidate = _row("2", quality=40.0, certainty=0.99, seeders=19)
    seeded: RankedCandidate = _row("3", quality=20.0, certainty=0.99, seeders=20)
    assert list_order((weak, unknown, seeded)) == (seeded, unknown, weak)


def test_list_order_unknown_seeds_follow_known_seeds_of_a_full_tie() -> None:
    unknown: RankedCandidate = _row("1", quality=40.0, certainty=0.99, seeders=None)
    known: RankedCandidate = _row("2", quality=40.0, certainty=0.99, seeders=20)
    assert list_order((unknown, known)) == (known, unknown)


def test_representative_prefers_match_then_uncertain_then_conflict_then_path() -> None:
    files: dict[str, ReleaseFile] = {
        path: ReleaseFile(path, None, None, from_listing=False, file_index=None)
        for path in (
            "B/Star Garden - 05.mkv",
            "A/Star Garden - 05.mkv",
            "A/Moon Garden - 05.mkv",
            "A/Star Garden - 05.rar",
        )
    }
    assessed: dict[str, tuple[ReleaseFile, IdentityEvidence]] = {
        path: (file, identity_evidence(_target(), file.identity_candidate(""))) for path, file in files.items()
    }
    assert representative(list(assessed.values()))[0].path == "A/Star Garden - 05.mkv"
    assert representative([assessed["A/Star Garden - 05.rar"], assessed["A/Moon Garden - 05.mkv"]])[0].path == (
        "A/Moon Garden - 05.mkv"
    )


def test_rank_candidates_two_matching_files_of_one_release_make_an_ambiguous_row() -> None:
    first: StreamCandidate = _stream(path="A/Star Garden - 05.mkv", info_hash="c" * 40, file_index=0)
    second: StreamCandidate = _stream(path="B/Star Garden - 05.mkv", info_hash="c" * 40, file_index=1)
    ranked: tuple[RankedCandidate, ...] = _rank(_target(), [second, first])
    assert len(ranked) == 1
    assert (ranked[0].ambiguous, ranked[0].stream.path, ranked[0].stream.file_index) == (
        True,
        "A/Star Garden - 05.mkv",
        0,
    )
    assert ranked[0].files == ("B/Star Garden - 05.mkv", "A/Star Garden - 05.mkv")


def test_rank_candidates_release_without_files_is_assessed_on_its_name() -> None:
    named: StreamCandidate = _stream(None, release="Star Garden - 05 [1080p]")
    other: StreamCandidate = _stream(None, release="Star Garden S02E05 [1080p]")
    ranked: tuple[RankedCandidate, ...] = _rank(_target(), [other, named])
    assert [candidate.stream for candidate in ranked] == [named, other]
    assert [candidate.release_name_only for candidate in ranked] == [True, True]
    assert ranked[0].identity.verdict is IdentityVerdict.MATCH
    assert ranked[0].confidence is not None
    assert (ranked[1].conflict, ranked[1].confidence) == (True, None)


def test_rank_candidates_blue_box_s2e1_suggests_the_seeded_web_original_over_a_weakly_seeded_polish_match() -> None:
    target: dict[str, object] = next(
        case["target"] for case in _regression_cases() if "Blue Box" in case["target"]["aliases"]
    )
    polish_flag: tuple[str, ...] = ("Multi Subs", "\U0001f1f5\U0001f1f1")
    trix: StreamCandidate = _stream(
        "[Trix] Blue Box S02E01 [WEB-DL 1080p AV1 Opus] (Tri Audio, Multi Subs).mkv", seeders=12, tags=polish_flag
    )
    dkb: StreamCandidate = _stream(
        "[DKB] Ao no Hako - S02E01 [1080p][HEVC x265 10bit][Dual-Audio][Multi-Subs][B53BC902].mkv",
        seeders=285,
        tags=("Multi Subs",),
    )
    tsundere: StreamCandidate = _stream(
        "Blue Box S02E01 MULTi 1080p NF WEB-DL DDP5.1 AV1-Tsundere-Raws.mkv", seeders=157
    )
    ranked: tuple[RankedCandidate, ...] = _rank(target, [trix, dkb, tsundere])
    assert [candidate.stream for candidate in ranked] == [tsundere, trix, dkb]
    assert {candidate.identity.verdict for candidate in ranked} == {IdentityVerdict.MATCH}
    assert suggestion(ranked, numbering=True) == (0, False)
    assert [candidate.stream for candidate in visible(ranked, 0)] == [tsundere, trix]


def test_list_order_unsupported_container_follows_supported_rows_of_its_group() -> None:
    avi: StreamCandidate = _stream("Star Garden - 05 [1080p].avi", seeders=500)
    unknown: StreamCandidate = _stream(None, release="Star Garden - 05 [720p]")
    mkv: StreamCandidate = _stream("Star Garden - 05 [480p].mkv", seeders=900)
    ranked: tuple[RankedCandidate, ...] = _rank(_target(), [avi, mkv, unknown])
    assert [candidate.stream for candidate in ranked] == [unknown, mkv, avi]
    assert [candidate.supported for candidate in ranked] == [None, True, False]


def test_rank_candidates_same_hash_files_form_one_row_on_the_matching_file() -> None:
    ranked: tuple[RankedCandidate, ...] = _rank(
        identity_target(_fixture_graph(_SLIME_S1), _SLIME_S1, _fixture_mapping(_SLIME_S1), 4, now=_NOW),
        [
            stream
            for stream in _fixture_streams("torrentio__kitsu-41024-4.json")
            if stream.info_hash.startswith("21ff7425")
        ],
    )
    assert len(ranked) == 1
    assert (ranked[0].stream.file_index, ranked[0].identity.verdict, ranked[0].ambiguous) == (
        3,
        IdentityVerdict.MATCH,
        False,
    )
    assert len(ranked[0].files) == 2


def test_suggestion_prefers_a_match_to_an_earlier_uncertain_row() -> None:
    match_720: StreamCandidate = _stream("Star Garden - 05 [720p].mkv")
    uncertain_1080: StreamCandidate = _stream("Moon Garden - 05 [1080p].mkv")
    ranked: tuple[RankedCandidate, ...] = _rank(_target(), [match_720, uncertain_1080])
    assert [candidate.stream for candidate in ranked] == [uncertain_1080, match_720]
    assert suggestion(ranked, numbering=True) == (1, False)


def test_suggestion_never_picks_a_release_without_seeders() -> None:
    empty: RankedCandidate = _row("1", quality=36.0, certainty=1.0, seeders=0)
    seeded: RankedCandidate = _row("2", quality=35.0, certainty=1.0, seeders=3)
    assert suggestion((empty, seeded), numbering=True) == (1, False)
    assert suggestion((empty,), numbering=True) == (None, False)


def test_suggestion_marks_uncertain() -> None:
    match: tuple[RankedCandidate, ...] = _rank(_target(), [_stream("Star Garden - 05 [1080p].mkv")])
    uncertain: tuple[RankedCandidate, ...] = _rank(_target(), [_stream("Moon Garden - 05 [1080p].mkv")])
    assert suggestion(match, numbering=True) == (0, False)
    assert suggestion(uncertain, numbering=True) == (0, True)


def test_suggestion_skips_conflict_dub_only_and_unsupported_rows() -> None:
    avi_match: StreamCandidate = _stream("Star Garden - 05 [1080p].avi")
    dubbed: StreamCandidate = _stream("Star Garden - 05 [1080p].mkv", tags=("Dubbed",))
    mismatch: StreamCandidate = _stream("Star Garden - 05 [1080p].rar")
    low: StreamCandidate = _stream("Star Garden - 05 [480p].mkv")
    ranked: tuple[RankedCandidate, ...] = _rank(_target(), [avi_match, dubbed, mismatch, low])
    assert [candidate.stream for candidate in ranked] == [low, avi_match, dubbed, mismatch]
    assert suggestion(ranked, numbering=True) == (0, False)


def test_suggestion_none_when_group_one_empty() -> None:
    dubbed: StreamCandidate = _stream("Star Garden - 05 [1080p].mkv", tags=("Dubbed",))
    mismatch: StreamCandidate = _stream("Star Garden - 05.rar")
    avi: StreamCandidate = _stream("Star Garden - 05 [1080p].avi")
    assert suggestion(_rank(_target(), [dubbed, mismatch, avi]), numbering=True) == (None, False)
    assert suggestion((), numbering=True) == (None, False)


def test_suggestion_without_target_numbering_is_none() -> None:
    ranked: tuple[RankedCandidate, ...] = _rank(_target(), [_stream("Star Garden - 05 [1080p].mkv")])
    assert suggestion(ranked, numbering=False) == (None, False)


def test_visible_hides_720p_and_lower_only_beside_a_usable_high_resolution_match() -> None:
    heights: tuple[str, ...] = ("2160p", "1440p", "720p", "480p")
    lower: list[StreamCandidate] = [_stream(f"Star Garden - 05 [{height}].mkv") for height in heights[1:]]
    unknown: StreamCandidate = _stream("Star Garden - 05.mkv")
    high: StreamCandidate = _stream("Star Garden - 05 [2160p].mkv")
    shown: tuple[RankedCandidate, ...] = visible(_rank(_target(), [*lower, unknown, high]))
    assert [candidate.traits.resolution for candidate in shown] == [2160, 1440, None]
    unsupported: StreamCandidate = _stream("Star Garden - 05 [1080p].avi")
    assert len(visible(_rank(_target(), [*lower, unsupported]))) == len(lower) + 1


def test_visible_keeps_the_suggestion_when_the_only_high_match_cannot_be_suggested() -> None:
    low: StreamCandidate = _stream("Star Garden - 05 [720p].mkv")
    dubbed: StreamCandidate = _stream("Star Garden - 05 [1080p].mkv", tags=("Dubbed",))
    ranked: tuple[RankedCandidate, ...] = _rank(_target(), [dubbed, low])
    assert [(row.traits.resolution, row.traits.dub_only, row.identity.verdict) for row in ranked] == [
        (720, False, IdentityVerdict.MATCH),
        (1080, True, IdentityVerdict.MATCH),
    ]
    assert suggestion(ranked, numbering=True) == (0, False)
    assert visible(ranked) == ranked


def test_visible_never_hides_the_suggestion_beside_a_suggestible_high_match() -> None:
    low: RankedCandidate = _rank(_target(), [_stream("Star Garden - 05 [720p].mkv")])[0]
    high: RankedCandidate = _rank(_target(), [_stream("Star Garden - 05 [1080p].mkv")])[0]
    other: RankedCandidate = _rank(_target(), [_stream("Star Garden - 05 [480p].mkv")])[0]
    rows: tuple[RankedCandidate, ...] = (low, high, other)
    assert visible(rows, 0) == (low, high)
    assert visible(rows) == (high,)


def test_visible_hides_mismatches_uncertain_rows_and_other_seasons_beside_a_match() -> None:
    kept: set[str] = {"Star Garden - 05 [1080p].mkv"}
    others: set[str] = {"Moon Garden - 05 [1080p].mkv", "Star Garden S02E05 [1080p].mkv"}
    hidden: set[str] = {
        "Star Garden S01E06 [1080p].mkv",
        "Star Garden S01E07 The Silent Winter Night [1080p].mkv",
        "Star Garden - 05 Extra [1080p].mkv",
    }
    ranked: tuple[RankedCandidate, ...] = _rank(_target(), [_stream(name) for name in sorted(kept | hidden | others)])
    assert {row.stream.file_name for row in ranked if row.identity.verdict is IdentityVerdict.MISMATCH} == hidden
    index, uncertain = suggestion(ranked, numbering=True)
    assert index is not None
    assert not uncertain
    shown: tuple[RankedCandidate, ...] = visible(ranked, index)
    assert {row.stream.file_name for row in shown} == kept
    assert ranked[index] in shown
    assert next(row for row in ranked if row.stream.file_name == "Star Garden S02E05 [1080p].mkv").conflict


def test_visible_keeps_an_uncertain_suggestion_beside_mismatches() -> None:
    names: list[str] = ["Moon Garden - 05 [1080p].mkv", "Star Garden S01E06 [1080p].mkv"]
    ranked: tuple[RankedCandidate, ...] = _rank(_target(), [_stream(name) for name in names])
    index, uncertain = suggestion(ranked, numbering=True)
    assert index is not None
    assert uncertain
    assert visible(ranked, index) == (ranked[index],)


_SOLO_LEVELING_S2E1_AIRED: Final[datetime] = datetime(2025, 1, 4, 15, tzinfo=UTC)

_SOLO_LEVELING_S2E13_AIRED: Final[datetime] = datetime(2025, 3, 29, 15, tzinfo=UTC)

_SOLO_LEVELING_DATES: Final[SeasonDates] = SeasonDates(
    aired={number: _SOLO_LEVELING_S2E1_AIRED + timedelta(weeks=number - 1) for number in range(1, 14)},
    episodes=13,
    scheduled=True,
)

_SOLO_LEVELING_ECHOES: Final[tuple[tuple[str, datetime, str], ...]] = (
    (
        "[ToonsHub] Solo Leveling S02E13 1080p CR WEB-DL AAC2.0 H.264 "
        "(Ore dake Level Up na Ken, Multi-Audio, Multi-Subs)",
        datetime(2025, 4, 19, 20, 29, tzinfo=UTC),
        _GROUP_NUMBERING.reason,
    ),
    (
        "[PacMan] Solo.Leveling.S02E13.1080p.CR.WEB-DL.AAC2.0.H.264",
        datetime(2026, 9, 1, 4, 42, tzinfo=UTC),
        _GROUP_NUMBERING.reason,
    ),
    (
        "[DKB] Solo Leveling - S02E13 [1080p][HEVC x265 10bit][Dual-Audio][Multi-Subs]",
        datetime(2025, 3, 29, 17, 36, tzinfo=UTC),
        _WEEKLY_ECHO.reason,
    ),
    (
        "[Erai-raws] Ore dake Level Up na Ken Season 2: Arise from the Shadow - 13 [1080p CR WEB-DL AVC AAC][MultiSub]",
        datetime(2025, 3, 29, 16, 33, tzinfo=UTC),
        _WEEKLY_ECHO.reason,
    ),
    (
        "[EMBER] Ore dake Level Up na Ken S02E13 [1080p] [HEVC WEBRip DDP] (Solo Leveling Season 2)",
        datetime(2025, 4, 1, 5, 8, tzinfo=UTC),
        _WEEKLY_ECHO.reason,
    ),
)

_SOLO_LEVELING_ABSOLUTE: Final[tuple[str, ...]] = (
    "[ASW] Solo Leveling - 13 [1080p HEVC x265 10Bit][AAC]",
    "[SubsPlease] Solo Leveling - 13 (1080p) [69C63E88].mkv",
)

_SOLO_LEVELING_FIRST_SEASON: Final[tuple[str, ...]] = (
    "[ASW] Solo Leveling - 01 [1080p HEVC x265 10Bit][AAC]",
    "[SubsPlease] Solo Leveling - 01 (1080p) [547E0168].mkv",
)


def _solo_leveling_local_matches() -> list[StreamCandidate]:
    return [
        _stream(
            "[ToonsHub] Solo Leveling S02E01 1080p CR WEB-DL AAC2.0 H.264 (Multi-Subs).mkv",
            release="[ToonsHub] Solo Leveling S02E01 1080p CR WEB-DL AAC2.0 H.264 (Multi-Subs)",
        ),
        _stream(None, release="[PacMan] Solo.Leveling.S02E01.1080p.CR.WEB-DL.AAC2.0.H.264"),
        _stream(None, release="[DKB] Solo Leveling - S02E01 [1080p][HEVC x265 10bit][Dual-Audio][Multi-Subs]"),
        _stream(
            None,
            release="[Erai-raws] Ore dake Level Up na Ken Season 2: Arise from the Shadow - 01 "
            "[1080p CR WEB-DL AVC AAC][MultiSub][55FBD905]",
        ),
    ]


def _released(name: str, published: datetime | None) -> StreamCandidate:
    return _stream(None, release=name, published=published)


def _dated_rank(
    target: dict[str, object], streams: list[StreamCandidate], dates: SeasonDates | None
) -> dict[StreamCandidate, RankedCandidate]:
    ranked: tuple[RankedCandidate, ...] = rank_candidates(
        target, streams_releases(streams, pack_name=_pack_name), donghua=False, dates=dates
    )
    return {row.stream: row for row in ranked}


def _verdicts(rows: Mapping[StreamCandidate, RankedCandidate], streams: list[StreamCandidate]) -> list[tuple[str, str]]:
    return [(rows[stream].identity.verdict.value, rows[stream].identity.reason) for stream in streams]


def test_rank_candidates_solo_leveling_s2e1_matches_absolute_releases_and_hides_older_and_later_episodes() -> None:
    matches: list[StreamCandidate] = _solo_leveling_local_matches()
    echoes: list[StreamCandidate] = [_released(name, published) for name, published, _ in _SOLO_LEVELING_ECHOES]
    absolute: list[StreamCandidate] = [
        _released(name, _SOLO_LEVELING_S2E1_AIRED + timedelta(hours=3)) for name in _SOLO_LEVELING_ABSOLUTE
    ]
    first: list[StreamCandidate] = [
        _released(name, datetime(2024, 1, 6, 22, 19, tzinfo=UTC)) for name in _SOLO_LEVELING_FIRST_SEASON
    ]
    rows: dict[StreamCandidate, RankedCandidate] = _dated_rank(
        _solo_leveling_s2e1(), [*echoes, *absolute, *first, *matches], _SOLO_LEVELING_DATES
    )
    assert _verdicts(rows, echoes) == [("mismatch", reason) for _, _, reason in _SOLO_LEVELING_ECHOES]
    assert _verdicts(rows, absolute) == [("match", _ABSOLUTE_ONLY.reason)] * len(absolute)
    assert _verdicts(rows, first) == [("mismatch", _PUBLISHED_EARLY.reason)] * len(first)
    assert {rows[stream].identity.verdict for stream in matches} == {IdentityVerdict.MATCH}
    assert [(rows[stream].conflict, rows[stream].confidence) for stream in [*echoes, *first]] == [(True, None)] * 7
    ranked: tuple[RankedCandidate, ...] = list_order(tuple(rows.values()))
    index, uncertain = suggestion(ranked, numbering=True)
    assert index is not None
    assert not uncertain
    assert {row.stream for row in visible(ranked, index)} == {
        stream for stream in [*matches, *absolute] if "HEVC" not in stream.release
    }


def test_rank_candidates_without_dates_leaves_solo_leveling_numbers_to_h1() -> None:
    names: list[str] = [
        *_SOLO_LEVELING_ABSOLUTE,
        *_SOLO_LEVELING_FIRST_SEASON,
        *(name for name, _, _ in _SOLO_LEVELING_ECHOES),
    ]
    undated: list[StreamCandidate] = [_released(name, None) for name in names]
    dated: list[StreamCandidate] = [_released(name, _SOLO_LEVELING_S2E13_AIRED) for name in names]
    matches: list[StreamCandidate] = _solo_leveling_local_matches()
    without_dates: dict[StreamCandidate, RankedCandidate] = _dated_rank(_solo_leveling_s2e1(), [*dated, *matches], None)
    without_published: dict[StreamCandidate, RankedCandidate] = _dated_rank(
        _solo_leveling_s2e1(), [*undated, *matches], replace(_SOLO_LEVELING_DATES, episodes=None)
    )
    assert {without_dates[stream].identity.verdict for stream in dated} == {IdentityVerdict.INSUFFICIENT}
    assert {without_published[stream].identity.verdict for stream in undated} == {IdentityVerdict.INSUFFICIENT}


def test_rank_candidates_uncertain_release_published_more_than_two_days_before_the_target_aired_is_a_mismatch() -> None:
    aired: datetime = datetime(2026, 9, 5, 15, tzinfo=UTC)
    dates: SeasonDates = SeasonDates({5: aired}, None, scheduled=True)
    early_match: StreamCandidate = _stream("Star Garden - 05 [1080p].mkv", published=aired - timedelta(days=30))
    early_uncertain: StreamCandidate = _stream("Moon Garden - 05 [1080p].mkv", published=aired - timedelta(days=3))
    leak: StreamCandidate = _stream("Moon Garden - 05 [720p].mkv", published=aired - timedelta(days=1))
    weekly: StreamCandidate = _stream("Star Garden - 05 [480p].mkv", published=aired + timedelta(hours=2))
    undated: StreamCandidate = _stream("Moon Garden - 05 [576p].mkv")
    rows: dict[StreamCandidate, RankedCandidate] = _dated_rank(
        _target(), [early_match, early_uncertain, leak, weekly, undated], dates
    )
    assert _verdicts(rows, [early_uncertain]) == [("mismatch", _PUBLISHED_EARLY.reason)]
    assert [rows[stream].identity.verdict for stream in (early_match, leak, weekly, undated)] == [
        IdentityVerdict.MATCH,
        IdentityVerdict.INSUFFICIENT,
        IdentityVerdict.MATCH,
        IdentityVerdict.INSUFFICIENT,
    ]
    assert rows[early_match].identity.reason != _PUBLISHED_EARLY.reason


def test_rank_candidates_matching_release_published_over_thirty_days_before_the_target_aired_is_a_mismatch() -> None:
    aired: datetime = datetime(2026, 9, 5, 15, tzinfo=UTC)
    dates: SeasonDates = SeasonDates({5: aired}, None, scheduled=True)
    old: StreamCandidate = _stream("Star Garden - 05 [1080p].mkv", published=aired - timedelta(days=30, hours=1))
    early_access: StreamCandidate = _stream("Star Garden - 05 [720p].mkv", published=aired - timedelta(days=29))
    rows: dict[StreamCandidate, RankedCandidate] = _dated_rank(_target(), [old, early_access], dates)
    assert _verdicts(rows, [old]) == [("mismatch", _PUBLISHED_EARLY.reason)]
    assert rows[early_access].identity.verdict is IdentityVerdict.MATCH


def test_rank_candidates_judges_publication_against_the_air_date_of_the_target_episode_itself() -> None:
    aired: datetime = datetime(2026, 9, 5, 15, tzinfo=UTC)
    dates: SeasonDates = SeasonDates({4: aired - timedelta(weeks=1), 5: aired}, None, scheduled=True)
    stream: StreamCandidate = _stream("Star Garden - 04 [1080p].mkv", published=aired - timedelta(days=5))
    current: RankedCandidate = _dated_rank(_target(), [stream], dates)[stream]
    previous: RankedCandidate = _dated_rank(_target(local_episode=4, episode=4, absolute=4), [stream], dates)[stream]
    assert (current.identity.verdict, current.identity.reason) == (IdentityVerdict.MISMATCH, _PUBLISHED_EARLY.reason)
    assert previous.identity.verdict is IdentityVerdict.MATCH


def test_rank_candidates_bare_absolute_number_matches_only_when_no_local_episode_had_that_number() -> None:
    published: datetime = _SOLO_LEVELING_S2E1_AIRED + timedelta(hours=3)
    name: str = "[SubsPlease] Solo Leveling - 13 (1080p) [69C63E88].mkv"
    target: dict[str, object] = _solo_leveling_s2e1()
    stream: StreamCandidate = _released(name, published)
    undated: StreamCandidate = _released(name, None)
    late: StreamCandidate = _released(name, _SOLO_LEVELING_S2E13_AIRED - timedelta(days=1, hours=12))
    unscheduled: SeasonDates = SeasonDates({1: _SOLO_LEVELING_S2E1_AIRED}, None, scheduled=True)
    cases: list[tuple[StreamCandidate, SeasonDates, IdentityVerdict]] = [
        (stream, _SOLO_LEVELING_DATES, IdentityVerdict.MATCH),
        (late, replace(_SOLO_LEVELING_DATES, episodes=None), IdentityVerdict.INSUFFICIENT),
        (undated, replace(_SOLO_LEVELING_DATES, episodes=12), IdentityVerdict.INSUFFICIENT),
        (undated, replace(_SOLO_LEVELING_DATES, episodes=13), IdentityVerdict.INSUFFICIENT),
        (stream, unscheduled, IdentityVerdict.MATCH),
        (stream, replace(unscheduled, scheduled=False), IdentityVerdict.INSUFFICIENT),
        (_released(name, _SOLO_LEVELING_S2E1_AIRED + timedelta(weeks=11)), unscheduled, IdentityVerdict.INSUFFICIENT),
    ]
    assert [_dated_rank(target, [row], dates)[row].identity.verdict for row, dates, _ in cases] == [
        verdict for _, _, verdict in cases
    ]
    assert _dated_rank(target, [stream], _SOLO_LEVELING_DATES)[stream].identity.reason == _ABSOLUTE_ONLY.reason


def test_rank_candidates_bare_absolute_number_matches_only_when_published_near_the_target_air_date() -> None:
    name: str = "[SubsPlease] Solo Leveling - 13 (1080p) [69C63E88].mkv"
    target: dict[str, object] = _solo_leveling_s2e1()
    dates: SeasonDates = replace(_SOLO_LEVELING_DATES, episodes=12)
    window: list[tuple[timedelta, IdentityVerdict]] = [
        (-timedelta(days=2), IdentityVerdict.MATCH),
        (timedelta(days=14), IdentityVerdict.MATCH),
        (-timedelta(days=2, hours=1), IdentityVerdict.MISMATCH),
        (timedelta(days=14, hours=1), IdentityVerdict.INSUFFICIENT),
        (timedelta(days=365), IdentityVerdict.INSUFFICIENT),
    ]
    rows: list[StreamCandidate] = [_released(name, _SOLO_LEVELING_S2E1_AIRED + offset) for offset, _ in window]
    assert [_dated_rank(target, [row], dates)[row].identity.verdict for row in rows] == [
        verdict for _, verdict in window
    ]
    aired: StreamCandidate = _released(name, _SOLO_LEVELING_S2E1_AIRED + timedelta(hours=3))
    without_target: SeasonDates = replace(dates, aired={13: _SOLO_LEVELING_S2E13_AIRED})
    assert _dated_rank(target, [aired], without_target)[aired].identity.verdict is IdentityVerdict.INSUFFICIENT


def test_rank_candidates_weekly_echo_needs_the_episode_air_window_weeks_after_the_target() -> None:
    name: str = "[DKB] Solo Leveling - S02E13 [1080p][HEVC x265 10bit][Dual-Audio][Multi-Subs]"
    target: dict[str, object] = _solo_leveling_s2e1()
    window: list[tuple[datetime, IdentityVerdict]] = [
        (_SOLO_LEVELING_S2E13_AIRED - timedelta(hours=23), IdentityVerdict.MISMATCH),
        (_SOLO_LEVELING_S2E13_AIRED + timedelta(days=3), IdentityVerdict.MISMATCH),
        (_SOLO_LEVELING_S2E13_AIRED - timedelta(days=1, hours=1), IdentityVerdict.INSUFFICIENT),
        (_SOLO_LEVELING_S2E13_AIRED + timedelta(days=3, hours=1), IdentityVerdict.INSUFFICIENT),
    ]
    rows: list[StreamCandidate] = [_released(name, published) for published, _ in window]
    assert [_dated_rank(target, [row], _SOLO_LEVELING_DATES)[row].identity.verdict for row in rows] == [
        verdict for _, verdict in window
    ]
    soon: SeasonDates = replace(
        _SOLO_LEVELING_DATES, aired={1: _SOLO_LEVELING_S2E1_AIRED, 13: _SOLO_LEVELING_S2E1_AIRED + timedelta(days=13)}
    )
    early: StreamCandidate = _released(name, _SOLO_LEVELING_S2E1_AIRED + timedelta(days=13))
    assert _dated_rank(target, [early], soon)[early].identity.verdict is IdentityVerdict.INSUFFICIENT


def test_rank_candidates_weekly_echo_carrying_the_target_episode_title_stays_uncertain_and_hidden() -> None:
    titled: StreamCandidate = _stream(
        "Solo.Leveling.S02E13.You.Arent.E-Rank.Are.You.1080p.CR.WEB-DL.AAC2.0.H.264-ToonsHub.mkv",
        release="[ToonsHub] Solo Leveling S02E13 1080p CR WEB-DL AAC2.0 H.264 (Ore dake Level Up na Ken, Multi-Subs)",
        published=_SOLO_LEVELING_S2E13_AIRED + timedelta(hours=2),
    )
    rows: dict[StreamCandidate, RankedCandidate] = _dated_rank(
        _solo_leveling_s2e1(), [titled, *_solo_leveling_local_matches()], _SOLO_LEVELING_DATES
    )
    assert rows[titled].identity.verdict is IdentityVerdict.INSUFFICIENT
    assert rows[titled] not in visible(tuple(rows.values()))


def test_rank_candidates_group_echo_needs_sxxeyy_its_group_local_match_and_an_aired_local_episode() -> None:
    late: datetime = datetime(2025, 4, 19, 20, 29, tzinfo=UTC)
    toonshub: str = (
        "[ToonsHub] Solo Leveling S02E13 1080p CR WEB-DL AAC2.0 H.264 (Ore dake Level Up na Ken, Multi-Subs)"
    )
    erai: str = (
        "[Erai-raws] Ore dake Level Up na Ken Season 2: Arise from the Shadow - 13 [1080p CR WEB-DL AVC AAC][MultiSub]"
    )
    matches: list[StreamCandidate] = _solo_leveling_local_matches()
    hidden: StreamCandidate = _released(toonshub, late)
    target_day: StreamCandidate = _released(toonshub, _SOLO_LEVELING_S2E1_AIRED + timedelta(hours=1))
    not_mapped: StreamCandidate = _released(erai, late)
    nth_season: StreamCandidate = _released("[ToonsHub] Solo Leveling 2nd Season - 13 [1080p]", late)
    rows: dict[StreamCandidate, RankedCandidate] = _dated_rank(
        _solo_leveling_s2e1(), [hidden, target_day, not_mapped, nth_season, *matches], _SOLO_LEVELING_DATES
    )
    lone: dict[StreamCandidate, RankedCandidate] = _dated_rank(_solo_leveling_s2e1(), [hidden], _SOLO_LEVELING_DATES)
    unaired: SeasonDates = replace(_SOLO_LEVELING_DATES, aired={1: _SOLO_LEVELING_S2E1_AIRED})
    undated: dict[StreamCandidate, RankedCandidate] = _dated_rank(_solo_leveling_s2e1(), [hidden, *matches], unaired)
    assert _verdicts(rows, [hidden]) == [("mismatch", _GROUP_NUMBERING.reason)]
    assert [rows[stream].identity.verdict for stream in (target_day, not_mapped, nth_season)] == [
        IdentityVerdict.INSUFFICIENT
    ] * 3
    assert lone[hidden].identity.verdict is IdentityVerdict.INSUFFICIENT
    assert undated[hidden].identity.verdict is IdentityVerdict.INSUFFICIENT


def test_rank_candidates_bare_number_beyond_the_target_season_is_a_mismatch() -> None:
    dates: SeasonDates = SeasonDates({}, 12, scheduled=False)
    beyond: StreamCandidate = _stream("[Grp] Star Garden - 13 [1080p].mkv")
    last: StreamCandidate = _stream("[Grp] Star Garden - 12 [1080p].mkv")
    rows: dict[StreamCandidate, RankedCandidate] = _dated_rank(_target(), [beyond, last], dates)
    unknown: dict[StreamCandidate, RankedCandidate] = _dated_rank(_target(), [beyond], replace(dates, episodes=None))
    assert _verdicts(rows, [beyond]) == [("mismatch", _BEYOND_SEASON.reason)]
    assert rows[last].identity.verdict is IdentityVerdict.INSUFFICIENT
    assert unknown[beyond].identity.verdict is IdentityVerdict.INSUFFICIENT


def test_rank_candidates_group_marking_the_season_turns_its_bare_franchise_first_episode_into_another_season() -> None:
    marked: StreamCandidate = _stream(
        None, release="[Erai-raws] Ore dake Level Up na Ken Season 2: Arise from the Shadow - 01 [1080p][MultiSub]"
    )
    bare: StreamCandidate = _stream(
        None, release="[Erai-raws] Ore dake Level Up na Ken - 01 [1080p][Multiple Subtitle]"
    )
    other: StreamCandidate = _stream(None, release="[Other] Ore dake Level Up na Ken - 01 [1080p]")
    rows: dict[StreamCandidate, RankedCandidate] = _dated_rank(_solo_leveling_s2e1(), [marked, bare, other], None)
    assert rows[marked].identity.verdict is IdentityVerdict.MATCH
    assert _verdicts(rows, [bare]) == [("mismatch", _GROUP_SEASON.reason)]
    assert rows[other].identity.verdict is IdentityVerdict.INSUFFICIENT


def test_rank_candidates_row_with_the_checksum_of_one_assessed_verdict_takes_that_verdict() -> None:
    match: StreamCandidate = _stream("Star Garden - 05 [1080p][ABCDEF12].mkv")
    copy: StreamCandidate = _stream("Moon Garden - 05 [1080p][ABCDEF12].mkv")
    mismatch: StreamCandidate = _stream("Star Garden S01E06 [1080p][12345678].mkv")
    split_match: StreamCandidate = _stream("Star Garden - 05 [720p][12345678].mkv")
    split: StreamCandidate = _stream("Moon Garden - 05 [720p][12345678].mkv")
    lone: StreamCandidate = _stream("Moon Garden - 05 [480p][0FEDCBA9].mkv")
    rows: dict[StreamCandidate, RankedCandidate] = _dated_rank(
        _target(), [match, copy, mismatch, split_match, split, lone], None
    )
    assert _verdicts(rows, [copy]) == [("match", _CHECKSUM_REASON)]
    assert not rows[copy].conflict
    assert [rows[stream].identity.verdict for stream in (split, lone)] == [IdentityVerdict.INSUFFICIENT] * 2


def test_offer_rule_match_is_a_list_suggestion_but_automation_treats_it_as_uncertain() -> None:
    absolute: StreamCandidate = _released(
        "[SubsPlease] Solo Leveling - 13 (1080p) [69C63E88].mkv", _SOLO_LEVELING_S2E1_AIRED + timedelta(hours=3)
    )
    ranked: tuple[RankedCandidate, ...] = tuple(
        _dated_rank(_solo_leveling_s2e1(), [absolute], _SOLO_LEVELING_DATES).values()
    )
    assert suggestion(ranked, numbering=True) == (0, False)
    assert visible(ranked, 0) == ranked
    assert ranked[0].identity.verdict is IdentityVerdict.MATCH
    automated: ChoiceCandidate = choice_candidate(ranked[0])
    assert automated.verdict is IdentityVerdict.INSUFFICIENT
    assert choose([automated], excluded=frozenset(), threshold=None, failures=(), tsukihime=False) is None


def test_checksum_rule_match_is_uncertain_for_automation_while_its_h1_source_stays_a_match() -> None:
    match: StreamCandidate = _stream("Star Garden - 05 [1080p][ABCDEF12].mkv")
    copy: StreamCandidate = _stream("Moon Garden - 05 [1080p][ABCDEF12].mkv")
    rows: dict[StreamCandidate, RankedCandidate] = _dated_rank(_target(), [match, copy], None)
    assert [rows[stream].identity.verdict for stream in (match, copy)] == [IdentityVerdict.MATCH] * 2
    assert [choice_candidate(rows[stream]).verdict for stream in (match, copy)] == [
        IdentityVerdict.MATCH,
        IdentityVerdict.INSUFFICIENT,
    ]


def test_season_dates_keep_dated_episodes_the_anilist_count_and_whether_anilist_schedules_the_season() -> None:
    aired: datetime = datetime(2026, 9, 5, 15, tzinfo=UTC)
    listing: EpisodeListing = EpisodeListing(
        1,
        None,
        "TV",
        "RELEASING",
        12,
        (
            ListedEpisode(1, airs_at=aired, airs_at_fallback=True),
            ListedEpisode(2),
            ListedEpisode(3, airs_at=aired + timedelta(weeks=2)),
        ),
        (),
        None,
        None,
        None,
    )
    assert season_dates(listing, None) == SeasonDates({1: aired, 3: aired + timedelta(weeks=2)}, None, scheduled=True)
    fallback: EpisodeListing = replace(listing, episodes=listing.episodes[:2])
    assert season_dates(fallback, 12) == SeasonDates({1: aired}, 12, scheduled=False)


def test_suggestion_slime_s4e23_stream_without_file_is_assessed_on_its_release_name() -> None:
    target: dict[str, object] = identity_target(
        _fixture_graph(_SLIME_S1), _SLIME_S4, _fixture_mapping(_SLIME_S4), 23, now=_NOW
    )
    streams: list[StreamCandidate] = _fixture_streams("torrentio__kitsu-49235-23.json")
    shincaps: StreamCandidate = streams[11]
    transport_stream: StreamCandidate = streams[37]
    assert (shincaps.file_name, shincaps.path) == (None, None)
    ranked: tuple[RankedCandidate, ...] = _rank(target, [transport_stream, shincaps])
    assert ranked[0].stream.info_hash == shincaps.info_hash
    assert (ranked[0].release_name_only, ranked[0].identity.verdict, ranked[0].conflict) == (
        True,
        IdentityVerdict.INSUFFICIENT,
        False,
    )
    assert (ranked[0].supported, ranked[0].traits.resolution) == (None, 1080)
    assert (ranked[1].supported, ranked[1].traits.resolution) == (False, 1080)
    assert suggestion(ranked, numbering=True) == (0, True)


def test_rank_candidates_slime_s1e4_suggests_main_series_and_never_matches_diaries_or_oad() -> None:
    target: dict[str, object] = identity_target(
        _fixture_graph(_SLIME_S1), _SLIME_S1, _fixture_mapping(_SLIME_S1), 4, now=_NOW
    )
    ranked: tuple[RankedCandidate, ...] = _rank(target, _fixture_streams("torrentio__kitsu-41024-4.json"))
    shown: set[str] = {Path(file).name for candidate in ranked for file in candidate.files}
    assert shown >= _SLIME_NEIGHBOR_FILES
    assert not any(candidate.ambiguous for candidate in ranked)
    assert all(
        candidate.identity.verdict is not IdentityVerdict.MATCH
        for candidate in ranked
        if candidate.stream.file_name in _SLIME_NEIGHBOR_FILES
    )
    index: int | None = suggestion(ranked, numbering=True)[0]
    assert index is not None
    suggested: RankedCandidate = ranked[index]
    assert suggested.identity.verdict is IdentityVerdict.MATCH
    assert suggested.stream.file_name not in _SLIME_NEIGHBOR_FILES


def _diaries_own_releases() -> list[StreamCandidate]:
    return [
        _stream(
            "[SubsPlease] Tensei Shitara Slime Datta Ken - Tensura Nikki - 04 (1080p) [ABCD1234].mkv",
            info_hash="a" * 40,
            release="[SubsPlease] Tensei Shitara Slime Datta Ken - Tensura Nikki - 04 (1080p) [ABCD1234]",
        ),
        _stream("The Slime Diaries - 04 [1080p].mkv", info_hash="b" * 40, release="The Slime Diaries - 04 [1080p]"),
    ]


@pytest.mark.parametrize("root_id", [_SLIME_S1, _SLIME_DIARIES])
def test_rank_candidates_diaries_target_rejects_main_series_and_keeps_own_releases(root_id: int) -> None:
    target: dict[str, object] = identity_target(_fixture_graph(root_id), _SLIME_DIARIES, _mapping({}), 4, now=_NOW)
    own: list[StreamCandidate] = _diaries_own_releases()
    ranked: tuple[RankedCandidate, ...] = _rank(target, [*_fixture_streams("torrentio__kitsu-41024-4.json"), *own])
    matches: list[StreamCandidate] = [
        candidate.stream for candidate in ranked if candidate.identity.verdict is IdentityVerdict.MATCH
    ]
    assert sorted(matches, key=lambda stream: stream.info_hash) == own
    main: RankedCandidate = next(
        candidate
        for candidate in ranked
        if any(
            Path(file).name == "[Trix] Tensei Shitara Slime Datta Ken - S01E04 (BD 1080p AV1).mkv"
            for file in candidate.files
        )
    )
    assert main.identity.verdict is not IdentityVerdict.MATCH
    index, uncertain = suggestion(ranked, numbering=True)
    assert index is not None
    assert ranked[index].stream in own
    assert not uncertain


@pytest.mark.parametrize("root_id", [_SLIME_S1, _SLIME_DIARIES])
def test_rank_candidates_diaries_target_never_matches_a_shared_package_by_its_title(root_id: int) -> None:
    target: dict[str, object] = identity_target(_fixture_graph(root_id), _SLIME_DIARIES, _mapping({}), 4, now=_NOW)
    package: list[StreamCandidate] = [
        stream
        for stream in _fixture_streams("torrentio__kitsu-41024-4.json")
        if stream.info_hash.startswith("21ff7425")
    ]
    assert all("Tensura Nikki" in stream.release for stream in package)
    batch: StreamCandidate = _stream(
        "Tensei Shitara Slime Datta Ken - 04.mkv",
        release="Tensei Shitara Slime Datta Ken S01 + The Slime Diaries [Batch]",
        path="Season 1/Tensei Shitara Slime Datta Ken - 04.mkv",
    )
    ranked: tuple[RankedCandidate, ...] = _rank(target, [*package, batch])
    assert [candidate.identity.verdict for candidate in ranked] == [IdentityVerdict.INSUFFICIENT] * 2


@pytest.mark.parametrize("case", _regression_cases(), ids=lambda case: case["cause"])
def test_identity_regression_case_keeps_expected_verdict(case: dict[str, Any]) -> None:
    assert classify(case["target"], case["candidate"]).verdict == case["expected_verdict"]


def test_visible_hides_unseeded_rows_so_a_dead_high_match_never_hides_live_lower_matches() -> None:
    dead: StreamCandidate = _stream("Star Garden - 05 [1080p].mkv", seeders=0)
    live: StreamCandidate = _stream("Star Garden - 05 [720p].mkv", seeders=10)
    other: StreamCandidate = _stream("Star Garden - 05 [720p].mkv", seeders=8, provider="nyaa")
    ranked: tuple[RankedCandidate, ...] = _rank(_target(), [dead, live, other])
    assert {row.stream.info_hash for row in visible(ranked)} == {live.info_hash, other.info_hash}


def test_a_small_unmarked_file_follows_the_full_files_of_its_class_and_never_leads_the_suggestion() -> None:
    full: StreamCandidate = _stream(
        "[ToonsHub] Star Garden - 05 [1080p CR WEB-DL].mkv", size_text="1.4 GiB", seeders=40
    )
    small: StreamCandidate = _stream("[Gremlin] Star Garden - 05 [1080p].mkv", size_text="398 MiB", seeders=90)
    ranked: tuple[RankedCandidate, ...] = _rank(_target(), [small, full])
    assert [(row.stream.info_hash, row.traits.small) for row in ranked] == [
        (full.info_hash, False),
        (small.info_hash, True),
    ]
    assert suggestion(ranked, numbering=True) == (0, False)
    assert [row.stream.info_hash for row in visible(ranked)] == [full.info_hash, small.info_hash]
    assert suggestion(ranked[1:], numbering=True) == (0, False)


def test_only_an_unmarked_file_below_half_the_median_seeded_matching_web_original_is_small() -> None:
    web: list[StreamCandidate] = [
        _stream(f"[G{digit}] Star Garden - 05 [1080p WEB-DL].mkv", size_text="1.4 GiB", seeders=30) for digit in "123"
    ]
    weak: StreamCandidate = _stream("[Weak] Star Garden - 05 [1080p WEB-DL].mkv", size_text="9 GiB", seeders=5)
    remux: StreamCandidate = _stream("[Disc] Star Garden - 05 [1080p BD Remux].mkv", size_text="9 GiB", seeders=50)
    encode: StreamCandidate = _stream("[Enc] Star Garden - 05 [1080p HEVC].mkv", size_text="300 MiB", seeders=50)
    small_web: StreamCandidate = _stream("[Web] Star Garden - 05 [1080p WEB-DL].mkv", size_text="500 MiB", seeders=50)
    unmarked: StreamCandidate = _stream("[Raw] Star Garden - 05 [1080p].mkv", size_text="700 MiB", seeders=50)
    tiny: StreamCandidate = _stream("[Tiny] Star Garden - 05 [1080p].mkv", size_text="400 MiB", seeders=50)
    ranked: tuple[RankedCandidate, ...] = _rank(_target(), [*web, weak, remux, encode, small_web, unmarked, tiny])
    assert {row.stream.info_hash for row in ranked if row.traits.small} == {tiny.info_hash}


def test_a_season_batch_sets_no_size_reference_for_single_episodes() -> None:
    single: StreamCandidate = _stream("Star Garden - 05 [1080p].mkv", size_text="1.4 GiB", seeders=10)
    batch: StreamCandidate = _stream(None, release="Star Garden - 01-12 [1080p]", size_text="40 GiB", seeders=10)
    ranked: tuple[RankedCandidate, ...] = _rank(_target(), [single, batch])
    assert not any(row.traits.small for row in ranked)


@pytest.mark.parametrize(
    "name",
    [
        "[Erai-raws] Moon Garden S4 - 21 [1080p].mkv",
        "[SubsPlease] Moon Garden - 21 (1080p) [ABCDEF12].mkv",
        "Moon.Garden.S04E21.1080p.WEB-DL.H.264-Group.mkv",
        "[Erai-raws] Star Garden S4 - 21 [1080p].mkv",
        "[Erai-raws] Star Garden - 57 (S04E21) [1080p].mkv",
        "[Erai-raws] Star Garden - 23 (S02E09) [1080p].mkv",
        "[Group] Star Garden 21 (Hoshi no Niwa) [1080p].mkv",
    ],
)
def test_suggestion_never_picks_an_uncertain_release_printing_another_episode(name: str) -> None:
    target: dict[str, object] = _target(season=4, episode=9, local_episode=9, absolute=45)
    ranked: tuple[RankedCandidate, ...] = _rank(target, [_stream(name, release=name, seeders=50)])
    assert ranked[0].identity.verdict is not IdentityVerdict.MATCH
    assert suggestion(ranked, numbering=True) == (None, False)


@pytest.mark.parametrize(
    ("file_name", "release"),
    [
        ("[Group] Moon Garden S4 - 09 [1080p].mkv", ""),
        ("[Group] Moon Garden - 45 [1080p].mkv", ""),
        ("[Group] Moon Garden [1080p].mkv", ""),
        (None, "[Group] Moon Garden S4 (01-24) [1080p] [Batch]"),
        (None, "[Group] Moon Garden S4 01-24 [1080p]"),
        (None, "[Group] Star Garden S4 (01-24) [1080p] [Batch]"),
        (None, "[Group] Star Garden S4 01-24 [1080p]"),
    ],
)
def test_suggestion_keeps_an_uncertain_release_without_a_contradicting_number(
    file_name: str | None, release: str
) -> None:
    target: dict[str, object] = _target(season=4, episode=9, local_episode=9, absolute=45)
    ranked: tuple[RankedCandidate, ...] = _rank(target, [_stream(file_name, release=release, seeders=50)])
    assert suggestion(ranked, numbering=True) == (0, True)


@pytest.mark.parametrize("file_name", ["21.mkv", "21 [1080p].mkv", "[Group] Hoshi no Niwa S4 - 21 [1080p].mkv"])
def test_suggestion_never_picks_a_pack_file_printing_another_episode(file_name: str) -> None:
    release: str = "[Group] Moon Garden S4 (01-24) [1080p] [Batch]"
    pack: StreamCandidate = _stream(file_name, release=release, path=f"Moon Garden/{file_name}", seeders=50)
    ranked: tuple[RankedCandidate, ...] = _rank(_target(season=4, episode=9, local_episode=9, absolute=45), [pack])
    assert suggestion(ranked, numbering=True) == (None, False)


@pytest.mark.parametrize("title", ["86 Hoshi no Niwa", "3-gatsu no Niwa", "100-man no Niwa", "21 Hoshi no Niwa"])
def test_suggestion_reads_the_episode_number_and_never_a_number_of_the_title(title: str) -> None:
    for number, expected in ((5, True), (21, False)):
        name: str = f"[Group] {title} - {number:02d} [1080p].mkv"
        ranked: tuple[RankedCandidate, ...] = _rank(_target(), [_stream(name, release=name, seeders=50)])
        assert (suggestion(ranked, numbering=True)[0] is not None) is expected, name


def test_suggestion_keeps_an_uncertain_film_and_special_with_a_number_in_its_title() -> None:
    names: list[str] = ["[Group] Moon Garden - 2 [1080p].mkv"]
    for changes in ({"type": "MOVIE", "season": None, "episode": None}, {"type": "SPECIAL", "season": 0}):
        ranked: tuple[RankedCandidate, ...] = _rank(_target(**changes), [_stream(name) for name in names])
        assert suggestion(ranked, numbering=True) == (0, True)


def test_suggestion_with_match_only_and_no_usable_match_is_none() -> None:
    uncertain: tuple[RankedCandidate, ...] = _rank(_target(), [_stream("Moon Garden - 05 [1080p].mkv")])
    assert suggestion(uncertain, numbering=True, match_only=True) == (None, False)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1.4 GiB", 1_503_238_553),
        ("1.4 GB", 1_400_000_000),
        ("927.39 MB", 927_390_000),
        ("250,5 MiB", 262_668_288),
        ("rozmiar nieznany", None),
    ],
)
def test_size_bytes_reads_binary_and_decimal_units(text: str, expected: int | None) -> None:
    assert size_bytes(text) == expected


def _listed(name: str, size: str, seeders: int | None, *, english: bool = True) -> StreamCandidate:
    return _stream(
        None,
        release=name,
        size_text=size,
        seeders=seeders,
        source="tsukihime",
        subtitle_languages=("en",) if english else (),
        audio_languages=("ja",),
    )


def _automatic(ranked: tuple[RankedCandidate, ...]) -> ChoiceCandidate | None:
    return choose(
        tuple(choice_candidate(row) for row in ranked),
        excluded=frozenset(),
        threshold=None,
        failures=(),
        tsukihime=False,
    )


def test_a_transcode_is_hidden_and_never_suggested_beside_a_seeded_original_of_its_resolution() -> None:
    original: StreamCandidate = _listed("[A] Star Garden - 05 (1080p)", "1.4 GiB", 20)
    transcode: StreamCandidate = _listed("[B] Star Garden - 05 [1080p HEVC x265]", "400 MiB", 900)
    lower: StreamCandidate = _listed("[C] Star Garden - 05 (720p)", "700 MiB", 900)
    ranked: tuple[RankedCandidate, ...] = _rank(_target(), [transcode, original])
    assert [row.stream.release for row in ranked] == [original.release, transcode.release]
    assert [row.stream.release for row in visible(ranked)] == [original.release]
    assert suggestion(ranked, numbering=True) == (0, False)
    beside_lower: tuple[RankedCandidate, ...] = _rank(_target(), [lower, transcode])
    assert [row.stream.release for row in visible(beside_lower)] == [transcode.release]
    assert suggestion(beside_lower, numbering=True) == (0, False)


def test_a_polish_transcode_is_hidden_beside_an_original_without_polish_that_is_suggested_and_chosen() -> None:
    original: StreamCandidate = _listed("[A] Star Garden - 05 (1080p)", "1.4 GiB", 900)
    polish: StreamCandidate = replace(
        _listed("[B] Star Garden - 05 [1080p HEVC x265]", "400 MiB", 900), subtitle_languages=("pl",)
    )
    ranked: tuple[RankedCandidate, ...] = _rank(_target(), [polish, original])
    assert [row.stream.release for row in ranked] == [original.release, polish.release]
    assert [row.stream.release for row in visible(ranked)] == [original.release]
    assert suggestion(ranked, numbering=True) == (0, False)
    assert _automatic(ranked) == choice_candidate(ranked[0])


def test_a_weakly_seeded_original_leads_the_list_suggestion_and_automation_over_a_seeded_transcode() -> None:
    original: StreamCandidate = _listed("[SubsPlease] Star Garden - 05 (1080p)", "1.5 GiB", 9)
    transcode: StreamCandidate = _listed("[ASW] Star Garden - 05 [1080p HEVC x265 10Bit][AAC]", "150 MiB", 290)
    ranked: tuple[RankedCandidate, ...] = _rank(_target(), [transcode, original])
    assert [row.stream.release for row in ranked] == [original.release, transcode.release]
    assert [row.stream.release for row in visible(ranked)] == [original.release]
    assert suggestion(ranked, numbering=True) == (0, False)
    assert _automatic(ranked) == choice_candidate(ranked[0])


@pytest.mark.parametrize("seeders", [1, 19, None], ids=["one", "weak", "unknown"])
def test_an_original_with_any_seeds_hides_a_transcode_of_its_resolution(seeders: int | None) -> None:
    original: StreamCandidate = _listed("[A] Star Garden - 05 (1080p)", "1.4 GiB", seeders)
    transcode: StreamCandidate = _listed("[B] Star Garden - 05 [1080p HEVC x265]", "400 MiB", 900)
    ranked: tuple[RankedCandidate, ...] = _rank(_target(), [transcode, original])
    assert [row.stream.release for row in visible(ranked)] == [original.release]
    index, uncertain = suggestion(ranked, numbering=True)
    assert index is not None
    assert (ranked[index].stream.release, uncertain) == (original.release, False)


def test_a_seeded_original_leads_a_weakly_seeded_polish_original_on_the_list_and_in_automation() -> None:
    frixy: StreamCandidate = replace(
        _listed("[FrixySubs] Star Garden - 05 [1080p]", "1.4 GiB", 2), subtitle_languages=("pl",)
    )
    english: StreamCandidate = _listed("[SubsPlease] Star Garden - 05 (1080p)", "1.4 GiB", 128)
    ranked: tuple[RankedCandidate, ...] = _rank(_target(), [frixy, english])
    assert [row.stream.release for row in ranked] == [english.release, frixy.release]
    assert [row.stream.release for row in visible(ranked)] == [english.release, frixy.release]
    assert suggestion(ranked, numbering=True) == (0, False)
    assert _automatic(ranked) == choice_candidate(ranked[0])


def test_a_transcode_is_shown_and_suggested_when_no_original_with_seeds_can_be_suggested() -> None:
    dead: StreamCandidate = _listed("[A] Star Garden - 05 (1080p)", "1.4 GiB", 0)
    dubbed: StreamCandidate = replace(
        _listed("[D] Star Garden - 05 (1080p) [English Dub]", "1.4 GiB", 900), audio_languages=("en",)
    )
    transcode: StreamCandidate = _listed("[B] Star Garden - 05 [1080p WEBRip]", "400 MiB", 20)
    ranked: tuple[RankedCandidate, ...] = _rank(_target(), [dead, dubbed, transcode])
    assert [row.stream.release for row in ranked] == [dead.release, transcode.release, dubbed.release]
    assert [row.stream.release for row in visible(ranked)] == [transcode.release, dubbed.release]
    assert suggestion(ranked, numbering=True) == (1, False)
    assert _automatic(ranked) == choice_candidate(ranked[1])


def test_an_uncertain_original_never_hides_a_transcode_beside_a_live_match() -> None:
    transcode: StreamCandidate = _listed("[B] Star Garden - 05 [1080p HEVC x265]", "400 MiB", 900)
    uncertain: StreamCandidate = _listed("[M] Moon Garden - 05 (1080p WEB-DL)", "1.4 GiB", 900)
    ranked: tuple[RankedCandidate, ...] = _rank(_target(), [uncertain, transcode])
    assert [(row.stream.release, row.identity.verdict) for row in ranked] == [
        (uncertain.release, IdentityVerdict.INSUFFICIENT),
        (transcode.release, IdentityVerdict.MATCH),
    ]
    assert [row.stream.release for row in visible(ranked)] == [transcode.release]
    assert suggestion(ranked, numbering=True) == (1, False)


def test_a_transcode_below_1080_lines_is_never_shown_suggested_or_admitted() -> None:
    low: StreamCandidate = _listed("[B] Star Garden - 05 [720p HEVC]", "200 MiB", 900)
    ranked: tuple[RankedCandidate, ...] = _rank(_target(), [low])
    assert visible(ranked, 0) == ()
    assert suggestion(ranked, numbering=True) == (None, False)
    assert _automatic(ranked) is None
    original: StreamCandidate = _listed("[A] Star Garden - 05 (480p)", "300 MiB", 2)
    with_original: tuple[RankedCandidate, ...] = _rank(_target(), [low, original])
    assert [row.stream.release for row in visible(with_original)] == [original.release]
    assert suggestion(with_original, numbering=True) == (1, False)


def test_bitrate_groups_within_five_percent_tie_and_leave_the_order_to_the_group() -> None:
    erai: StreamCandidate = _listed("[Erai-raws] Star Garden - 05 [1080p WEB-DL]", "615.1 MB", 900)
    toons: StreamCandidate = _listed("[ToonsHub] Star Garden S01E05 1080p WEB-DL", "590.1 MB", 30)
    smaller: StreamCandidate = _listed("[SubsPlease] Star Garden - 05 (1080p)", "560 MB", 30)
    unknown: StreamCandidate = _listed("[VARYG] Star Garden S01E05 1080p WEB-DL", "rozmiar nieznany", 30)
    ranked: tuple[RankedCandidate, ...] = _rank(_target(), [unknown, smaller, erai, toons])
    assert [row.stream.release for row in ranked] == [toons.release, erai.release, smaller.release, unknown.release]
    assert [row.traits.size_rank for row in ranked] == [0, 0, 1, None]


def test_a_bitrate_group_keeps_a_file_of_exactly_95_percent_of_its_largest_and_drops_a_smaller_one() -> None:
    largest: StreamCandidate = _listed("[A] Star Garden - 05 (1080p)", "1000 MB", 30)
    edge: StreamCandidate = _listed("[B] Star Garden - 05 (1080p)", "950 MB", 30)
    below: StreamCandidate = _listed("[C] Star Garden - 05 (1080p)", "949 MB", 30)
    ranked: tuple[RankedCandidate, ...] = _rank(_target(), [below, edge, largest])
    assert {row.stream.release: row.traits.size_rank for row in ranked} == {
        largest.release: 0,
        edge.release: 0,
        below.release: 1,
    }


def test_a_hidden_transcode_never_moves_the_bitrate_groups_of_the_shown_rows() -> None:
    erai: StreamCandidate = _listed("[Erai-raws] Star Garden - 05 [1080p][Multiple Subtitle]", "1461 MB", 900)
    subsplease: StreamCandidate = _listed("[SubsPlease] Star Garden - 05 (1080p)", "1460 MB", 900)
    transcode: StreamCandidate = _listed("[ASW] Star Garden - 05 [1080p HEVC x265]", "1537.5 MB", 900)
    ranked: tuple[RankedCandidate, ...] = _rank(_target(), [erai, transcode, subsplease])
    assert [(row.stream.release, row.traits.size_rank) for row in visible(ranked)] == [
        (subsplease.release, 0),
        (erai.release, 0),
    ]
    assert _automatic(ranked) == choice_candidate(ranked[0])


def _bluray_offer() -> EpisodeOffer:
    streams: list[StreamCandidate] = [
        replace(_listed("[SubsPlease] Star Garden - 05 (1080p)", "1.4 GiB", 50), subtitle_languages=("pl",)),
        _listed("Star Garden S01E05 1080p BluRay REMUX AVC FLAC-Disc", "7 GiB", 40),
        _listed("Star Garden S01E05 1080p BluRay REMUX AVC FLAC-Weak", "7 GiB", 5),
        _listed("Star Garden S01E05 2160p BluRay REMUX HEVC-Uhd", "20 GiB", 60),
        _listed("[Enc] Star Garden - 05 [BDRip 1080p x265 10bit]", "500 MiB", 300),
    ]
    ranked: tuple[RankedCandidate, ...] = _rank(_target(), streams)
    index: int | None = suggestion(ranked, numbering=True)[0]
    return EpisodeOffer(EpisodeKey(1, 5), ranked, index, datetime(2026, 1, 1, tzinfo=UTC), {})


def test_an_offer_ranked_without_the_bluray_preference_stays_exactly_as_it_was() -> None:
    offer: EpisodeOffer = _bluray_offer()
    assert rank_offer(offer, bluray=False) == offer
    assert rank_offer(rank_offer(offer, bluray=True), bluray=False) == offer
    assert offer.suggestion is not None
    assert offer.candidates[offer.suggestion].stream.release == "[SubsPlease] Star Garden - 05 (1080p)"


def test_the_bluray_preference_suggests_a_seeded_remux_but_keeps_resolution_and_the_seed_gate_first() -> None:
    offer: EpisodeOffer = rank_offer(_bluray_offer(), bluray=True)
    assert offer.suggestion is not None
    suggested: RankedCandidate = offer.candidates[offer.suggestion]
    assert suggested.stream.release == "Star Garden S01E05 1080p BluRay REMUX AVC FLAC-Disc"
    assert suggested.quality == 40.0
    assert [row.stream.release for row in visible(offer.candidates, offer.suggestion)] == [
        "Star Garden S01E05 1080p BluRay REMUX AVC FLAC-Disc",
        "[SubsPlease] Star Garden - 05 (1080p)",
        "Star Garden S01E05 1080p BluRay REMUX AVC FLAC-Weak",
        "Star Garden S01E05 2160p BluRay REMUX HEVC-Uhd",
    ]


def test_the_bluray_preference_puts_the_higher_bitrate_disc_first_even_against_higher_quality() -> None:
    small: StreamCandidate = _listed("[Salieri] Star Garden - 05 (BD 1080p)", "1.5 GiB", 60)
    large: StreamCandidate = _listed("Star Garden S01E05 1080p BluRay REMUX AVC FLAC-Disc", "7 GiB", 25, english=False)
    ranked: tuple[RankedCandidate, ...] = _rank(_target(), [small, large])
    offer: EpisodeOffer = EpisodeOffer(EpisodeKey(1, 5), ranked, 0, datetime(2026, 1, 1, tzinfo=UTC), {})
    assert ranked[0].stream.release == small.release
    assert [row.stream.release for row in rank_offer(offer, bluray=True).candidates] == [large.release, small.release]


def _bluray_order(name: str, audio: tuple[str, ...]) -> list[str]:
    clean: StreamCandidate = _listed("Star Garden S01E05 1080p BluRay REMUX AVC FLAC-Disc", "7 GiB", 40)
    other: StreamCandidate = replace(_listed(name, "9 GiB", 40), audio_languages=audio)
    ranked: tuple[RankedCandidate, ...] = _rank(_target(), [other, clean])
    offer: EpisodeOffer = EpisodeOffer(EpisodeKey(1, 5), ranked, 0, datetime(2026, 1, 1, tzinfo=UTC), {})
    return [row.stream.release for row in rank_offer(offer, bluray=True).candidates]


@pytest.mark.parametrize(
    ("name", "audio"),
    [
        ("Star Garden - 05 (English Dubbed Dual Audio) [BD Remux 1080p]", ()),
        ("Star Garden - 05 [BD Remux 1080p] [Dub - Japanese, English]", ("ja", "en")),
    ],
    ids=["dual-audio", "japanese-listed"],
)
def test_the_bluray_preference_keeps_a_dubbed_disc_with_original_audio_first_by_bitrate(
    name: str, audio: tuple[str, ...]
) -> None:
    assert _bluray_order(name, audio)[0] == name


@pytest.mark.parametrize(
    "later",
    [
        "[Timecraft] Star Garden - 05 [BDRemux 1080p] [RUS Voiceover]",
        "Star Garden - 05 [2018, BDRemux 1080p] MVO + Original",
        "Star.Garden.S01E05.ENG-DUB.1080p.BluRay.Remux",
    ],
    ids=["voice-over", "mvo", "dub"],
)
def test_the_bluray_preference_puts_a_dubbed_or_packed_disc_after_a_clean_one_of_lower_bitrate(later: str) -> None:
    assert _bluray_order(later, ())[-1] == later
    clean: StreamCandidate = _listed("Star Garden S01E05 1080p BluRay REMUX AVC FLAC-Disc", "7 GiB", 40)
    pack: StreamCandidate = _stream(
        "Star Garden - 05 [BD Remux 1080p].mkv", release="[Box] Star Garden (01-12) [BD Remux 1080p]", seeders=40
    )
    dubbed: StreamCandidate = replace(_listed(later, "9 GiB", 40), audio_languages=())
    ranked: tuple[RankedCandidate, ...] = _rank(_target(), [replace(pack, size_text="12 GiB"), dubbed, clean])
    offer: EpisodeOffer = EpisodeOffer(EpisodeKey(1, 5), ranked, 0, datetime(2026, 1, 1, tzinfo=UTC), {})
    preferred: EpisodeOffer = rank_offer(offer, bluray=True)
    assert [row.stream.release for row in preferred.candidates] == [clean.release, pack.release, dubbed.release]
    assert preferred.suggestion == 0
    assert rank_offer(preferred, bluray=False) == rank_offer(offer, bluray=False)


@pytest.mark.parametrize(
    ("name", "seeders", "verdict", "conflict"),
    [
        ("[X] Star Garden S01E06 (1080p WEB-DL)", 900, IdentityVerdict.MISMATCH, True),
        ("[C] Star Garden S02E05 (1080p WEB-DL)", 900, IdentityVerdict.INSUFFICIENT, True),
        ("[M] Moon Garden - 05 (1080p WEB-DL)", 900, IdentityVerdict.INSUFFICIENT, False),
        ("[W] Star Garden - 05 (1080p WEB-DL)", 19, IdentityVerdict.MATCH, False),
    ],
    ids=["mismatch", "conflict", "uncertain", "weak"],
)
def test_the_small_median_skips_a_web_file_that_is_not_a_seeded_match(
    name: str, seeders: int, verdict: IdentityVerdict, conflict: bool
) -> None:
    originals: list[StreamCandidate] = [
        _listed(f"[N{digit}] Star Garden - 05 (1080p WEB-DL)", "1.4 GiB", 30) for digit in "12"
    ]
    tiny: StreamCandidate = _listed("[T] Star Garden - 05 (1080p)", "600 MiB", 30)
    ranked: tuple[RankedCandidate, ...] = _rank(_target(), [*originals, _listed(name, "300 MiB", seeders), tiny])
    assert {row.stream.release: (row.identity.verdict, row.conflict) for row in ranked}[name] == (verdict, conflict)
    assert [row.stream.release for row in ranked if row.traits.small] == [tiny.release]


_DARK_SUMMONER_E05: Final[tuple[tuple[str, str, int, bool], ...]] = (
    ("[Erai-raws] Star Garden - 05 [1080p HIDIVE WEB-DL AVC AAC][MultiSub][5D2C1B0A]", "492.2 MB", 361, True),
    ("[SubsPlus+] Star Garden - S01E05 (AMZN WEB-DL 1080p AVC EAC3)", "590.1 MB", 182, True),
    ("Star.Garden.S01E05.1080p.AMZN.WEB-DL.DDP2.0.H.264-VARYG", "590.1 MB", 20, True),
    ("[SubsPlease] Star Garden - 05 (1080p) [9F3A2B1C]", "492.1 MB", 1021, True),
    ("Star Garden S01E05 1080p AMZN WEB-DL DDP2.0 H 264-WF", "615.1 MB", 40, False),
    ("[ASW] Star Garden - 05 [1080p HEVC x265 10Bit][AAC]", "178.4 MB", 177, True),
    ("[Ironclad] Star Garden - 05 [1080p AV1]", "180.2 MB", 56, True),
    ("[DKB] Star Garden - S01E05 [1080p][HEVC x265 10bit][Multi-Subs]", "172.8 MB", 31, True),
    ("[Onalrie] Star Garden - S01E05 [1080p WEBRip AV1]", "113.5 MB", 20, True),
)


def test_dark_summoner_e05_suggests_and_admits_the_subsplus_amazon_file() -> None:
    streams: list[StreamCandidate] = [
        _listed(name, size, seeders, english=english) for name, size, seeders, english in _DARK_SUMMONER_E05
    ]
    ranked: tuple[RankedCandidate, ...] = _rank(_target(), streams)
    assert {row.identity.verdict for row in ranked} == {IdentityVerdict.MATCH}
    index, uncertain = suggestion(ranked, numbering=True)
    assert index is not None
    assert not uncertain
    assert ranked[index].stream.release == streams[1].release
    assert [row.stream.release for row in visible(ranked, index)] == [
        streams[1].release,
        streams[3].release,
        streams[0].release,
        streams[2].release,
        streams[4].release,
    ]
    assert _automatic(ranked) == choice_candidate(ranked[index])


_TOARU_E03: Final[tuple[tuple[str, str, int], ...]] = (
    ("[Erai-raws] Star Garden - 05 [1080p CR WEBRip HEVC AAC][MultiSub][A03B54D3]", "748 MB", 203),
    ("[Erai-raws] Star Garden - 05 [1080p CR WEB-DL AVC AAC][MultiSub][C4B83B60]", "1457 MB", 192),
    ("[ToonsHub] Star Garden S01E05 1080p CR WEB-DL AAC2.0 H.264 (Multi-Subs)", "1458 MB", 45),
    ("[VARYG] Star Garden S01E05 1080p CR WEB-DL AAC2.0 H.264 (Multi-Subs)", "1460 MB", 34),
    ("[SubsPlease] Star Garden - 05 (1080p) [60F29250]", "1448 MB", 335),
    ("[ASW] Star Garden - 05 [1080p HEVC x265 10Bit][AAC]", "393 MB", 199),
    ("[Gremlin] Star Garden - 05 [1080p]", "398 MB", 35),
)


def test_toaru_anbu_no_item_e03_suggests_a_web_dl_original_of_the_first_group_not_the_crunchyroll_webrip() -> None:
    streams: list[StreamCandidate] = [_listed(name, size, seeders) for name, size, seeders in _TOARU_E03]
    ranked: tuple[RankedCandidate, ...] = _rank(_target(), streams)
    index, _uncertain = suggestion(ranked, numbering=True)
    assert index is not None
    assert ranked[index].stream.release == streams[2].release
    assert [row.stream.release for row in visible(ranked, index)] == [
        streams[2].release,
        streams[3].release,
        streams[4].release,
        streams[1].release,
        streams[6].release,
    ]
    assert [row.traits.small for row in visible(ranked, index)] == [False, False, False, False, True]
    assert _automatic(ranked) == choice_candidate(ranked[index])


def test_horimiya_e05_suggests_the_weakly_seeded_original_and_hides_a_better_seeded_webrip() -> None:
    gsk: StreamCandidate = _listed("[GSK_kun] Star Garden - 05 [WEBRip 1080p x264 10-bit AAC]", "755 MB", 6)
    subsplease: StreamCandidate = _listed("[SubsPlease] Star Garden - 05 (1080p) [CE289A36]", "1379 MB", 4)
    erai: StreamCandidate = _listed("[Erai-raws] Star Garden - 05 [1080p][Multiple Subtitle]", "1380 MB", 3)
    ranked: tuple[RankedCandidate, ...] = _rank(_target(), [gsk, erai, subsplease])
    assert [row.stream.release for row in ranked] == [subsplease.release, erai.release, gsk.release]
    assert suggestion(ranked, numbering=True) == (0, False)
    assert [row.stream.release for row in visible(ranked)] == [subsplease.release, erai.release]
    assert _automatic(ranked) == choice_candidate(ranked[0])
