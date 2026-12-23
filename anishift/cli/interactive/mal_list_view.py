"""Draw the Lista tab: status filters, the table beside one cover and one sentence about every state."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from functools import lru_cache
from types import MappingProxyType
from typing import Final

from rich.cells import cell_len
from rich.text import Text

from anishift.application import (
    ListConnection,
    ListRow,
    ListStatus,
    LocalFacts,
    MalListed,
    MalStatus,
    MalTitle,
    entry_title,
)
from anishift.cli.interactive.actions import PANEL_ACTIONS, Action, ScreenActions, footer_segments
from anishift.cli.interactive.anime_state import AnimeRow, AnimeScreen, AnimeSnapshot
from anishift.cli.interactive.anime_view import AnimeFrame, fit, highlighted_row, notice_lines, render_anime, shown_rows
from anishift.cli.interactive.menu import pack_keys
from anishift.cli.interactive.native_image import NATIVE_IMAGE_ANCHOR
from anishift.cli.interactive.pointer import Click, ClickKind, mark_inert, mark_target
from anishift.cli.interactive.state_texts import date_time, safe_text
from anishift.text.plural import plural

__all__ = [
    "FILTER_KEY",
    "FILTER_LABELS",
    "LOGIN_PATH",
    "MINUS",
    "ListFilter",
    "ListModel",
    "ListOrder",
    "ListPainted",
    "column_widths",
    "found_actions",
    "list_actions",
    "progress_text",
    "render_list",
    "shown_name",
    "state_parts",
]

# ── Constants ─────────────────────────────────────────────────────────────────

FILTER_KEY: Final[str] = "mal_filter:"
"""Prefix of the key a click on a filter sends, followed by the filter value."""

_SORT_KEY: Final[str] = "text:t"
"""Key a click on the sort name sends."""

_TITLE_CAP: Final[int] = 48
"""Widest title cell of the table, so one very long title does not stretch every row."""

_NAMES_KEPT: Final[int] = 8192
"""Title cells kept in memory, because every filter, order and change measures the whole list again."""

_STATE_KEPT: Final[int] = 2
"""Parts of the state that always stay: the connection with its next step, or with the waiting changes."""

_NONE: Final[str] = "–"
"""Shown for a value MyAnimeList does not have."""

_SEASONS: Final[Mapping[str, str]] = MappingProxyType(
    {"winter": "Zima", "spring": "Wiosna", "summer": "Lato", "fall": "Jesień"}
)
"""Polish names of the MAL seasons."""

_TYPES: Final[Mapping[str, str]] = MappingProxyType(
    {
        "tv": "TV",
        "ova": "OVA",
        "ona": "ONA",
        "movie": "Movie",
        "special": "Special",
        "tv_special": "TV Special",
        "music": "Music",
        "cm": "CM",
        "pv": "PV",
    }
)
"""MAL media types in the spelling of the MAL site."""

_UNKNOWN_TYPE: Final[str] = "unknown"
"""Media type with which MAL says that it has none."""

LOGIN_PATH: Final[str] = "U → Połączenia → MyAnimeList"
"""Where the owner signs in, named by every state that needs a sign-in."""

MINUS: Final[str] = "\u2212"
"""Minus sign, which a number key shows beside a plus of the same width."""

_VIEW_ACTIONS: Final[tuple[Action, ...]] = (("F", "filtr"), ("T", "sortowanie"), ("/", "szukaj"))
"""Actions that work without any entry shown."""

_ENTRY_ACTIONS: Final[tuple[Action, ...]] = (
    (f"+ {MINUS}", "odcinek"),
    ("1\u20130", "ocena"),
    ("C", "obejrzane"),
    ("Enter", "edytuj"),
    ("Space", "zaznacz"),
)
"""Actions on the entry under the cursor or on the marked ones."""

_DESCRIPTIONS: Final[Mapping[Action, str]] = MappingProxyType(
    {
        (f"+ {MINUS}", "odcinek"): "Zmienia liczbę obejrzanych odcinków o jeden; ostatni ustawia Obejrzane",
        ("1\u20130", "ocena"): "Ustawia ocenę od 1 do 10; klawisz 0 to 10",
        ("C", "obejrzane"): "Ustawia Obejrzane z pełną liczbą odcinków",
        ("Enter", "edytuj"): "Otwiera status, ocenę i odcinki wpisu albo zaznaczonych wpisów",
        ("Enter", "dodaj"): "Otwiera formularz nowego wpisu; na listę trafia dopiero po zapisie",
        ("Space", "zaznacz"): "Zaznacza wpis, żeby jeden klawisz zmienił kilka naraz",
        ("A", "wszystkie"): "Zaznacza albo odznacza wszystkie pokazane wpisy",
        ("/", "szukaj"): "Pokazuje tylko wpisy z wpisanym tekstem w nazwie",
        ("N", "dodaj"): "Szuka tytułu w MyAnimeList, żeby dodać go do listy",
        ("N", "szukaj"): "Szuka innego tytułu w MyAnimeList",
        ("D", "pobierz"): "Otwiera odcinki tytułu z zaznaczonymi trzema następnymi do obejrzenia",
        ("S", "subskrybuj"): "Otwiera wybór odcinków i dodaje subskrypcję tytułu",
        ("Del", "usuń z listy"): "Usuwa wpis z listy MyAnimeList po drugim naciśnięciu; tytuł spoza listy tylko ukrywa",
        ("Ctrl+Z", "cofnij"): "Cofa ostatnią zmianę zrobioną na Liście albo klawiszem E, także usunięcie",
    }
)
"""What the keys do on this tab, where some of them mean something else than on the others."""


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

    DEFAULT = "default"
    TITLE = "title"
    SCORE = "score"
    MEAN = "mean"
    AIRED = "aired"
    SEASON = "season"
    REMAINING = "remaining"
    UPDATED = "updated"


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
        ListOrder.DEFAULT: "domyślne",
        ListOrder.TITLE: "tytuł",
        ListOrder.SCORE: "ocena",
        ListOrder.MEAN: "średnia MAL",
        ListOrder.AIRED: "data emisji",
        ListOrder.SEASON: "sezon",
        ListOrder.REMAINING: "ile odcinków zostało",
        ListOrder.UPDATED: "ostatnio zmienione",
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
    actions: ScreenActions
    cursor: int = 0
    offset: int = 0
    follow: bool = True
    hovered: int | None = None
    query: str = ""
    field: Text | None = None
    empty: str = ""
    message: str = ""
    state: tuple[str, ...] = ()
    cover: tuple[int, int] | None = None
    stored: frozenset[int] = frozenset()
    marked: frozenset[int] = frozenset()
    found: str | None = None
    """Text searched for in all of MyAnimeList, whose results replace the owner's list."""
    asking: bool = False
    """Whether the open field takes a title to look for in all of MyAnimeList."""


