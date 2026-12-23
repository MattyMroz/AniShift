"""The ``list_*`` commands of the local control channel."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, replace
from typing import Final

from anishift.application.control_views import decode_view, encode_view
from anishift.application.mal_list.rules import matches
from anishift.application.mal_list.service import MalList
from anishift.application.mal_list.types import EntryEdit, ListPage, ListRow, MalListError
from anishift.errors import WorkflowError
from anishift.platform.local_control import ControlErrorCode, ControlRequest, ControlResponse
from anishift.services.mal import MalKind, MalStatus
from anishift.utils.logger import get_logger

__all__ = ["LIST_PREFIX", "ListCommands"]

logger = get_logger(__name__)

# ── Constants ─────────────────────────────────────────────────────────────────

LIST_PREFIX: Final[str] = "list_"
"""Beginning of the name of every command about the MyAnimeList list."""

_CHANGE_KINDS: Final[frozenset[str]] = frozenset({"list_change", "list_add", "list_remove"})
"""Commands whose repeated identifier returns the first answer, because a second +1 would count twice."""

_ANSWER_LIMIT: Final[int] = 256
"""Remembered answers of change commands."""


# ── Types ─────────────────────────────────────────────────────────────────────


class _InvalidPayloadError(WorkflowError):
    pass


@dataclass(frozen=True, slots=True)
class _Show:
    kind: MalKind
    status: MalStatus | None = None
    search: str = ""


@dataclass(frozen=True, slots=True)
class _Find:
    kind: MalKind
    text: str


@dataclass(frozen=True, slots=True)
class _Refresh:
    kinds: tuple[MalKind, ...] = tuple(MalKind)


@dataclass(frozen=True, slots=True)
class _Entry:
    kind: MalKind
    mal_id: int


@dataclass(frozen=True, slots=True)
class _Change:
    kind: MalKind
    mal_id: int
    edit: EntryEdit


@dataclass(frozen=True, slots=True)
class _SignOut:
    discard: int = 0


# ── Commands ──────────────────────────────────────────────────────────────────


class ListCommands:
    """Translate control requests to calls of the list, on the thread of the connection that asked."""

    def __init__(self, mal_list: MalList) -> None:
        self._list: MalList = mal_list
        self._answers: OrderedDict[str, ControlResponse] = OrderedDict()

    def handle(self, request: ControlRequest) -> ControlResponse:
        """Answer one ``list_*`` request; a slow MAL holds back only the connection that asked."""
        known: ControlResponse | None = self._answers.get(request.command_id)
        if known is not None:
            return known
        try:
            result: dict[str, object] | None = self._perform(request)
        except MalListError as error:
            logger.info("A MAL list command was refused", command_kind=request.kind, reason=error.reason)
            return ControlResponse.refused(
                ControlErrorCode.REFUSED, str(error), error.reason.value, details=error.details
            )
        except _InvalidPayloadError as error:
            return ControlResponse.refused(ControlErrorCode.INVALID_PAYLOAD, str(error))
        if result is None:
            return ControlResponse.refused(ControlErrorCode.UNKNOWN_COMMAND, "The resident does not know this command")
        response: ControlResponse = ControlResponse.succeeded(result)
        if request.kind in _CHANGE_KINDS:
            self._answers[request.command_id] = response
            while len(self._answers) > _ANSWER_LIMIT:
                self._answers.popitem(last=False)
        return response

    def _perform(self, request: ControlRequest) -> dict[str, object] | None:  # noqa: PLR0911
        match request.kind:
            case "list_status":
                return self._status()
            case "list_show":
                return self._show(_asked(_Show, request))
            case "list_find":
                find: _Find = _asked(_Find, request)
                return {"entries": [encode_view(row) for row in self._list.find(find.kind, find.text)]}
            case "list_refresh":
                self._list.refresh(_asked(_Refresh, request).kinds)
                return self._status()
            case "list_change":
                change: _Change = _asked(_Change, request)
                return self._changed(self._list.change((change.kind, change.mal_id), change.edit))
            case "list_add":
                addition: _Change = _asked(_Change, request)
                return self._changed(self._list.add((addition.kind, addition.mal_id), addition.edit))
            case "list_remove":
                removed: _Entry = _asked(_Entry, request)
                self._list.remove((removed.kind, removed.mal_id))
                return self._changed(None)
            case "list_login":
                self._list.sign_in()
                return self._status()
            case "list_login_cancel":
                self._list.cancel_sign_in()
                return self._status()
            case "list_logout":
                self._list.sign_out(_asked(_SignOut, request).discard)
                return self._status()
            case _:
                return None

    def _status(self) -> dict[str, object]:
        return encode_view(self._list.status())

    def _show(self, asked: _Show) -> dict[str, object]:
        page: ListPage = self._list.show(asked.kind)
        chosen: tuple[ListRow, ...] = tuple(
            row
            for row in page.entries
            if (asked.status is None or (row.listed is not None and row.listed.status is asked.status))
            and (not asked.search or matches(row.title, asked.search))
        )
        return encode_view(replace(page, entries=chosen))

    def _changed(self, row: ListRow | None) -> dict[str, object]:
        return {
            "entry": None if row is None else encode_view(row),
            "revision": self._list.revision,
            "waiting": self._list.waiting,
            "connection": self._list.connection.value,
        }


def _asked[T](model: type[T], request: ControlRequest) -> T:
    try:
        return decode_view(model, dict(request.payload))
    except ValueError:
        message: str = "The list command has missing or invalid values"
        raise _InvalidPayloadError(message) from None
