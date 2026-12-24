"""Draw the Lista tab: status filters, the table beside one cover and one sentence about every state."""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from functools import lru_cache
from types import MappingProxyType
from typing import Any, Final

from rich.cells import cell_len
from rich.text import Text

from anishift.application import (
    ListConnection,
    ListRow,
    ListStatus,
    MalKind,
    MalListed,
    MalStatus,
    MalTitle,
    entry_title,
)
from anishift.cli.interactive.actions import COLUMNS, PANEL_ACTIONS, Action, ScreenActions, footer_segments
from anishift.cli.interactive.anime_columns import (
    MAL_ANIME_CHOICE,
    MAL_MANGA_CHOICE,
    TITLE_CAP,
    ColumnChoice,
    Table,
    table_of,
)
from anishift.cli.interactive.anime_state import AnimeRow, AnimeScreen, AnimeSnapshot
from anishift.cli.interactive.anime_view import (
    EMPTY_KEY,
    NO_BREAK,
    AnimeFrame,
    beside_cover,
    column_width,
    cover_room,
    fit,
    highlighted_row,
    notice_lines,
    render_anime,
    shown_rows,
    spaced_symbols,
)
from anishift.cli.interactive.menu import pack_keys
from anishift.cli.interactive.native_image import NATIVE_IMAGE_ANCHOR
from anishift.cli.interactive.pointer import Click, ClickKind, mark_target
from anishift.cli.interactive.state_texts import date_time, safe_text
from anishift.text.plural import plural

__all__ = [
    "COLUMN_CHOICES",
    "FILTER_KEY",
    "KIND_KEY",
    "LOGIN_PATH",
    "MINUS",
    "NO_VALUE",
    "SEASONS",
    "WORDS",
    "KindWords",
    "ListFilter",
    "ListModel",
    "ListOrder",
    "ListPainted",
    "column_widths",
    "found_actions",
    "genres_text",
    "list_actions",
    "list_table",
    "progress_text",
    "render_list",
    "score_text",
    "shown_name",
    "state_parts",
    "unwatched",
    "volumes_text",
]

# ── Constants ─────────────────────────────────────────────────────────────────

FILTER_KEY: Final[str] = "mal_filter:"
"""Prefix of the key a click on a filter sends, followed by the filter value."""

_SORT_KEY: Final[str] = "text:t"
"""Key a click on the sort name sends."""

KIND_KEY: Final[str] = "text:g"
"""Key that switches between anime and manga, sent too by a click on the kind that is not shown."""


_MOST_FILTER_LINES: Final[int] = 3
"""Lines of filters beside a cover; more of them would leave no room for the rows, so the cover goes instead."""

_NAMES_KEPT: Final[int] = 8192
"""Title cells kept in memory, because every filter, order and change measures the whole list again."""

_STATE_KEPT: Final[int] = 2
"""Parts of the state that always stay: the connection with its next step, or with the waiting changes."""

NO_VALUE: Final[str] = "–"
"""Shown for a value MyAnimeList does not have."""

SEASONS: Final[Mapping[str, str]] = MappingProxyType(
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
        "one_shot": "One-shot",
        "oel": "OEL",
    }
)
"""MAL media types in the spelling of the MAL site."""

