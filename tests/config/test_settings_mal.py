from __future__ import annotations

import pytest

from anishift.config.settings import Settings

pytestmark = pytest.mark.unit


def test_mal_client_id_is_empty_until_the_owner_sets_it(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ANISHIFT_MAL_CLIENT_ID", raising=False)
    assert Settings(_env_file=None).mal_client_id == ""


def test_mal_client_id_comes_from_the_environment_and_stays_out_of_repr(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANISHIFT_MAL_CLIENT_ID", "invented-client")
    settings: Settings = Settings(_env_file=None)
    assert settings.mal_client_id == "invented-client"
    assert "invented-client" not in repr(settings)
