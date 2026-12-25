"""Where every Polish letter stands and when the voice reaches it."""

from __future__ import annotations

from typing import Final
import re
from bisect import bisect_right
from collections.abc import Callable
from dataclasses import dataclass

from .ass import DESIGN_HEIGHT, num
from .font import SongFont

# ── Constants ─────────────────────────────────────────────────────────────────

_VOWELS: Final[str] = "aąeęioóuyéōūāīē"
"""Letters that carry a syllable."""

_PAIRS: Final[tuple[str, ...]] = ("dzi", "ch", "cz", "dz", "dź", "dż", "rz", "sz")
"""Consonants written with more than one letter."""

_WORD_GAP: Final[float] = 0.07
"""Extra space between words as a share of the letter size, room for the jumping syllables."""

LONG_NOTE_MS: Final[int] = 620
"""Shortest syllable that counts as a held note."""

# ── Types ─────────────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class Syllable:
    """One sung syllable, in milliseconds."""

    start: int
    end: int


@dataclass(frozen=True, slots=True)
class SungLine:
    """One Polish line with the times of the syllables sung under it."""

    text: str
    syllables: tuple[Syllable, ...]
    enter: int
    leave: int

    @property
    def start(self) -> int:
        """Time of the first sound."""
        return self.syllables[0].start

    @property
    def end(self) -> int:
        """Time of the last sound."""
        return self.syllables[-1].end


@dataclass(frozen=True, slots=True)
class Canvas:
    """Script picture size, and the picture height in which libass counts blur."""

    width: int
    height: int
    blur_height: int = 1080

    @property
    def blur_scale(self) -> float:
        """Blur tag units per design pixel."""
        return self.blur_height / DESIGN_HEIGHT

    @property
    def scale(self) -> float:
        """Script pixels per design pixel."""
        return self.height / DESIGN_HEIGHT

    @property
    def center(self) -> float:
        """Middle of the picture in design pixels."""
        return self.width / self.scale / 2

    @property
    def breadth(self) -> float:
        """Width of the picture in design pixels."""
        return self.width / self.scale


@dataclass(frozen=True, slots=True)
class Letter:
    """One visible letter in design pixels."""

    char: str
    index: int
    left: float
    width: float
    beat: int
    onset: float
    release: float

    @property
    def center(self) -> float:
        """Horizontal middle."""
        return self.left + self.width / 2


@dataclass(frozen=True, slots=True)
class Beat:
    """Polish letters lit by one sung syllable."""

    start: float
    end: float
    left: float
    right: float
    first: int
    last: int

    @property
    def center(self) -> float:
        """Horizontal middle."""
        return (self.left + self.right) / 2

    @property
    def held(self) -> bool:
        """Tell whether the note is long."""
        return self.end - self.start >= LONG_NOTE_MS


@dataclass(frozen=True, slots=True)
class Layout:
    """Line placed on the picture."""

    font: SongFont
    size: float
    baseline: float
    left: float
    right: float
    scale: float
    runs: tuple[tuple[str, float], ...]
    letters: tuple[Letter, ...]
    beats: tuple[Beat, ...]

    def body(self, first: int = 0, last: int | None = None, paint: Callable[[float], str] | None = None) -> str:
        """Write a piece of the line with its kerning and, letter by letter, its colour."""
        out: list[str] = []
        spacing = 0.0
        tint = ""
        x = self.left + sum(w for _, w in self.runs[:first])
        for i in range(first, len(self.runs) if last is None else last):
            char, advance = self.runs[i]
            tags = ""
            kern = advance - self.font.width(char) * self.size
            if abs(kern - spacing) > 0.02:
                tags += f"\\fsp{num(kern * self.scale)}"
                spacing = kern
            if paint is not None and char != " ":
                now = paint((x + advance / 2 - self.left) / (self.right - self.left))
                if now != tint:
                    tags += f"\\1c{now}"
                    tint = now
            out.append("{" + tags + "}" + char if tags else char)
            x += advance
        return "".join(out)

    @property
    def middle(self) -> float:
        """Height of the middle of small letters."""
        return self.baseline - 0.26 * self.size

    @property
    def top(self) -> float:
        """Highest ink."""
        return self.baseline - self.font.ascent * self.size

    @property
    def bottom(self) -> float:
        """Lowest ink."""
        return self.baseline + self.font.descent * self.size

    @property
    def fontsize(self) -> float:
        """ASS font size."""
        return self.font.fontsize(self.size)

    def voice(self, t: float) -> float:
        """Return how far the voice has gone at a time."""
        points = self.path()
        i = bisect_right([p[0] for p in points], t)
        if i == 0:
            return self.left
        if i == len(points):
            return self.right
        (t0, x0), (t1, x1) = points[i - 1], points[i]
        return x0 + (x1 - x0) * (t - t0) / max(1e-6, t1 - t0)

    def path(self) -> list[tuple[float, float]]:
        """Return the times and places the voice passes."""
        out: list[tuple[float, float]] = []
        for b in self.beats:
            travel = min(b.end - b.start, 1400.0)
            out.extend(((b.start, b.left), (b.start + travel * 0.96, b.right)))
        return out