_GENRE_ICONS: Final[Mapping[str, str]] = MappingProxyType(
    {
        "Action": "⚔️",
        "Adventure": "🧭",
        "Avant Garde": "🎨",
        "Award Winning": "🏆",
        "Boys Love": "🍆",
        "Comedy": "😆",
        "Drama": "💢",
        "Ecchi": "💦",
        "Erotica": "💦",
        "Fantasy": "🐉",
        "Girls Love": "🍑",
        "Gourmet": "🍰",
        "Hentai": "🔞",
        "Horror": "😱",
        "Mystery": "🗝️",
        "Romance": "💘",
        "Sci-Fi": "🤖",
        "Slice of Life": "☕",
        "Sports": "🏀",
        "Supernatural": "👻",
        "Suspense": "⏳",
        "Thriller": "⏳",
        "Adult Cast": "🍷",
        "Anthropomorphic": "🦊",
        "CGDCT": "👧",
        "Childcare": "🍼",
        "Combat Sports": "🥊",
        "Crossdressing": "👗",
        "Delinquents": "🚬",
        "Detective": "🔍",
        "Educational": "📚",
        "Gag Humor": "🤡",
        "Gore": "🩸",
        "Harem": "💞",
        "High Stakes Game": "🎰",
        "Historical": "🏯",
        "Idols (Female)": "💃",
        "Idols (Male)": "🕺",
        "Isekai": "🌀",
        "Iyashikei": "🍃",
        "Love Polygon": "📐",
        "Love Status Quo": "🥰",
        "Magical Sex Shift": "🔄",
        "Mahou Shoujo": "🪄",
        "Martial Arts": "🥋",
        "Mecha": "🦾",
        "Medical": "🩺",
        "Memoir": "📝",
        "Military": "🪖",
        "Music": "🎸",
        "Mythology": "🔱",
        "Organized Crime": "💰",
        "Otaku Culture": "📺",
        "Parody": "🥸",
        "Performing Arts": "🎭",
        "Pets": "🐶",
        "Psychological": "🧠",
        "Racing": "🏁",
        "Reincarnation": "🐣",
        "Reverse Harem": "💐",
        "Samurai": "👘",
        "School": "🏫",
        "Showbiz": "🎬",
        "Space": "🚀",
        "Strategy Game": "🎲",
        "Super Power": "⚡",
        "Survival": "🆘",
        "Team Sports": "🏐",
        "Time Travel": "⏰",
        "Urban Fantasy": "🌃",
        "Vampire": "🧛",
        "Video Game": "🎮",
        "Villainess": "😈",
        "Visual Arts": "🗿",
        "Workplace": "💼",
        "Josei": "👩",
        "Kids": "🧸",
        "Seinen": "👨",
        "Shoujo": "🎀",
        "Shounen": "👊",
    }
)
"""Icon of every MAL genre as in the owner's MyAnimeList skin, with its AniList name, then of the other tags."""

_OTHER_GENRE_ICON: Final[str] = "🏷️"
"""Icon of a genre that MAL adds later, the tag which the skin gives to one without its own icon."""

_UNKNOWN_TYPE: Final[str] = "unknown"
"""Media type with which MAL says that it has none."""

LOGIN_PATH: Final[str] = "U → Połączenia → MyAnimeList"
"""Where the owner signs in, named by every state that needs a sign-in."""

MINUS: Final[str] = "\u2212"
"""Minus sign, which a number key shows beside a plus of the same width."""

_VIEW_ACTIONS: Final[tuple[Action, ...]] = (("F", "filtr"), ("T", "sortowanie"), ("/", "szukaj"))
"""Actions that work without any entry shown."""

_ANIME_ACTIONS: Final[tuple[Action, ...]] = (("D", "pobierz"), ("S", "subskrybuj"))
"""Actions that only anime have, because AniShift downloads no manga."""

_SHARED_DESCRIPTIONS: Final[Mapping[Action, str]] = MappingProxyType(
    {
        ("1\u20130", "ocena"): "Ustawia ocenę od 1 do 10; klawisz 0 to 10",
        ("Enter", "dodaj"): "Otwiera formularz nowego wpisu; na listę trafia dopiero po Enter albo zmianie w nim",
        ("Space", "zaznacz"): "Zaznacza wpis, żeby jeden klawisz zmienił kilka naraz",
        ("A", "wszystkie"): "Zaznacza albo odznacza wszystkie pokazane wpisy",
        ("/", "szukaj"): "Pokazuje tylko wpisy z wpisanym tekstem w nazwie",
        ("N", "dodaj"): "Szuka tytułu w MyAnimeList, żeby dodać go do listy",
        ("N", "szukaj"): "Szuka innego tytułu w MyAnimeList",
        ("Del", "usuń z listy"): "Usuwa wpis z listy MyAnimeList po drugim naciśnięciu; tytuł spoza listy tylko ukrywa",
        ("Ctrl+Z", "cofnij"): "Cofa ostatnią zmianę zrobioną na Liście albo klawiszem E, także usunięcie",
    }
)
"""What the keys do on this tab for both kinds, where some of them mean something else than on the others."""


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


