from __future__ import annotations

from typing import Final

import httpx
import pytest

from anishift.config.settings import Settings
from anishift.paths import config_dir, env_path
from anishift.services.http_requests import RequestControl
from anishift.services.mal import (
    MalAnswer,
    MalClient,
    MalConnection,
    MalEntry,
    MalKind,
    MalSession,
    MalTokenStore,
)

pytestmark = pytest.mark.network

_FIELDS: Final[tuple[str, ...]] = ("status", "score", "progress", "updated_at")


def test_signed_in_owner_reads_the_account_both_lists_and_the_search() -> None:
    client_id: str = Settings(_env_file=env_path()).mal_client_id
    control: RequestControl = RequestControl(httpx.HTTPTransport(retries=0))
    with httpx.Client(transport=control) as http:
        session: MalSession = MalSession(
            MalConnection(http, control), client_id, MalTokenStore(config_dir() / "mal" / "token.bin")
        )
        if not client_id or not session.signed_in():
            pytest.skip("no MyAnimeList sign-in on this machine")
        client: MalClient = MalClient(session)
        known_account: bool = client.account_id() > 0
        answer: MalAnswer[tuple[MalEntry, ...]] = client.entries(MalKind.ANIME)
        manga: int = len(client.entries(MalKind.MANGA).value)
        first: MalEntry | None = answer.value[0] if answer.value else None
        same: bool = first is None or client.entry(MalKind.ANIME, first.title.mal_id).value.listed == first.listed
        kinds: set[str | None] = {entry.title.media_type for entry in client.search(MalKind.MANGA, "honzuki")}
    missing: dict[str, int] = {
        name: sum(entry.listed is None or getattr(entry.listed, name) is None for entry in answer.value)
        for name in _FIELDS
    }
    assert known_account
    assert answer.server_time is not None
    assert missing == dict.fromkeys(_FIELDS, 0)
    assert manga >= 0
    assert same
    assert "light_novel" in kinds
