"""Words, lines, rows and key hints of the season view of the Anime tab, computed without I/O."""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from enum import StrEnum
from types import MappingProxyType
from typing import Final

from rich.text import Text

from anishift.application import BroadcastSeason, ListRow, SeasonTitle, TitleStatus, entry_title
from anishift.cli.interactive.actions import ARROWS, COLUMNS, Action, ScreenActions
from anishift.cli.interactive.anime_columns import Table
from anishift.cli.interactive.anime_rows import listed_cells
from anishift.cli.interactive.anime_state import AnimeRow
from anishift.cli.interactive.anime_view import column_width, spaced_symbols
from anishift.cli.interactive.mal_list_view import NO_VALUE, SEASONS, genres_text
from anishift.cli.interactive.pointer import Click, ClickKind, mark_target
from anishift.cli.interactive.state_texts import date_time, safe_text

__all__ = [
    "FORMAT_KEY",
    "FORMAT_KINDS",
    "ORDERS",
    "ORDER_KEY",
    "SeasonFormat",
    "SeasonOrder",
    "column_widths",
    "longest_actions",
    "order_line",
    "season_actions",
    "season_entry",
    "season_heading",
    "season_rows",
]

# ── Constants ─────────────────────────────────────────────────────────────────

FORMAT_KEY: Final[str] = "season_format:"
"""Prefix of the key a click on a format sends, followed by the format value."""

ORDER_KEY: Final[str] = "text:g"
"""Key a click on the sort name sends."""


_MONTHS: Final[tuple[str, ...]] = (
    "sty",
    "lut",
    "mar",
    "kwi",
    "maj",
    "cze",
    "lip",
    "sie",
    "wrz",
    "paź",
    "lis",
    "gru",
)
"""Short Polish month names, shown for a start whose day is unknown."""

_KINDS: Final[Mapping[str, str]] = MappingProxyType(
    {"MOVIE": "Film", "TV_SHORT": "TV krótkie", "SPECIAL": "Special", "MUSIC": "Music"}
)
"""Shown names of the AniList formats that are not a plain abbreviation."""

_SUBSCRIBED: Final[str] = "subskrybujesz"
"""Mark in the description of a title that already has a subscription."""

_OPEN: Final[Action] = ("Enter", "odcinki")
"""Action on a title with episodes."""

_TRAILER: Final[Action] = ("T", "zwiastun")
"""Action on a title with a trailer."""

_SUBSCRIBE: Final[Action] = ("S", "subskrybuj")
"""Action on a title that can be or is subscribed."""

_ADD: Final[tuple[Action, ...]] = (("N", "na listę"),)
"""Action on a title while the MyAnimeList list is known."""

_VIEW: Final[tuple[Action, ...]] = ((ARROWS, "sezon"), ("F", "formaty"), ("G", "sortowanie"))
"""Actions on the season itself."""

_DESCRIPTIONS: Final[Mapping[Action, str]] = MappingProxyType(
    {
        ("R", "odśwież"): "Pyta AniList o ten sezon od nowa",
        ("Ctrl+Z", "cofnij"): "Cofa ostatnią zmianę listy MyAnimeList zrobioną tutaj klawiszem N",
    }
)
"""What the keys do in the season view, where they mean something else than on the other screens."""


# ── Types ─────────────────────────────────────────────────────────────────────


class SeasonFormat(StrEnum):
    """Which formats the season shows, in the order F steps through."""

    TV = "tv"
    ALL = "all"
    FILMS = "films"


class SeasonOrder(StrEnum):
    """Order of the season, in the order its window lists them."""

    POPULARITY = "popularity"
    START = "start"
    TITLE = "title"


FORMAT_KINDS: Final[Mapping[SeasonFormat, frozenset[str]]] = MappingProxyType(
    {SeasonFormat.TV: frozenset({"TV", "TV_SHORT"}), SeasonFormat.FILMS: frozenset({"MOVIE"})}
)
"""AniList formats of each choice that leaves some out."""

_FORMATS: Final[Mapping[SeasonFormat, str]] = MappingProxyType(
    {SeasonFormat.TV: "TV i krótkie TV", SeasonFormat.ALL: "Wszystkie", SeasonFormat.FILMS: "Filmy"}
)
"""Shown names of the formats."""

ORDERS: Final[Mapping[SeasonOrder, str]] = MappingProxyType(
    {SeasonOrder.POPULARITY: "popularność", SeasonOrder.START: "data startu", SeasonOrder.TITLE: "tytuł"}
)
"""Shown names of the orders."""


# ── Lines ─────────────────────────────────────────────────────────────────────


def _season_name(season: BroadcastSeason) -> str:
    return f"{SEASONS[season.name.value.lower()]} {season.year}"


def _append_part(line: Text, label: str, key: str, *, chosen: bool) -> None:
    if line:
        line.append(" · ", style="gray")
    line.append(label, style="brand_accent" if chosen else "gray")
    if key:
        mark_target(line, len(line) - len(label), len(line), Click(ClickKind.KEY, key=key))


def season_entry(season: BroadcastSeason) -> Text:
    """Return the line under the empty search field that opens *season*."""
    line: Text = Text(f"↓ Sezony: {_season_name(season)}", style="white_bold")
    mark_target(line, 0, len(line), Click(ClickKind.KEY, key="down"))
    return line


