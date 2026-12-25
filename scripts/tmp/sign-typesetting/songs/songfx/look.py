"""The contract of ``anishift/services/songs/look.py`` on top of the effects."""

from __future__ import annotations

from typing import Final
import colorsys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from pysubs2 import Alignment, Color, SSAEvent, SSAStyle

from .character import Character
from .color import Palette, Scene
from .font import SongFont, uuencode
from .song import EFFECTS, Effect, line_events, load_font
from .voice import Canvas, SungLine, Syllable, compose

# ── Constants ─────────────────────────────────────────────────────────────────

_LEAD_MS: Final[int] = 150
"""Time by which a shown line starts before its first sound."""

_TAIL_MS: Final[int] = 250
"""Time by which a shown line ends after its last sound, unless the next one starts."""

_SHORTEST_MS: Final[int] = 60
"""Shortest syllable that still gets its own light."""

_SEED: Final[int] = 7
"""Seed of every random choice; the text of the line is added to it."""

# ── Types ─────────────────────────────────────────────────────────────────────


class ShownSyllable(Protocol):
    """Sung syllable of ``anishift.services.songs.types``."""

    start_ms: int
    length_ms: int


class ShownLine(Protocol):
    """Shown line of ``anishift.services.songs.types``."""

    start_ms: int
    end_ms: int
    text: str
    syllables: tuple[ShownSyllable, ...]


class Colors(Protocol):
    """Two colours of a song, written as ``#RRGGBB``."""

    glow: str
    outline: str


class Frame(Protocol):
    """Script canvas of ``anishift.services.songs.look``."""

    width: int
    height: int
    blur_height: int


@dataclass(frozen=True, slots=True)
class SongLook:
    """Everything a song decides once: its effect, its character and its colours in episode time."""

    effect: Effect
    font: SongFont = field(repr=False)
    character: Character = field(default_factory=Character)
    scene: Scene | None = None

    @classmethod
    def load(cls, name: str, fonts: Path, character: Character | None = None, scene: Scene | None = None) -> SongLook:
        """Read the typeface of an effect that suits a song."""
        song = character or Character()
        return cls(EFFECTS[name], load_font(EFFECTS[name], song.energy, fonts), song, scene)


# ── Drawing ───────────────────────────────────────────────────────────────────


def song_styles(look: SongLook, frame: Frame) -> dict[str, SSAStyle]:
    """Return the style ``render`` uses; it is named after the embedded font."""
    size = look.font.fontsize(look.effect.face(look.character.energy).size) * _canvas(frame).scale
    white, clear = Color(255, 255, 255), Color(0, 0, 0, 255)
    style = SSAStyle(fontname=look.font.family, fontsize=round(size, 2), primarycolor=white, backcolor=clear, outline=0.0, shadow=0.0)
    style.alignment = Alignment.TOP_LEFT
    style.marginl = style.marginr = style.marginv = 0
    return {look.font.family: style}


def song_fonts(look: SongLook) -> dict[str, list[str]]:
    """Return the entry for ``SSAFile.fonts_opaque`` that keeps the typeface inside the subtitle file."""
    return {f"{look.font.family.replace(' ', '')}_0.ttf": uuencode(look.font.embedded()).split("\n")}


def words_at_rest(line: ShownLine, look: SongLook, frame: Frame) -> SSAEvent:
    """Return the whole line where its words stand when nothing moves."""
    canvas = _canvas(frame)
    face = look.effect.face(look.character.energy)
    layout = compose(_sung(line), look.font, canvas, face.size, face.baseline)
    k = canvas.scale
    place = f"{{\\an7\\pos({layout.left * k:.2f},{layout.top * k:.2f})\\fs{layout.fontsize * k:.2f}}}"
    return SSAEvent(line.start_ms, line.end_ms, place + layout.body(), layer=60, style=look.font.family)


def render(line: ShownLine, colors: Colors, look: SongLook, frame: Frame) -> list[SSAEvent]:
    """Return the events that draw one line; the same arguments always give the same events."""
    scene = look.scene or Scene(((0, Palette(_hue(colors.glow), _hue(colors.outline))),))
    events = line_events(_sung(line), look.effect, look.font, scene, look.character, _canvas(frame), _SEED)
    return [SSAEvent(e.start, e.end, e.text, layer=e.layer, style=e.style) for e in events]


# ── Input ─────────────────────────────────────────────────────────────────────


def _canvas(frame: Frame) -> Canvas:
    return Canvas(frame.width, frame.height, frame.blur_height)


def _sung(line: ShownLine) -> SungLine:
    first, last = line.start_ms + _LEAD_MS, max(line.start_ms + 2 * _LEAD_MS, line.end_ms - _TAIL_MS)
    sung = tuple(Syllable(s.start_ms, s.start_ms + s.length_ms) for s in line.syllables if s.length_ms >= _SHORTEST_MS)
    sung = sung or (Syllable(first, last),)
    return SungLine(line.text, sung, line.start_ms, max(sung[-1].end - _LEAD_MS, line.end_ms - 200))


def _hue(color: str) -> float:
    r, g, b = (int(color[i : i + 2], 16) / 255 for i in (1, 3, 5))
    return colorsys.rgb_to_hls(r, g, b)[0]
