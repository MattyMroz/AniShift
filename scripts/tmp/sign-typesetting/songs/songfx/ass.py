"""ASS events built from absolute times, in units of a 1080 line picture."""

from __future__ import annotations

from typing import Final
from collections.abc import Iterable
from dataclasses import dataclass, field

# ── Constants ─────────────────────────────────────────────────────────────────

DESIGN_HEIGHT: Final[float] = 1080.0
"""Picture height the effects are drawn for; every length is scaled from it."""

_LENGTHS: Final[frozenset[str]] = frozenset({"bord", "shad", "xshad", "yshad", "fs", "fsp"})
"""Override tags whose value is a length."""

_DRAWING_BITS: Final[int] = 2
"""Drawing coordinates are stored in 1 / 2 ** bits of a pixel."""

# ── Types ─────────────────────────────────────────────────────────────────────

type Point = tuple[float, float]


@dataclass(frozen=True, slots=True)
class Event:
    """One dialogue line with times in milliseconds."""

    layer: int
    start: int
    end: int
    style: str
    text: str


@dataclass(frozen=True, slots=True)
class Shape:
    """Vector drawing around its own origin."""

    commands: tuple[tuple[str, tuple[Point, ...]], ...]

    def __add__(self, other: Shape) -> Shape:
        return Shape(self.commands + other.commands)

    def moved(self, dx: float, dy: float) -> Shape:
        """Return the drawing shifted by an offset."""
        return Shape(tuple((c, tuple((x + dx, y + dy) for x, y in p)) for c, p in self.commands))


@dataclass(slots=True)
class Stage:
    """Collect the events of one song line."""

    scale: float
    style: str
    blur_scale: float = 1.0
    events: list[Event] = field(default_factory=list)

    def at(self, layer: int, start: float, end: float) -> Sprite:
        """Open a new event between two absolute times."""
        a = max(0, round(start / 10) * 10)
        return Sprite(self, layer, a, max(a + 10, round(end / 10) * 10))


@dataclass(slots=True)
class Sprite:
    """One event under construction; every time is absolute."""

    stage: Stage
    layer: int
    start: int
    end: int
    tags: list[str] = field(default_factory=list)

    def _rel(self, t: float) -> int:
        return round(t - self.start)

    def _props(self, props: dict[str, float | str]) -> str:
        out: list[str] = []
        for k, v in props.items():
            if isinstance(v, str):
                out.append(f"\\{_TAG.get(k, k)}{v}")
            else:
                unit = self.stage.scale if k in _LENGTHS else self.stage.blur_scale if k == "blur" else 1.0
                out.append(f"\\{k}{num(v * unit)}")
        return "".join(out)

    def set(self, **props: float | str) -> Sprite:
        """Set the starting value of tags."""
        self.tags.append(self._props(props))
        return self

    def pos(self, x: float, y: float) -> Sprite:
        """Put the event in one place."""
        s = self.stage.scale
        self.tags.append(f"\\pos({num(x * s)},{num(y * s)})")
        return self

    def org(self, x: float, y: float) -> Sprite:
        """Set the point the event turns around."""
        s = self.stage.scale
        self.tags.append(f"\\org({num(x * s)},{num(y * s)})")
        return self

    def move(self, a: Point, b: Point, start: float | None = None, end: float | None = None) -> Sprite:
        """Move the event in a straight line, by default for its whole life."""
        s = self.stage.scale
        when = "" if start is None or end is None else f",{self._rel(start)},{self._rel(end)}"
        self.tags.append(f"\\move({num(a[0] * s)},{num(a[1] * s)},{num(b[0] * s)},{num(b[1] * s)}{when})")
        return self

    def fade(self, into: float, out: float) -> Sprite:
        """Fade in and out over the given durations."""
        self.tags.append(f"\\fad({round(into)},{round(out)})")
        return self

    def to(self, start: float, end: float, accel: float = 1.0, **props: float | str) -> Sprite:
        """Animate tags between two times."""
        acc = "" if accel == 1.0 else f"{num(accel)},"
        self.tags.append(f"\\t({self._rel(start)},{self._rel(end)},{acc}{self._props(props)})")
        return self

    def clip(self, x0: float, y0: float, x1: float, y1: float) -> Sprite:
        """Show only a rectangle."""
        self.tags.append(self._clip(x0, y0, x1, y1))
        return self

    def clip_to(self, start: float, end: float, x0: float, y0: float, x1: float, y1: float) -> Sprite:
        """Animate the visible rectangle."""
        self.tags.append(f"\\t({self._rel(start)},{self._rel(end)},{self._clip(x0, y0, x1, y1)})")
        return self

    def _clip(self, *edges: float) -> str:
        return "\\clip(" + ",".join(str(round(e * self.stage.scale)) for e in edges) + ")"

    def text(self, body: str) -> None:
        """Finish the event with text."""
        self.stage.events.append(Event(self.layer, self.start, self.end, self.stage.style, "{" + "".join(self.tags) + "}" + body))

    def draw(self, shape: Shape) -> None:
        """Finish the event with a drawing centred on its position."""
        k = self.stage.scale * 2**_DRAWING_BITS
        out: list[str] = []
        last = ""
        for cmd, pts in shape.commands:
            if cmd != last or cmd == "m":
                out.append(cmd)
                last = cmd
            out.extend(f"{round(x * k)} {round(y * k)}" for x, y in pts)
        self.tags.append(f"\\an7\\p{_DRAWING_BITS + 1}")
        self.text(" ".join(out))


_TAG: Final[dict[str, str]] = {"c1": "1c", "c3": "3c", "c4": "4c", "a1": "1a", "a3": "3a", "a4": "4a"}
"""Tags whose real name starts with a digit."""

# ── Values ────────────────────────────────────────────────────────────────────


def num(v: float) -> str:
    """Write a number with at most 2 decimals and no trailing zeros."""
    text = f"{v:.2f}".rstrip("0").rstrip(".")
    return "0" if text == "-0" else text


def alpha(opacity: float) -> str:
    """Write an opacity between 0 and 1 as an ASS alpha."""
    return f"&H{round(255 * (1 - min(1.0, max(0.0, opacity)))):02X}&"


def polygon(points: Iterable[Point]) -> Shape:
    """Build a closed straight-edged drawing."""
    p = tuple(points)
    return Shape((("m", (p[0],)), ("l", p[1:])))


def clock(ms: int) -> str:
    """Write milliseconds as an ASS time."""
    c = max(0, round(ms / 10))
    return f"{c // 360000}:{c // 6000 % 60:02d}:{c // 100 % 60:02d}.{c % 100:02d}"
