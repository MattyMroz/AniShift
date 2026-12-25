"""Read, change and search the owner's MyAnimeList lists."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from types import MappingProxyType
from typing import Final

import httpx

from anishift.services.mal.auth import MalSession
from anishift.services.mal.connection import json_object
from anishift.services.mal.errors import MalError, MalRefusedError, MalUnavailableError, MalUnconfirmedError
from anishift.services.mal.types import (
    MalAnswer,
    MalChange,
    MalEntry,
    MalKind,
    MalListed,
    MalSeason,
    MalStatus,
    MalTitle,
)
from anishift.utils.logger import get_logger

__all__ = ["MalClient"]

logger = get_logger(__name__)

# ── Constants ─────────────────────────────────────────────────────────────────

_API_URL: Final[str] = "https://api.myanimelist.net/v2"
"""Root of the MAL API; a page link outside it is refused, because the request carries the token."""

_PAGE_LIMIT: Final[str] = "1000"
"""Entries in one list page, the largest number MAL allows."""

_SEARCH_LIMIT: Final[str] = "25"
"""Titles in one search answer."""

_NOT_FOUND: Final[int] = 404
"""Status with which MAL may answer the removal of an entry that is not on the list."""

_COMMON_FIELDS: Final[str] = "mean,genres,start_date,end_date,media_type,status,alternative_titles,main_picture"
"""Title fields that both kinds have."""


# ── Types ─────────────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class _Names:
    title_fields: str
    list_fields: str
    parts: str
    airing: str
    progress: str
    written_progress: str
    repeating: str
    statuses: Mapping[MalStatus, str]


_NAMES: Final[Mapping[MalKind, _Names]] = MappingProxyType(
    {
        MalKind.ANIME: _Names(
            title_fields=f"num_episodes,start_season,studios,{_COMMON_FIELDS}",
            list_fields="list_status{status,score,num_episodes_watched,is_rewatching,updated_at}",
            parts="num_episodes",
            airing="currently_airing",
            progress="num_episodes_watched",
            written_progress="num_watched_episodes",
            repeating="is_rewatching",
            statuses={
                MalStatus.CURRENT: "watching",
                MalStatus.COMPLETED: "completed",
                MalStatus.ON_HOLD: "on_hold",
                MalStatus.DROPPED: "dropped",
                MalStatus.PLANNED: "plan_to_watch",
            },
        ),
        MalKind.MANGA: _Names(
            title_fields=f"num_chapters,num_volumes,{_COMMON_FIELDS}",
            list_fields="list_status",
            parts="num_chapters",
            airing="currently_publishing",
            progress="num_chapters_read",
            written_progress="num_chapters_read",
            repeating="is_rereading",
            statuses={
                MalStatus.CURRENT: "reading",
                MalStatus.COMPLETED: "completed",
                MalStatus.ON_HOLD: "on_hold",
                MalStatus.DROPPED: "dropped",
                MalStatus.PLANNED: "plan_to_read",
            },
        ),
    }
)
"""MAL names of the fields and statuses of each kind."""


# ── Lists ─────────────────────────────────────────────────────────────────────


class MalClient:
    """Talk to the MAL lists of the owner signed in to *session*."""

    def __init__(self, session: MalSession) -> None:
        self._session: MalSession = session

    def account_id(self) -> int:
        """Return the MAL number of the signed-in account."""
        body: Mapping[str, object] = json_object(self._session.send("GET", f"{_API_URL}/users/@me"))
        return _identifier(body.get("id"))

    def entries(self, kind: MalKind) -> MalAnswer[tuple[MalEntry, ...]]:
        """Return the whole list in title order; a failure of any page is a failure of the whole read."""
        entries: dict[int, MalEntry] = {}
        url: str | None = f"{_API_URL}/users/@me/{kind}list"
        params: dict[str, str] | None = {
            "fields": f"{_NAMES[kind].list_fields},{_NAMES[kind].title_fields}",
            "sort": f"{kind}_title",
            "limit": _PAGE_LIMIT,
            "nsfw": "true",
        }
        read: set[str] = set()
        while url is not None:
            read.add(url)
            response: httpx.Response = self._session.send("GET", url, params=params)
            body: Mapping[str, object] = json_object(response)
            for node, listed in _rows(body):
                if listed is None:
                    raise _unusable()
                entry: MalEntry = _entry(kind, node, listed)
                entries[entry.title.mal_id] = entry
            url, params = _next_page(body), None
            if url in read:
                raise _unusable()
        logger.info("MAL list read", kind=kind, count=len(entries), pages=len(read))
        return MalAnswer(tuple(entries.values()), _server_time(response))

    def entry(self, kind: MalKind, mal_id: int) -> MalAnswer[MalEntry]:
        """Return one title with its current list state."""
        response: httpx.Response = self._session.send(
            "GET", f"{_API_URL}/{kind}/{mal_id}", params={"fields": f"my_list_status,{_NAMES[kind].title_fields}"}
        )
        node: Mapping[str, object] = json_object(response)
        return MalAnswer(_entry(kind, node, node.get("my_list_status")), _server_time(response))

    def save(self, kind: MalKind, mal_id: int, change: MalChange) -> MalAnswer[MalEntry]:
        """Add or change one entry and return it as MAL keeps it, because MAL silently cuts too high progress."""
        self._session.send("PATCH", _entry_url(kind, mal_id), form=_form(kind, change))
        try:
            answer: MalAnswer[MalEntry] = self.entry(kind, mal_id)
        except MalError as error:
            logger.warning("MAL entry saved but not read back", kind=kind, code=error.context.code)
            message: str = "MyAnimeList accepted the change, but the entry could not be read back"
            raise MalUnconfirmedError(message) from error
        if answer.value.listed is None:
            raise _unusable()
        logger.info("MAL entry saved", kind=kind)
        return answer

    def delete(self, kind: MalKind, mal_id: int) -> None:
        """Remove one entry; an entry that is not on the list counts as removed."""
        try:
            self._session.send("DELETE", _entry_url(kind, mal_id))
        except MalRefusedError as error:
            if error.status != _NOT_FOUND:
                raise
        logger.info("MAL entry removed", kind=kind)

    def search(self, kind: MalKind, text: str) -> tuple[MalEntry, ...]:
        """Return the titles matching *text*, each with its list state; light novels come with the manga."""
        response: httpx.Response = self._session.send(
            "GET",
            f"{_API_URL}/{kind}",
            params={
                "q": text,
                "limit": _SEARCH_LIMIT,
                "nsfw": "true",
                "fields": f"my_list_status,{_NAMES[kind].title_fields}",
            },
        )
        return tuple(_entry(kind, node, node.get("my_list_status")) for node, _ in _rows(json_object(response)))


def _entry_url(kind: MalKind, mal_id: int) -> str:
    return f"{_API_URL}/{kind}/{mal_id}/my_list_status"


def _form(kind: MalKind, change: MalChange) -> dict[str, str]:
    names: _Names = _NAMES[kind]
    if change.volumes is not None and kind is MalKind.ANIME:
        message: str = "An anime entry has no volumes"
        raise ValueError(message)
    values: dict[str, object] = {
        "status": None if change.status is None else names.statuses[change.status],
        "score": change.score,
        names.written_progress: change.progress,
        "num_volumes_read": change.volumes,
    }
    form: dict[str, str] = {name: str(value) for name, value in values.items() if value is not None}
    if not form:
        message = "The change names no field"
        raise ValueError(message)
    return form


# ── Answers ───────────────────────────────────────────────────────────────────


def _rows(body: Mapping[str, object]) -> list[tuple[Mapping[str, object], object]]:
    data: object = body.get("data")
    if not isinstance(data, list):
        raise _unusable()
    rows: list[tuple[Mapping[str, object], object]] = []
    for row in data:
        node: object = row.get("node") if isinstance(row, Mapping) else None
        if not isinstance(node, Mapping):
            raise _unusable()
        rows.append((node, row.get("list_status")))
    return rows


def _next_page(body: Mapping[str, object]) -> str | None:
    paging: object = body.get("paging")
    if not isinstance(paging, Mapping):
        raise _unusable()
    url: object = paging.get("next")
    if url is None:
        return None
    if not isinstance(url, str) or not url.startswith(f"{_API_URL}/"):
        raise _unusable()
    return url


def _entry(kind: MalKind, node: Mapping[str, object], listed: object) -> MalEntry:
    names: _Names = _NAMES[kind]
    name: object = node.get("title")
    if not isinstance(name, str) or not name:
        raise _unusable()
    title: MalTitle = MalTitle(
        kind=kind,
        mal_id=_identifier(node.get("id")),
        name=name,
        other_names=_other_names(node.get("alternative_titles")),
        english=_english(node.get("alternative_titles")),
        media_type=_text(node.get("media_type")),
        parts=_number(node.get(names.parts)) or None,
        volumes=_number(node.get("num_volumes")) or None,
        mean=_mean(node.get("mean")),
        genres=_item_names(node.get("genres")),
        studios=_item_names(node.get("studios")),
        season=_season(node.get("start_season")),
        start_date=_text(node.get("start_date")),
        end_date=_text(node.get("end_date")),
        airing=node.get("status") == names.airing,
        picture_url=_picture(node.get("main_picture")),
    )
    return MalEntry(title, _listed(names, listed))


def _listed(names: _Names, listed: object) -> MalListed | None:
    if listed is None:
        return None
    if not isinstance(listed, Mapping):
        raise _unusable()
    repeating: object = listed.get(names.repeating)
    return MalListed(
        status=next((status for status, name in names.statuses.items() if name == listed.get("status")), None),
        score=_number(listed.get("score")),
        progress=_number(listed.get(names.progress)),
        volumes=_number(listed.get("num_volumes_read")),
        repeating=repeating if isinstance(repeating, bool) else None,
        updated_at=_moment(listed.get("updated_at")),
    )


def _identifier(value: object) -> int:
    number: int | None = _number(value)
    if not number:
        raise _unusable()
    return number


def _number(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _mean(value: object) -> float | None:
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else None


def _other_names(value: object) -> tuple[str, ...]:
    if not isinstance(value, Mapping):
        return ()
    synonyms: object = value.get("synonyms")
    names: list[object] = [value.get("en"), value.get("ja"), *(synonyms if isinstance(synonyms, list) else ())]
    return tuple(dict.fromkeys(name for name in names if isinstance(name, str) and name))


def _english(value: object) -> str | None:
    return _text(value.get("en")) if isinstance(value, Mapping) else None


def _item_names(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    names: list[str | None] = [_text(item.get("name")) for item in value if isinstance(item, Mapping)]
    return tuple(name for name in names if name is not None)


def _season(value: object) -> MalSeason | None:
    match value:
        case {"year": int() as year, "season": str() as name}:
            return MalSeason(year, name)
        case _:
            return None


def _picture(value: object) -> str | None:
    if not isinstance(value, Mapping):
        return None
    return _text(value.get("large")) or _text(value.get("medium"))


def _moment(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        moment: datetime = datetime.fromisoformat(value)
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def _server_time(response: httpx.Response) -> datetime | None:
    try:
        moment: datetime = parsedate_to_datetime(response.headers.get("date", ""))
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def _unusable() -> MalUnavailableError:
    return MalUnavailableError("MyAnimeList returned an unusable answer")
