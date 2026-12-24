"""Shape of the letters of a face, measured on a few drawn ones: serifs, stroke contrast and hand-drawn stems."""

from __future__ import annotations

import io
from dataclasses import dataclass
from functools import lru_cache
from statistics import fmean, median
from typing import TYPE_CHECKING, Final

from PIL import Image, ImageDraw, ImageFont

if TYPE_CHECKING:
    from pathlib import Path

    from anishift.services.fonts.types import FontFace

__all__ = ["LetterShape", "letter_shape"]

# ── Constants ─────────────────────────────────────────────────────────────────

_SIZE: Final[int] = 400
"""Em size in pixels the letters are drawn at."""

_INK: Final[int] = 127
"""Coverage from which a pixel counts as ink."""

_STEM_HEIGHTS: Final[tuple[float, ...]] = (0.15, 0.25, 0.35, 0.65, 0.75, 0.85)
"""Heights of an H, as shares of it, that cross only its stems."""

_FOOT_HEIGHTS: Final[tuple[float, ...]] = (0.01, 0.03, 0.97, 0.985)
"""Heights of an H, as shares of it, that cross its serifs."""

_SHAPE_CACHE_SIZE: Final[int] = 256
"""Measured faces kept per process."""


@dataclass(frozen=True, slots=True)
class LetterShape:
    """Serif width and stem bend of an H in stem widths, and the thick to thin stroke ratio of an o."""

    serif: float
    contrast: float
    bend: float


def letter_shape(face: FontFace) -> LetterShape | None:
    """Measure the letters of a face, or return None when it draws no H or o."""
    return _letter_shape(face.path, face.face_index)


@lru_cache(maxsize=_SHAPE_CACHE_SIZE)
def _letter_shape(path: Path, face_index: int) -> LetterShape | None:
    font: ImageFont.FreeTypeFont = ImageFont.truetype(io.BytesIO(path.read_bytes()), _SIZE, index=face_index)
    stems, rounds = _ink(font, "H"), _ink(font, "o")
    if stems is None or rounds is None:
        return None
    rows: list[tuple[int, int]] = [_first_stroke(stems, share) for share in _STEM_HEIGHTS]
    stem: float = max(1.0, median(width for _, width in rows))
    foot: int = max(_first_stroke(stems, share)[1] for share in _FOOT_HEIGHTS)
    turned: Image.Image = rounds.transpose(Image.Transpose.TRANSPOSE)
    thin: int = max(1, min(_first_stroke(turned, share / 12)[1] for share in range(4, 9)))
    return LetterShape(foot / stem - 1, _first_stroke(rounds, 0.5)[1] / thin, _bend(rows) / stem)


def _ink(font: ImageFont.FreeTypeFont, letter: str) -> Image.Image | None:
    canvas: Image.Image = Image.new("L", (2 * _SIZE, 2 * _SIZE))
    ImageDraw.Draw(canvas).text((_SIZE // 2, _SIZE // 4), letter, font=font, fill=255)
    drawn: Image.Image = canvas.point([255 * (value > _INK) for value in range(256)])
    box: tuple[int, int, int, int] | None = drawn.getbbox()
    return None if box is None else drawn.crop(box)


def _first_stroke(letter: Image.Image, share: float) -> tuple[int, int]:
    line: int = min(letter.height - 1, int(letter.height * share))
    row: bytes = letter.crop((0, line, letter.width, line + 1)).tobytes()
    start: int = max(0, row.find(b"\xff"))
    end: int = row.find(b"\x00", start)
    return start, (len(row) if end < 0 else end) - start


def _bend(rows: list[tuple[int, int]]) -> float:
    lefts: list[float] = [float(start) for start, _ in rows]
    middle: float = (len(lefts) - 1) / 2
    slope: float = sum((place - middle) * left for place, left in enumerate(lefts)) / sum(
        (place - middle) ** 2 for place in range(len(lefts))
    )
    mean: float = fmean(lefts)
    return max(abs(left - mean - slope * (place - middle)) for place, left in enumerate(lefts))
