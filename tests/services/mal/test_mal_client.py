from __future__ import annotations

from datetime import UTC, datetime
from typing import Final

import httpx
import pytest
from mal_support import (
    ACCESS,
    CLIENT_ID,
    DATE,
    GRANT,
    MONTH_S,
    NEW_ACCESS,
    NEW_REFRESH,
    NOW,
    REFRESH,
    TOKEN_PATH,
    FakeMal,
    RotatingServer,
    bearer,
    form,
    scripted,
)

from anishift.errors import TransientError
from anishift.services.mal import (
    MalAnswer,
    MalChange,
    MalEntry,
    MalError,
    MalKind,
    MalListed,
    MalLoginRequiredError,
    MalPausedError,
    MalRefusedError,
    MalSeason,
    MalStatus,
    MalStorageError,
    MalTitle,
    MalUnavailableError,
    MalUnconfirmedError,
)
from anishift.services.mal.tokens import MalToken

pytestmark = pytest.mark.unit

_LIST: Final[str] = "https://api.myanimelist.net/v2/users/@me/animelist"

_FULL_NODE: Final[dict[str, object]] = {
    "id": 11,
    "title": "Kuroi Tokei",
    "main_picture": {"medium": "https://cdn.myanimelist.net/m.jpg", "large": "https://cdn.myanimelist.net/l.jpg"},
    "alternative_titles": {"synonyms": ["KT", "Black Clock"], "en": "Black Clock", "ja": "黒い時計"},
    "num_episodes": 13,
    "mean": 7.41,
    "genres": [{"id": 1, "name": "Action"}, {"id": 8, "name": "Drama"}],
    "studios": [{"id": 4, "name": "Bones"}, {"id": 569, "name": "MAPPA"}],
    "start_season": {"year": 2021, "season": "winter"},
    "start_date": "2021-01-09",
    "end_date": "2021-04",
    "media_type": "tv",
    "status": "currently_airing",
}

_LISTED: Final[dict[str, object]] = {
    "status": "watching",
    "score": 8,
    "num_episodes_watched": 2,
    "is_rewatching": False,
    "updated_at": "2026-12-20T18:30:00+00:00",
}


def _page(*rows: tuple[dict[str, object], dict[str, object]], following: str | None = None) -> httpx.Response:
    return httpx.Response(
        200,
        headers={"Date": DATE},
        json={
            "data": [{"node": node, "list_status": listed} for node, listed in rows],
            "paging": {} if following is None else {"next": following},
        },
    )


def _title(number: int) -> tuple[dict[str, object], dict[str, object]]:
    return {"id": number, "title": f"Title {number}"}, {"status": "plan_to_watch", "score": 0}


def test_entries_full_row_keeps_every_field() -> None:
    mal: FakeMal = FakeMal(scripted(_page((_FULL_NODE, _LISTED))))
    assert mal.client.entries(MalKind.ANIME) == MalAnswer(
        (
            MalEntry(
                MalTitle(
                    kind=MalKind.ANIME,
                    mal_id=11,
                    name="Kuroi Tokei",
                    other_names=("Black Clock", "黒い時計", "KT"),
                    english="Black Clock",
                    media_type="tv",
                    parts=13,
                    mean=7.41,
                    genres=("Action", "Drama"),
                    studios=("Bones", "MAPPA"),
                    season=MalSeason(2021, "winter"),
                    start_date="2021-01-09",
                    end_date="2021-04",
                    airing=True,
                    picture_url="https://cdn.myanimelist.net/l.jpg",
                ),
                MalListed(
                    status=MalStatus.CURRENT,
                    score=8,
                    progress=2,
                    repeating=False,
                    updated_at=datetime(2026, 12, 20, 18, 30, tzinfo=UTC),
                ),
            ),
        ),
        datetime(2027, 1, 15, 8, tzinfo=UTC),
    )