_TABLES: Final[Mapping[tuple[MalKind, bool], AnimeScreen]] = MappingProxyType(
    {
        (MalKind.ANIME, False): AnimeScreen.LIST,
        (MalKind.ANIME, True): AnimeScreen.FOUND,
        (MalKind.MANGA, False): AnimeScreen.MANGA_LIST,
        (MalKind.MANGA, True): AnimeScreen.MANGA_FOUND,
    }
)
"""Table of each kind: the owner's list, or the titles found in MyAnimeList."""

COLUMN_CHOICES: Final[Mapping[MalKind, ColumnChoice]] = MappingProxyType(
    {MalKind.ANIME: MAL_ANIME_CHOICE, MalKind.MANGA: MAL_MANGA_CHOICE}
)
"""Columns to choose from for both tables of each kind."""


# ── Types ─────────────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class KindWords:
    """Words of the tab that differ between anime and manga."""

    name: str
    filters: Mapping[ListFilter, str]
    orders: Mapping[ListOrder, str]
    parts: str
    released: str
    finding: str
    asking: str
    all_seen: str
    none_seen: str
    entry_actions: tuple[Action, ...]
    other_kind: Action
    descriptions: Mapping[Action, str]


@dataclass(frozen=True, slots=True)
class ListModel:
    """Everything one frame of the Lista tab shows."""

    kind: MalKind
    chosen: ListFilter
    counts: Mapping[ListFilter, int]
    order: ListOrder
    entries: Sequence[ListRow]
    widths: tuple[int, ...]
    columns: tuple[str, ...]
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
    covers: tuple[tuple[int, int], ...] = ()
    stored: frozenset[int] = frozenset()
    marked: frozenset[int] = frozenset()
    found: str | None = None
    asking: bool = False


@dataclass(frozen=True, slots=True)
class ListPainted:
    """One painted frame with the window of entries it shows and the title whose cover it places."""

    text: Text
    offset: int
    visible: int
    cover_id: int | None
    cover_rows: int = 0


# ── Words ─────────────────────────────────────────────────────────────────────


