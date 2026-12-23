"""Draw the Lista tab: status filters, the table beside one cover and one sentence about every state."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from types import MappingProxyType
from typing import Final

from rich.text import Text

from anishift.application.mal_list.types import ListConnection, ListRow, ListStatus
from anishift.cli.interactive.actions import PANEL_ACTIONS, ScreenActions, footer_segments
from anishift.cli.interactive.anime_state import AnimeRow, AnimeScreen, AnimeSnapshot
from anishift.cli.interactive.anime_view import AnimeFrame, fit, highlighted_row, render_anime, shown_rows
from anishift.cli.interactive.native_image import NATIVE_IMAGE_ANCHOR
from anishift.cli.interactive.pointer import Click, ClickKind, mark_target
from anishift.cli.interactive.state_texts import date_time, safe_text
from anishift.services.mal import MalListed, MalStatus, MalTitle

__all__ = [
    "FILTER_KEY",
    "FILTER_LABELS",
    "LOGIN_PATH",
    "ListFilter",
    "ListModel",
    "ListOrder",
    "ListPainted",
    "column_widths",
    "list_actions",
    "render_list",
    "state_line",
]

# ── Constants ─────────────────────────────────────────────────────────────────

FILTER_KEY: Final[str] = "mal_filter:"
"""Prefix of the key a click on a filter sends, followed by the filter value."""

_SORT_KEY: Final[str] = "text:t"
"""Key a click on the sort name sends."""

_TITLE_CAP: Final[int] = 60
"""Widest title cell of the table, so one very long title does not stretch every row."""

_FULL_TITLE_FROM: Final[int] = 40
"""Title width from which the line under the table repeats the whole title, because the table may cut it."""

_NONE: Final[str] = "–"
"""Shown for a value MyAnimeList does not have."""

_SEASONS: Final[Mapping[str, str]] = MappingProxyType(
    {"winter": "Zima", "spring": "Wiosna", "summer": "Lato", "fall": "Jesień"}
)
"""Polish names of the MAL seasons."""

_TYPES: Final[Mapping[str, str]] = MappingProxyType(
    {"tv": "TV", "ova": "OVA", "ona": "ONA", "movie": "Movie", "special": "Special", "music": "Music"}
)
"""MAL media types in the spelling of the MAL site."""

_UNKNOWN_TYPE: Final[str] = "unknown"
"""Media type with which MAL says that it has none."""

LOGIN_PATH: Final[str] = "U → Połączenia → MyAnimeList"
"""Where the owner signs in, named by every state that needs a sign-in."""


class ListFilter(StrEnum):
    """Which entries the table shows."""

    ALL = "all"
    CURRENT = MalStatus.CURRENT.value
    COMPLETED = MalStatus.COMPLETED.value
    ON_HOLD = MalStatus.ON_HOLD.value
    DROPPED = MalStatus.DROPPED.value
    PLANNED = MalStatus.PLANNED.value


class ListOrder(StrEnum):
    """Order of the table."""

    UPDATED = "updated"
    TITLE = "title"
    SCORE = "score"
    AIRED = "aired"
    SEASON = "season"
    REMAINING = "remaining"


FILTER_LABELS: Final[Mapping[ListFilter, str]] = MappingProxyType(
    {
        ListFilter.ALL: "Wszystko",
        ListFilter.CURRENT: "Oglądam",
        ListFilter.COMPLETED: "Obejrzane",
        ListFilter.ON_HOLD: "Odłożone",
        ListFilter.DROPPED: "Porzucone",
        ListFilter.PLANNED: "Planowane",
    }
)
"""Polish name of every filter."""

_ORDER_LABELS: Final[Mapping[ListOrder, str]] = MappingProxyType(
    {
        ListOrder.UPDATED: "ostatnio zmienione",
        ListOrder.TITLE: "tytuł",
        ListOrder.SCORE: "ocena",
        ListOrder.AIRED: "data emisji",
        ListOrder.SEASON: "sezon",
        ListOrder.REMAINING: "ile odcinków zostało",
    }
)
"""Polish name of every order."""


# ── Types ─────────────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class ListModel:
    """Everything one frame of the Lista tab shows."""

    chosen: ListFilter
    counts: Mapping[ListFilter, int]
    order: ListOrder
    entries: Sequence[ListRow]
    widths: tuple[int, ...]
    cursor: int = 0
    offset: int = 0
    follow: bool = True
    hovered: int | None = None
    query: str = ""
    field: Text | None = None
    empty: str = ""
    state: str = ""
    cover: tuple[int, int] | None = None
    stored: frozenset[int] = frozenset()


@dataclass(frozen=True, slots=True)
class ListPainted:
    """One painted frame with the window of entries it shows and the title whose cover it places."""

    text: Text
    offset: int
    visible: int
    cover_id: int | None


# ── Values ────────────────────────────────────────────────────────────────────


def _progress(title: MalTitle, listed: MalListed | None) -> str:
    seen: int = 0 if listed is None else listed.progress or 0
    return f"{seen} / {title.parts or '?'}"


def _score(listed: MalListed | None) -> str:
    return f"★{listed.score}" if listed is not None and listed.score else _NONE


def _season(title: MalTitle) -> str:
    if title.season is None:
        return _NONE
    return f"{_SEASONS.get(title.season.name, title.season.name.title())} {title.season.year}"


def _type(title: MalTitle) -> str:
    if title.media_type is None or title.media_type == _UNKNOWN_TYPE:
        return _NONE
    return _TYPES.get(title.media_type, title.media_type.replace("_", " ").title())


def _mean(title: MalTitle) -> str:
    return _NONE if title.mean is None else f"{title.mean:.2f}"


def _cells(row: ListRow) -> tuple[str, ...]:
    title: MalTitle = row.title
    return (
        fit(safe_text(title.name), _TITLE_CAP),
        _mean(title),
        _score(row.listed),
        _progress(title, row.listed),
        _season(title),
        _type(title),
    )


def column_widths(entries: Sequence[ListRow]) -> tuple[int, ...]:
    """Return the cells each column needs over all *entries*, so scrolling never moves a column."""
    widths: list[int] = [0] * 6
    for row in entries:
        for position, value in enumerate(_cells(row)):
            widths[position] = max(widths[position], Text(value).cell_len)
    return tuple(widths)


def _anime_row(row: ListRow) -> AnimeRow:
    name, mean, score, progress, season, kind = _cells(row)
    return AnimeRow(
        str(row.title.mal_id),
        name,
        mean=mean,
        score=score,
        progress=progress,
        date=season,
        kind=kind,
    )


def _detail(row: ListRow) -> str:
    name: str = safe_text(row.title.name)
    genres: str = safe_text(", ".join(row.title.genres))
    full: str = name if Text(name).cell_len > _FULL_TITLE_FROM else ""
    return " · ".join(part for part in (full, genres) if part)


# ── Lines ─────────────────────────────────────────────────────────────────────


def _filters(chosen: ListFilter, counts: Mapping[ListFilter, int], width: int) -> Text:
    for counted in (tuple(ListFilter), (chosen,)):
        line: Text = Text()
        for value in ListFilter:
            label: str = FILTER_LABELS[value]
            if value in counted:
                label = f"{label} {counts.get(value, 0)}"
            if line:
                line.append(" · ", style="gray")
            line.append(label, style="brand_accent" if value is chosen else "gray")
            mark_target(line, len(line) - len(label), len(line), Click(ClickKind.KEY, key=f"{FILTER_KEY}{value}"))
        if line.cell_len <= width:
            return line
    shown: str = f"{FILTER_LABELS[chosen]} {counts.get(chosen, 0)}"
    order: tuple[ListFilter, ...] = tuple(ListFilter)
    place: int = order.index(chosen)
    compact: Text = Text(f"← {shown} ({place + 1}/{len(order)}) →", style="brand_accent")
    mark_target(compact, 0, 1, Click(ClickKind.KEY, key=f"{FILTER_KEY}{order[place - 1]}"))
    after: ListFilter = order[(place + 1) % len(order)]
    mark_target(compact, len(compact) - 1, len(compact), Click(ClickKind.KEY, key=f"{FILTER_KEY}{after}"))
    return compact


def _order_line(order: ListOrder, query: str) -> Text:
    name: str = f"Sortowanie: {_ORDER_LABELS[order]}"
    line: Text = Text(name, style="gray")
    mark_target(line, 0, len(line), Click(ClickKind.KEY, key=_SORT_KEY))
    if query:
        line.append(f" · Szukasz: {safe_text(query)}", style="brand_accent")
    return line


def _plural(count: int) -> str:
    if count == 1:
        return "1 zmiana czeka"
    if count % 10 in {2, 3, 4} and count % 100 not in {12, 13, 14}:
        return f"{count} zmiany czekają"
    return f"{count} zmian czeka"


def _copy(read_at: datetime | None) -> str:
    return "" if read_at is None else f"kopia z {date_time(read_at)}"


def _signed_out_line(*, has_client_id: bool) -> str:
    if not has_client_id:
        return "Brak identyfikatora aplikacji MyAnimeList · dodaj ANISHIFT_MAL_CLIENT_ID do .env"
    return f"Niezalogowany do MyAnimeList · zaloguj: {LOGIN_PATH}"


def _connection_line(status: ListStatus, read_at: datetime | None, *, has_client_id: bool, now: datetime) -> str:
    match status.connection:
        case ListConnection.SIGNED_OUT:
            return _signed_out_line(has_client_id=has_client_id)
        case ListConnection.LOGIN_REQUIRED:
            return " · ".join(part for part in (f"Zaloguj ponownie: {LOGIN_PATH}", _copy(read_at)) if part)
        case ListConnection.OTHER_ACCOUNT:
            return "Czekają zmiany z innego konta MyAnimeList · nic nie jest wysyłane"
        case ListConnection.OFFLINE:
            return " · ".join(part for part in ("Bez sieci", _copy(read_at)) if part)
        case ListConnection.PAUSED if status.paused_until is not None:
            left: int = max(int((status.paused_until - now).total_seconds() + 0.999), 0)
            return f"MyAnimeList wstrzymał zapytania · wznowienie za {left // 60}:{left % 60:02d}"
        case _:
            return ""


def state_line(
    status: ListStatus | None,
    read_at: datetime | None,
    *,
    has_client_id: bool,
    now: datetime,
    problem: str = "",
) -> str:
    """Return the sentence about the connection, the reading and the waiting changes, empty when all is well."""
    if status is None:
        return problem
    parts: list[str] = [_connection_line(status, read_at, has_client_id=has_client_id, now=now)]
    if status.reading and read_at is not None:
        parts.append("Odświeżam…")
    if status.waiting:
        parts.append(_plural(status.waiting))
    parts.append(problem)
    return " · ".join(part for part in parts if part)


def list_actions() -> ScreenActions:
    """Return the actions of the Lista tab."""
    return ScreenActions((("F", "filtr"), ("T", "sortowanie"), ("/", "szukaj"), ("R", "odśwież")), PANEL_ACTIONS)


# ── Frame ─────────────────────────────────────────────────────────────────────


def render_list(model: ListModel, columns: int, rows: int, now: float) -> ListPainted:
    """Paint the tab in *columns* x *rows*, building only the rows of the shown window."""
    heading: Text = _filters(model.chosen, model.counts, max(columns - 4, 1))
    controls: tuple[str, ...] = footer_segments(list_actions())
    total: int = len(model.entries)
    probe: AnimeSnapshot = AnimeSnapshot(
        AnimeScreen.LIST if total else AnimeScreen.DETAILS,
        "",
        controls=controls,
        heading=heading,
        subheading=_order_line(model.order, "" if model.field is not None else model.query),
        notice=model.state,
        editing_range=model.field is not None,
        field_label="Szukaj",
        rendered_field=model.field,
        widths=model.widths,
    )
    if not total:
        empty: AnimeRow = AnimeRow("empty", model.empty, navigable=False)
        blank: AnimeFrame = render_anime(replace(probe, items=(empty,)), columns, rows, now)
        return ListPainted(blank.text, 0, 0, None)
    fill: bool = total > shown_rows(probe, columns, rows)
    visible: int = max(shown_rows(replace(probe, fill=fill), columns, rows), 1)
    offset: int = min(model.offset, max(total - visible, 0))
    cursor: int = min(model.cursor, total - 1)
    if model.follow:
        offset = max(min(offset, cursor), cursor - visible + 1)
    window: Sequence[ListRow] = model.entries[offset : offset + visible]
    covers: tuple[int | None, ...] = tuple(
        row.title.mal_id if row.title.mal_id in model.stored else None for row in window
    )
    highlight: int | None = highlighted_row(model.hovered, cursor - offset, range(len(window)), covers)
    notice: str = "\n".join(part for part in (_detail(model.entries[cursor]), model.state) if part)
    frame: AnimeFrame = render_anime(
        replace(
            probe,
            items=tuple(map(_anime_row, window)),
            cursor=cursor - offset,
            notice=notice,
            fill=fill,
            cover=model.cover,
            highlight=highlight,
        ),
        columns,
        rows,
        now,
    )
    followed: int = offset if highlight is None else min(max(offset + highlight, 0), total - 1)
    mal_id: int = model.entries[followed].title.mal_id
    shown: bool = NATIVE_IMAGE_ANCHOR in frame.text.plain and mal_id in model.stored
    return ListPainted(frame.text, offset, visible, mal_id if shown else None)
