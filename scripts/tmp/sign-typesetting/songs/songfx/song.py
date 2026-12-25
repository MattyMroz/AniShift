"""From one sung line to ASS events, and from a whole song to an ASS file."""

from __future__ import annotations

from typing import Final
import random
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from .ass import Event, Stage, clock
from .bloom import bloom
from .character import Character
from .color import Scene
from .crystal import crystal
from .fireworks import fireworks
from .font import SongFont, uuencode
from .voice import Canvas, Layout, SungLine, Syllable, compose

# ── Constants ─────────────────────────────────────────────────────────────────

STYLE_PREFIX: Final[str] = "AniShift Song"
"""Start of every style name of a song, which keeps the lines away from the reader."""

_LEAD_MS: Final[int] = 420
"""Longest time a line waits on the picture before its first sound."""

_LINGER_MS: Final[int] = 450
"""Longest time a line stays after its last sound."""

_HANDOVER_MS: Final[int] = 300
"""Time between the end of one line's stay and the first sound of the next."""

_RELAY_MS: Final[int] = 140
"""Time by which the wave of the new line follows the wave of the old one."""

# ── Types ─────────────────────────────────────────────────────────────────────

type Draw = Callable[[Stage, SungLine, Layout, Scene, Character, random.Random], None]


@dataclass(frozen=True, slots=True)
class Face:
    """Typeface with the size and the baseline that suit it on a 1080 line picture."""

    file: str
    name: str
    size: float
    baseline: float


@dataclass(frozen=True, slots=True)
class Effect:
    """One song look: its drawing and its lettering for calm and for lively songs."""

    name: str
    draw: Draw
    calm: Face
    lively: Face

    def face(self, energy: float) -> Face:
        """Return the typeface that suits the energy of a song."""
        return self.lively if energy >= 0.5 else self.calm


# ── Effects ───────────────────────────────────────────────────────────────────

EFFECTS: Final[dict[str, Effect]] = {
    "fajerwerki": Effect(
        "Fajerwerki", fireworks, Face("Alegreya-Italic-Black.ttf", "Alegreya Black Italic", 96, 140), Face("KaushanScript-Regular.ttf", "Kaushan Script", 98, 140)
    ),
    "krysztal": Effect("Krysztal", crystal, Face("YesevaOne-Regular.ttf", "Yeseva One", 84, 138), Face("Lobster-Regular.ttf", "Lobster", 98, 140)),
    "kwiaty": Effect("Kwiaty", bloom, Face("Charm-Bold.ttf", "Charm", 98, 140), Face("Merienda-Bold.ttf", "Merienda", 78, 138)),
}
"""Every song look by its short name."""

# ── Events ────────────────────────────────────────────────────────────────────


def plan(text: str, sung: Sequence[Syllable], before: int | None, after: int | None) -> SungLine:
    """Give a line its time on the picture between its neighbours."""
    start, end = sung[0].start, sung[-1].end
    enter = start - _LEAD_MS if before is None else max(start - _LEAD_MS, min(before + _RELAY_MS, start - 80))
    leave = end + _LINGER_MS if after is None else max(end - 140, min(end + _LINGER_MS, after - _HANDOVER_MS))
    return SungLine(text, tuple(sung), max(0, enter), leave)


def line_events(line: SungLine, effect: Effect, font: SongFont, scene: Scene, song: Character, canvas: Canvas, seed: int) -> list[Event]:
    """Draw one line; the same input always gives the same events."""
    face = effect.face(song.energy)
    layout = compose(line, font, canvas, face.size, face.baseline)
    stage = Stage(canvas.scale, font.family, canvas.blur_scale)
    effect.draw(stage, line, layout, scene, song, random.Random(f"{seed}:{line.text}"))
    return stage.events


def shift(line: SungLine, by: int) -> SungLine:
    """Move a line in time."""
    sung = tuple(Syllable(s.start + by, s.end + by) for s in line.syllables)
    return replace(line, syllables=sung, enter=line.enter + by, leave=line.leave + by)


# ── File ──────────────────────────────────────────────────────────────────────


def script(events: Sequence[Event], fonts: Sequence[SongFont], canvas: Canvas) -> str:
    """Write a complete ASS file with its fonts inside."""
    head = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {canvas.width}",
        f"PlayResY: {canvas.height}",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        "YCbCr Matrix: TV.709",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, "
        "StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        *(f"Style: {f.family},{f.family},60,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1" for f in fonts),
        "",
        "[Fonts]",
    ]
    for font in fonts:
        head += [f"fontname: {font.family.replace(' ', '')}_0.ttf", uuencode(font.embedded())]
    head += ["", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    rows = [f"Dialogue: {e.layer},{clock(e.start)},{clock(e.end)},{e.style},,0,0,0,,{e.text}" for e in events]
    return "\n".join([*head, *rows, ""])


def load_font(effect: Effect, energy: float, folder: Path) -> SongFont:
    """Read the typeface of an effect; its family is also the name of the ASS style."""
    face = effect.face(energy)
    return SongFont.load(folder / face.file, f"{STYLE_PREFIX} {face.name}")
