"""One MyAnimeList request with its transport failures mapped to the domain errors."""

from __future__ import annotations

from collections.abc import Mapping
from http import HTTPStatus
from typing import Final

import httpx

from anishift.services.http_requests import MYANIMELIST, USER_AGENT, ProviderCooldown, RequestControl
from anishift.services.mal.errors import MalError, MalPausedError, MalUnavailableError
from anishift.utils.logger import get_logger

__all__ = ["MalConnection", "json_object"]

logger = get_logger(__name__)

# ── Constants ─────────────────────────────────────────────────────────────────

_TIMEOUT_S: Final[float] = 60.0
"""Timeout of one request; a page of 1000 entries takes about 2 seconds."""

_PAUSE_STATUSES: Final[frozenset[int]] = frozenset({HTTPStatus.FORBIDDEN, HTTPStatus.TOO_MANY_REQUESTS})
"""Answers with which MAL asks for a break."""


# ── Requests ──────────────────────────────────────────────────────────────────


class MalConnection:
    """Send requests through a caller-owned HTTP client whose transport is *control*."""

    def __init__(self, http: httpx.Client, control: RequestControl, *, timeout_s: float = _TIMEOUT_S) -> None:
        self._http: httpx.Client = http
        self._control: RequestControl = control
        self._timeout_s: float = timeout_s

    def send(
        self,
        method: str,
        url: str,
        *,
        params: Mapping[str, str] | None = None,
        form: Mapping[str, str] | None = None,
        access_token: str | None = None,
    ) -> httpx.Response:
        """Return a 2xx or 4xx answer; raise when MAL paused, failed or was not reached."""
        headers: dict[str, str] = {"User-Agent": USER_AGENT, "Accept": "application/json"}
        if access_token is not None:
            headers["Authorization"] = f"Bearer {access_token}"
        try:
            response: httpx.Response = self._http.request(
                method,
                url,
                params=params,
                data=form,
                headers=headers,
                timeout=self._timeout_s,
                follow_redirects=False,
            )
        except ProviderCooldown as error:
            raise self._paused() from error
        except (httpx.HTTPError, httpx.InvalidURL) as error:
            logger.warning("MAL request failed", method=method, reason=type(error).__name__)
            message: str = "MyAnimeList could not be reached"
            raise MalUnavailableError(message) from error
        if response.status_code in _PAUSE_STATUSES:
            logger.warning("MAL paused the requests", method=method, status=response.status_code)
            raise self._paused()
        if response.is_redirect or response.is_server_error:
            logger.warning("MAL request failed", method=method, status=response.status_code)
            message = f"MyAnimeList answered with HTTP {response.status_code}"
            raise MalUnavailableError(message)
        return response

    def _paused(self) -> MalError:
        return MalPausedError(self._control.blocked_until((MYANIMELIST,)))


def json_object(response: httpx.Response) -> Mapping[str, object]:
    """Return the JSON object of *response*, without chaining a decoding error that holds its body."""
    try:
        body: object = response.json()
    except ValueError:
        body = None
    if not isinstance(body, Mapping):
        message: str = "MyAnimeList returned an unusable answer"
        raise MalUnavailableError(message)
    return body