def test_entries_and_search_ask_for_studios_in_the_same_request() -> None:
    mal: FakeMal = FakeMal(scripted(_page((_FULL_NODE, _LISTED)), _page((_FULL_NODE, _LISTED))))
    mal.client.entries(MalKind.ANIME)
    found: tuple[MalEntry, ...] = mal.client.search(MalKind.ANIME, "kuroi")
    assert ["studios" in request.url.params["fields"].split(",") for request in mal.sent] == [True, True]
    assert found[0].title.studios == ("Bones", "MAPPA")


def test_entries_missing_fields_stay_empty() -> None:
    node: dict[str, object] = {"id": 12, "title": "Shiroi Kage", "num_episodes": 0, "main_picture": None}
    entry: MalEntry = FakeMal(scripted(_page((node, {})))).client.entries(MalKind.ANIME).value[0]
    assert entry == MalEntry(MalTitle(kind=MalKind.ANIME, mal_id=12, name="Shiroi Kage"), MalListed())


def test_entries_manga_reads_chapters_and_volumes() -> None:
    node: dict[str, object] = {
        "id": 21,
        "title": "Kami no Hon",
        "num_chapters": 80,
        "num_volumes": 9,
        "media_type": "manhwa",
        "status": "currently_publishing",
    }
    listed: dict[str, object] = {
        "status": "reading",
        "score": 9,
        "num_chapters_read": 30,
        "num_volumes_read": 3,
        "is_rereading": True,
    }
    mal: FakeMal = FakeMal(scripted(_page((node, listed))))
    entry: MalEntry = mal.client.entries(MalKind.MANGA).value[0]
    assert (entry.title.parts, entry.title.volumes, entry.title.media_type) == (80, 9, "manhwa")
    assert (entry.title.english, entry.title.airing) == (None, True)
    assert entry.listed == MalListed(MalStatus.CURRENT, 9, 30, 3, repeating=True)
    assert "status" in mal.sent[0].url.params["fields"].split(",")
    assert "studios" not in mal.sent[0].url.params["fields"]
    assert mal.sent[0].url.path == "/v2/users/@me/mangalist"
    assert mal.sent[0].url.params["sort"] == "manga_title"


def test_entries_three_pages_are_joined_in_title_order() -> None:
    mal: FakeMal = FakeMal(
        scripted(
            _page(_title(3), _title(1), following=f"{_LIST}?offset=1000"),
            _page(_title(5), following=f"{_LIST}?offset=2000"),
            _page(_title(2)),
        )
    )
    assert [entry.title.mal_id for entry in mal.client.entries(MalKind.ANIME).value] == [3, 1, 5, 2]
    first: httpx.QueryParams = mal.sent[0].url.params
    assert (first["nsfw"], first["sort"], first["limit"]) == ("true", "anime_title", "1000")
    assert [request.url.params.get("offset") for request in mal.sent] == [None, "1000", "2000"]
    assert {bearer(request) for request in mal.sent} == {ACCESS}
    assert mal.now == NOW + 2


def test_entries_empty_list_is_a_complete_read() -> None:
    assert FakeMal(scripted(_page())).client.entries(MalKind.ANIME).value == ()


@pytest.mark.parametrize(
    "middle",
    [
        httpx.Response(500),
        httpx.Response(200, text="<html>"),
        httpx.Response(200, json={"data": []}),
        httpx.Response(200, json={"paging": {}}),
        httpx.Response(200, json={"data": [{"node": {"id": 4}, "list_status": {}}], "paging": {}}),
        httpx.Response(200, json={"data": [{"node": {"id": 4, "title": "Title 4"}}], "paging": {}}),
        httpx.ConnectError("offline"),
        httpx.ReadTimeout("slow"),
    ],
)
def test_entries_failed_middle_page_fails_the_whole_read(middle: httpx.Response | Exception) -> None:
    mal: FakeMal = FakeMal(
        scripted(_page(_title(1), following=f"{_LIST}?offset=1000"), middle, _page(_title(2))),
    )
    with pytest.raises(MalUnavailableError):
        mal.client.entries(MalKind.ANIME)
    assert len(mal.sent) == 2


