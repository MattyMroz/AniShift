"""Rows, actions and commands of the panel's Subscriptions tab."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Final

from anishift.cli.interactive.actions import PANEL_ACTIONS, Action, ScreenActions
from anishift.cli.interactive.anime_state import AnimeRow
from anishift.cli.interactive.state_texts import ANILIST_DOWN, date_time, safe_text
from anishift.cli.interactive.subscription_texts import (
    CHECK_SHOWN_S,
    SubscriptionState,
    check_state,
    check_text,
    row_columns,
    row_state,
)

__all__ = [
    "NO_SUBSCRIPTIONS",
    "command_kind",
    "shown_check",
    "subscription_actions",
    "subscription_rows",
    "subscription_warning",
]

# ── Constants ─────────────────────────────────────────────────────────────────

NO_SUBSCRIPTIONS: Final[str] = "Brak subskrypcji"
"""Only line of an empty subscription list."""

_CHECKING: Final[str] = "Sprawdzam…"
"""Stan of a subscription whose requested check has not answered yet."""

_SHADOW_WARNING: Final[str] = "Tryb próbny · subskrypcje niczego nie pobierają"
"""Status row above the list while the owner records proposals instead of attempts."""

_SEPARATOR: Final[str] = " · "
"""Separator between an episode label and the rest of a subscription state."""

_ADD_KEYS: Final[str] = "D"
"""Keys the subscription footer names for adding a subscription."""

_COMMANDS: Final[dict[str, str]] = {
    "delete": "subscription_remove",
    "text:x": "subscription_remove",
    "text:r": "subscription_check",
    "text:f": "subscription_check",
}
"""Owner commands of the list keys other than the pause toggle."""


def subscription_rows(
    subscriptions: list[Mapping[str, object]],
    checks: Mapping[str, tuple[str, str, datetime]],
    now: datetime,
) -> tuple[AnimeRow, ...]:
    """Return one table row per subscription, showing a recent check in place of its state."""
    states: list[SubscriptionState] = []
    for item in subscriptions:
        state: SubscriptionState = row_state(item, now)
        shown: tuple[str, str, datetime] | None = checks.get(str(item.get("subscription_id")))
        if shown is not None and now < shown[2]:
            state = SubscriptionState(shown[0], shown[1])
        states.append(state)
    width: int = max((len(label) for state in states if (label := _episode_label(state.text))), default=0)
    rows: list[AnimeRow] = []
    for item, state in zip(subscriptions, states, strict=True):
        episodes, ready = row_columns(item)
        rows.append(
            AnimeRow(
                str(item.get("subscription_id")),
                safe_text(item.get("title", "")),
                number=episodes,
                ready=ready,
                status=_aligned(state.text, width),
                detail="" if state.detail == state.text else state.detail,
            )
        )
    return tuple(rows)


def _episode_label(text: str) -> str:
    head, _, _ = text.partition(_SEPARATOR)
    return head if head.startswith("E") and head[1:].isdigit() else ""


def _aligned(text: str, width: int) -> str:
    label: str = _episode_label(text)
    return label.ljust(width) + text[len(label) :] if label else text


def subscription_actions(row: Mapping[str, object] | None, *, loaded: bool) -> ScreenActions:
    """Return the actions of the highlighted subscription, or adding the first one to a loaded empty list."""
    undo: tuple[Action, ...] = (("Ctrl+Z", "cofnij"), *PANEL_ACTIONS)
    if row is None:
        return ScreenActions(((_ADD_KEYS, "dodaj pierwszą"),) if loaded else (), undo)
    toggle: Action = ("W", "wznów" if row.get("paused") else "wstrzymaj")
    details: tuple[Action, ...] = (("Enter", "szczegóły"),) if type(row.get("anilist_id")) is int else ()
    return ScreenActions((*details, (_ADD_KEYS, "dodaj"), toggle), (("R", "sprawdź teraz"), ("Del", "usuń"), *undo))


def subscription_warning(*, problem: bool, catalog_as_of: datetime | None, shadow: bool) -> str:
    """Return the status row above the list: a monitoring problem, saved AniList data or shadow mode."""
    if problem:
        return "Monitoring nie działa: nie można zapisać stanu"
    if catalog_as_of is not None:
        return f"{ANILIST_DOWN} · subskrypcje działają na danych z {date_time(catalog_as_of)}"
    return _SHADOW_WARNING if shadow else ""


def command_kind(key: str, row: Mapping[str, object]) -> str:
    """Return the owner command a list key sends for ``row``, the pause toggle by default."""
    return _COMMANDS.get(key, "subscription_resume" if row.get("paused") else "subscription_pause")


def shown_check(check: Mapping[str, object] | None, now: datetime) -> tuple[str, str, datetime]:
    """Return the Stan, notice and expiry of a pending check, or of the owner's result ``check``."""
    expires: datetime = now + timedelta(seconds=CHECK_SHOWN_S)
    if check is None:
        return _CHECKING, _CHECKING, expires
    return check_state(check), check_text(check), expires
