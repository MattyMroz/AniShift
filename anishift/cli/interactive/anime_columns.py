"""Columns of the panel tables: what each one shows, which go when the window is narrow and which the owner chooses."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import lru_cache
from types import MappingProxyType
from typing import Final

from anishift.cli.interactive.anime_state import AnimeRow, AnimeScreen
from anishift.config.user_settings import DEFAULT_MAL_ANIME_COLUMNS, DEFAULT_MAL_MANGA_COLUMNS, DEFAULT_SEASON_COLUMNS

__all__ = [
    "MAL_ANIME_CHOICE",
    "MAL_MANGA_CHOICE",
    "SEASON_CHOICE",
    "TITLE_CAP",
    "TITLE_FLOOR",
    "Column",
    "ColumnChoice",
    "Table",
    "table_of",
]

# ── Constants ─────────────────────────────────────────────────────────────────

TITLE_FLOOR: Final[int] = 12
"""Fewest title cells kept before the first column goes."""

TITLE_CAP: Final[int] = 48
"""Widest title cell of a chosen table, so one very long title does not stretch every row."""

_RELEASE_TITLE_FLOOR: Final[int] = 40
"""Fewest release name cells kept before the first release column goes."""

_LIST_TITLE_FLOOR: Final[int] = 28
"""Fewest title cells of a chosen table kept before its first column goes."""

_STUDIO_CAP: Final[int] = 18
"""Widest studio cell, so a title of many studios does not hide the column of the whole table."""

_GENRES_CAP: Final[int] = 30
"""Widest genres cell, because the whole list stands in the description."""

_TITLE: Final[str] = "title"
"""Name of the column that every table has."""

_LATE: Final[frozenset[str]] = frozenset({"score", "progress"})
"""Columns that go after every other one of a layout made by the owner."""

_TABLES_KEPT: Final[int] = 64
"""Tables kept in memory, one for each screen and choice of columns."""


# ── Types ─────────────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class Column:
    """One column under its settings *name*, which is also the row field it shows unless *field* names another."""

    name: str
    label: str
    field: str = ""
    right: bool = False
    most: int | None = None
    counts: bool = False
    seasonal: bool = False
    described: bool = False

    @property
    def row_field(self) -> str:
        """Name of the row field with the value."""
        return self.field or self.name

    def value(self, row: AnimeRow) -> str:
        """Return the text of the column in *row*."""
        return str(getattr(row, self.row_field))


@dataclass(frozen=True, slots=True)
class Table:
    """Columns from the left, and the positions of those that go in a narrow window, the first one first."""

    columns: tuple[Column, ...]
    leaving: tuple[int, ...] = ()
    prefix: int = 2
    floor: int = TITLE_FLOOR
    whole_status: bool = False
    drops_empty: bool = False

    @property
    def title(self) -> int:
        """Position of the title."""
        return next(position for position, column in enumerate(self.columns) if column.name == _TITLE)

    def values(self, row: AnimeRow) -> tuple[str, ...]:
        """Return the texts of *row* from the left."""
        return tuple(column.value(row) for column in self.columns)


@dataclass(frozen=True, slots=True)
class ColumnChoice:
    """Columns the owner may show in one table, the initial ones and the order in which those go.

    The *kept* column never goes for lack of room; with *leads* it stands before the title while it is the first one.
    """

    setting: str
    name: str
    columns: tuple[Column, ...]
    initial: tuple[str, ...]
    leaving: tuple[str, ...]
    kept: str
    leads: bool = False

    def known(self, names: Iterable[str]) -> tuple[str, ...]:
        """Return *names* without the ones this table does not have and without repeated ones."""
        offered: frozenset[str] = frozenset(column.name for column in self.columns)
        return tuple(name for name in dict.fromkeys(names) if name in offered)

    def chosen(self, names: Iterable[str]) -> tuple[Column, ...]:
        """Return the columns of *names* in their order."""
        offered: dict[str, Column] = {column.name: column for column in self.columns}
        return tuple(offered[name] for name in self.known(names))


# ── Choices ───────────────────────────────────────────────────────────────────

_MEAN: Final[Column] = Column("mean", "MAL", right=True)
"""Average score on MyAnimeList."""

_SCORE: Final[Column] = Column("score", "Ocena", right=True)
"""Score the owner gave."""

_EPISODES: Final[Column] = Column("progress", "Odcinki", counts=True)
"""Episodes the owner watched beside their number."""

_TYPE: Final[Column] = Column("type", "Typ", field="kind")
"""Format of the title."""

_STUDIO: Final[Column] = Column("studio", "Studio", most=_STUDIO_CAP)
"""Studios that made the title."""

_GENRES: Final[Column] = Column("genres", "Gatunki", most=_GENRES_CAP, described=True)
"""Genres without the icons they have in the description."""

_AIRED: Final[Column] = Column("aired", "Emisja", described=True)
"""First and last day of the title."""

_UPDATED: Final[Column] = Column("updated", "Zmieniono")
"""Day of the last change of the entry."""

_STATUS: Final[Column] = Column("status", "Na liście")
"""Place of a found title on the owner's list, shown in the search results whatever the owner chose."""

MAL_ANIME_CHOICE: Final[ColumnChoice] = ColumnChoice(
    "mal_anime_columns",
    "Lista",
    (
        _MEAN,
        _SCORE,
        _EPISODES,
        Column("season", "Sezon", field="date", seasonal=True),
        _TYPE,
        _STUDIO,
        _GENRES,
        _AIRED,
        _UPDATED,
    ),
    DEFAULT_MAL_ANIME_COLUMNS,
    ("type", "season", "mean", "score"),
    "progress",
)
"""Columns of the owner's anime and of the anime found in MyAnimeList."""

