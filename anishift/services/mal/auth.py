"""MyAnimeList sign-in in the browser and requests that carry its token."""

from __future__ import annotations

import secrets
import threading
import time
import webbrowser
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from http import HTTPStatus
from typing import Final

import httpx

from anishift.services.mal.callback import CALLBACK_URL, SignInCallback
from anishift.services.mal.connection import MalConnection, json_object
from anishift.services.mal.errors import (
    MalError,
    MalLoginRequiredError,
    MalRefusedError,
    MalSignInError,
    MalStorageError,
    MalUnavailableError,
    SignInFailure,
)
from anishift.services.mal.tokens import MalToken, MalTokenStore
from anishift.utils.logger import get_logger

__all__ = ["SIGN_IN_TIMEOUT_S", "MalSession"]

logger = get_logger(__name__)

# ── Constants ─────────────────────────────────────────────────────────────────

SIGN_IN_TIMEOUT_S: Final[float] = 300.0
"""Time in which the owner has to agree in the browser."""

_AUTHORIZE_URL: Final[str] = "https://myanimelist.net/v1/oauth2/authorize"
"""Page on which the owner agrees to the sign-in."""

_TOKEN_URL: Final[str] = "https://myanimelist.net/v1/oauth2/token"  # noqa: S105 - public address
"""Endpoint that issues and renews the token pair."""

_VERIFIER_BYTES: Final[int] = 96
"""Random bytes of the PKCE verifier, which give its longest allowed form of 128 characters."""

_STATE_BYTES: Final[int] = 32
"""Random bytes of the value that ties the browser answer to this sign-in."""

_RENEWAL_MARGIN_S: Final[float] = 14 * 86400.0
"""Remaining life of the access token that starts its renewal; the refresh token lives only about as long as it."""

_REFUSAL_STATUSES: Final[frozenset[int]] = frozenset({HTTPStatus.BAD_REQUEST, HTTPStatus.NOT_FOUND})
"""Only answers that settle a request for good; any other one may differ next time."""

_RENEWAL_RETRY_S: Final[float] = 3600.0
"""Wait after a failed early renewal, during which the still valid access token stays in use."""


# ── Types ─────────────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class _Unsaved:
    renewed: MalToken
    replaced: MalToken


# ── Session ───────────────────────────────────────────────────────────────────


