"""Window in which the owner chooses the order of the Lista tab."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

from rich.text import Text

from anishift.cli.interactive.mal_list_view import ListOrder
from anishift.cli.interactive.menu import paint_choices
from anishift.cli.interactive.pointer import CRUMB_SEPARATOR

__all__ = ["ORDER_CLICK", "OrderForm", "render_orders"]

# ── Constants ─────────────────────────────────────────────────────────────────

ORDER_CLICK: Final[str] = "order:"
"""Prefix of the key a click on a row sends, followed by the row."""

_HINT: Final[str] = "↑↓ wybierz · Enter sortuj · Esc wróć bez zmian"
"""Keys of the window."""


# ── Form ──────────────────────────────────────────────────────────────────────


class OrderForm:
    """Every order of one list with a mark at the *current* one, where the cursor starts."""

    def __init__(self, name: str, orders: Mapping[ListOrder, str], current: ListOrder) -> None:
        self.name: str = name
        self.current: ListOrder = current
        self._orders: tuple[tuple[ListOrder, str], ...] = tuple(orders.items())
        self.row: int = tuple(orders).index(current)

    def lines(self) -> tuple[tuple[str, bool], ...]:
        """Return the label of every row and whether it is the current order."""
        return tuple((label, order is self.current) for order, label in self._orders)

    def handle(self, key: str) -> ListOrder | None:
        """Move by one *key* or return the order it chooses."""
        if key in {"up", "down"}:
            self.row = (self.row + (1 if key == "down" else -1)) % len(self._orders)
            return None
        if key.startswith(ORDER_CLICK):
            self.row = int(key.removeprefix(ORDER_CLICK))
        elif key not in {"enter", "space"}:
            return None
        return self._orders[self.row][0]


# ── Frame ─────────────────────────────────────────────────────────────────────


def render_orders(form: OrderForm, columns: int, rows: int) -> Text:
    """Paint every order of *form* in one centered block."""
    title: str = CRUMB_SEPARATOR.join((form.name, "Sortowanie"))
    return paint_choices(title, form.lines(), form.row, ORDER_CLICK, _HINT, columns, rows, exclusive=True)