@pytest.mark.parametrize("following", ["https://example.org/v2/", "http://api.myanimelist.net/v2/users/@me", "/v2"])
def test_entries_foreign_next_page_never_gets_the_token(following: str) -> None:
    mal: FakeMal = FakeMal(scripted(_page(_title(1), following=following)))
    with pytest.raises(MalUnavailableError):
        mal.client.entries(MalKind.ANIME)
    assert len(mal.sent) == 1


def test_entries_repeated_next_page_stops_the_read() -> None:
    again: str = f"{_LIST}?offset=1000"
    mal: FakeMal = FakeMal(scripted(_page(_title(1), following=again), _page(_title(2), following=again)))
    with pytest.raises(MalUnavailableError):
        mal.client.entries(MalKind.ANIME)


def test_redirect_is_not_followed_with_the_token() -> None:
    mal: FakeMal = FakeMal(scripted(httpx.Response(302, headers={"Location": "https://example.org/"})))
    with pytest.raises(MalUnavailableError):
        mal.client.account_id()
    assert len(mal.sent) == 1


def test_account_id_is_the_number_of_the_owner() -> None:
    mal: FakeMal = FakeMal(scripted(httpx.Response(200, json={"id": 77, "name": "invented"})))
    assert mal.client.account_id() == 77


@pytest.mark.parametrize("listed", [None, _LISTED])
def test_entry_tells_whether_the_title_is_listed(listed: dict[str, object] | None) -> None:
    node: dict[str, object] = _FULL_NODE if listed is None else {**_FULL_NODE, "my_list_status": listed}
    mal: FakeMal = FakeMal(scripted(httpx.Response(200, headers={"Date": DATE}, json=node)))
    answer: MalAnswer[MalEntry] = mal.client.entry(MalKind.ANIME, 11)
    assert (answer.value.listed is None) == (listed is None)
    assert answer.server_time == datetime(2027, 1, 15, 8, tzinfo=UTC)
    assert mal.calls() == [("GET", "/v2/anime/11")]


def test_save_sends_only_named_fields_and_returns_progress_cut_by_mal() -> None:
    kept: dict[str, object] = {**_FULL_NODE, "my_list_status": {**_LISTED, "num_episodes_watched": 13}}
    mal: FakeMal = FakeMal(scripted(httpx.Response(200, json={}), httpx.Response(200, json=kept)))
    answer: MalAnswer[MalEntry] = mal.client.save(MalKind.ANIME, 11, MalChange(progress=18))
    assert form(mal.sent[0]) == {"num_watched_episodes": "18"}
    assert mal.calls() == [("PATCH", "/v2/anime/11/my_list_status"), ("GET", "/v2/anime/11")]
    assert answer.value.listed is not None
    assert answer.value.listed.progress == 13


@pytest.mark.parametrize(
    ("kind", "change", "expected"),
    [
        (
            MalKind.ANIME,
            MalChange(MalStatus.COMPLETED, 10, 13),
            {"status": "completed", "score": "10", "num_watched_episodes": "13"},
        ),
        (
            MalKind.ANIME,
            MalChange(MalStatus.PLANNED, 0, 0),
            {"status": "plan_to_watch", "score": "0", "num_watched_episodes": "0"},
        ),
        (
            MalKind.MANGA,
            MalChange(MalStatus.CURRENT, progress=31, volumes=4),
            {"status": "reading", "num_chapters_read": "31", "num_volumes_read": "4"},
        ),
    ],
)
def test_save_uses_the_names_of_the_kind(kind: MalKind, change: MalChange, expected: dict[str, str]) -> None:
    kept: dict[str, object] = {"id": 11, "title": "Kuroi Tokei", "my_list_status": {}}
    mal: FakeMal = FakeMal(scripted(httpx.Response(200, json={}), httpx.Response(200, json=kept)))
    mal.client.save(kind, 11, change)
    assert form(mal.sent[0]) == expected