def season_heading(season: BroadcastSeason, *, last: bool) -> Text:
    """Return the season between its neighbours, which a click opens; after the *last* one there is nothing to open."""
    line: Text = Text()
    _append_part(line, _season_name(season.previous()), "left", chosen=False)
    _append_part(line, _season_name(season), "", chosen=True)
    _append_part(line, _season_name(season.following()), "" if last else "right", chosen=False)
    return line


def order_line(chosen: SeasonFormat, counts: Mapping[SeasonFormat, int], order: SeasonOrder, width: int) -> Text:
    """Return every format with its count and the order, or the *chosen* format alone in a narrow window."""
    line: Text = _order_parts(tuple(SeasonFormat), chosen, counts, order)
    return line if line.cell_len <= width else _order_parts((chosen,), chosen, counts, order)


def _order_parts(
    shown: Sequence[SeasonFormat], chosen: SeasonFormat, counts: Mapping[SeasonFormat, int], order: SeasonOrder
) -> Text:
    line: Text = Text()
    for value in shown:
        count: str = f" {counts[value]}" if value in counts else ""
        _append_part(line, f"{_FORMATS[value]}{count}", f"{FORMAT_KEY}{value}", chosen=value is chosen)
    _append_part(line, f"Sortowanie: {ORDERS[order]}", ORDER_KEY, chosen=False)
    return line


# ── Rows ──────────────────────────────────────────────────────────────────────


def _start(title: SeasonTitle, season: BroadcastSeason) -> str:
    if title.candidate.start is not None:
        day: str = f"{title.candidate.start:%d.%m}"
        return day if title.candidate.start.year == season.year else f"{day}.{title.candidate.start.year}"
    if title.start_month is None:
        return NO_VALUE
    month: str = _MONTHS[title.start_month - 1]
    return month if title.candidate.year in {None, season.year} else f"{month} {title.candidate.year}"


def _next_episode(title: SeasonTitle) -> str:
    if title.candidate.status is not TitleStatus.RELEASING or title.next_airing is None:
        return ""
    if title.next_airing.airing_at is None:
        return ""
    return f"następny odcinek E{title.next_airing.episode} {date_time(title.next_airing.airing_at)}"


def _season_row(
    title: SeasonTitle, season: BroadcastSeason, known: Mapping[int, ListRow] | None, *, subscribed: bool
) -> AnimeRow:
    name: str = spaced_symbols(safe_text(entry_title(title.candidate.english, title.candidate.romaji)))
    romaji: str = spaced_symbols(safe_text(title.candidate.romaji))
    kind: str = title.candidate.format or NO_VALUE
    score, progress = listed_cells(title.candidate.mal_id, known)
    notes: tuple[str, ...] = (_SUBSCRIBED if subscribed else "", _next_episode(title), genres_text(title.genres))
    return AnimeRow(
        str(title.candidate.anilist_id),
        name,
        date=_start(title, season),
        score=score,
        progress=progress,
        studio=safe_text(", ".join(title.studios)) or NO_VALUE,
        kind=_KINDS.get(kind, kind),
        genres=safe_text(", ".join(title.genres)) or NO_VALUE,
        detail=name,
        original="" if romaji == name else romaji,
        note=" · ".join(note for note in notes if note),
    )


def season_rows(
    titles: Sequence[SeasonTitle],
    season: BroadcastSeason,
    known: Mapping[int, ListRow] | None,
    subscribed: Collection[int],
) -> tuple[AnimeRow, ...]:
    """Return one row per title, with the owner's score and episodes when the list is *known*."""
    return tuple(
        _season_row(title, season, known, subscribed=title.candidate.anilist_id in subscribed) for title in titles
    )


def column_widths(rows: Collection[AnimeRow], table: Table) -> tuple[int, ...]:
    """Return the cells each column of *table* needs over all *rows*."""
    return tuple(column_width(column, map(column.value, rows)) for column in table.columns)


# ── Actions ───────────────────────────────────────────────────────────────────


def longest_actions(*, listed: bool) -> ScreenActions:
    """Return the actions of a title that has them all, whose key lines every title keeps room for."""
    return ScreenActions((_OPEN, _TRAILER, _SUBSCRIBE, *(_ADD if listed else ()), *_VIEW))


def season_actions(title: SeasonTitle | None, *, listed: bool, subscribed: bool, failed: bool) -> ScreenActions:
    """Return the actions with the cursor on *title*, with N while the MyAnimeList list is *listed*."""
    again: tuple[Action, ...] = (("R", "odśwież"),)
    if title is None:
        footer: tuple[Action, ...] = (*(again if failed else ()), *_VIEW, COLUMNS)
        return ScreenActions(footer, (*(() if failed else again), ("/", "szukaj")), _DESCRIPTIONS)
    status: TitleStatus = title.candidate.status
    on_title: tuple[Action, ...] = (
        *((_OPEN,) if status is not TitleStatus.NOT_YET_RELEASED else ()),
        *((_TRAILER,) if title.trailer_url() is not None else ()),
        *((_SUBSCRIBE,) if status is not TitleStatus.FINISHED or subscribed else ()),
        *(_ADD if listed else ()),
    )
    undo: tuple[Action, ...] = (("Ctrl+Z", "cofnij"),) if listed else ()
    more: tuple[Action, ...] = (*again, *undo, ("/", "szukaj"), ("C", "kopiuj"))
    return ScreenActions((*on_title, *_VIEW, COLUMNS), more, _DESCRIPTIONS)
