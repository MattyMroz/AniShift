"""Titles, list entries and changes of a MyAnimeList list; titles stay out of every ``repr``."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

__all__ = [
    "MalAnswer",
    "MalChange",
    "MalEntry",
    "MalKind",
    "MalListed",
    "MalSeason",
    "MalStatus",
    "MalTitle",
]


class MalKind(StrEnum):
    """The two separate MAL lists; manhwa, manhua and light novels belong to the manga list."""

    ANIME = "anime"
    MANGA = "manga"


class MalStatus(StrEnum):
    """Place of an entry on either list; ``CURRENT`` and ``PLANNED`` cover the watching and reading names."""

    CURRENT = "current"
    COMPLETED = "completed"
    ON_HOLD = "on_hold"
    DROPPED = "dropped"
    PLANNED = "planned"


@dataclass(frozen=True, slots=True)
class MalSeason:
    """Season in which an anime started."""

    year: int
    name: str


@dataclass(frozen=True, slots=True)
class MalTitle:
    """One MAL title; every field except its number and name may be missing."""

    kind: MalKind
    mal_id: int
    name: str = field(repr=False)
    other_names: tuple[str, ...] = field(default=(), repr=False)
    english: str | None = field(default=None, repr=False)
    """English name, which *other_names* keeps too."""
    media_type: str | None = None
    parts: int | None = None
    """Number of episodes or chapters; ``None`` while MAL does not know it."""
    volumes: int | None = None
    mean: float | None = None
    genres: tuple[str, ...] = ()
    season: MalSeason | None = None
    start_date: str | None = None
    """Date as MAL writes it, sometimes only a year or a year and a month."""
    end_date: str | None = None
    airing: bool = False
    """Whether new episodes or chapters still come out."""
    picture_url: str | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class MalListed:
    """What the owner's list says about one title."""

    status: MalStatus | None = None
    score: int | None = None
    """Owner's rating from 1 to 10; 0 means no rating."""
    progress: int | None = None
    """Number of watched episodes or read chapters."""
    volumes: int | None = None
    repeating: bool | None = None
    updated_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class MalEntry:
    """One title with its list state, which is ``None`` for a title outside the list."""

    title: MalTitle
    listed: MalListed | None


@dataclass(frozen=True, slots=True)
class MalAnswer[T]:
    """A value read from MAL with the server time of the last response."""

    value: T
    server_time: datetime | None


@dataclass(frozen=True, slots=True)
class MalChange:
    """Fields to write; ``None`` leaves the field on MAL as it is."""

    status: MalStatus | None = None
    score: int | None = None
    """Rating from 1 to 10; 0 removes it."""
    progress: int | None = None
    volumes: int | None = None
