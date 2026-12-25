"""Shared single-line editing, selection and cursor rendering for every text field."""

from __future__ import annotations

from typing import Final

from prompt_toolkit.application.current import get_app
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.document import Document
from prompt_toolkit.selection import SelectionState
from rich.text import Text

from anishift.cli.interactive.pointer import Click, ClickKind, character_offset, mark_target
from anishift.text.graphemes import split_graphemes

__all__ = ["EDIT_KEYS", "TextInput", "is_edit_key"]

# ── Constants ─────────────────────────────────────────────────────────────────

EDIT_KEYS: Final[frozenset[str]] = frozenset(
    {
        "left",
        "right",
        "home",
        "end",
        "backspace",
        "delete",
        "space",
        "ctrl-left",
        "ctrl-right",
        "ctrl-home",
        "ctrl-end",
        "ctrl-backspace",
        "ctrl-delete",
        "shift-left",
        "shift-right",
        "shift-home",
        "shift-end",
        "ctrl-shift-left",
        "ctrl-shift-right",
        "ctrl-shift-home",
        "ctrl-shift-end",
        "select-all",
        "cut",
        "copy",
        "paste",
        "undo",
        "redo",
    }
)
"""Normalized editing keys shared by all fields and delayed settings saves."""


def is_edit_key(key: str) -> bool:
    """Whether a normalized key belongs to single-line editing."""
    return key in EDIT_KEYS or key.startswith(("text:", "paste:"))


class TextInput:
    """One text buffer with ordinary editing, an optional replace-on-first-type value or a *secret* never copied."""

    def __init__(self, text: str = "", *, pristine: bool = False, secret: bool = False) -> None:
        self._buffer: Buffer = Buffer(document=Document(text, len(text)), multiline=False)
        self.pristine: bool = pristine
        self.secret: bool = secret

    @property
    def text(self) -> str:
        """Return the complete unmasked value."""
        return self._buffer.text

    @property
    def cursor(self) -> int:
        """Return the cursor's character offset."""
        return self._buffer.cursor_position

    @property
    def selected(self) -> bool:
        """Whether a nonempty range is selected."""
        start, end = self._buffer.document.selection_range()
        return self._buffer.selection_state is not None and start != end

    def reset(self, text: str = "", *, pristine: bool = False) -> None:
        """Replace the field value and discard selection and undo history."""
        self._buffer.reset(document=Document(text, len(text)))
        self.pristine = pristine

    @property
    def selected_text(self) -> str:
        """Return the selected source text without changing clipboard or selection."""
        start, end = self._buffer.document.selection_range()
        return self.text[start:end] if self.selected else ""

    @property
    def selection_range(self) -> tuple[int, int] | None:
        """Return selected character bounds for a renderer without changing the buffer."""
        return self._buffer.document.selection_range() if self.selected else None

    def handle(self, key: str) -> bool:
        """Apply one key and report consumption; unselected Ctrl+C remains an interrupt."""
        if key == "interrupt":
            if not self.selected:
                return False
            key = "copy"
        if not is_edit_key(key):
            return False
        if key in EDIT_KEYS and key.endswith(("left", "right", "home", "end")):
            self._move(key)
            return True
        if key in {"copy", "cut", "select-all", "undo", "redo"}:
            self._command(key)
            return True
        if key in {"backspace", "delete", "ctrl-backspace", "ctrl-delete"}:
            self._delete(key)
            return True
        text: str = (
            get_app().clipboard.get_data().text if key == "paste" else " " if key == "space" else key.split(":", 1)[1]
        )
        self._insert("".join(character for character in text if character.isprintable()))
        return True

    def render(self, width: int, *, masked: bool = False, focused: bool = True) -> Text:
        """Render the value with cursor and selection while focused; an empty idle field keeps one clickable cell."""
        value: str = "•" * len(self.text) if masked else self.text
        line: Text = Text(value if value or focused else " ", style="white_bold" if focused else "gray")
        if not focused:
            line.truncate(max(width, 1), overflow="crop")
            mark_target(line, 0, len(line), Click(ClickKind.FIELD, 0))
            return line
        if self.selected:
            selection_start, selection_end = self._buffer.document.selection_range()
            line.stylize("reverse", selection_start, selection_end)
        if self.cursor == len(value):
            line.append(" ")
        start: int = 0
        end: int = 0
        for grapheme in split_graphemes(line.plain):
            end = start + len(grapheme)
            if self.cursor < end:
                break
            start = end
        line.stylize("reverse", start, end)
        cursor_cells: int = line[:end].cell_len
        hidden: int = character_offset(line.plain, min(max(cursor_cells - max(width, 1), 0), line[:start].cell_len))
        result: Text = line[hidden:]
        result.truncate(max(width, 1), overflow="crop")
        mark_target(result, 0, len(result), Click(ClickKind.FIELD, hidden))
        return result

    def place(self, index: int, anchor: int | None = None) -> None:
        """Put the cursor before character ``index``, selecting from ``anchor`` if given, else dropping a selection."""
        self._buffer.selection_state = (
            None if anchor is None or anchor == index else SelectionState(min(max(anchor, 0), len(self.text)))
        )
        self._buffer.cursor_position = min(max(index, 0), len(self.text))
        self.pristine = False

    def _move(self, key: str) -> None:
        selecting: bool = "shift-" in key
        document: Document = self._buffer.document
        if selecting and self._buffer.selection_state is None:
            self._buffer.selection_state = SelectionState(self.cursor)
        if key.endswith("home"):
            target: int = 0
        elif key.endswith("end"):
            target = len(self.text)
        elif key.startswith("ctrl-"):
            delta: int = (
                (document.find_previous_word_beginning() or -self.cursor)
                if key.endswith("left")
                else (document.find_next_word_beginning() or len(self.text) - self.cursor)
            )
            target = self.cursor + delta
        elif self.selected and not selecting:
            start, end = document.selection_range()
            target = start if key.endswith("left") else end
        else:
            target = self.cursor + (-1 if key.endswith("left") else 1)
        self._buffer.cursor_position = min(max(target, 0), len(self.text))
        if not selecting:
            self._buffer.selection_state = None
        self.pristine = False

    def _delete(self, key: str) -> None:
        self._buffer.save_to_undo_stack()
        self.pristine = False
        if self.selected:
            self._buffer.cut_selection()
            return
        previous: bool = key.endswith("backspace")
        count: int = 1
        if key.startswith("ctrl-"):
            document: Document = self._buffer.document
            count = (
                -(document.find_previous_word_beginning() or -self.cursor)
                if previous
                else (document.find_next_word_ending() or len(self.text) - self.cursor)
            )
        if previous:
            self._buffer.delete_before_cursor(count)
        else:
            self._buffer.delete(count)

    def _insert(self, text: str) -> None:
        if not text:
            return
        self._buffer.save_to_undo_stack()
        if self.pristine:
            self._buffer.document = Document()
        elif self.selected:
            self._buffer.cut_selection()
        self.pristine = False
        self._buffer.insert_text(text)

    def _command(self, key: str) -> None:
        self.pristine = False
        if key == "select-all":
            self._buffer.selection_state = SelectionState(0)
            self._buffer.cursor_position = len(self.text)
        elif key == "undo":
            self._buffer.undo()
        elif key == "redo":
            self._buffer.redo()
        elif self.selected:
            selection: SelectionState | None = self._buffer.selection_state
            if key == "cut":
                self._buffer.save_to_undo_stack()
            get_app().clipboard.set_data(
                self._buffer.cut_selection() if key == "cut" else self._buffer.copy_selection()
            )
            if key == "copy":
                self._buffer.selection_state = selection