WORDS: Final[Mapping[MalKind, KindWords]] = MappingProxyType(
    {
        MalKind.ANIME: KindWords(
            name="Anime",
            filters={
                ListFilter.ALL: "Wszystko",
                ListFilter.CURRENT: "Oglądam",
                ListFilter.COMPLETED: "Obejrzane",
                ListFilter.ON_HOLD: "Odłożone",
                ListFilter.DROPPED: "Porzucone",
                ListFilter.PLANNED: "Planowane",
            },
            orders={
                ListOrder.DEFAULT: "domyślne",
                ListOrder.TITLE: "tytuł",
                ListOrder.SCORE: "ocena",
                ListOrder.MEAN: "średnia MAL",
                ListOrder.AIRED: "data emisji",
                ListOrder.SEASON: "sezon",
                ListOrder.REMAINING: "ile odcinków zostało",
                ListOrder.UPDATED: "ostatnio zmienione",
            },
            parts="Odcinki",
            released="emisja",
            finding="Szukanie w MyAnimeList",
            asking="Szukaj w MyAnimeList",
            all_seen="wszystkie odcinki obejrzane",
            none_seen="nie ma obejrzanego odcinka do odjęcia",
            entry_actions=(
                (f"+ {MINUS}", "odcinek"),
                ("1\u20130", "ocena"),
                ("C", "obejrzane"),
                ("Enter", "edytuj"),
                ("Space", "zaznacz"),
            ),
            other_kind=("G", "mangi"),
            descriptions={
                **_SHARED_DESCRIPTIONS,
                (f"+ {MINUS}", "odcinek"): "Zmienia liczbę obejrzanych odcinków o jeden; ostatni ustawia Obejrzane",
                ("C", "obejrzane"): "Ustawia Obejrzane z pełną liczbą odcinków",
                ("Enter", "edytuj"): "Otwiera status, ocenę i odcinki wpisu albo zaznaczonych; wyjście zapisuje",
                ("G", "mangi"): "Pokazuje listę mang, manhw i nowelek",
                ("D", "pobierz"): "Otwiera odcinki tytułu z zaznaczonymi trzema następnymi, których jeszcze nie masz",
                ("S", "subskrybuj"): "Otwiera wybór odcinków i dodaje subskrypcję tytułu",
            },
        ),
        MalKind.MANGA: KindWords(
            name="Mangi",
            filters={
                ListFilter.ALL: "Wszystko",
                ListFilter.CURRENT: "Czytam",
                ListFilter.COMPLETED: "Przeczytane",
                ListFilter.ON_HOLD: "Odłożone",
                ListFilter.DROPPED: "Porzucone",
                ListFilter.PLANNED: "Planowane",
            },
            orders={
                ListOrder.DEFAULT: "domyślne",
                ListOrder.TITLE: "tytuł",
                ListOrder.SCORE: "ocena",
                ListOrder.MEAN: "średnia MAL",
                ListOrder.AIRED: "data startu",
                ListOrder.REMAINING: "ile rozdziałów zostało",
                ListOrder.UPDATED: "ostatnio zmienione",
            },
            parts="Rozdziały",
            released="publikacja",
            finding="Szukanie mang w MyAnimeList",
            asking="Szukaj mang w MyAnimeList",
            all_seen="wszystkie rozdziały przeczytane",
            none_seen="nie ma przeczytanego rozdziału do odjęcia",
            entry_actions=(
                (f"+ {MINUS}", "rozdział"),
                ("1\u20130", "ocena"),
                ("C", "przeczytane"),
                ("Enter", "edytuj"),
                ("Space", "zaznacz"),
            ),
            other_kind=("G", "anime"),
            descriptions={
                **_SHARED_DESCRIPTIONS,
                (f"+ {MINUS}", "rozdział"): "Zmienia liczbę przeczytanych rozdziałów; ostatni ustawia Przeczytane",
                ("C", "przeczytane"): "Ustawia Przeczytane z pełną liczbą rozdziałów i tomów",
                (
                    "Enter",
                    "edytuj",
                ): "Otwiera status, ocenę, rozdziały i tomy wpisu albo zaznaczonych; wyjście zapisuje",
                ("G", "anime"): "Pokazuje listę anime",
                ("Del", "usuń z listy"): "Usuwa wpis z listy MyAnimeList po drugim naciśnięciu",
            },
        ),
    }
)
"""Words of both kinds."""


# ── Values ────────────────────────────────────────────────────────────────────


def shown_name(title: MalTitle) -> str:
    """Return the name the table shows, English when MAL knows it, as every panel view names an anime."""
    return entry_title(title.english, title.name)


@lru_cache(maxsize=_NAMES_KEPT)
def _name_cell(name: str) -> str:
    return fit(spaced_symbols(safe_text(name)), TITLE_CAP)


def _mean(title: MalTitle) -> str:
    return NO_VALUE if title.mean is None else f"{title.mean:.2f}"


def progress_text(title: MalTitle, listed: MalListed | None) -> str:
    """Return the watched episodes or read chapters beside the length of the title."""
    return NO_VALUE if listed is None else f"{listed.progress or 0}/{title.parts or '?'}"


def volumes_text(title: MalTitle, listed: MalListed | None) -> str:
    """Return the read volumes beside their number."""
    return NO_VALUE if listed is None else f"{listed.volumes or 0}/{title.volumes or '?'}"


def unwatched(row: ListRow) -> bool:
    """Tell whether AniShift downloaded more episodes of the title than the owner has watched."""
    watched: int = 0 if row.listed is None else row.listed.progress or 0
    return row.local is not None and (row.local.downloaded or 0) > watched


