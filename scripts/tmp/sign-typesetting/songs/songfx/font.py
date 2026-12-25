"""Song typeface: letter positions, outlines and the small copy embedded in the ASS file."""

from __future__ import annotations

from typing import Final
import io
import random
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fontTools import subset
from fontTools.pens.recordingPen import DecomposingRecordingPen
from fontTools.ttLib import TTFont

from .ass import Point

# ── Constants ─────────────────────────────────────────────────────────────────

ALPHABET: Final[str] = "".join(chr(c) for c in range(32, 127)) + "ĄĆĘŁŃÓŚŹŻąćęłńóśźżéÉōūāīēŌŪ–—…„”“’«»~·♪"
"""Characters kept in the embedded copy."""

_CURVE_STEPS: Final[int] = 4
"""Straight pieces that replace one curve of an outline."""

# ── Types ─────────────────────────────────────────────────────────────────────

type Contour = tuple[Point, ...]


@dataclass(slots=True)
class SongFont:
    """Typeface with letter widths and outlines as fractions of the font size."""

    path: Path
    family: str
    ascent: float
    descent: float
    _font: Any = field(repr=False)
    _cmap: dict[int, str] = field(repr=False)
    _kerning: dict[tuple[str, str], float] = field(repr=False)
    _outlines: dict[str, tuple[Contour, ...]] = field(default_factory=dict, repr=False)

    @classmethod
    def load(cls, path: Path, family: str) -> SongFont:
        """Read a static TrueType or OpenType file."""
        font: Any = TTFont(path)
        glyphs: Any = font.getGlyphSet()
        names: dict[int, str] = font.getBestCmap()
        em: float = font["head"].unitsPerEm
        top = 0.0
        low = 0.0
        for char in "ŻŹĆÓjygąęłp":
            pen = _bounds(glyphs, names[ord(char)])
            top, low = max(top, pen[1]), min(low, pen[0])
        return cls(path, family, top / em, -low / em, font, names, _pair_kerning(font, names))

    @property
    def em(self) -> int:
        """Units per font size."""
        return int(self._font["head"].unitsPerEm)

    def width(self, char: str) -> float:
        """Return the advance of a letter."""
        name = self._cmap.get(ord(char), self._cmap[ord(" ")])
        return float(self._font["hmtx"][name][0]) / self.em

    def kerning(self, left: str, right: str) -> float:
        """Return the extra space between 2 letters."""
        return self._kerning.get((self._cmap.get(ord(left), ""), self._cmap.get(ord(right), "")), 0.0) / self.em

    def outline(self, char: str) -> tuple[Contour, ...]:
        """Return the flat outline of a letter, y down, baseline at 0."""
        if char not in self._outlines:
            name = self._cmap.get(ord(char))
            self._outlines[char] = () if name is None else _flatten(self._font.getGlyphSet(), name, self.em)
        return self._outlines[char]

    def embedded(self) -> bytes:
        """Return the file with only our letters, its own name and predictable metrics."""
        options = subset.Options()
        options.layout_features = []
        options.name_IDs = [1, 2, 3, 4, 6]
        options.hinting = False
        options.notdef_outline = True
        font: Any = TTFont(self.path)
        cutter = subset.Subsetter(options)
        cutter.populate(text=ALPHABET)
        cutter.subset(font)
        for record in font["name"].names:
            record.string = "Regular" if record.nameID == 2 else self.family.replace(" ", "") if record.nameID == 6 else self.family
        up, down = round(self.ascent * self.em), round(self.descent * self.em)
        os2 = font["OS/2"]
        os2.usWinAscent, os2.usWinDescent = up, down
        os2.sTypoAscender, os2.sTypoDescender, os2.sTypoLineGap = up, -down, 0
        os2.usWeightClass, os2.fsSelection, os2.fsType = 400, 64, 0
        font["head"].macStyle = 0
        font["hhea"].ascent, font["hhea"].descent, font["hhea"].lineGap = up, -down, 0
        out = io.BytesIO()
        font.save(out, reorderTables=False)
        return out.getvalue()

    def fontsize(self, size: float) -> float:
        """Return the ASS font size that draws one em as the given size."""
        return size * (self.ascent + self.descent)


# ── Outlines ──────────────────────────────────────────────────────────────────


def _bounds(glyphs: Any, name: str) -> tuple[float, float]:
    ys = [p[1] for c in _flatten(glyphs, name, 1) for p in c]
    return -max(ys), -min(ys)


