from __future__ import annotations

import sys
from pathlib import Path

import pytest
from mal_support import ACCESS, NOW, REFRESH

from anishift.platform.private_dir import PrivateDirectoryError
from anishift.platform.protected import protect
from anishift.services.mal import MalLoginRequiredError, MalStorageError, MalTokenStore, tokens
from anishift.services.mal.tokens import MalToken

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(sys.platform != "win32", reason="DPAPI exists only on Windows"),
]


def test_token_file_keeps_only_encrypted_text_and_reads_back(tmp_path: Path) -> None:
    path: Path = tmp_path / "mal" / "token.bin"
    token: MalToken = MalToken(ACCESS, REFRESH, NOW)
    MalTokenStore(path).save(MalToken("older", "older", NOW))
    MalTokenStore(path).save(token)
    assert MalTokenStore(path).load() == token
    assert ACCESS.encode() not in path.read_bytes()
    assert list(path.parent.iterdir()) == [path]


def test_token_file_missing_or_cleared_means_no_sign_in(tmp_path: Path) -> None:
    store: MalTokenStore = MalTokenStore(tmp_path / "token.bin")
    assert store.load() is None
    store.clear()
    store.save(MalToken(ACCESS, REFRESH, NOW))
    store.clear()
    assert store.load() is None


@pytest.mark.parametrize("damage", ["cut", "changed", "empty", "foreign"])
def test_token_file_damaged_requires_a_new_sign_in(tmp_path: Path, damage: str) -> None:
    path: Path = tmp_path / "token.bin"
    MalTokenStore(path).save(MalToken(ACCESS, REFRESH, NOW))
    data: bytes = path.read_bytes()
    path.write_bytes(
        {
            "cut": data[: len(data) // 2],
            "changed": data[:-1] + bytes([data[-1] ^ 0xFF]),
            "empty": b"",
            "foreign": protect(b'{"access": "", "refresh": "x", "expires_at": 1}'),
        }[damage]
    )
    with pytest.raises(MalLoginRequiredError):
        MalTokenStore(path).load()


def test_token_file_save_failure_keeps_the_previous_token(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path: Path = tmp_path / "token.bin"
    store: MalTokenStore = MalTokenStore(path)
    store.save(MalToken(ACCESS, REFRESH, NOW))

    def refuse(_: Path) -> None:
        raise PrivateDirectoryError

    monkeypatch.setattr(tokens, "restrict_directory", refuse)
    with pytest.raises(MalStorageError):
        store.save(MalToken("other", "other", NOW))
    assert store.load() == MalToken(ACCESS, REFRESH, NOW)


@pytest.mark.parametrize("value", ["", "two words", "line\nbreak", "zażółć"])
def test_token_unfit_for_a_header_is_refused_without_its_text(value: str) -> None:
    with pytest.raises(ValueError, match="invalid form") as caught:
        MalToken(value, REFRESH, NOW)
    assert not value or value not in str(caught.value)
