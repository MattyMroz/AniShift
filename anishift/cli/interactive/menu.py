"""Selectable list layout shared by Manual and State."""

from __future__ import annotations

from collections.abc import Sequence

from rich.console import Console
from rich.text import Text

from anishift.cli.interactive.pointer import (
    POINTER,
    Click,
    ClickKind,
    mark_inert,
    mark_keys,
    mark_row,
    mark_target,
)


def header(title: str, columns: int, rows: int, content_rows: int) -> Text:
    """Build the centered heading used by selectable lists."""
    top: int = max((rows - content_rows - 5) // 2, 0)
    shown: str = truncate_right(title, max(columns - 2, 1))
    left: int = max((columns - len(shown)) // 2, 0)
    content: Text = Text("\n" * top)
    content.append(" " * left)
    content.append_text(mark_inert(Text(shown, style="white_bold")))
    content.append("\n\n")
    return content


def append_row(  # noqa: PLR0913
    content: Text, left: int, label: str | Text, active: bool, marker: str = "  ", *, index: int | None = None
) -> None:
    """Append one selectable row using the shared pointer and palette, tagged with its list ``index``."""
    content.append(" " * left)
    pointer: Text = Text(f"{POINTER} " if active else "  ", style="brand_accent" if active else "white_bold")
    content.append_text(mark_inert(pointer.append(marker)))
    if isinstance(label, Text):
        content.append_text(label)
    else:
        content.append(label, style="brand_accent" if active else "white_bold")
    if index is not None:
        mark_row(content, index)
    content.append("\n")


def left_padding(columns: int, entries: Sequence[str]) -> int:
    """Center a list using the width of its labels and markers."""
    width: int = max((len(entry) for entry in entries), default=1) + 4
    return max((columns - min(width, columns)) // 2, 0)


def fit_entries(entries: Sequence[str], columns: int) -> tuple[str, ...]:
    """Fit list labels inside the terminal margins."""
    width: int = max(columns - 8, 1)
    return tuple(truncate_right(entry, width) for entry in entries)


def truncate_right(value: str, width: int) -> str:
    """Shorten a label with an ellipsis when necessary."""
    if len(value) <= width:
        return value
    if width <= 1:
        return "…"
    return f"{value[: width - 1]}…"


def visible_window(count: int, selected: int, rows: int, *, heights: Sequence[int] | None = None) -> tuple[int, int]:
    """Keep the selected row visible within the list viewport."""
    budget: int = max(rows - 7, 1)
    if heights is not None and count:
        start: int = min(selected, count - 1)
        end: int = start + 1
        used: int = heights[start]
        while start > 0 and used + heights[start - 1] <= max(budget // 2, heights[selected]):
            start -= 1
            used += heights[start]
        while end < count and used + heights[end] <= budget:
            used += heights[end]
            end += 1
        while start > 0 and used + heights[start - 1] <= budget:
            start -= 1
            used += heights[start]
        return start, end
    if count <= budget:
        return 0, count
    start = min(max(selected - budget // 2, 0), count - budget)
    return start, start + budget


def wrap_entries(entries: Sequence[str | Text], columns: int) -> tuple[tuple[str | Text, ...], ...]:
    """Wrap plain labels through Rich, indenting continuations like their line, keeping progress rows intact."""
    width: int = max(columns - 8, 1)
    console: Console = Console(width=width)
    return tuple(
        (label,) if isinstance(label, Text) else _wrap_label(label, console, width) or ("",) for label in entries
    )


def _wrap_label(label: str, console: Console, width: int) -> tuple[str, ...]:
    lines: list[str] = []
    for paragraph in label.split("\n"):
        text: str = paragraph.lstrip(" ")
        indent: str = paragraph[: len(paragraph) - len(text)]
        room: int = max(width - len(indent), 1)
        lines.extend(f"{indent}{line.plain}" for line in Text(text).wrap(console, room))
    return tuple(lines)


def append_wrapped_row(  # noqa: PLR0913
    content: Text, left: int, lines: Sequence[str | Text], active: bool, marker: str, *, index: int | None = None
) -> None:
    """Keep a wrapped title under its label with one pointer and one selection marker."""
    for line_index, line in enumerate(lines):
        label: str | Text = line
        if line_index and isinstance(line, str):
            label = Text(line, style="brand_accent" if active else "white_bold")
        first: bool = line_index == 0
        append_row(content, left, label, active and first, marker if first else " " * len(marker), index=index)


def pack_keys(keys: Sequence[str], width: int, *, optional: Sequence[str] = (), limit: int = 2) -> tuple[str, ...]:
    """Pack key hints into at most ``limit`` lines, dropping ``optional`` hints before cutting the rest."""
    unique: list[str] = list(dict.fromkeys(segment for key in keys for segment in key.split(" · ") if segment))
    lines: list[str] = _pack(unique, width)
    for dropped in optional:
        if len(lines) <= limit:
            break
        unique = [segment for segment in unique if segment != dropped]
        lines = _pack(unique, width)
    if len(lines) > limit:
        lines = [*lines[: limit - 1], truncate_right(" · ".join(lines[limit - 1 :]), width)]
    return tuple(lines)


def _pack(segments: Sequence[str], width: int) -> list[str]:
    lines: list[str] = []
    for segment in segments:
        joined: str = f"{lines[-1]} · {segment}" if lines else segment
        if lines and Text(joined).cell_len <= width:
            lines[-1] = joined
        else:
            lines.append(truncate_right(segment, width))
    return lines


def _fitted_block(title: Text, painted_rows: Sequence[Sequence[Text]], budget: int, pointed: int) -> list[Text]:
    lines: list[Text] = [line for painted in painted_rows for line in painted]
    if len(lines) + 2 <= budget:
        return [title, Text(), *lines]
    last: int = sum(map(len, painted_rows[: pointed + 1]))
    first: int = max(last - max(budget, 1), 0)
    return lines[first : first + max(budget, 1)]


def centered_cell(columns: int, cells: int, left: int = 1) -> int:
    """Return the first cell of a heading of *cells* on the axis of the window, moved off what ends before *left*."""
    return max(min(max((columns - cells) // 2, left), columns - cells - 1), 0)


def paint_form(  # noqa: PLR0913, PLR0917
    title: Text,
    painted_rows: Sequence[Sequence[Text]],
    pointed: int,
    left: int,
    footer: Sequence[str | Text],
    columns: int,
    rows: int,
    *,
    floor: int = 1,
) -> Text:
    """Center *title* from *floor* on over *painted_rows* at *left*; a low window gets only the rows up to *pointed*."""
    mark_inert(title)
    budget: int = rows - len(footer) - 1
    block: list[Text] = _fitted_block(title, painted_rows, budget, pointed)
    content: Text = Text("\n" * max(min((rows - len(block) - 3) // 2, budget - len(block)), 0))
    for line in block:
        indent: int = centered_cell(columns, title.cell_len, floor) if line is title else left
        line.truncate(max(columns - indent - 1, 1))
        line.pad_left(indent)
        content.append_text(line)
        content.append("\n")
    return with_footer(content, footer, columns, rows)


def _painted_choice(label: str, click_key: str, marks: tuple[str, str], *, chosen: bool, pointed: bool) -> Text:
    line: Text = mark_inert(Text(f"{POINTER} " if pointed else "  ", style="brand_accent"))
    start: int = len(line)
    line.append(marks[0] if chosen else marks[1], style="brand_accent" if chosen else "gray")
    line.append(f" {label}", style="brand_accent" if pointed else "white_bold")
    mark_target(line, start, len(line), Click(ClickKind.KEY, key=click_key))
    return line


def paint_choices(  # noqa: PLR0913, PLR0917
    title: str,
    choices: Sequence[tuple[str, bool]],
    pointed: int,
    click_key: str,
    hint: str,
    columns: int,
    rows: int,
    *,
    exclusive: bool,
) -> Text:
    """Paint one row for each of *choices*, named by *click_key* and its number; *exclusive* ones get a round mark."""
    marks: tuple[str, str] = ("●", "○") if exclusive else ("[x]", "[ ]")
    painted: list[list[Text]] = [
        [_painted_choice(label, f"{click_key}{index}", marks, chosen=chosen, pointed=index == pointed)]
        for index, (label, chosen) in enumerate(choices)
    ]
    width: int = max(line.cell_len for (line,) in painted)
    hints: tuple[str, ...] = pack_keys((hint,), max(columns - 2, 1))
    left: int = max((columns - width) // 2, 1)
    return paint_form(Text(title, style="white_bold"), painted, pointed, left, ("", *hints), columns, rows)


def with_footer(content: Text, hints: Sequence[str | Text], columns: int, rows: int) -> Text:
    """Pin centered keyboard hints above the shared application status line."""
    width: int = max(columns - 2, 1)
    console: Console = Console(width=width)
    footer: list[Text] = [
        line
        for hint in hints
        for line in (
            (hint if isinstance(hint, Text) else mark_keys(mark_inert(Text(hint, style="gray")))).wrap(console, width)
            or (Text(),)
        )
    ]
    footer = footer[: max(rows - 1, 1)]
    budget: int = max(rows - 1 - len(footer), 0)
    body: list[Text] = list(content.split("\n"))[:budget]
    result: Text = Text("\n").join(body)
    result.append("\n" * max(budget - len(body) + int(bool(body)), 0))
    for index, line in enumerate(footer):
        if index:
            result.append("\n")
        result.append(" " * max((columns - line.cell_len) // 2, 0))
        result.append_text(line)
    return result
