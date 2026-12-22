from __future__ import annotations

import sys
from typing import Final

import pytest

from anishift.platform.protected import ProtectedDataError, protect, unprotect

_WINDOWS_ONLY: Final[pytest.MarkDecorator] = pytest.mark.skipif(
    sys.platform != "win32", reason="DPAPI exists only on Windows"
)


@_WINDOWS_ONLY
@pytest.mark.integration
@pytest.mark.parametrize("data", [b"", b"plain text", bytes(range(256)) * 40])
def test_unprotect_after_protect_returns_the_same_bytes(data: bytes) -> None:
    assert unprotect(protect(data)) == data


@_WINDOWS_ONLY
@pytest.mark.integration
def test_protect_hides_the_text() -> None:
    assert b"plain text" not in protect(b"plain text")


@_WINDOWS_ONLY
@pytest.mark.integration
@pytest.mark.parametrize("position", [0, 60, -1])
def test_unprotect_damaged_data_is_refused_without_its_content(position: int) -> None:
    damaged: bytearray = bytearray(protect(b"plain text"))
    damaged[position] ^= 0xFF
    with pytest.raises(ProtectedDataError) as caught:
        unprotect(bytes(damaged))
    assert "damaged" in str(caught.value)
    assert caught.value.context.details["windows_error"] != 0


@_WINDOWS_ONLY
@pytest.mark.integration
@pytest.mark.parametrize("data", [b"", b"not encrypted"])
def test_unprotect_foreign_data_is_refused(data: bytes) -> None:
    with pytest.raises(ProtectedDataError):
        unprotect(data)


@pytest.mark.unit
def test_protect_outside_windows_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    with pytest.raises(ProtectedDataError, match="only on Windows"):
        protect(b"plain text")
    with pytest.raises(ProtectedDataError, match="only on Windows"):
        unprotect(b"plain text")