MAL_MANGA_CHOICE: Final[ColumnChoice] = ColumnChoice(
    "mal_manga_columns",
    "Mangi",
    (
        _MEAN,
        _SCORE,
        replace(_EPISODES, label="Rozdziały"),
        Column("volumes", "Tomy", field="ready"),
        Column("start", "Start", field="date"),
        _TYPE,
        _GENRES,
        _AIRED,
        _UPDATED,
    ),
    DEFAULT_MAL_MANGA_COLUMNS,
    ("type", "start", "mean", "volumes", "score"),
    "progress",
)
"""Columns of the owner's manga and of the manga found in MyAnimeList."""

SEASON_CHOICE: Final[ColumnChoice] = ColumnChoice(
    "season_columns",
    "Sezon",
    (Column("start", "Start", field="date"), _SCORE, _EPISODES, _STUDIO, _TYPE, _GENRES),
    DEFAULT_SEASON_COLUMNS,
    ("studio", "progress", "score", "type"),
    "start",
    leads=True,
)
"""Columns of a season."""

_CHOICES: Final[Mapping[AnimeScreen, ColumnChoice]] = MappingProxyType(
    {
        AnimeScreen.LIST: MAL_ANIME_CHOICE,
        AnimeScreen.FOUND: MAL_ANIME_CHOICE,
        AnimeScreen.MANGA_LIST: MAL_MANGA_CHOICE,
        AnimeScreen.MANGA_FOUND: MAL_MANGA_CHOICE,
        AnimeScreen.SEASON: SEASON_CHOICE,
    }
)
"""Choice behind every table whose columns the owner chooses."""


# ── Tables ────────────────────────────────────────────────────────────────────

_CATALOGUE: Final[Table] = Table(
    (
        Column("date", "Premiera"),
        Column(_TITLE, "Tytuł"),
        _SCORE,
        _EPISODES,
        _TYPE,
        Column("status", "Status"),
    ),
    leaving=(3, 2),
    drops_empty=True,
)
"""Table of the titles found in AniList and of the entries of one title."""

_FIXED: Final[Mapping[AnimeScreen, Table]] = MappingProxyType(
    {
        AnimeScreen.TITLES: _CATALOGUE,
        AnimeScreen.ENTRIES: _CATALOGUE,
        AnimeScreen.EPISODES: Table(
            (Column("number", "Nr"), Column(_TITLE, "Tytuł"), Column("date", "Emisja"), Column("status", "Stan")),
            prefix=6,
            whole_status=True,
        ),
        AnimeScreen.RELEASES: Table(
            (
                Column(_TITLE, "Wydanie"),
                Column("image", "Obraz"),
                Column("audio", "Audio"),
                Column("subtitles", "Napisy"),
                Column("size", "Rozmiar", right=True),
                Column("seeds", "Seedy", right=True),
                Column("quality", "Jakość", right=True),
                Column("confidence", "Pewność"),
            ),
            leaving=(4, 3, 2, 1, 5),
            prefix=8,
            floor=_RELEASE_TITLE_FLOOR,
        ),
        AnimeScreen.SUBSCRIPTIONS: Table(
            (
                Column(_TITLE, "Tytuł"),
                Column("number", "Odcinki", counts=True),
                Column("ready", "Gotowe"),
                Column("status", "Stan"),
            ),
            leaving=(2, 1),
            whole_status=True,
        ),
        AnimeScreen.LIBRARY: Table(
            (Column(_TITLE, "Tytuł"), Column("number", "Odcinki", right=True), Column("status", "Stan")),
            leaving=(1,),
        ),
    }
)
"""Tables with the same columns for everyone."""


@lru_cache(maxsize=_TABLES_KEPT)
def table_of(screen: AnimeScreen, names: tuple[str, ...] | None = None) -> Table:
    """Return the table of *screen* with the columns of *names* chosen by the owner, by default the initial ones."""
    choice: ColumnChoice | None = _CHOICES.get(screen)
    if choice is None:
        return _FIXED[screen]
    chosen: tuple[Column, ...] = choice.chosen(choice.initial if names is None else names)
    leaving: tuple[str, ...] = _leaving(choice, chosen)
    if screen in {AnimeScreen.FOUND, AnimeScreen.MANGA_FOUND}:
        chosen = _found(chosen)
    lead: int = int(choice.leads and bool(chosen) and chosen[0].name == choice.kept)
    columns: tuple[Column, ...] = (*chosen[:lead], Column(_TITLE, "Tytuł", most=TITLE_CAP), *chosen[lead:])
    places: dict[str, int] = {column.name: position for position, column in enumerate(columns)}
    return Table(
        columns,
        tuple(places[name] for name in leaving if name in places),
        prefix=6 if screen in {AnimeScreen.LIST, AnimeScreen.MANGA_LIST} else 2,
        floor=_LIST_TITLE_FLOOR,
        drops_empty=screen is AnimeScreen.SEASON,
    )


def _leaving(choice: ColumnChoice, chosen: Sequence[Column]) -> tuple[str, ...]:
    names: tuple[str, ...] = tuple(column.name for column in chosen)
    if names == choice.initial:
        return choice.leaving
    return tuple(sorted((name for name in reversed(names) if name != choice.kept), key=lambda name: name in _LATE))


def _found(chosen: Sequence[Column]) -> tuple[Column, ...]:
    shown: list[Column] = [
        replace(column, seasonal=column.row_field == "date") for column in chosen if column.name != "volumes"
    ]
    after: int = next((position for position, column in enumerate(shown, 1) if column.counts), 0)
    return (*shown[:after], _STATUS, *shown[after:])
