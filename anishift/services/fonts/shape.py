"""Shape of the letters of a face, measured on a few drawn ones: serifs, stroke contrast and hand-drawn stems."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from math import ceil
from statistics import linear_regression, median
from typing import TYPE_CHECKING, Final

from PIL import Image, ImageDraw

from anishift.services.fonts.metrics import REFERENCE_SIZE, sized_font
from anishift.utils.logger import get_logger

if TYPE_CHECKING:
    from pathlib import Path

    from PIL import ImageFont

    from anishift.services.fonts.types import FontFace

__all__ = ["LetterShape", "letter_shape"]

logger = get_logger(__name__)

# ── Constants ─────────────────────────────────────────────────────────────────

_INK: Final[int] = 127
"""Coverage from which a pixel counts as ink."""

_STEM_HEIGHTS: Final[tuple[float, ...]] = (0.15, 0.25, 0.35, 0.65, 0.75, 0.85)
"""Heights of an H, as shares of it, that cross only its stems."""

_FOOT_HEIGHTS: Final[tuple[float, ...]] = (0.01, 0.03, 0.97, 0.985)
"""Heights of an H, as shares of it, that cross its serifs."""

_ARCH_WIDTHS: Final[tuple[float, ...]] = (0.35, 0.4, 0.5, 0.6, 0.65)
"""Places across an o, as shares of its width, that cross its arch near the thinnest point."""

_EDGE_STEP: Final[float] = 1.0
"""Pixels the drawn edge of a straight stem may leave its line by, because its rows and columns are whole pixels."""

_SHAPE_CACHE_SIZE: Final[int] = 256
"""Measured faces kept per process."""


@dataclass(frozen=True, slots=True)
class LetterShape:
    """Serif width and stem bend of an H in stem widths, and the thick to thin stroke ratio of an o."""

    serif: float
    contrast: float
    bend: float


def letter_shape(face: FontFace) -> LetterShape | None:
    """Measure the letters of a face, or return None when it is damaged or draws no H or o."""
    return _letter_shape(face.path, face.face_index) if {ord("H"), ord("o")} <= face.codepoints else None


@lru_cache(maxsize=_SHAPE_CACHE_SIZE)
def _letter_shape(path: Path, face_index: int) -> LetterShape | None:
    try:
        font: ImageFont.FreeTypeFont = sized_font(path, face_index, REFERENCE_SIZE)
        upright, rounded = _ink(font, "H"), _ink(font, "o")
    except OSError as error:
        logger.debug("Font letters not drawn", file=path.name, reason=type(error).__name__)
        return None
    if upright is None or rounded is None:
        return None
    rows: list[tuple[int, int]] = [_first_stroke(upright, share) for share in _STEM_HEIGHTS]
    stem: float = max(1.0, median(width for _, width in rows))
    foot: int = max(_first_stroke(upright, share)[1] for share in _FOOT_HEIGHTS)
    turned: Image.Image = rounded.transpose(Image.Transpose.TRANSPOSE)
    thin: int = max(1, min(_first_stroke(turned, share)[1] for share in _ARCH_WIDTHS))
    return LetterShape(foot / stem - 1, _first_stroke(rounded, 0.5)[1] / thin, _bend([left for left, _ in rows]) / stem)


def _ink(font: ImageFont.FreeTypeFont, letter: str) -> Image.Image | None:
    left, top, right, bottom = font.getbbox(letter)
    canvas: Image.Image = Image.new("L", (ceil(right - left), ceil(bottom - top)))
    ImageDraw.Draw(canvas).text((-left, -top), letter, font=font, fill=255)
    drawn: Image.Image = canvas.point([255 * (value > _INK) for value in range(256)])
    box: tuple[int, int, int, int] | None = drawn.getbbox()
    return None if box is None else drawn.crop(box)


def _first_stroke(letter: Image.Image, share: float) -> tuple[int, int]:
    line: int = min(letter.height - 1, int(letter.height * share))
    row: bytes = letter.crop((0, line, letter.width, line + 1)).tobytes()
    start: int = max(0, row.find(b"\xff"))
    end: int = row.find(b"\x00", start)
    return start, (len(row) if end < 0 else end) - start


def _bend(lefts: list[int]) -> float:
    slope, start = linear_regression(_STEM_HEIGHTS, lefts)
    away: float = max(abs(left - start - slope * share) for share, left in zip(_STEM_HEIGHTS, lefts, strict=True))
    return max(0.0, away - _EDGE_STEP)