# ── Polish syllables ──────────────────────────────────────────────────────────


def split_syllables(word: str) -> list[str]:
    """Split a Polish word into sung pieces."""
    low = word.lower()
    cores = [
        i
        for i, c in enumerate(low)
        if c in _VOWELS and not (c == "i" and i + 1 < len(low) and low[i + 1] in _VOWELS) and not (c == "u" and i and low[i - 1] in "ae")
    ]
    if len(cores) < 2:
        return [word]
    cuts: list[int] = []
    for a, b in zip(cores, cores[1:], strict=False):
        between = low[a + 1 : b]
        soft = between.endswith("i") and len(between) > 1
        stem = between[:-1] if soft else between
        pair = next((p for p in _PAIRS if stem.endswith(p)), "")
        onset = max(len(pair), 1 if stem else 0) + soft
        cuts.append(b - onset)
    return [word[i:j] for i, j in zip([0, *cuts], [*cuts, len(word)], strict=True)]


def _pieces(text: str) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    at = 0
    waiting: int | None = None
    for word in text.split(" "):
        parts = split_syllables(word)
        for part in parts:
            first = at if waiting is None else waiting
            waiting = None
            at += len(part)
            if len(parts) == 1 and not any(c in _VOWELS for c in word.lower()):
                waiting = first
            else:
                out.append((first, at))
        at += 1
    if waiting is not None:
        out.append((waiting, len(text)))
    return out


def _times(count: int, sung: tuple[Syllable, ...]) -> list[tuple[float, float]]:
    onsets = [float(s.start) for s in sung]
    end = float(sung[-1].end)
    if count <= len(onsets):
        starts = [onsets[round(i * len(onsets) / count)] for i in range(count)]
    else:
        edges = [*onsets, end]
        starts = []
        for i in range(count):
            p = i * len(onsets) / count
            k = int(p)
            starts.append(edges[k] + (p - k) * (edges[k + 1] - edges[k]))
    return list(zip(starts, [*starts[1:], end], strict=True))


# ── Layout ────────────────────────────────────────────────────────────────────


def compose(line: SungLine, font: SongFont, canvas: Canvas, size: float, baseline: float, margin: float = 110.0) -> Layout:
    """Place a line and give every letter its moment."""
    text = " ".join(line.text.split())
    widths = [font.width(c) + (_WORD_GAP if c == " " else 0.0) for c in text]
    kerns = [font.kerning(a, b) for a, b in zip(text, text[1:], strict=False)] + [0.0]
    total = sum(widths) + sum(kerns)
    size = min(size, (canvas.breadth - 2 * margin) / total)
    x = canvas.center - total * size / 2
    left = x
    places: list[float] = []
    for width, kern in zip(widths, kerns, strict=True):
        places.append(x)
        x += (width + kern) * size
    pieces = _pieces(text)
    letters: list[Letter] = []
    beats: list[Beat] = []
    for (first, last), (start, end) in zip(pieces, _times(len(pieces), line.syllables), strict=True):
        a, b = places[first], places[last - 1] + widths[last - 1] * size
        travel = min(end - start, 1400.0) * 0.96
        for i in range(first, last):
            if text[i] != " ":
                onset = start + travel * (places[i] - a) / max(1.0, b - a)
                letters.append(Letter(text[i], i, places[i], widths[i] * size, len(beats), onset, end))
        beats.append(Beat(start, end, a, b, first, last))
    runs = tuple((c, (w + k) * size) for c, w, k in zip(text, widths, kerns, strict=True))
    return Layout(font, size, baseline, left, x, canvas.scale, runs, tuple(letters), tuple(beats))


def parse_karaoke(text: str, start: int, end: int) -> tuple[Syllable, ...]:
    """Read the syllable times of a karaoke line."""
    out: list[Syllable] = []
    t = start
    for cs, sound in re.findall(r"\{[^}]*?\\k[fo]?(\d+)[^}]*\}([^{]*)", text, re.IGNORECASE):
        t1 = t + int(cs) * 10
        if sound.strip():
            out.append(Syllable(t, t1))
        elif out:
            out[-1] = Syllable(out[-1].start, t1)
        t = t1
    return tuple(out) or (Syllable(start, end),)
