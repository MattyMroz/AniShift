"""Draw one Polish song line as ASS events; every effect lives behind ``render``."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from pysubs2 import Alignment, Color, SSAEvent, SSAStyle

from anishift.services.songs.types import ShownLine, SongColors
from anishift.services.subtitles import SONG_STYLE

__all__ = ["BASE_HEIGHT", "Frame", "render", "song_styles", "words_at_rest"]

# ── Constants ─────────────────────────────────────────────────────────────────

_FONT: Final[str] = "Candara"
"""Windows font with all Polish letters."""

BASE_HEIGHT: Final[int] = 1080
"""Canvas and picture height all sizes below are given for."""

_FONT_SIZE: Final[float] = 76.0
"""Letter size."""

_TOP_MARGIN: Final[float] = 46.0
"""Distance from the top edge."""

_SIDE_MARGIN: Final[float] = 120.0
"""Distance from the left and right edge at which a line wraps."""

_OUTLINE_WIDTH: Final[float] = 3.0
"""Width of the dark letter outline."""

_GLOW_WIDTH: Final[float] = 9.0
"""Width and softness of the glow behind the letters."""

_FADE: Final[str] = r"\fad(220,260)"
"""Fade in and out of a line in milliseconds."""


# ── Types ─────────────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class Frame:
    """Script canvas of the subtitle file, in script pixels, and the picture height in which libass counts blur."""

    width: int
    height: int
    blur_height: int = BASE_HEIGHT

    def scaled(self, size: float) -> float:
        """Return a size given for a canvas 1080 pixels high in pixels of this canvas."""
        return round(size * self.height / BASE_HEIGHT, 2)

    def blurred(self, size: float) -> float:
        """Return the value of the blur tag that looks as this one does in a picture 1080 pixels high."""
        return round(size * self.blur_height / BASE_HEIGHT, 2)


# ── Drawing ───────────────────────────────────────────────────────────────────


def song_styles(frame: Frame) -> dict[str, SSAStyle]:
    """Return every style ``render`` uses; each name starts with ``SONG_STYLE``."""
    return {
        SONG_STYLE: SSAStyle(
            fontname=_FONT,
            fontsize=frame.scaled(_FONT_SIZE),
            primarycolor=Color(255, 255, 255),
            bold=True,
            italic=True,
            outline=frame.scaled(_OUTLINE_WIDTH),
            shadow=0.0,
            alignment=Alignment.TOP_CENTER,
            marginl=round(frame.scaled(_SIDE_MARGIN)),
            marginr=round(frame.scaled(_SIDE_MARGIN)),
            marginv=round(frame.scaled(_TOP_MARGIN)),
        )
    }


def words_at_rest(line: ShownLine, frame: Frame) -> SSAEvent:
    """Return the whole line where its words stand when nothing moves; it decides which other lines it would cover."""
    place: str = rf"{{\an8\pos({frame.width / 2:g},{frame.scaled(_TOP_MARGIN):g})\q0}}"
    return SSAEvent(line.start_ms, line.end_ms, place + line.text, layer=1, style=SONG_STYLE)


def render(line: ShownLine, palette: SongColors, frame: Frame) -> list[SSAEvent]:
    """Return the events that draw one line; the same arguments always give the same events."""
    letters: SSAEvent = words_at_rest(line, frame)
    glow: SSAEvent = letters.copy()
    glow.layer = 0
    size: str = rf"\bord{frame.scaled(_GLOW_WIDTH):g}\blur{frame.blurred(_GLOW_WIDTH):g}"
    glow.text = rf"{{{_FADE}{size}\1a&HFF&\3a&H30&\3c{_ass_color(palette.glow)}}}{letters.text}"
    letters.text = rf"{{{_FADE}\3c{_ass_color(palette.outline)}}}{letters.text}"
    return [glow, letters]


def _ass_color(color: str) -> str:
    return f"&H{color[5:7]}{color[3:5]}{color[1:3]}&"