class MalSession:
    """Sign the owner in and send requests one at a time with the stored token; *client_id* is asked at each sign-in."""

    def __init__(
        self,
        connection: MalConnection,
        client_id: Callable[[], str],
        store: MalTokenStore,
        *,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._connection: MalConnection = connection
        self._client_id: Callable[[], str] = client_id
        self._store: MalTokenStore = store
        self._clock: Callable[[], float] = clock
        self._lock: threading.Lock = threading.Lock()
        self._renewal_after: float = 0.0
        self._unsaved: _Unsaved | None = None

    def sign_in(
        self,
        cancelled: threading.Event,
        *,
        open_browser: Callable[[str], bool] = webbrowser.open,
        timeout_s: float = SIGN_IN_TIMEOUT_S,
    ) -> None:
        """Open the MAL page, wait for the owner's answer and store the token pair."""
        client_id: str = self._client_id()
        if not client_id:
            raise MalSignInError(SignInFailure.CLIENT_ID_MISSING)
        verifier: str = secrets.token_urlsafe(_VERIFIER_BYTES)
        try:
            code: str = self._browser_code(client_id, verifier, cancelled, open_browser, timeout_s)
        except MalSignInError as error:
            logger.warning("MAL sign-in failed", reason=error.reason)
            raise
        with self._lock:
            self._store.save(
                self._issued(
                    {
                        "client_id": client_id,
                        "grant_type": "authorization_code",
                        "code": code,
                        "code_verifier": verifier,
                        "redirect_uri": CALLBACK_URL,
                    },
                    refused=MalSignInError(SignInFailure.CODE_REFUSED),
                )
            )
            self._renewal_after = 0.0
            self._unsaved = None
        logger.info("MAL sign-in completed")

    def sign_out(self) -> None:
        """Forget the stored token pair."""
        with self._lock:
            self._store.clear()
            self._unsaved = None
        logger.info("MAL sign-in forgotten")

    def signed_in(self) -> bool:
        """Return whether a usable token pair is known, without asking MAL."""
        with self._lock:
            try:
                return self._known() is not None
            except MalLoginRequiredError:
                return False

    def send(
        self,
        method: str,
        url: str,
        *,
        params: Mapping[str, str] | None = None,
        form: Mapping[str, str] | None = None,
    ) -> httpx.Response:
        """Return the 200 answer to one signed-in request, renewing a rejected token once."""
        with self._lock:
            token: MalToken = self._current()
            response: httpx.Response = self._connection.send(
                method, url, params=params, form=form, access_token=token.access
            )
            if response.status_code == HTTPStatus.UNAUTHORIZED:
                token = self._renewed(token)
                response = self._connection.send(method, url, params=params, form=form, access_token=token.access)
        if response.status_code == HTTPStatus.UNAUTHORIZED:
            raise _login_required()
        if response.status_code in _REFUSAL_STATUSES:
            logger.warning("MAL refused a request", method=method, status=response.status_code)
            raise MalRefusedError(response.status_code)
        _check_ok(response, method)
        return response

    def _browser_code(
        self,
        client_id: str,
        verifier: str,
        cancelled: threading.Event,
        open_browser: Callable[[str], bool],
        timeout_s: float,
    ) -> str:
        state: str = secrets.token_urlsafe(_STATE_BYTES)
        query: httpx.QueryParams = httpx.QueryParams(
            {
                "response_type": "code",
                "client_id": client_id,
                "code_challenge": verifier,
                "code_challenge_method": "plain",
                "state": state,
                "redirect_uri": CALLBACK_URL,
            }
        )
        try:
            callback: SignInCallback = SignInCallback(state)
        except OSError as error:
            raise MalSignInError(SignInFailure.PORT_BUSY) from error
        with callback:
            try:
                opened: bool = open_browser(f"{_AUTHORIZE_URL}?{query}")
            except webbrowser.Error:
                opened = False
            if not opened:
                raise MalSignInError(SignInFailure.BROWSER_FAILED)
            return callback.wait(cancelled, timeout_s)

    def _current(self) -> MalToken:
        token: MalToken | None = self._known()
        if token is None:
            raise _login_required()
        self._save_renewed()
        now: float = self._clock()
        if token.expires_at - now > _RENEWAL_MARGIN_S or now < self._renewal_after:
            return token
        try:
            return self._renewed(token)
        except MalError as error:
            self._renewal_after = now + _RENEWAL_RETRY_S
            logger.warning("Early MAL token renewal failed", code=error.context.code)
            return token

    def _known(self) -> MalToken | None:
        if self._unsaved is None:
            return self._store.load()
        try:
            stored: MalToken | None = self._store.load()
        except MalLoginRequiredError, MalStorageError:
            return self._unsaved.renewed
        if stored == self._unsaved.replaced:
            return self._unsaved.renewed
        self._unsaved = None
        return stored

    def _save_renewed(self) -> None:
        if self._unsaved is None:
            return
        try:
            self._store.save(self._unsaved.renewed)
        except MalStorageError:
            logger.warning("Renewed MAL token stays in memory until it can be saved")
        else:
            self._unsaved = None

    def _renewed(self, token: MalToken) -> MalToken:
        try:
            renewed: MalToken = self._issued(
                {"grant_type": "refresh_token", "refresh_token": token.refresh}, refused=_login_required()
            )
        except MalLoginRequiredError:
            known: MalToken | None = self._known()
            if known is None or known == token:
                raise
            logger.info("MAL token renewed by another session taken from its file")
            return known
        self._unsaved = _Unsaved(renewed, token if self._unsaved is None else self._unsaved.replaced)
        self._save_renewed()
        logger.info("MAL token renewed")
        return renewed

    def _issued(self, grant: Mapping[str, str], *, refused: MalError) -> MalToken:
        response: httpx.Response = self._connection.send(
            "POST", _TOKEN_URL, form={"client_id": self._client_id(), **grant}
        )
        if response.status_code in {HTTPStatus.BAD_REQUEST, HTTPStatus.UNAUTHORIZED}:
            logger.warning("MAL refused to issue a token", status=response.status_code)
            raise refused
        _check_ok(response, "POST")
        match json_object(response):
            case {
                "access_token": str() as access,
                "refresh_token": str() as refresh,
                "expires_in": int() as expires_in,
            }:
                try:
                    return MalToken(access, refresh, self._clock() + expires_in)
                except ValueError:
                    pass
        message: str = "MyAnimeList returned an unusable token"
        raise MalUnavailableError(message)


def _check_ok(response: httpx.Response, method: str) -> None:
    if response.status_code != HTTPStatus.OK:
        logger.warning("Unexpected MAL answer", method=method, status=response.status_code)
        message: str = f"MyAnimeList answered with HTTP {response.status_code}"
        raise MalUnavailableError(message)


def _login_required() -> MalLoginRequiredError:
    return MalLoginRequiredError("The MyAnimeList sign-in is missing or no longer valid")