@pytest.mark.parametrize("change", [MalChange(), MalChange(volumes=1)])
def test_save_impossible_change_is_not_sent(change: MalChange) -> None:
    mal: FakeMal = FakeMal(scripted())
    with pytest.raises(ValueError, match=r"no field|no volumes"):
        mal.client.save(MalKind.ANIME, 11, change)
    assert mal.sent == []


@pytest.mark.parametrize(
    "answers",
    [
        (httpx.Response(503),),
        (httpx.Response(400),),
        (httpx.Response(404),),
        (httpx.Response(429),),
        (httpx.Response(200, text="<html>"),),
        (httpx.ConnectError("offline"),),
        (httpx.Response(401), httpx.Response(400)),
    ],
)
def test_save_accepted_but_not_read_back_is_told_from_a_refusal(
    answers: tuple[httpx.Response | Exception, ...],
) -> None:
    mal: FakeMal = FakeMal(scripted(httpx.Response(200, json={}), *answers))
    with pytest.raises(MalUnconfirmedError) as caught:
        mal.client.save(MalKind.ANIME, 11, MalChange(score=5))
    assert isinstance(caught.value, TransientError)
    assert isinstance(caught.value.__cause__, MalError)


def test_save_not_kept_by_mal_is_not_a_success() -> None:
    mal: FakeMal = FakeMal(scripted(httpx.Response(200, json={}), httpx.Response(200, json=_FULL_NODE)))
    with pytest.raises(MalUnavailableError):
        mal.client.save(MalKind.ANIME, 11, MalChange(score=5))


@pytest.mark.parametrize("status", [400, 404])
def test_save_refused_by_mal_is_permanent(status: int) -> None:
    mal: FakeMal = FakeMal(scripted(httpx.Response(status, json={"error": "bad_request"})))
    with pytest.raises(MalRefusedError) as caught:
        mal.client.save(MalKind.ANIME, 11, MalChange(score=11))
    assert caught.value.status == status
    assert len(mal.sent) == 1


@pytest.mark.parametrize("status", [200, 404])
def test_delete_missing_entry_counts_as_removed(status: int) -> None:
    mal: FakeMal = FakeMal(scripted(httpx.Response(status)))
    mal.client.delete(MalKind.MANGA, 21)
    assert mal.calls() == [("DELETE", "/v2/manga/21/my_list_status")]


def test_delete_refused_by_mal_is_an_error() -> None:
    with pytest.raises(MalRefusedError):
        FakeMal(scripted(httpx.Response(400))).client.delete(MalKind.ANIME, 11)


@pytest.mark.parametrize("status", [201, 204, 304, 402, 405, 408, 409, 423, 451])
def test_unexpected_answer_is_not_a_permanent_refusal(status: int) -> None:
    mal: FakeMal = FakeMal(scripted(httpx.Response(status), httpx.Response(status)))
    with pytest.raises(MalUnavailableError):
        mal.client.save(MalKind.ANIME, 11, MalChange(score=5))
    with pytest.raises(MalUnavailableError):
        mal.client.delete(MalKind.ANIME, 11)


@pytest.mark.parametrize("status", [404, 409])
def test_unexpected_renewal_answer_is_not_a_refusal_of_the_change(status: int) -> None:
    mal: FakeMal = FakeMal(scripted(httpx.Response(401), httpx.Response(status)))
    with pytest.raises(MalUnavailableError):
        mal.client.save(MalKind.ANIME, 11, MalChange(score=5))


def test_search_manga_returns_a_light_novel_and_its_list_state() -> None:
    rows: list[dict[str, object]] = [
        {"node": {"id": 31, "title": "Hon no Mushi", "media_type": "light_novel"}},
        {"node": {"id": 32, "title": "Hon no Umi", "media_type": "manga", "my_list_status": {"status": "on_hold"}}},
    ]
    mal: FakeMal = FakeMal(scripted(httpx.Response(200, json={"data": rows, "paging": {}})))
    found: tuple[MalEntry, ...] = mal.client.search(MalKind.MANGA, "hon no")
    assert [(entry.title.mal_id, entry.title.media_type) for entry in found] == [(31, "light_novel"), (32, "manga")]
    assert [entry.listed for entry in found] == [None, MalListed(MalStatus.ON_HOLD)]
    assert (mal.sent[0].url.path, mal.sent[0].url.params["q"]) == ("/v2/manga", "hon no")


