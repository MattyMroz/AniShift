"""Encrypted storage of the MyAnimeList token pair in one caller-chosen file."""

from __future__ import annotations

import json
import os
import string
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final
from uuid import uuid4

from anishift.platform.private_dir import PrivateDirectoryError, restrict_directory
from anishift.platform.protected import ProtectedDataError, protect, unprotect
from anishift.services.mal.errors import MalLoginRequiredError, MalStorageError
from anishift.utils.logger import get_logger
from anishift.utils.safe_fs import safe_replace

__all__ = ["MalToken", "MalTokenStore"]

logger = get_logger(__name__)

# ── Constants ─────────────────────────────────────────────────────────────────

_TOKEN_CHARACTERS: Final[frozenset[str]] = frozenset(string.ascii_letters + string.digits + string.punctuation)
"""Characters allowed in a token; HTTPX quotes a header value with any other one in its error text."""


# ── Tokens ────────────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class MalToken:
    """Access and refresh token of one sign-in, hidden from ``repr``."""

    access: str = field(repr=False)
    refresh: str = field(repr=False)
    expires_at: float
    """Epoch time at which MAL stops accepting the access token."""

    def __post_init__(self) -> None:
        """Refuse a token that cannot stand in an HTTP header."""
        if not all(value and _TOKEN_CHARACTERS.issuperset(value) for value in (self.access, self.refresh)):
            message: str = "The MyAnimeList token has an invalid form"
            raise ValueError(message)


class MalTokenStore:
    """Keep the token pair in *path*, encrypted for the current Windows account."""

    def __init__(self, path: Path) -> None:
        self._path: Path = path

    def load(self) -> MalToken | None:
        """Return the stored pair, or ``None`` before the first sign-in; a damaged file requires a new sign-in."""
        try:
            data: bytes = self._path.read_bytes()
        except FileNotFoundError:
            return None
        except OSError as error:
            raise _storage_error("read") from error
        try:
            return _decode(unprotect(data))
        except ProtectedDataError, ValueError:
            logger.warning("MAL sign-in file is unusable")
            message: str = "The stored MyAnimeList sign-in is unusable"
            raise MalLoginRequiredError(message) from None

    def save(self, token: MalToken) -> None:
        """Replace the file in one step and restrict its directory to the current account."""
        document: dict[str, object] = {
            "access": token.access,
            "refresh": token.refresh,
            "expires_at": token.expires_at,
        }
        temporary: Path = self._path.with_name(f"{self._path.name}.{uuid4().hex}.tmp")
        try:
            data: bytes = protect(json.dumps(document).encode())
            self._path.parent.mkdir(parents=True, exist_ok=True)
            restrict_directory(self._path.parent)
            try:
                with temporary.open("wb") as handle:
                    handle.write(data)
                    handle.flush()
                    os.fsync(handle.fileno())
                safe_replace(temporary, self._path)
            finally:
                temporary.unlink(missing_ok=True)
        except (OSError, ProtectedDataError, PrivateDirectoryError) as error:
            logger.warning("MAL sign-in could not be saved", reason=type(error).__name__)
            raise _storage_error("saved") from error

    def clear(self) -> None:
        """Forget the stored pair."""
        try:
            self._path.unlink(missing_ok=True)
        except OSError as error:
            raise _storage_error("removed") from error


def _decode(data: bytes) -> MalToken:
    match json.loads(data):
        case {"access": str() as access, "refresh": str() as refresh, "expires_at": int() | float() as expires_at}:
            return MalToken(access, refresh, float(expires_at))
        case _:
            message: str = "The stored MyAnimeList token has an unknown form"
            raise ValueError(message)


def _storage_error(action: str) -> MalStorageError:
    return MalStorageError(f"The MyAnimeList sign-in could not be {action}")