@dataclass(frozen=True, slots=True)
class ListPainted:
    """One painted frame with the window of entries it shows and the title whose cover it places."""

    text: Text
    offset: int
    visible: int
    cover_id: int | None


# ── Values ────────────────────────────────────────────────────────────────────


def shown_name(title: MalTitle) -> str:
    """Return the name the table shows, English when MAL knows it, as every panel view names an anime."""
    return entry_title(title.english, title.name)


@lru_cache(maxsize=_NAMES_KEPT)
def _name_cell(name: str) -> str:
    return fit(safe_text(name), _TITLE_CAP)


def _mean(title: MalTitle) -> str:
    return _NONE if title.mean is None else f"{title.mean:.2f}"


def progress_text(title: MalTitle, listed: MalListed | None) -> str:
    """Return the watched episodes beside the length of the title."""
    return _NONE if listed is None else f"{listed.progress or 0}/{title.parts or '?'}"


def _downloaded(local: LocalFacts | None) -> str:
    return _NONE if local is None or local.downloaded is None else str(local.downloaded)


def _score(listed: MalListed | None) -> str:
    return str(listed.score) if listed is not None and listed.score else _NONE


def _season(title: MalTitle) -> str:
    if title.season is None:
        return _NONE
    return f"{_SEASONS.get(title.season.name, title.season.name.title())} {title.season.year}"


def _type(title: MalTitle) -> str:
    if title.media_type is None or title.media_type == _UNKNOWN_TYPE:
        return _NONE
    return _TYPES.get(title.media_type, title.media_type.replace("_", " ").title())


def _aired(title: MalTitle) -> str:
    first, last = (".".join(reversed((date or "").split("-"))) for date in (title.start_date, title.end_date))
    if first and last:
        return f"emisja {first}" if first == last else f"emisja {first}–{last}"
    if first:
        return f"emisja od {first}"
    return f"emisja do {last}" if last else ""


def _status(listed: MalListed | None) -> str:
    return _NONE if listed is None or listed.status is None else FILTER_LABELS[ListFilter(listed.status.value)]


def _cells(row: ListRow, *, found: bool = False) -> tuple[str, ...]:
    title: MalTitle = row.title
    return (
        _name_cell(shown_name(title)),
        _mean(title),
        _score(row.listed),
        progress_text(title, row.listed),
        _status(row.listed) if found else _downloaded(row.local),
        _season(title),
        _type(title),
    )


