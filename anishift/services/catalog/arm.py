"""Read the IDs one anime has in other catalogs from arm-server."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from http import HTTPStatus
from typing import Final

import httpx

from anishift.errors import ErrorCode, ErrorContext
from anishift.services.catalog.errors import TitleCatalogError
from anishift.services.http_requests import USER_AGENT, request_scope
from anishift.utils.logger import get_logger

__all__ = ["ARM_URL", "ArmCatalog", "ArmIds"]

logger = get_logger(__name__)

# ── Constants ─────────────────────────────────────────────────────────────────

ARM_URL: Final[str] = "https://arm.haglund.dev/api/v2/ids"
"""Public ID bridge endpoint."""

_TIMEOUT_S: Final[float] = 20.0
"""Timeout for one ID request."""

_ANILIST: Final[str] = "anilist"
"""Name of AniList in the questions and answers of arm-server."""

_MYANIMELIST: Final[str] = "myanimelist"
"""Name of MyAnimeList in the questions and answers of arm-server."""

_PAIR_REASON: Final[str] = "mal_pair"
"""Reason counted for the requests that join AniList and MyAnimeList numbers."""


@dataclass(frozen=True, slots=True)
class ArmIds:
    """Bridge IDs of one AniList entry; ``None`` where arm-server knows none."""

    anidb_id: int | None
    tvdb_season: int | None


class ArmCatalog:
    """Fetch bridge IDs through a caller-owned HTTP client."""

    def __init__(self, http: httpx.Client, *, timeout_s: float = _TIMEOUT_S) -> None:
        self._http: httpx.Client = http
        self._timeout_s: float = timeout_s

    def ids(self, anilist_id: int) -> ArmIds:
        """Return the AniDB ID and TheTVDB season, both ``None`` for an unknown entry."""
        body: Mapping[str, object] = self._read({"source": _ANILIST, "id": anilist_id})
        result: ArmIds = ArmIds(_number(body.get("anidb")), _number(body.get("thetvdb-season")))
        logger.info("Bridge IDs read", provider="arm", anidb=result.anidb_id is not None)
        return result

    def mal_id(self, anilist_id: int, *, deadline_s: float | None = None) -> int | None:
        """Return the MyAnimeList number of one AniList entry, ``None`` when arm-server knows none."""
        return self._paired(_ANILIST, anilist_id, _MYANIMELIST, deadline_s)

    def anilist_id(self, mal_id: int, *, deadline_s: float | None = None) -> int | None:
        """Return the AniList number of one MyAnimeList title, ``None`` when arm-server knows none."""
        return self._paired(_MYANIMELIST, mal_id, _ANILIST, deadline_s)

    def _paired(self, source: str, number: int, wanted: str, deadline_s: float | None) -> int | None:
        with request_scope(_PAIR_REASON, {}, deadline_s=deadline_s):
            paired: int | None = _number(self._read({"source": source, "id": number, "include": wanted}).get(wanted))
        logger.info("Paired ID read", provider="arm", source=source, known=paired is not None)
        return paired

    def _read(self, params: Mapping[str, str | int]) -> Mapping[str, object]:
        try:
            response: httpx.Response = self._http.get(
                ARM_URL, params=params, headers={"User-Agent": USER_AGENT}, timeout=self._timeout_s
            )
            if response.status_code == HTTPStatus.NOT_FOUND:
                return {}
            if response.status_code != HTTPStatus.OK:
                raise _ids_error()
            body: object = response.json()
        except (httpx.HTTPError, ValueError) as error:
            logger.warning("Bridge IDs failed", provider="arm", code=ErrorCode.EPISODE_CATALOG_FAILED)
            raise _ids_error() from error
        if body is None:
            return {}
        if not isinstance(body, Mapping):
            raise _ids_error()
        return body


def _number(value: object) -> int | None:
    return value if type(value) is int else None


def _ids_error() -> TitleCatalogError:
    return TitleCatalogError(
        context=ErrorContext(
            code=ErrorCode.EPISODE_CATALOG_FAILED,
            message="arm-server returned no usable bridge IDs",
            suggestion="Try the episode catalog again later",
        )
    )