def _flatten(glyphs: Any, name: str, em: float) -> tuple[Contour, ...]:
    pen = DecomposingRecordingPen(glyphs)
    glyphs[name].draw(pen)
    out: list[Contour] = []
    current: list[Point] = []
    for op, args in pen.value:
        if op == "moveTo":
            current = [args[0]]
        elif op == "lineTo":
            current.append(args[0])
        elif op == "curveTo":
            a, (b, c, d) = current[-1], args
            for i in range(1, _CURVE_STEPS + 1):
                t = i / _CURVE_STEPS
                u = 1 - t
                current.append(tuple(u**3 * a[k] + 3 * u * u * t * b[k] + 3 * u * t * t * c[k] + t**3 * d[k] for k in (0, 1)))  # type: ignore[arg-type]
        elif op == "qCurveTo":
            points = list(args)
            if points[-1] is None:
                points = points[:-1]
                start = _middle(points[-1], points[0])
                current = [start]
                points.append(start)
            for i, control in enumerate(points[:-1]):
                a = current[-1]
                end = points[-1] if i == len(points) - 2 else _middle(control, points[i + 1])
                for j in range(1, _CURVE_STEPS // 2 + 2):
                    t = j / (_CURVE_STEPS // 2 + 1)
                    u = 1 - t
                    current.append(tuple(u * u * a[k] + 2 * u * t * control[k] + t * t * end[k] for k in (0, 1)))  # type: ignore[arg-type]
        elif op in {"closePath", "endPath"} and len(current) > 2:
            out.append(tuple((x / em, -y / em) for x, y in current))
    return tuple(out)


def _middle(a: Point, b: Point) -> Point:
    return (a[0] + b[0]) / 2, (a[1] + b[1]) / 2


def inside(contours: tuple[Contour, ...], x: float, y: float) -> bool:
    """Tell whether a point lies on the ink of an outline."""
    winding = 0
    for contour in contours:
        for (x0, y0), (x1, y1) in zip(contour, contour[1:] + contour[:1], strict=True):
            if (y0 <= y) != (y1 <= y) and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
                winding += 1 if y1 > y0 else -1
    return winding != 0


def ink_points(contours: tuple[Contour, ...], count: int, rng: random.Random) -> list[Point]:
    """Pick random points on the ink of an outline."""
    if not contours:
        return []
    xs = [p[0] for c in contours for p in c]
    ys = [p[1] for c in contours for p in c]
    out: list[Point] = []
    for _ in range(count * 40):
        if len(out) == count:
            break
        x, y = rng.uniform(min(xs), max(xs)), rng.uniform(min(ys), max(ys))
        if inside(contours, x, y):
            out.append((x, y))
    return out


# ── Kerning ───────────────────────────────────────────────────────────────────


def _pair_kerning(font: Any, names: dict[int, str]) -> dict[tuple[str, str], float]:
    ours = {names[ord(c)] for c in ALPHABET if ord(c) in names}
    pairs: dict[tuple[str, str], float] = {}
    if "GPOS" not in font:
        return pairs
    table = font["GPOS"].table
    wanted = {i for f in table.FeatureList.FeatureRecord if f.FeatureTag == "kern" for i in f.Feature.LookupListIndex}
    for index in sorted(wanted):
        for outer in table.LookupList.Lookup[index].SubTable:
            sub = getattr(outer, "ExtSubTable", outer)
            if getattr(sub, "LookupType", 0) != 2:
                continue
            for i, left in enumerate(sub.Coverage.glyphs):
                if left not in ours:
                    continue
                if sub.Format == 1:
                    for record in sub.PairSet[i].PairValueRecord:
                        if record.SecondGlyph in ours and record.Value1 is not None:
                            pairs.setdefault((left, record.SecondGlyph), getattr(record.Value1, "XAdvance", 0))
                    continue
                row = sub.Class1Record[sub.ClassDef1.classDefs.get(left, 0)].Class2Record
                for right in ours:
                    value = row[sub.ClassDef2.classDefs.get(right, 0)].Value1
                    move = getattr(value, "XAdvance", 0) if value is not None else 0
                    if move:
                        pairs.setdefault((left, right), move)
    return pairs


# ── Embedding ─────────────────────────────────────────────────────────────────


def uuencode(data: bytes) -> str:
    """Write a file the way the [Fonts] section of an ASS file stores it."""
    out: list[str] = []
    for i in range(0, len(data), 3):
        chunk = data[i : i + 3]
        value = int.from_bytes(chunk.ljust(3, b"\0"))
        out.append("".join(chr((value >> shift & 63) + 33) for shift in (18, 12, 6, 0))[: len(chunk) + 1])
    text = "".join(out)
    return "\n".join(text[i : i + 80] for i in range(0, len(text), 80))