def score_text(listed: MalListed | None) -> str:
    """Return the owner's score, or a dash for a title without one."""
    return str(listed.score) if listed is not None and listed.score else NO_VALUE


def _season(title: MalTitle) -> str:
    if title.season is None:
        return NO_VALUE
    return f"{SEASONS.get(title.season.name, title.season.name.title())} {title.season.year}"


def _start(title: MalTitle) -> str:
    return NO_VALUE if title.start_date is None else title.start_date.partition("-")[0]


def _type(title: MalTitle) -> str:
    if title.media_type is None or title.media_type == _UNKNOWN_TYPE:
        return NO_VALUE
    return _TYPES.get(title.media_type, title.media_type.replace("_", " ").title())


def genres_text(genres: Iterable[str]) -> str:
    """Return every genre with its icon, each label kept on one line."""
    labels: list[str] = [f"{_GENRE_ICONS.get(genre, _OTHER_GENRE_ICON)} {safe_text(genre)}" for genre in genres]
    return " · ".join(label.replace(" ", NO_BREAK) for label in labels)


def _names(names: Iterable[str]) -> str:
    return safe_text(", ".join(names)) or NO_VALUE


def _dates(title: MalTitle) -> str:
    first, last = (".".join(reversed((date or "").split("-"))) for date in (title.start_date, title.end_date))
    if first and last:
        return first if first == last else f"{first}–{last}"
    if first:
        return f"od {first}"
    return f"do {last}" if last else ""


def _released(title: MalTitle) -> str:
    dates: str = _dates(title)
    return f"{WORDS[title.kind].released} {dates}" if dates else ""


def _updated(listed: MalListed | None) -> str:
    if listed is None or listed.updated_at is None:
        return NO_VALUE
    return f"{listed.updated_at.astimezone():%d.%m.%Y}"


def _status(row: ListRow) -> str:
    if row.listed is None or row.listed.status is None:
        return NO_VALUE
    return WORDS[row.title.kind].filters[ListFilter(row.listed.status.value)]


_VALUES: Final[Mapping[str, Callable[[ListRow], str]]] = MappingProxyType(
    {
        "title": lambda row: _name_cell(shown_name(row.title)),
        "mean": lambda row: _mean(row.title),
        "score": lambda row: score_text(row.listed),
        "progress": lambda row: progress_text(row.title, row.listed),
        "volumes": lambda row: volumes_text(row.title, row.listed),
        "status": _status,
        "season": lambda row: _season(row.title),
        "start": lambda row: _start(row.title),
        "type": lambda row: _type(row.title),
        "studio": lambda row: _names(row.title.studios),
        "genres": lambda row: _names(row.title.genres),
        "aired": lambda row: _dates(row.title) or NO_VALUE,
        "updated": lambda row: _updated(row.listed),
    }
)
"""Text of every column in one entry."""


def list_table(kind: MalKind, columns: tuple[str, ...], *, found: bool) -> Table:
    """Return the table of *kind* with the chosen *columns*: the owner's list, or the titles *found* in MyAnimeList."""
    return table_of(_TABLES[kind, found], columns)


def column_widths(entries: Collection[ListRow], table: Table) -> tuple[int, ...]:
    """Return the cells each column of *table* needs over all *entries*."""
    return tuple(column_width(column, map(_VALUES[column.name], entries)) for column in table.columns)


def _anime_row(row: ListRow, table: Table) -> AnimeRow:
    title: MalTitle = row.title
    cells: dict[str, Any] = {column.row_field: _VALUES[column.name](row) for column in table.columns}
    return AnimeRow(
        str(title.mal_id),
        **cells,
        eligible=row.listed is not None,
        detail=spaced_symbols(safe_text(shown_name(title))),
        original="" if shown_name(title) == title.name else spaced_symbols(safe_text(title.name)),
        note=" · ".join(part for part in (_released(title), genres_text(title.genres)) if part),
    )


# ── Lines ─────────────────────────────────────────────────────────────────────