def column_widths(entries: Sequence[ListRow], *, found: bool = False) -> tuple[int, ...]:
    """Return the cells each column needs over all *entries*, so scrolling never moves a column."""
    cells: tuple[tuple[str, ...], ...] = tuple(_cells(row, found=found) for row in entries)
    return tuple(max(map(cell_len, column)) for column in zip(*cells, strict=True))


def _anime_row(row: ListRow) -> AnimeRow:
    title: MalTitle = row.title
    name, mean, score, progress, downloaded, season, kind = _cells(row)
    return AnimeRow(
        str(title.mal_id),
        name,
        mean=mean,
        score=score,
        progress=progress,
        ready=downloaded,
        date=season,
        kind=kind,
        status=_status(row.listed),
        eligible=row.listed is not None,
        detail=safe_text(shown_name(title)),
        original="" if shown_name(title) == title.name else safe_text(title.name),
        note=" · ".join(part for part in (_aired(title), safe_text(", ".join(title.genres))) if part),
    )


# ── Lines ─────────────────────────────────────────────────────────────────────


def _filters(chosen: ListFilter, counts: Mapping[ListFilter, int], width: int) -> Text:
    order: tuple[ListFilter, ...] = tuple(ListFilter)
    line: Text = _filter_line(order, chosen, counts)
    if line.cell_len <= width:
        return line
    half: int = len(order) // 2
    return Text("\n").join(_filter_line(part, chosen, counts) for part in (order[:half], order[half:]))


def _filter_line(shown: Sequence[ListFilter], chosen: ListFilter, counts: Mapping[ListFilter, int]) -> Text:
    line: Text = Text()
    for value in shown:
        label: str = f"{FILTER_LABELS[value]} {counts.get(value, 0)}"
        if line:
            line.append(" · ", style="gray")
        line.append(label, style="brand_accent" if value is chosen else "gray")
        mark_target(line, len(line) - len(label), len(line), Click(ClickKind.KEY, key=f"{FILTER_KEY}{value}"))
    return line


def _order_line(order: ListOrder, query: str, marked: int) -> Text:
    name: str = f"Sortowanie: {_ORDER_LABELS[order]}"
    line: Text = Text(name, style="gray")
    mark_target(line, 0, len(line), Click(ClickKind.KEY, key=_SORT_KEY))
    if query:
        line.append(f" · Szukasz: {safe_text(query)}", style="brand_accent")
    if marked:
        line.append(f" · Zaznaczone: {marked}", style="brand_accent")
    return line


def _headings(model: ListModel, width: int) -> tuple[Text, Text]:
    if model.found is None:
        query: str = "" if model.field is not None and not model.asking else model.query
        return _filters(model.chosen, model.counts, width), _order_line(model.order, query, len(model.marked))
    count: str = f"Wyniki: {len(model.entries)}" if model.entries else ""
    searched: Text = Text("Szukanie w MyAnimeList", style="gray")
    searched.append(f" · {safe_text(model.found)}", style="brand_accent")
    return searched, Text(count, style="gray")


def _plural(count: int) -> str:
    if count == 1:
        return "1 zmiana czeka"
    if count % 10 in {2, 3, 4} and count % 100 not in {12, 13, 14}:
        return f"{count} zmiany czekają"
    return f"{count} zmian czeka"


def _unpaired_text(count: int) -> str:
    return f"{count} {plural(count, 'pobrany tytuł', 'pobrane tytuły', 'pobranych tytułów')} bez pary z MAL"


def _connection_parts(  # noqa: PLR0911 - one sentence for each connection
    status: ListStatus, *, has_client_id: bool, now: datetime
) -> tuple[str, ...]:
    match status.connection:
        case ListConnection.SIGNED_OUT if not has_client_id:
            return "Brak identyfikatora MyAnimeList", "dodaj ANISHIFT_MAL_CLIENT_ID do .env"
        case ListConnection.SIGNED_OUT:
            return "Niezalogowany do MyAnimeList", f"zaloguj: {LOGIN_PATH}"
        case ListConnection.LOGIN_REQUIRED:
            return (f"Zaloguj ponownie: {LOGIN_PATH}",)
        case ListConnection.OTHER_ACCOUNT:
            return "Czekają zmiany z innego konta MyAnimeList", "nic nie jest wysyłane"
        case ListConnection.OFFLINE:
            return ("Bez sieci",)
        case ListConnection.PAUSED if status.paused_until is not None:
            left: int = max(int((status.paused_until - now).total_seconds() + 0.999), 0)
            return "MyAnimeList wstrzymał zapytania", f"wznowienie za {left // 60}:{left % 60:02d}"
        case _:
            return ()