def test_rejected_token_is_renewed_once_and_the_request_repeated() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == TOKEN_PATH:
            return httpx.Response(200, json=GRANT)
        return httpx.Response(200 if bearer(request) == NEW_ACCESS else 401, json={"id": 77})

    mal: FakeMal = FakeMal(respond)
    assert mal.client.account_id() == 77
    assert [path for _, path in mal.calls()] == ["/v2/users/@me", TOKEN_PATH, "/v2/users/@me"]
    assert form(mal.sent[1]) == {"client_id": CLIENT_ID, "grant_type": "refresh_token", "refresh_token": REFRESH}
    assert mal.store.token == MalToken(NEW_ACCESS, NEW_REFRESH, NOW + 1 + MONTH_S)


@pytest.mark.parametrize(
    "answers",
    [
        (httpx.Response(401), httpx.Response(200, json=dict(GRANT)), httpx.Response(401)),
        (httpx.Response(401), httpx.Response(400, json={"error": "invalid_grant"})),
        (httpx.Response(401), httpx.Response(401, json={"error": "invalid_client"})),
    ],
)
def test_rejected_token_without_renewal_requires_a_sign_in(answers: tuple[httpx.Response, ...]) -> None:
    mal: FakeMal = FakeMal(scripted(*answers))
    with pytest.raises(MalLoginRequiredError):
        mal.client.account_id()
    assert len(mal.sent) == len(answers)


@pytest.mark.parametrize(
    "answer",
    [httpx.Response(503), httpx.Response(200, json={"access_token": "only"}), httpx.ConnectError("offline")],
)
def test_renewal_without_mal_keeps_the_stored_token(answer: httpx.Response | Exception) -> None:
    mal: FakeMal = FakeMal(scripted(httpx.Response(401), answer))
    with pytest.raises(MalUnavailableError):
        mal.client.account_id()
    assert mal.store.token == MalToken(ACCESS, REFRESH, NOW + MONTH_S)


def test_request_without_a_stored_token_is_not_sent() -> None:
    mal: FakeMal = FakeMal(scripted(), signed_in=False)
    with pytest.raises(MalLoginRequiredError):
        mal.client.account_id()
    assert mal.sent == []


def test_token_near_its_end_is_renewed_before_the_request() -> None:
    mal: FakeMal = FakeMal(
        scripted(httpx.Response(200, json=dict(GRANT)), httpx.Response(200, json={"id": 77})),
        token=MalToken(ACCESS, REFRESH, NOW + 13 * 86400),
    )
    assert mal.client.account_id() == 77
    assert [path for _, path in mal.calls()] == [TOKEN_PATH, "/v2/users/@me"]
    assert bearer(mal.sent[1]) == NEW_ACCESS


def test_failed_early_renewal_keeps_the_valid_token_and_waits_an_hour() -> None:
    account: httpx.Response = httpx.Response(200, json={"id": 77})
    mal: FakeMal = FakeMal(
        scripted(httpx.Response(503), account, account, httpx.Response(200, json=dict(GRANT)), account),
        token=MalToken(ACCESS, REFRESH, NOW + 13 * 86400),
    )
    mal.client.account_id()
    mal.client.account_id()
    assert [bearer(request) for request in mal.sent[1:]] == [ACCESS, ACCESS]
    mal.now += 3600
    mal.client.account_id()
    assert bearer(mal.sent[-1]) == NEW_ACCESS


def _expiring() -> MalToken:
    return MalToken(ACCESS, REFRESH, NOW + 13 * 86400)


