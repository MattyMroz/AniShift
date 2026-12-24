"""Window in which the owner chooses the columns of a table, and the choices kept in the settings."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Final, Protocol

from rich.cells import cell_len
from rich.text import Text

from anishift.cli.interactive.anime_columns import Column, ColumnChoice
from anishift.cli.interactive.menu import pack_keys, paint_form
from anishift.cli.interactive.pointer import POINTER, Click, ClickKind, mark_inert, mark_target
from anishift.config.field_catalog import SettingValue
from anishift.config.user_settings import UserSettings
from anishift.errors import AniShiftError
from anishift.utils.logger import get_logger

__all__ = ["ChosenColumns", "ColumnForm", "render_columns"]

logger = get_logger(__name__)

# ── Constants ─────────────────────────────────────────────────────────────────

_CLICK_KEY: Final[str] = "column:"
"""Prefix of the key a click on a row sends, followed by the row."""

_HINT: Final[str] = "↑↓ wybierz · Space pokaż lub ukryj · ←→ przesuń · R układ początkowy · Esc zapisz i wróć"
"""Keys of the window."""

_STEPS: Final[Mapping[str, int]] = MappingProxyType({"up": -1, "left": -1, "down": 1, "right": 1})
"""Direction of every arrow: up and down move the cursor, left and right the column."""


# ── Types ─────────────────────────────────────────────────────────────────────


class ColumnSettings(Protocol):
    """Panel preferences as the application facade offers them."""

    def settings_snapshot(self) -> UserSettings:
        """Return the preferences this panel runs on."""

    def update_setting(self, setting_id: str, value: SettingValue) -> UserSettings:
        """Change one preference in the stored file."""

    def reload_preferences(self) -> None:
        """Take the preferences another window has stored."""


# ── Choices ───────────────────────────────────────────────────────────────────


class ChosenColumns:
    """Columns the owner chose for every table, read from *settings* once and kept there with each change."""

    def __init__(self, settings: ColumnSettings | None = None) -> None:
        self._settings: ColumnSettings | None = settings
        self._names: dict[str, tuple[str, ...]] = {}

    def names(self, choice: ColumnChoice) -> tuple[str, ...]:
        """Return the names of the shown columns of *choice*, without the ones this version does not know."""
        known: tuple[str, ...] | None = self._names.get(choice.setting)
        if known is None:
            stored: tuple[str, ...] = choice.initial
            if self._settings is not None:
                stored = getattr(self._settings.settings_snapshot(), choice.setting)
            known = self._names[choice.setting] = choice.known(stored)
        return known

    def reread(self) -> None:
        """Take what another window has stored, so a change made here does not bring an older choice back."""
        if self._settings is None:
            return
        try:
            self._settings.reload_preferences()
        except (AniShiftError, OSError, ValueError) as problem:
            logger.warning("The stored columns were not read again", error_class=type(problem).__name__)
            return
        self._names.clear()

    def keep(self, choice: ColumnChoice, names: tuple[str, ...]) -> bool:
        """Show *names* from now on and answer whether they are stored for the next start too."""
        self._names[choice.setting] = names
        if self._settings is None:
            return True
        try:
            self._settings.update_setting(choice.setting, names)
        except (AniShiftError, OSError, ValueError) as problem:
            logger.warning("The columns were not saved", setting=choice.setting, error_class=type(problem).__name__)
            return False
        return True


# ── Form ──────────────────────────────────────────────────────────────────────


class ColumnForm:
    """Every column of one table with a mark at the shown ones, which stand first in the order of the table."""

    def __init__(self, choice: ColumnChoice, names: tuple[str, ...]) -> None:
        self.choice: ColumnChoice = choice
        self.row: int = 0
        self._opened: tuple[str, ...] = names
        self._columns: list[Column] = []
        self._shown: set[str] = set()
        self._lay_out(names)

    def _lay_out(self, names: tuple[str, ...]) -> None:
        self._shown = set(names)
        hidden: tuple[Column, ...] = tuple(column for column in self.choice.columns if column.name not in self._shown)
        self._columns = [*self.choice.chosen(names), *hidden]

    @property
    def names(self) -> tuple[str, ...]:
        """Names of the shown columns from the left."""
        return tuple(column.name for column in self._columns if column.name in self._shown)

    @property
    def changed(self) -> bool:
        """Whether the table will look different than when the window opened."""
        return self.names != self._opened

    def lines(self) -> tuple[tuple[str, bool], ...]:
        """Return the label of every row and whether its column is shown."""
        return tuple((column.label, column.name in self._shown) for column in self._columns)

    def handle(self, key: str) -> None:
        """Change the window by one *key*."""
        letter: str = key.casefold()
        if key.startswith(_CLICK_KEY):
            self.row = int(key.removeprefix(_CLICK_KEY))
            self._toggle()
        elif key in {"up", "down"}:
            self.row = self._beside(key)
        elif key in {"left", "right"}:
            self._move(self._beside(key))
        elif key == "space":
            self._toggle()
        elif letter == "text:r":
            self._lay_out(self.choice.initial)

    def _beside(self, key: str) -> int:
        return min(max(self.row + _STEPS[key], 0), len(self._columns) - 1)

    def _move(self, target: int) -> None:
        self._columns.insert(target, self._columns.pop(self.row))
        self.row = target

    def _toggle(self) -> None:
        self._shown ^= {self._columns[self.row].name}


# ── Frame ─────────────────────────────────────────────────────────────────────


def _painted_row(label: str, index: int, *, shown: bool, pointed: bool) -> Text:
    line: Text = mark_inert(Text(f"{POINTER} " if pointed else "  ", style="brand_accent"))
    start: int = len(line)
    line.append("[x]" if shown else "[ ]", style="brand_accent" if shown else "gray")
    line.append(f" {label}", style="brand_accent" if pointed else "white_bold")
    mark_target(line, start, len(line), Click(ClickKind.KEY, key=f"{_CLICK_KEY}{index}"))
    return line


def render_columns(form: ColumnForm, columns: int, rows: int) -> Text:
    """Paint every column of *form* in one centered block, which no change of a mark or of the order moves."""
    painted: list[list[Text]] = [
        [_painted_row(label, index, shown=shown, pointed=index == form.row)]
        for index, (label, shown) in enumerate(form.lines())
    ]
    width: int = max(cell_len(line.plain) for (line,) in painted)
    title: Text = Text(f"KOLUMNY: {form.choice.name}", style="white_bold")
    hints: tuple[str, ...] = pack_keys((_HINT,), max(columns - 2, 1))
    return paint_form(title, painted, form.row, max((columns - width) // 2, 1), ("", *hints), columns, rows)
