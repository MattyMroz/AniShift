from __future__ import annotations

import threading
import time

import httpx
import pytest
from conftest import HANG_GUARD_S

from anishift.errors import ErrorCode
from anishift.services.catalog.arm import ArmCatalog, ArmIds
from anishift.services.catalog.errors import TitleCatalogError
from anishift.services.http_requests import USER_AGENT, RequestControl

pytestmark = pytest.mark.unit


def test_ids_reads_anidb_and_tvdb_season() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://arm.haglund.dev/api/v2/ids?source=anilist&id=210031"
        assert request.headers["User-Agent"] == USER_AGENT
        return httpx.Response(
            200,
            json={"anidb": 19983, "anilist": 210031, "kitsu": 50634, "thetvdb": 457078, "thetvdb-season": 2},
        )

    with httpx.Client(transport=httpx.MockTransport(respond)) as http:
        assert ArmCatalog(http).ids(210031) == ArmIds(19983, 2)


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(404),
        httpx.Response(200, text="null"),
        httpx.Response(200, json={"anidb": None, "thetvdb": None, "thetvdb-season": None}),
    ],
)
def test_ids_unknown_entry_has_no_ids(response: httpx.Response) -> None:
    with httpx.Client(transport=httpx.MockTransport(lambda _: response)) as http:
        assert ArmCatalog(http).ids(1) == ArmIds(None, None)


def test_pairs_are_read_in_both_directions() -> None:
    asked: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.query.decode())
        wanted: str = request.url.params["include"]
        return httpx.Response(200, json={wanted: {"myanimelist": 59027, "anilist": 210031}[wanted]})

    with httpx.Client(transport=httpx.MockTransport(respond)) as http:
        assert ArmCatalog(http).mal_id(210031) == 59027
        assert ArmCatalog(http).anilist_id(59027, deadline_s=1.0) == 210031
    assert asked == ["source=anilist&id=210031&include=myanimelist", "source=myanimelist&id=59027&include=anilist"]


@pytest.mark.parametrize("response", [httpx.Response(200, text="null"), httpx.Response(200, json={"anilist": None})])
def test_title_without_a_pair_is_not_a_failure(response: httpx.Response) -> None:
    with httpx.Client(transport=httpx.MockTransport(lambda _: response)) as http:
        assert ArmCatalog(http).anilist_id(1) is None


def test_pair_asked_by_a_key_ends_within_its_deadline() -> None:
    release: threading.Event = threading.Event()

    def respond(request: httpx.Request) -> httpx.Response:
        del request
        assert release.wait(HANG_GUARD_S)
        return httpx.Response(200, text="null")

    control: RequestControl = RequestControl(httpx.MockTransport(respond))
    started: float = time.monotonic()
    try:
        with httpx.Client(transport=control) as http, pytest.raises(TitleCatalogError):
            ArmCatalog(http).anilist_id(1, deadline_s=0.2)
    finally:
        release.set()
    assert time.monotonic() - started < 5


@pytest.mark.parametrize(
    "response",
    [httpx.Response(429), httpx.Response(500), httpx.Response(200, text="not json"), httpx.Response(200, json=[])],
)
def test_ids_invalid_response_has_episode_catalog_code(response: httpx.Response) -> None:
    with (
        httpx.Client(transport=httpx.MockTransport(lambda _: response)) as http,
        pytest.raises(TitleCatalogError) as caught,
    ):
        ArmCatalog(http).ids(1)
    assert caught.value.context.code is ErrorCode.EPISODE_CATALOG_FAILED