@pytest.mark.parametrize("early", [True, False])
def test_renewed_pair_that_cannot_be_saved_stays_in_use_until_it_is_saved(*, early: bool) -> None:
    server: RotatingServer = RotatingServer()
    mal: FakeMal = FakeMal(server, token=_expiring() if early else None)
    if not early:
        server.access = "revoked-by-mal"
    stored: MalToken | None = mal.store.token
    mal.store.locked = True
    for _ in range(3):
        assert mal.client.account_id() == 77
    assert (server.issued, mal.store.token) == (1, stored)
    mal.store.locked = False
    assert mal.client.account_id() == 77
    assert mal.store.token is not None
    assert (server.issued, mal.store.token.access, mal.store.token.refresh) == (1, "access-1", "refresh-1")


@pytest.mark.parametrize("problem", [MalStorageError(), MalLoginRequiredError()])
def test_unsaved_pair_survives_an_unreadable_file(problem: MalError) -> None:
    mal: FakeMal = FakeMal(RotatingServer(), token=_expiring())
    mal.store.locked = True
    mal.client.account_id()
    mal.store.unreadable = problem
    assert mal.session.signed_in()
    assert mal.client.account_id() == 77


def test_unsaved_pair_renewed_again_is_saved_in_its_newest_form() -> None:
    server: RotatingServer = RotatingServer()
    mal: FakeMal = FakeMal(server, token=_expiring())
    mal.store.locked = True
    mal.client.account_id()
    mal.now += 20 * 86400
    mal.client.account_id()
    mal.store.locked = False
    mal.client.account_id()
    assert mal.store.token is not None
    assert (server.issued, mal.store.token.refresh) == (2, "refresh-2")


def test_unsaved_pair_gives_way_to_a_newer_file_and_to_a_sign_out() -> None:
    server: RotatingServer = RotatingServer()
    mal: FakeMal = FakeMal(server, token=_expiring())
    mal.store.locked = True
    mal.client.account_id()
    newer: MalToken = MalToken("access-newer", "refresh-newer", NOW + MONTH_S)
    server.access, mal.store.token = newer.access, newer
    mal.store.locked = False
    assert mal.client.account_id() == 77
    assert mal.store.token == newer

    mal = FakeMal(RotatingServer(), token=_expiring())
    mal.store.locked = True
    mal.client.account_id()
    mal.session.sign_out()
    assert not mal.session.signed_in()
    with pytest.raises(MalLoginRequiredError):
        mal.client.account_id()


@pytest.mark.parametrize("early", [True, False])
def test_pair_renewed_by_another_session_is_taken_from_the_file(*, early: bool) -> None:
    server: RotatingServer = RotatingServer()
    newer: MalToken = MalToken("access-other", "refresh-other", NOW + MONTH_S)
    server.access, server.refresh = newer.access, newer.refresh

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == TOKEN_PATH:
            mal.store.token = newer
        return server(request)

    mal: FakeMal = FakeMal(respond, token=_expiring() if early else None)
    assert mal.client.account_id() == 77
    assert (server.issued, mal.store.token) == (0, newer)


def test_pair_of_another_session_refused_as_well_requires_a_sign_in() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == TOKEN_PATH:
            mal.store.token = MalToken("access-other", "refresh-other", NOW + MONTH_S)
        return httpx.Response(401)

    mal: FakeMal = FakeMal(respond)
    with pytest.raises(MalLoginRequiredError):
        mal.client.account_id()
    assert len(mal.sent) == 3


@pytest.mark.parametrize("status", [403, 429])
@pytest.mark.parametrize(("headers", "pause"), [({}, 60.0), ({"Retry-After": "120"}, 120.0)])
def test_pause_by_mal_carries_its_end_and_stops_every_request(
    status: int, headers: dict[str, str], pause: float
) -> None:
    mal: FakeMal = FakeMal(scripted(httpx.Response(status, headers=headers), httpx.Response(200, json={"id": 77})))
    for _ in range(2):
        with pytest.raises(MalPausedError) as caught:
            mal.client.account_id()
        assert caught.value.until == NOW + pause
    assert len(mal.sent) == 1
    mal.now = NOW + pause
    assert mal.client.account_id() == 77
