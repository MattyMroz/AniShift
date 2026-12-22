from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from datetime import date
from itertools import batched
from pathlib import Path
from typing import Any, Final

import httpx

from anishift.services.catalog import SeasonAiring

DISABLED: Final[dict[str, object]] = {
    "data": None,
    "errors": [
        {
            "message": "The AniList API has been temporarily disabled due to severe stability issues",
            "status": 403,
        }
    ],
}

_RECORDINGS: Final[Path] = Path(__file__).resolve().parent / "fixtures/search"


class FakeAniList:
    def __init__(self, nodes: Mapping[int, Mapping[str, Any]], schedules: Iterable[SeasonAiring] = ()) -> None:
        self.nodes: dict[int, Mapping[str, Any]] = dict(nodes)
        self.schedules: dict[int, SeasonAiring] = {item.anilist_id: item for item in schedules}
        self.found: list[int] = []
        self.withheld: set[int] = set()
        self.failure: int | type[httpx.TransportError] | None = None
        self.asked: list[dict[str, Any]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        variables: dict[str, Any] = json.loads(request.content)["variables"]
        self.asked.append(variables)
        if isinstance(self.failure, type):
            raise self.failure("down", request=request)
        if self.failure is not None:
            return httpx.Response(self.failure, json=DISABLED)
        if "ids" in variables:
            known: list[int] = [item for item in variables["ids"] if item in self.nodes and item not in self.withheld]
            return _data({"Page": {"media": [self.media(item) for item in known]}})
        if "search" in variables:
            return _data({"Page": {"media": [self.media(item) for item in self.found]}})
        if "page" in variables:
            return self._schedule(variables["id"], variables["page"])
        if variables["id"] not in self.nodes:
            return _not_found()
        return _data({"Media": self.media(variables["id"])})

    def media(self, identifier: int) -> dict[str, Any]:
        node: Mapping[str, Any] = self.nodes[identifier]
        edges: list[Any] = node.get("relations", {"edges": []})["edges"]
        return {**node, "relations": {"edges": [{**edge, "node": self._child(edge["node"])} for edge in edges]}}

    def _child(self, child: Mapping[str, Any]) -> Mapping[str, Any]:
        if "title" in child or child["id"] not in self.nodes:
            return child
        return {key: value for key, value in self.nodes[child["id"]].items() if key != "relations"}

    def _schedule(self, identifier: int, page: int) -> httpx.Response:
        schedule: SeasonAiring | None = self.schedules.get(identifier)
        if schedule is None:
            return _not_found()
        pages: list[Any] = list(batched(schedule.episodes, 25, strict=False)) or [()]
        start: date | None = schedule.start_date
        return _data(
            {
                "Media": {
                    "id": identifier,
                    "status": schedule.status.value,
                    "episodes": schedule.episode_count,
                    "startDate": None
                    if start is None
                    else {"year": start.year, "month": start.month, "day": start.day},
                    "airingSchedule": {
                        "pageInfo": {"currentPage": page, "hasNextPage": page < len(pages)},
                        "nodes": [
                            {
                                "episode": item.episode,
                                "airingAt": None if item.airing_at is None else int(item.airing_at.timestamp()),
                            }
                            for item in pages[page - 1]
                        ],
                    },
                }
            }
        )


def recorded_nodes(*roots: int) -> dict[int, Mapping[str, Any]]:
    answers: list[Mapping[str, Any]] = [
        media
        for root in roots
        for request in json.loads((_RECORDINGS / f"anilist__franchise__{root}.json").read_bytes())["requests"]
        for media in request["body"]["data"]["Page"]["media"]
    ]
    nodes: dict[int, Mapping[str, Any]] = {}
    for media in answers:
        _nested(media, nodes)
    return {**nodes, **{media["id"]: media for media in answers}}


def _nested(node: Mapping[str, Any], nodes: dict[int, Mapping[str, Any]]) -> None:
    if node["type"] != "ANIME":
        return
    if "relations" in node or node["id"] not in nodes:
        nodes[node["id"]] = node
    for edge in node.get("relations", {"edges": []})["edges"]:
        _nested(edge["node"], nodes)


def _not_found() -> httpx.Response:
    return httpx.Response(404, json={"errors": [{"message": "Not Found.", "status": 404}], "data": {"Media": None}})


def _data(data: object) -> httpx.Response:
    return httpx.Response(200, json={"data": data})