def state_parts(  # noqa: PLR0913 - one parameter for each fact
    status: ListStatus | None,
    read_at: datetime | None,
    *,
    has_client_id: bool,
    now: datetime,
    problem: str = "",
    unpaired: int = 0,
) -> tuple[str, ...]:
    """Return what is worth knowing about the connection, the changes and the copy, the most important first."""
    if status is None:
        return ()
    cut_off: bool = status.connection in {ListConnection.OFFLINE, ListConnection.LOGIN_REQUIRED}
    parts: tuple[str, ...] = (
        *_connection_parts(status, has_client_id=has_client_id, now=now),
        problem,
        _plural(status.waiting) if status.waiting else "",
        f"kopia z {date_time(read_at)}" if cut_off and read_at is not None else "",
        "Odświeżam…" if status.reading and read_at is not None else "",
        _unpaired_text(unpaired) if unpaired else "",
    )
    return tuple(part for part in parts if part)


def _notice(message: str, state: Sequence[str], width: int) -> str:
    """Return the *message* and the *state* on one line, or below each other when they do not fit beside each other."""
    beside: str = " · ".join(part for part in (message, *state) if part)
    if cell_len(beside) <= width:
        return beside
    kept: list[str] = list(state)
    while len(kept) > _STATE_KEPT and cell_len(" · ".join(kept)) > width:
        kept.pop()
    return "\n".join((*notice_lines(message, width), *pack_keys(kept, width)))


def list_actions(*, listed: bool) -> ScreenActions:
    """Return the actions of the owner's list, those on entries only while some are *listed*."""
    more: tuple[Action, ...] = (
        ("N", "dodaj"),
        *((("D", "pobierz"), ("S", "subskrybuj"), ("A", "wszystkie"), ("Del", "usuń z listy")) if listed else ()),
        ("Ctrl+Z", "cofnij"),
        ("R", "odśwież"),
        *PANEL_ACTIONS,
    )
    return ScreenActions((*(_ENTRY_ACTIONS if listed else ()), *_VIEW_ACTIONS), more, _DESCRIPTIONS)


def found_actions(row: ListRow | None) -> ScreenActions:
    """Return the actions of the titles found in MyAnimeList with the cursor on *row*."""
    if row is None:
        return ScreenActions((("N", "szukaj"),), (("Ctrl+Z", "cofnij"), *PANEL_ACTIONS), _DESCRIPTIONS)
    if row.listed is None:
        return ScreenActions(
            (("Enter", "dodaj"), ("N", "szukaj")), (("Ctrl+Z", "cofnij"), *PANEL_ACTIONS), _DESCRIPTIONS
        )
    entry: tuple[Action, ...] = (("Enter", "edytuj"), *_ENTRY_ACTIONS[:3], ("N", "szukaj"))
    return ScreenActions(entry, (("Del", "usuń z listy"), ("Ctrl+Z", "cofnij"), *PANEL_ACTIONS), _DESCRIPTIONS)


# ── Frame ─────────────────────────────────────────────────────────────────────


def render_list(model: ListModel, columns: int, rows: int, now: float) -> ListPainted:
    """Paint the tab in *columns* x *rows*, building only the rows of the shown window."""
    width: int = max(columns - 4, 1)
    total: int = len(model.entries)
    table: AnimeScreen = AnimeScreen.LIST if model.found is None else AnimeScreen.FOUND
    heading, subheading = _headings(model, width)
    probe: AnimeSnapshot = AnimeSnapshot(
        table if total else AnimeScreen.DETAILS,
        "",
        selected=frozenset(map(str, model.marked)),
        controls=footer_segments(model.actions),
        heading=heading,
        subheading=subheading,
        notice=_notice(model.message, model.state, width),
        editing_range=model.field is not None,
        field_label="Szukaj w MyAnimeList" if model.asking else "Szukaj",
        rendered_field=model.field,
        widths=model.widths,
    )
    fill: bool = max(total, 1) > shown_rows(probe, columns, rows)
    if not total:
        empty: AnimeRow = AnimeRow("empty", model.empty, navigable=False)
        blank: AnimeFrame = render_anime(replace(probe, items=(empty,), fill=fill), columns, rows, now)
        lines: list[Text] = list(blank.text.split("\n"))
        if blank.visible:
            lines[blank.first_row] = mark_inert(Text(lines[blank.first_row].plain, style="gray"))
        return ListPainted(Text("\n").join(lines), model.offset, 0, None)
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
    frame: AnimeFrame = render_anime(
        replace(
            probe,
            items=tuple(map(_anime_row, window)),
            cursor=cursor - offset,
            described=_anime_row(model.entries[cursor]),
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
