"""Pure terminal layout with explicit text-only mouse hit regions."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Final

from rich.cells import cell_len
from rich.console import Console
from rich.spinner import Spinner
from rich.text import Text

from anishift.cli.interactive.actions import ACTION_NOTICES, BLURAY, pack_footer
from anishift.cli.interactive.anime_columns import TITLE_FLOOR, Column, Table, table_of
from anishift.cli.interactive.anime_state import (
    AnimeRow,
    AnimeScreen,
    AnimeSnapshot,
    NoticeKind,
    query_left,
)
from anishift.cli.interactive.menu import append_wrapped_row
from anishift.cli.interactive.native_image import NATIVE_IMAGE_ANCHOR
from anishift.cli.interactive.pointer import (
    CRUMB_SEPARATOR,
    POINTER,
    Click,
    ClickKind,
    TextCell,
    TextPoint,
    character_offset,
    mark_crumbs,
    mark_inert,
    mark_keys,
    mark_row,
    mark_target,
    paint_selection,
    selected_cells,
    selected_text,
    text_cells,
)
from anishift.cli.interactive.state_texts import state_style
from anishift.text.graphemes import split_graphemes

# ── Constants ─────────────────────────────────────────────────────────────────

MIN_COLUMNS: Final[int] = 50
"""Minimum supported terminal width."""

_WARNINGS: Final[frozenset[str]] = frozenset({"Brak wydania", "Problem"})
"""Warning words of an empty release list and of a Library set, which name no episode state."""

WIDE_COLUMNS: Final[int] = 80
"""Widest text budget used for wrapped details and editors."""

_CONTEXT_ROWS: Final[int] = 2
"""Rows opening a table or list block: the context line and the global status or a blank line."""

_QUERY_TITLE: Final[str] = "ANIME"
"""Heading above the search field and its search progress, as in the classic search box."""

_QUERY_HEADING_ROWS: Final[int] = 2
"""Rows above the search field: its heading and one blank line."""

HEADER_ROWS: Final[int] = _CONTEXT_ROWS + 1
"""Rows above table data: the context rows and the column labels."""

FOOTER_ROWS: Final[int] = 5
"""Rows pinned at the bottom: selection summary, two notice lines and two key lines."""

_NOTICE_ROWS: Final[int] = 2
"""Most lines a notice or full title may occupy above the key lines."""

MIN_ROWS: Final[int] = HEADER_ROWS + 1 + FOOTER_ROWS
"""Minimum height retaining a data row and all footer regions."""

_MARGIN: Final[int] = 4
"""Cells kept free around centered blocks."""

_COVER_GAP: Final[int] = 2
"""Blank cells between the cover slot and the table, and the fewest left of the slot and right of the table."""


_TIGHT_SYMBOL: Final[re.Pattern[str]] = re.compile(r"([\u25a0-\u27bf])(?=[^\s\ufe0e\ufe0f\u200d])")
"""Symbol, like a star, that terminals count as one cell and draw wider, with a character right after it."""


_COLORS: Final[dict[NoticeKind, str]] = {
    NoticeKind.INFO: "gray",
    NoticeKind.SUCCESS: "success",
    NoticeKind.WARNING: "warning",
}
"""Theme role of each feedback kind."""

_LIST_SCREENS: Final[frozenset[AnimeScreen]] = frozenset(
    {AnimeScreen.DETAILS, AnimeScreen.FILES, AnimeScreen.BUSY, AnimeScreen.PROBLEM, AnimeScreen.DRAFT}
)
"""Screens rendering one plain text column instead of a table."""

_TEXT_SCREENS: Final[frozenset[AnimeScreen]] = frozenset({AnimeScreen.DETAILS, AnimeScreen.BUSY, AnimeScreen.PROBLEM})
"""Screens of text, not lists: a click points at a row, a double click never runs Enter there."""

_FILL_NOTICE_ROWS: Final[int] = 1
"""Rows a filled table keeps beneath its data for the highlighted row's detail or a notice."""

_RELEASE_NOTICE_ROWS: Final[int] = _NOTICE_ROWS + 1
"""Lines a release notice may take, so a truncated release name shows in full."""

_DESCRIPTION_ROWS: Final[int] = 3
"""Rows describing the chosen title, all kept when it needs fewer, so the cursor never moves the table."""

_LIST_NOTICE_ROWS: Final[int] = 1 + _DESCRIPTION_ROWS
"""Rows under a table with a description: the notice in the first, or in more of them, then the description."""

EMPTY_KEY: Final[str] = "empty"
"""Key of the only row of a table without titles, which says why in gray."""

_DESCRIBED_SCREENS: Final[frozenset[AnimeScreen]] = frozenset(
    {AnimeScreen.LIST, AnimeScreen.FOUND, AnimeScreen.MANGA_LIST, AnimeScreen.MANGA_FOUND, AnimeScreen.SEASON}
)
"""Tables with the chosen title described under them: the MyAnimeList list, the titles found there and a season."""