def _filters(model: ListModel, width: int) -> Text:
    order: tuple[ListFilter, ...] = tuple(ListFilter)
    for size in (len(order), len(order) // 2, len(order) // 3, 1):
        lines: list[Text] = [_filter_line(order[at : at + size], model) for at in range(0, len(order), size)]
        if max(line.cell_len for line in lines) <= width:
            break
    return Text("\n").join(lines)


def _filter_line(shown: Sequence[ListFilter], model: ListModel) -> Text:
    line: Text = Text()
    for value in shown:
        label: str = f"{WORDS[model.kind].filters[value]} {model.counts.get(value, 0)}"
        if line:
            line.append(" · ", style="gray")
        line.append(label, style="brand_accent" if value is model.chosen else "gray")
        mark_target(line, len(line) - len(label), len(line), Click(ClickKind.KEY, key=f"{FILTER_KEY}{value}"))
    return line


def _order_line(model: ListModel, width: int) -> Text:
    line: Text = _order_parts(model, tuple(MalKind))
    return line if line.cell_len <= width else _order_parts(model, (model.kind,))


def _order_parts(model: ListModel, kinds: Sequence[MalKind]) -> Text:
    line: Text = Text()
    for kind in kinds:
        name: str = WORDS[kind].name
        line.append(name, style="brand_accent" if kind is model.kind else "gray")
        if kind is not model.kind:
            mark_target(line, len(line) - len(name), len(line), Click(ClickKind.KEY, key=KIND_KEY))
        line.append(" · ", style="gray")
    sorting: str = f"Sortowanie: {WORDS[model.kind].orders[model.order]}"
    line.append(sorting, style="gray")
    mark_target(line, len(line) - len(sorting), len(line), Click(ClickKind.KEY, key=_SORT_KEY))
    if model.query and (model.field is None or model.asking):
        line.append(f" · Szukasz: {safe_text(model.query)}", style="brand_accent")
    if model.marked:
        line.append(f" · Zaznaczone: {len(model.marked)}", style="brand_accent")
    return line


def _headings(model: ListModel, width: int) -> tuple[Text, Text]:
    if model.found is None:
        return _filters(model, width), _order_line(model, width)
    count: str = f"Wyniki: {len(model.entries)}" if model.entries else ""
    searched: Text = Text(WORDS[model.kind].finding, style="gray")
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
    beside: str = " · ".join(part for part in (message, *state) if part)
    if cell_len(beside) <= width:
        return beside
    kept: list[str] = list(state)
    while len(kept) > _STATE_KEPT and cell_len(" · ".join(kept)) > width:
        kept.pop()
    return "\n".join((*notice_lines(message, width), *pack_keys(kept, width)))


def list_actions(kind: MalKind, *, listed: bool) -> ScreenActions:
    """Return the actions of the owner's list of *kind*, those on entries only while some are *listed*."""
    words: KindWords = WORDS[kind]
    local: tuple[Action, ...] = _ANIME_ACTIONS if kind is MalKind.ANIME else ()
    more: tuple[Action, ...] = (
        ("N", "dodaj"),
        *((*local, ("A", "wszystkie"), ("Del", "usuń z listy")) if listed else ()),
        ("Ctrl+Z", "cofnij"),
        ("R", "odśwież"),
        *PANEL_ACTIONS,
    )
    footer: tuple[Action, ...] = (*(words.entry_actions if listed else ()), *_VIEW_ACTIONS, words.other_kind, COLUMNS)
    return ScreenActions(footer, more, words.descriptions)


def found_actions(kind: MalKind, row: ListRow | None) -> ScreenActions:
    """Return the actions of the titles of *kind* found in MyAnimeList with the cursor on *row*."""
    words: KindWords = WORDS[kind]
    more: tuple[Action, ...] = (("Ctrl+Z", "cofnij"), *PANEL_ACTIONS)
    if row is None:
        return ScreenActions((("N", "szukaj"), COLUMNS), more, words.descriptions)
    if row.listed is None:
        return ScreenActions((("Enter", "dodaj"), ("N", "szukaj"), COLUMNS), more, words.descriptions)
    entry: tuple[Action, ...] = (("Enter", "edytuj"), *words.entry_actions[:3], ("N", "szukaj"), COLUMNS)
    return ScreenActions(entry, (("Del", "usuń z listy"), *more), words.descriptions)


# ── Frame ─────────────────────────────────────────────────────────────────────


def render_list(model: ListModel, columns: int, rows: int, now: float) -> ListPainted:
    """Paint the tab in *columns* x *rows*, building only the rows of the shown window."""
    width: int = max(columns - 4, 1)
    total: int = len(model.entries)
    screen: AnimeScreen = _TABLES[model.kind, model.found is not None]
    table: Table = table_of(screen, model.columns)
    beside: int | None = beside_cover(columns, model.covers[0]) if total and model.covers else None
    heading, subheading = _headings(model, beside or width)
    if beside and model.found is None and heading.plain.count("\n") >= _MOST_FILTER_LINES:
        return render_list(replace(model, covers=()), columns, rows, now)
    kinds: dict[bool, ListRow] = {} if model.found is None else {row.listed is None: row for row in model.entries}
    probe: AnimeSnapshot = AnimeSnapshot(
        screen if total else AnimeScreen.DETAILS,
        "",
        selected=frozenset(map(str, model.marked)),
        controls=footer_segments(model.actions),
        other_controls=tuple(footer_segments(found_actions(model.kind, row)) for row in kinds.values()),
        heading=heading,
        subheading=subheading,
        notice=_notice(model.message, model.state, width),
        editing_range=model.field is not None,
        field_label=WORDS[model.kind].asking if model.asking else "Szukaj",
        rendered_field=model.field,
        widths=model.widths,
        columns=model.columns,
    )
    fill: bool = max(total, 1) > shown_rows(probe, columns, rows)
    if not total:
        empty: AnimeRow = AnimeRow(EMPTY_KEY, model.empty, navigable=False)
        blank: AnimeFrame = render_anime(replace(probe, items=(empty,), fill=fill), columns, rows, now)
        return ListPainted(blank.text, model.offset, 0, None)
    visible: int = max(shown_rows(replace(probe, fill=fill), columns, rows), 1)
    offset: int = min(model.offset, max(total - visible, 0))
    cursor: int = min(model.cursor, total - 1)
    if model.follow:
        offset = max(min(offset, cursor), cursor - visible + 1)
    window: Sequence[ListRow] = model.entries[offset : offset + visible]
    pictures: tuple[int | None, ...] = tuple(
        row.title.mal_id if row.title.mal_id in model.stored else None for row in window
    )
    highlight: int | None = highlighted_row(model.hovered, cursor - offset, range(len(window)), pictures)
    room: int = cover_room(replace(probe, fill=fill), columns, rows)
    snapshot: AnimeSnapshot = replace(
        probe,
        items=tuple(_anime_row(row, table) for row in window),
        cursor=cursor - offset,
        described=_anime_row(model.entries[cursor], table),
        fill=fill,
        highlight=highlight,
    )
    boxes: list[tuple[int, int]] = [box for box in model.covers if box[1] <= room]
    frame: AnimeFrame = render_anime(replace(snapshot, cover=next(iter(boxes), None)), columns, rows, now)
    for box in boxes[1:]:
        if NATIVE_IMAGE_ANCHOR in frame.text.plain:
            break
        frame = render_anime(replace(snapshot, cover=box), columns, rows, now)
        boxes[0] = box
    if model.covers and NATIVE_IMAGE_ANCHOR not in frame.text.plain:
        return render_list(replace(model, covers=()), columns, rows, now)
    cover_rows: int = boxes[0][1] if boxes else 0
    followed: int = offset if highlight is None else min(max(offset + highlight, 0), total - 1)
    mal_id: int = model.entries[followed].title.mal_id
    shown: bool = cover_rows > 0 and mal_id in model.stored
    return ListPainted(frame.text, offset, visible, mal_id if shown else None, cover_rows)
