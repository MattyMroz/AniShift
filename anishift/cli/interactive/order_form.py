"""Window in which the owner chooses the order of a list."""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from typing import Final

from rich.text import Text

from anishift.cli.interactive.menu import paint_choices
from anishift.cli.interactive.pointer import CRUMB_SEPARATOR

__all__ = ["OrderForm", "render_orders"]

# ── Constants ─────────────────────────────────────────────────────────────────

_CLICK_KEY: Final[str] = "order:"
"""Prefix of the key a click on a row sends, followed by the row."""

_HINT: Final[str] = "↑↓ wybierz · Space zaznacz · Enter zaznacz i wróć · Esc wróć"
"""Keys of the window."""


# ── Form ──────────────────────────────────────────────────────────────────────


class OrderForm[Order: StrEnum]:
    """Every order of one list with a mark at the *current* one, where the cursor starts."""

    def __init__(self, name: str, orders: Mapping[Order, str], current: Order) -> None:
        self.name: str = name
        self.current: Order = current
        self._orders: tuple[tuple[Order, str], ...] = tuple(orders.items())
        self.row: int = tuple(orders).index(current)

    def lines(self) -> tuple[tuple[str, bool], ...]:
        """Return the label of every row, with a capital first letter, and whether it is the current order."""
        return tuple((label[:1].upper() + label[1:], order is self.current) for order, label in self._orders)

    def handle(self, key: str) -> Order | None:
        """Move by one *key* or mark the order it chooses and return it."""
        if key in {"up", "down"}:
            self.row = (self.row + (1 if key == "down" else -1)) % len(self._orders)
            return None
        if key.startswith(_CLICK_KEY):
            self.row = int(key.removeprefix(_CLICK_KEY))
        elif key not in {"enter", "space"}:
            return None
        self.current = self._orders[self.row][0]
        return self.current


# ── Frame ─────────────────────────────────────────────────────────────────────


def render_orders[Order: StrEnum](form: OrderForm[Order], columns: int, rows: int) -> Text:
    """Paint every order of *form* in one centered block."""
    title: str = CRUMB_SEPARATOR.join((form.name, "Sortowanie"))
    return paint_choices(title, form.lines(), form.row, _CLICK_KEY, _HINT, columns, rows, exclusive=True)