NO_BREAK: Final[str] = "\u00a0"
"""Space that keeps the words beside it on one line of a notice or description."""

_GLUE: Final[str] = "\ue000"
"""Stand-in for the no-break space while Rich wraps, because Rich breaks a line at every kind of space."""

_BOXED_SCREENS: Final[frozenset[AnimeScreen]] = frozenset(
    {AnimeScreen.EPISODES, AnimeScreen.RELEASES, AnimeScreen.LIST, AnimeScreen.MANGA_LIST}
)
"""Tables whose rows can be marked."""


@dataclass(frozen=True, slots=True)
class AnimeFrame:
    """Return the painted frame and its text-only interaction geometry."""

    text: Text
    cells: tuple[TextCell, ...]
    visible: int
    first_row: int = HEADER_ROWS

    def selected_cells(self, selection: tuple[TextPoint, TextPoint] | None) -> tuple[TextCell, ...]:
        """Return whole graphemes intersected by an inclusive reading-order selection."""
        return selected_cells(self.cells, selection)

    def selected_text(self, selection: tuple[TextPoint, TextPoint] | None) -> str:
        """Copy text in reading order while omitting markers, borders and padding."""
        return selected_text(self.cells, selection)


@dataclass(frozen=True, slots=True)
class _Beside:
    margin: int
    left: int
    width: int
    middle: int


class _Canvas:
    def __init__(self, width: int, rows: int) -> None:
        self.width: int = width
        self.top: int = 0
        self.left: int = 0
        self.columns: int = width
        self.lines: list[Text] = [Text(" " * width) for _ in range(rows)]
        self.regions: list[tuple[int, int, str]] = []
        self.rows: dict[int, int] = {}
        self.boxes: dict[int, int] = {}
        self.opens: bool = True

    def place(self, columns: int) -> None:
        self.columns = max(min(columns, self.width - _MARGIN), 1)
        self.left = (self.width - self.columns) // 2

    def put(self, row: int, column: int, value: str, style: str = "white_bold", *, selectable: bool = False) -> None:
        if column >= self.columns:
            return
        self.write(row, self.left + column, Text(fit(value, self.columns - column), style), selectable=selectable)

    def center(self, row: int, *lines: Text, selectable: bool = False, beside: _Beside | None = None) -> None:
        shown: list[Text] = [line.copy() for line in lines]
        for line in shown:
            line.truncate(self.width - 2 if beside is None else beside.width, overflow="ellipsis")
        widest: int = max(line.cell_len for line in shown)
        column: int = max((self.width - widest) // 2, 0)
        if beside is not None:
            column = heading_cell(beside.middle, widest, beside.left, beside.width)
        for index, line in enumerate(shown):
            self.write(row + index, column + (widest - line.cell_len) // 2, line, selectable=selectable)

    def write(self, row: int, column: int, value: Text, *, selectable: bool) -> None:
        if not 0 <= row < len(self.lines) or not value.plain:
            return
        self.lines[row] = _overwrite(self.lines[row], column, value if selectable else mark_inert(value))
        if selectable:
            self.regions.append((row, column, value.plain))

    def tag(self, row: int, index: int) -> None:
        self.rows[row] = index

    def box(self, row: int, column: int, *, marked: bool) -> None:
        self.put(row, column, "[x]" if marked else "[ ]", "brand_accent" if marked else "gray")
        self.boxes[row] = self.left + column

    def finish(self, visible: int, selection: tuple[TextPoint, TextPoint] | None, first_row: int = 0) -> AnimeFrame:
        for row, index in self.rows.items():
            if 0 <= row < len(self.lines):
                mark_row(self.lines[row], index, opens=self.opens)
        for row, column in self.boxes.items():
            if row in self.rows and 0 <= row < len(self.lines):
                plain: str = self.lines[row].plain
                start: int = character_offset(plain, column)
                mark_target(
                    self.lines[row], start, character_offset(plain, column + 3), Click(ClickKind.TOGGLE, self.rows[row])
                )
        cells: tuple[TextCell, ...] = text_cells([line.plain for line in self.lines], self.regions)
        text: Text = Text("\n").join(self.lines)
        frame: AnimeFrame = AnimeFrame(text, cells, visible, first_row)
        paint_selection(text, frame.selected_cells(selection))
        return frame


def fit(value: str, width: int) -> str:
    """Fit printable graphemes into terminal cells with one ellipsis."""
    clean: str = "".join(character for character in value if character.isprintable() or character == "\u200d")
    if Text(clean).cell_len <= width:
        return clean
    result: list[str] = []
    used: int = 0
    for grapheme in split_graphemes(clean):
        size: int = Text(grapheme).cell_len
        if used + size > max(width - 1, 0):
            break
        result.append(grapheme)
        used += size
    return "".join(result) + ("…" if width else "")


def column_width(column: Column, values: Iterable[str]) -> int:
    """Return the cells *column* needs over all *values*, with the ones wider than its limit cut."""
    shown: set[str] = set(values)
    needed: int = max(map(cell_len, shown), default=0)
    if column.most is None or needed <= column.most:
        return needed
    return max(cell_len(fit(value, column.most)) for value in shown)


def spaced_symbols(value: str) -> str:
    """Return *value* with a space after each symbol drawn over the character that follows it."""
    return _TIGHT_SYMBOL.sub(lambda found: found[1] + " " * (Text(found[1]).cell_len == 1), value)


def highlighted_row(hovered: int | None, cursor: int, shown: range, covers: Sequence[object]) -> int | None:
    """Return the row the cover follows: none when every row has one cover, else the shown hovered row or the cursor."""
    if len(set(covers)) <= 1:
        return None
    return hovered if hovered is not None and hovered in shown else cursor


def visible_rows(rows: int) -> int:
    """Return how many data rows fit in a block of ``rows`` terminal rows."""
    return max(rows - HEADER_ROWS - FOOTER_ROWS, 1)


def overflows(screen: AnimeScreen, count: int, rows: int) -> bool:
    """Return whether ``count`` table rows overflow the centered layout of ``rows`` rows, so the table fills them."""
    table: bool = screen is AnimeScreen.DRAFT or (screen is not AnimeScreen.QUERY and screen not in _LIST_SCREENS)
    return table and (rows < MIN_ROWS or count > visible_rows(rows))


def shown_rows(snapshot: AnimeSnapshot, columns: int, rows: int) -> int:
    """Return how many item rows ``render_anime`` shows in ``columns`` x ``rows``, 0 when they do not fit."""
    if columns < MIN_COLUMNS:
        return 0
    if not snapshot.fill:
        room: int = rows - (_context_rows(snapshot) - _CONTEXT_ROWS) - (_pinned_rows(snapshot) - FOOTER_ROWS)
        return visible_rows(room) if room >= MIN_ROWS else 0
    return max(_filled(snapshot, columns, rows)[1], 0)


def cover_room(snapshot: AnimeSnapshot, columns: int, rows: int) -> int:
    """Return the most rows a cover beside the table of *snapshot* may take in ``columns`` x ``rows``."""
    return rows - len(_key_lines(snapshot, columns - _MARGIN)) - _footer_rows(snapshot, columns, rows)


def _context_rows(snapshot: AnimeSnapshot) -> int:
    return _CONTEXT_ROWS + (0 if snapshot.heading is None else snapshot.heading.plain.count("\n"))


def _pinned_rows(snapshot: AnimeSnapshot) -> int:
    return FOOTER_ROWS + (_LIST_NOTICE_ROWS - _NOTICE_ROWS if snapshot.screen in _DESCRIBED_SCREENS else 0)


def _notice_rows(snapshot: AnimeSnapshot, columns: int, rows: int) -> int:
    if snapshot.screen is AnimeScreen.RELEASES:
        return _RELEASE_NOTICE_ROWS
    if snapshot.screen in _DESCRIBED_SCREENS:
        return _described_rows(snapshot, columns, rows)
    return _FILL_NOTICE_ROWS if snapshot.fill else _NOTICE_ROWS


def _described_rows(snapshot: AnimeSnapshot, columns: int, rows: int) -> int:
    if not snapshot.fill:
        return _LIST_NOTICE_ROWS
    above: int = _context_rows(snapshot) + 2
    keys: int = len(_key_lines(snapshot, columns - _MARGIN))
    return min(max(rows - above - keys - int(snapshot.editing_range), int(bool(snapshot.notice))), _LIST_NOTICE_ROWS)


def _footer_rows(snapshot: AnimeSnapshot, columns: int, rows: int) -> int:
    summary: int = int(snapshot.screen is AnimeScreen.EPISODES or snapshot.editing_range)
    return _notice_rows(snapshot, columns, rows) + summary


def _context(snapshot: AnimeSnapshot) -> str:
    return CRUMB_SEPARATOR.join(snapshot.crumbs) if snapshot.crumbs else snapshot.title


def _empty_rows(snapshot: AnimeSnapshot) -> int:
    if snapshot.heading or _context(snapshot):
        return 0
    return 1 if snapshot.subheading or snapshot.global_status else _CONTEXT_ROWS


def _heading_lines(snapshot: AnimeSnapshot) -> list[Text]:
    status: Text = snapshot.subheading or Text(snapshot.global_status, _COLORS[snapshot.status_kind])
    heading: Text = snapshot.heading or Text(_context(snapshot), "white_bold")
    return [*heading.split("\n"), status]


def _filled(snapshot: AnimeSnapshot, columns: int, rows: int) -> tuple[int, int]:
    keys: tuple[str, ...] = _key_lines(snapshot, columns - _MARGIN)
    context: int = _context_rows(snapshot)
    heading: int = context if snapshot.screen in _LIST_SCREENS else context + 1
    spare: int = rows - heading - _footer_rows(snapshot, columns, rows) - len(keys)
    start: int = -min(max(_empty_rows(snapshot), 1 - spare), context)
    return start, spare - start


def render_anime(snapshot: AnimeSnapshot, columns: int, rows: int, now: float) -> AnimeFrame:
    """Render ``rows`` lines: content centered above the keys, info and keys pinned to the bottom."""
    width: int = max(columns, 1)
    visible: int = shown_rows(snapshot, columns, rows)
    if not visible:
        small: _Canvas = _Canvas(width, 1)
        small.center(0, Text("Powiększ terminal do 50 x 12", "warning"))
        return small.finish(0, None)
    if snapshot.screen is not AnimeScreen.RELEASES and snapshot.screen not in _LIST_SCREENS:
        items: tuple[AnimeRow, ...] = tuple(replace(item, title=spaced_symbols(item.title)) for item in snapshot.items)
        snapshot = replace(snapshot, items=items)
    keys: tuple[str, ...] = _key_lines(snapshot, width - _MARGIN)
    shown: int = len(snapshot.items[snapshot.offset : snapshot.offset + visible])
    query: bool = snapshot.screen is AnimeScreen.QUERY
    listed: bool = snapshot.screen in _LIST_SCREENS
    context: int = _context_rows(snapshot)
    heading: int = _QUERY_HEADING_ROWS if query else context if listed else context + 1
    height: int = heading + (1 if query else max(shown, 1))
    canvas: _Canvas = _Canvas(width, rows)
    canvas.opens = snapshot.screen not in _TEXT_SCREENS
    beside: _Beside | None = _beside(canvas, snapshot, now, visible)
    fixed: int | None = _filled(snapshot, width, rows)[0] if snapshot.fill else None
    if query:
        fixed = max(min((rows - len(keys) - 1) // 2 - heading, rows - FOOTER_ROWS - height), 0)
    empty: int = _empty_rows(snapshot)
    start, band = cover_block(
        rows - len(keys),
        height,
        None if beside is None else snapshot.cover,
        bottom=_footer_top(canvas, snapshot),
        ceiling=rows - _pinned_rows(snapshot),
        fixed=fixed,
        empty=empty,
    )
    if band is None:
        beside = None
        snapshot = replace(snapshot, cover=None)
    canvas.top = start + heading
    if not query:
        canvas.center(start, *_heading_lines(snapshot), selectable=True, beside=beside)
        if snapshot.heading is None and start >= 0:
            mark_crumbs(canvas.lines[start], snapshot.crumbs)
    title_width: int = 0
    if query:
        _query(canvas, snapshot)
    elif listed:
        title_width = _list(canvas, snapshot, visible)
    else:
        if beside is not None and band is not None and snapshot.cover is not None:
            firsts: dict[int, int] = {snapshot.offset + line: canvas.top + line for line in range(max(shown, 1))}
            text: range = range(max(start + empty, 0), start + height)
            place_cover(canvas.lines, snapshot.cover, beside.margin, band, text, firsts, snapshot.highlight)
        title_width = _table(canvas, snapshot, visible, now, beside)
    _footer(canvas, snapshot, keys, title_width, now, visible)
    return canvas.finish(visible, snapshot.selection, canvas.top)


def cover_block(  # noqa: PLR0913
    area: int,
    height: int,
    cover: tuple[int, int] | None,
    *,
    bottom: int,
    ceiling: int | None = None,
    fixed: int | None = None,
    empty: int = 0,
) -> tuple[int, range | None]:
    """Return the first of *height* rows centered in *area*, and the band of the slot beside them if it fits.

    A cover never moves the rows: the slot stands in the middle of the ones after the *empty* first rows, or its band is
    as high as they are when they are more than the slot takes.
    """
    centered: int = max(min((area - height) // 2, (area if ceiling is None else ceiling) - height), 0)
    start: int = centered if fixed is None else fixed
    if cover is None or cover[1] > bottom:
        return start, None
    text: range = range(max(start + empty, 0), start + height)
    if len(text) >= cover[1]:
        return start, text
    top: int = max(min(text.start - (cover[1] - len(text)) // 2, bottom - cover[1]), 0)
    return start, range(top, top + cover[1])


def _query(canvas: _Canvas, snapshot: AnimeSnapshot) -> None:
    canvas.center(canvas.top - _QUERY_HEADING_ROWS, Text(_QUERY_TITLE, "white_bold"))
    if snapshot.busy:
        canvas.center(canvas.top, Text(snapshot.busy, "brand_accent"))
        return
    left: int = query_left(canvas.width, snapshot.field)
    prompt: Text = Text(f"{POINTER} ", "brand_accent" if snapshot.query_focused else "gray")
    canvas.write(canvas.top, left, prompt, selectable=False)
    canvas.write(canvas.top, left + 2, (snapshot.rendered_field or Text(snapshot.field)).copy(), selectable=True)
    below: int = canvas.top + _QUERY_HEADING_ROWS
    if snapshot.subheading is not None and below < _footer_top(canvas, snapshot):
        canvas.center(below, snapshot.subheading)


def _list(canvas: _Canvas, snapshot: AnimeSnapshot, visible: int) -> int:
    items: tuple[AnimeRow, ...] = snapshot.items[snapshot.offset : snapshot.offset + visible]
    draft: bool = snapshot.screen is AnimeScreen.DRAFT
    prefix: int = 2 if snapshot.screen is AnimeScreen.FILES or draft else 0
    boxed: int = 4 if draft and any(item.number for item in items) else 0
    block: list[AnimeRow] = [item for item in items if not (draft and item.key.startswith("line"))]
    canvas.place(max((Text(item.title).cell_len for item in block), default=0) + prefix + boxed)
    for index, item in enumerate(items):
        row: int = canvas.top + index
        if item.navigable:
            canvas.tag(row, index + snapshot.offset)
        active: bool = index + snapshot.offset == snapshot.cursor and item.navigable
        style: str = "brand_accent" if snapshot.screen is AnimeScreen.BUSY else "white_bold"
        if item.key == EMPTY_KEY:
            style = "gray"
        if draft:
            style = "brand_accent" if active else "white_bold" if item.navigable else "gray"
        if draft and item.key.startswith("line"):
            canvas.center(row, Text(item.title, style), selectable=True)
            continue
        if prefix and active:
            canvas.put(row, 0, _pointer(active=True), "brand_accent")
        box: int = boxed if item.number else 0
        if box:
            canvas.box(row, prefix, marked=item.key in snapshot.selected)
        canvas.put(
            row,
            prefix + box if item.navigable or not draft else 0,
            item.title,
            style,
            selectable=(
                snapshot.screen is not AnimeScreen.BUSY and item.key != EMPTY_KEY and (not draft or bool(item.number))
            ),
        )
    return canvas.columns - prefix


def _spec(snapshot: AnimeSnapshot) -> Table:
    return table_of(snapshot.screen, snapshot.columns)


def _values(snapshot: AnimeSnapshot, item: AnimeRow, now: float) -> list[str]:
    values: list[str] = list(_spec(snapshot).values(item))
    if snapshot.screen is AnimeScreen.EPISODES and item.key in snapshot.searching:
        values[-1] = f"{spinner_frame(now)} Szukam"
    return values


def _widths(  # noqa: PLR0913
    snapshot: AnimeSnapshot, spec: Table, limit: int, now: float, visible: int, *, whole: bool = False
) -> tuple[list[int], list[int]]:
    widths: list[int] = [
        max(Text(column.label).cell_len, needed)
        for column, needed in zip(spec.columns, snapshot.widths or (0,) * len(spec.columns), strict=True)
    ]
    releases: bool = snapshot.screen is AnimeScreen.RELEASES
    measured: tuple[AnimeRow, ...] = (
        snapshot.items if releases or whole else snapshot.items[snapshot.offset : snapshot.offset + visible]
    )
    for item in () if snapshot.widths else measured:
        for position, value in enumerate(_values(snapshot, item, now)):
            widths[position] = max(widths[position], Text(value).cell_len)
    if spec.whole_status:
        widths[-1] = max([widths[-1], *(Text(_values(snapshot, item, now)[-1]).cell_len for item in snapshot.items)])
    if releases:
        widths[-1] = min(widths[-1], limit - spec.prefix - len("Wydanie") - len("Jakość") - 4)
    empty: set[int] = _empty_columns(snapshot, spec)
    shown: list[int] = [position for position in range(len(widths)) if position not in empty]
    floor: list[int] = list(widths)
    floor[spec.title] = min(widths[spec.title], spec.floor)
    for position in spec.leaving:
        if _table_width(spec, floor, shown) <= limit:
            break
        if position in shown:
            shown.remove(position)
    total: int = _table_width(spec, widths, shown)
    if total > limit:
        label: str = spec.columns[spec.title].label
        widths[spec.title] = max(widths[spec.title] - (total - limit), Text(label).cell_len)
    return widths, shown


def _empty_columns(snapshot: AnimeSnapshot, spec: Table) -> set[int]:
    if not spec.drops_empty:
        return set()
    return {
        position for position in spec.leaving if not any(spec.columns[position].value(item) for item in snapshot.items)
    }


def _table_width(spec: Table, widths: list[int], shown: list[int]) -> int:
    return spec.prefix + sum(widths[position] for position in shown) + 2 * (len(shown) - 1)


def _table(canvas: _Canvas, snapshot: AnimeSnapshot, visible: int, now: float, beside: _Beside | None) -> int:
    spec: Table = _spec(snapshot)
    widths, shown, _cover = _layout(canvas, snapshot, spec, now, visible)
    width: int = _table_width(spec, widths, shown)
    canvas.place(width)
    if beside is not None:
        canvas.left = beside.left + (beside.width - width) // 2
    columns: list[tuple[int, int, int]] = []
    column: int = spec.prefix
    for position in shown:
        columns.append((position, column, widths[position]))
        label: str = spec.columns[position].label
        shown_label: str = label.rjust(widths[position]) if spec.columns[position].right else label
        canvas.put(canvas.top - 1, column, shown_label, "gray")
        column += widths[position] + 2
    for index, item in enumerate(snapshot.items[snapshot.offset : snapshot.offset + visible], snapshot.offset):
        _item(canvas, snapshot, item, index, now, tuple(columns))
    return widths[spec.title]


def _layout(
    canvas: _Canvas, snapshot: AnimeSnapshot, spec: Table, now: float, visible: int
) -> tuple[list[int], list[int], int]:
    """Return column widths, shown columns and cover columns: the title shortens first, then the cover goes."""
    limit, cover = _table_room(canvas, snapshot)
    widths, shown = _widths(snapshot, spec, limit, now, visible, whole=cover > 0)
    longest: int = (
        snapshot.widths[spec.title]
        if snapshot.widths
        else max((Text(_values(snapshot, item, now)[spec.title]).cell_len for item in snapshot.items), default=0)
    )
    floor: int = TITLE_FLOOR if snapshot.screen in _DESCRIBED_SCREENS else spec.floor
    if not cover or (_table_width(spec, widths, shown) <= limit and widths[spec.title] >= min(floor, longest)):
        return widths, shown, cover
    widths, shown = _widths(snapshot, spec, canvas.width - _MARGIN, now, visible)
    return widths, shown, 0


def _table_room(canvas: _Canvas, snapshot: AnimeSnapshot) -> tuple[int, int]:
    """Return the cells a table may take and the cover slot columns left of it, 0 when the slot does not fit."""
    limit: int = canvas.width - _MARGIN
    narrowed: int | None = None if snapshot.cover is None else beside_cover(canvas.width, snapshot.cover)
    if narrowed is None or snapshot.cover is None:
        return limit, 0
    return narrowed, snapshot.cover[0]


def _beside(canvas: _Canvas, snapshot: AnimeSnapshot, now: float, visible: int) -> _Beside | None:
    if snapshot.cover is None or snapshot.screen is AnimeScreen.QUERY or snapshot.screen in _LIST_SCREENS:
        return None
    spec: Table = _spec(snapshot)
    widths, shown, cover = _layout(canvas, snapshot, spec, now, visible)
    room: int | None = beside_cover(canvas.width, snapshot.cover)
    if not cover or room is None:
        return None
    heading: int = max(line.cell_len for line in _heading_lines(snapshot))
    table: int = _table_width(spec, widths, shown)
    width: int = min(max(table, heading), room)
    margin, left = cover_columns(canvas.width, snapshot.cover, width)
    return _Beside(margin, left, width, left + (width - table) // 2 + (spec.prefix + table) // 2)


def _footer_top(canvas: _Canvas, snapshot: AnimeSnapshot) -> int:
    """Return the first row of the notices and keys pinned under a table."""
    rows: int = len(canvas.lines)
    return rows - len(_key_lines(snapshot, canvas.width - _MARGIN)) - _footer_rows(snapshot, canvas.width, rows)


def beside_cover(width: int, cover: tuple[int, int]) -> int | None:
    """Return the cells a list or table may take beside the cover slot, or None when too few are left."""
    narrowed: int = width - cover[0] - 3 * _COVER_GAP
    return None if narrowed < TITLE_FLOOR else narrowed


def cover_columns(width: int, cover: tuple[int, int], block: int) -> tuple[int, int]:
    """Return the first cell of the cover slot and of the *block* beside it, the two centered as one."""
    margin: int = max((width - cover[0] - _COVER_GAP - block) // 2, _COVER_GAP)
    return margin, margin + cover[0] + _COVER_GAP


def heading_cell(middle: int, cells: int, left: int, width: int) -> int:
    """Return the first cell of a heading of *cells* over *middle*, inside the block of *width* cells at *left*."""
    return max(min(middle - cells // 2, left + width - cells), left)


def place_cover(  # noqa: PLR0913, PLR0917
    lines: list[Text],
    cover: tuple[int, int],
    margin: int,
    band: range,
    rows: range,
    firsts: Mapping[int, int],
    highlight: int | None,
) -> None:
    """Anchor the slot at *margin* in *band* on the highlighted item, else *rows*, at the edge facing an undrawn one."""
    if highlight is not None:
        row: int = firsts.get(highlight, band.start - cover[1] if highlight < min(firsts, default=0) else band.stop)
        rows = range(row, row + 1)
    top: int = max(min(rows.start - (cover[1] - len(rows)) // 2, band.stop - cover[1]), band.start)
    lines[top] = _overwrite(lines[top], margin, mark_inert(Text(NATIVE_IMAGE_ANCHOR)))


def _overwrite(line: Text, column: int, value: Text) -> Text:
    """Return *line* with *value* written over its cells from *column*, padding a shorter line with spaces."""
    padded: Text = line + " " * (column - line.cell_len) if line.cell_len < column else line
    result: Text = padded[: character_offset(padded.plain, column)]
    result.append_text(value)
    result.append_text(padded[character_offset(padded.plain, column + value.cell_len) :])
    return result


def _pointer(*, active: bool) -> str:
    pointer: Text = Text()
    append_wrapped_row(pointer, 0, ("",), active, "")
    return pointer.plain.rstrip("\n")


def _item(  # noqa: PLR0913, PLR0917
    canvas: _Canvas,
    snapshot: AnimeSnapshot,
    item: AnimeRow,
    index: int,
    now: float,
    columns: tuple[tuple[int, int, int], ...],
) -> None:
    row: int = canvas.top + index - snapshot.offset
    if item.navigable:
        canvas.tag(row, index)
    active: bool = index == snapshot.cursor and item.navigable
    canvas.put(row, 0, _pointer(active=active), "brand_accent" if active else "white_bold")
    if snapshot.screen in _BOXED_SCREENS:
        boxed: bool = item.key in snapshot.selected or item.eligible
        if boxed or (snapshot.screen is AnimeScreen.EPISODES and item.navigable):
            canvas.box(row, 4 if snapshot.screen is AnimeScreen.RELEASES else 2, marked=item.key in snapshot.selected)
    if snapshot.screen is AnimeScreen.RELEASES:
        canvas.put(row, 2, ("*" if item.suggested else " ") + ("!" if item.uncertain else " "), "warning")
    searching: bool = item.key in snapshot.searching
    values: list[str] = _values(snapshot, item, now)
    spec: Table = _spec(snapshot)
    for position, start, width in columns:
        column: Column = spec.columns[position]
        value: str = values[position].rjust(width) if column.right else values[position]
        if column.seasonal:
            value = _season_cell(value, width)
        status: bool = position == len(values) - 1
        begun: bool = column.counts and value[:1].isdigit() and not value.startswith("0/")
        canvas.put(
            row,
            start,
            fit(value, width),
            "success" if begun else _value_style(value, active=active, item=item, searching=searching and status),
            selectable=not (searching and status),
        )


def _season_cell(value: str, width: int) -> str:
    name, space, year = value.rpartition(" ")
    return f"{f'{name}{space}'.ljust(width - len(year))}{year}" if year.isdecimal() else value


def _value_style(value: str, *, active: bool, item: AnimeRow, searching: bool) -> str:
    style: str | None = state_style(value)
    if not item.navigable or style == "gray":
        return "gray"
    if style == "error":
        return "error"
    if style == "warning" or value in _WARNINGS:
        return "warning"
    if searching:
        return "brand_accent"
    if style == "success":
        return "success"
    return "brand_accent" if active else "white_bold"


def _number_ranges(numbers: list[str]) -> list[str]:
    runs: list[list[str]] = []
    for number in numbers:
        previous: str = runs[-1][-1] if runs else ""
        if previous.isdigit() and number.isdigit() and int(number) == int(previous) + 1:
            runs[-1].append(number)
        else:
            runs.append([number])
    return [run[0] if len(run) == 1 else f"{run[0]}-{run[-1]}" for run in runs]


def _footer(  # noqa: PLR0913, PLR0917
    canvas: _Canvas, snapshot: AnimeSnapshot, keys: tuple[str, ...], title_width: int, now: float, visible: int
) -> None:
    selected: list[str] = [item.number for item in snapshot.items if item.key in snapshot.selected]
    summary: Text = Text(
        f"Zaznaczone: {len(selected)} ({', '.join(_number_ranges(selected))})"
        if selected and snapshot.screen is AnimeScreen.EPISODES
        else "",
        style="brand_accent",
    )
    if snapshot.editing_range:
        summary = Text(f"{snapshot.field_label}: ", style="brand_accent")
        summary.append_text(snapshot.rendered_field or Text(snapshot.field))
    summary.truncate(canvas.width - _MARGIN, overflow="ellipsis")
    notice: str = snapshot.notice
    listed: bool = snapshot.screen in _DESCRIBED_SCREENS
    if not notice and not listed and snapshot.items and snapshot.screen is not AnimeScreen.QUERY:
        item: AnimeRow = snapshot.items[snapshot.cursor]
        full_name: bool = Text(item.title).cell_len > title_width and (
            snapshot.screen is AnimeScreen.RELEASES or not item.detail
        )
        notice = item.title if full_name else item.detail
        if snapshot.screen in {AnimeScreen.SUBSCRIPTIONS, AnimeScreen.RELEASES}:
            notice = _unshown(snapshot, item, canvas, now, visible)
    color: str = _COLORS[snapshot.notice_kind]
    room: int = canvas.width - _MARGIN
    maximum: int = _notice_rows(snapshot, canvas.width, len(canvas.lines))
    lines: list[str] = notice_lines(notice, room, maximum=maximum)
    if listed:
        told: list[str] = [fit(line, room) for line in notice.split("\n")]
        lines = [*told, *_description(snapshot, canvas, now, visible, _LIST_NOTICE_ROWS - len(told))][:maximum]
    bottom: int = len(canvas.lines) - len(keys)
    canvas.center(bottom - len(lines) - 1, summary, selectable=True)
    for index, line in enumerate(lines):
        canvas.center(
            bottom - len(lines) + index, mark_keys(Text(line, style=color), only=ACTION_NOTICES), selectable=True
        )
    for index, line in enumerate(keys):
        hints: Text = mark_keys(Text(line, style="gray"))
        if snapshot.bluray:
            hints.highlight_words((" ".join(BLURAY),), "brand_accent")
        canvas.center(bottom + index, hints)


def _description(snapshot: AnimeSnapshot, canvas: _Canvas, now: float, visible: int, room: int) -> list[str]:
    item: AnimeRow | None = snapshot.described
    if item is None or room < 1:
        return [""] * room
    spec: Table = _spec(snapshot)
    widths, shown, _cover = _layout(canvas, snapshot, spec, now, visible)
    cut: str = item.detail if Text(item.detail).cell_len > widths[spec.title] else ""
    parts: tuple[str, ...] = (*_hidden(spec, shown, _values(snapshot, item, now)), cut, item.original, item.note)
    text: str = " · ".join(part for part in parts if part)
    lines: list[str] = notice_lines(text, canvas.width - _MARGIN, maximum=room)
    return [*lines, *[""] * (room - len(lines))]


def _hidden(spec: Table, shown: list[int], values: list[str]) -> list[str]:
    parts: list[str] = []
    for position in sorted(set(spec.leaving) - set(shown)):
        if spec.columns[position].described or (spec.drops_empty and not values[position]):
            continue
        label: str = spec.columns[position].label
        parts.append(f"{label if label.isupper() else label.lower()} {values[position].strip()}")
    return parts


def _unshown(snapshot: AnimeSnapshot, item: AnimeRow, canvas: _Canvas, now: float, visible: int) -> str:
    spec: Table = _spec(snapshot)
    widths, shown, _cover = _layout(canvas, snapshot, spec, now, visible)
    values: list[str] = _values(snapshot, item, now)
    releases: bool = snapshot.screen is AnimeScreen.RELEASES
    truncated: bool = Text(item.title).cell_len > widths[spec.title]
    parts: list[str] = [item.title] if releases and truncated else []
    if snapshot.screen is AnimeScreen.SUBSCRIPTIONS and (item.detail or Text(values[-1]).cell_len > widths[-1]):
        parts.append(item.detail or values[-1])
    parts.extend(_hidden(spec, shown, values))
    if item.note and not releases:
        parts.append(item.note)
    if releases and Text(values[-1]).cell_len > widths[-1]:
        parts.append(f"pewność {values[-1]}")
    if truncated and not releases:
        parts.append(item.title)
    if releases and item.note:
        parts.append(item.note)
    if releases and not parts:
        parts.append(item.detail)
    return " · ".join(parts)


def notice_lines(notice: str, width: int, *, maximum: int = _NOTICE_ROWS) -> list[str]:
    """Wrap *notice* into at most *maximum* lines without a separator at their ends, never at a no-break space."""
    if not notice:
        return []
    glued: Text = Text(notice.replace(NO_BREAK, _GLUE))
    lines: list[str] = [line.plain for line in glued.wrap(Console(width=width), width)]
    if len(lines) > maximum:
        rest: str = " ".join(line.strip() for line in lines[maximum - 1 :]).replace(_GLUE, " ")
        lines = [*lines[: maximum - 1], fit(rest, width)]
    return [line.strip().removeprefix("· ").removesuffix(" ·").replace(_GLUE, " ") for line in lines]


def _key_lines(snapshot: AnimeSnapshot, width: int) -> tuple[str, ...]:
    """Return the key lines, as many as the controls of any other row need, so the cursor never moves the table."""
    if snapshot.editing_range:
        return pack_footer(("Enter zastosuj", "Esc anuluj"), width)
    keys: tuple[str, ...] = pack_footer(snapshot.controls or ("Esc wróć",), width)
    needed: int = max((len(pack_footer(other, width)) for other in snapshot.other_controls), default=0)
    return (*keys, *("",) * (needed - len(keys)))


def spinner_frame(now: float) -> str:
    """Render Rich's dots animation at ten frames per second from an explicit clock."""
    spinner: Spinner = Spinner("dots", speed=0.8)
    spinner.start_time = 0
    return str(spinner.render(now))
