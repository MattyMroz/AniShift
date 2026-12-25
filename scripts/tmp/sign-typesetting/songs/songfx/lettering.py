"""Text moves shared by the effects: the waiting line, the sung syllable and the line at rest."""

from __future__ import annotations

from typing import Final
import random
from collections.abc import Callable
from dataclasses import dataclass

from .ass import Point, Sprite, Stage, alpha
from .color import WHITE, Palette, Scene, Stop
from .shapes import disc, glint
from .voice import Beat, Layout, SungLine

# ── Constants ─────────────────────────────────────────────────────────────────

BACK, HALO, GLOW, GHOST, INK, FILL, POP, FRONT = 10, 20, 30, 40, 50, 60, 70, 90
"""Layers of one line, from the picture to the viewer."""

_SPILL: Final[float] = 60.0
"""How far swashes reach outside the letter boxes."""

_LONGEST_POP_MS: Final[float] = 1500.0
"""Longest time a held syllable stays enlarged."""

_TURN_MS: Final[float] = 320.0
"""Time in which resting text takes the colours of a new shot."""

_STRIPS: Final[int] = 12
"""Strips that make the vertical blend of the letters."""

_WAVE_STEP_MS: Final[float] = 40.0
"""Time between two syllables of the wave in which one line replaces the other."""

_WAVE_MS: Final[float] = 440.0
"""Longest time the wave crosses the picture."""

_CAP: Final[float] = 0.7
"""Height of a capital letter as a share of the letter size."""

# ── Types ─────────────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class Rest:
    """When every syllable comes to rest and when it leaves."""

    settled: tuple[float, ...]
    gone: tuple[float, ...]


@dataclass(frozen=True, slots=True)
class Look:
    """How the letters of an effect are painted and how a sung syllable jumps out."""

    stops: tuple[Stop, ...]
    ink: float
    glow: float
    shortest: float
    peak: float
    held_peak: float
    held: float
    rise: float
    bounce: bool = False
    first: float = 100.0


# ── Times ─────────────────────────────────────────────────────────────────────


def pop_end(beat: Beat, look: Look) -> float:
    """Return when a syllable stops being enlarged."""
    return beat.start + min(_LONGEST_POP_MS, max(look.shortest, beat.end - beat.start))


def wave_step(layout: Layout) -> float:
    """Return the time between two syllables of the wave in which one line hands its place to the next."""
    return min(_WAVE_STEP_MS, _WAVE_MS / len(layout.beats))


def rest_times(layout: Layout, leave: float, look: Look) -> Rest:
    """Plan the end of every pop and the exit wave from left to right."""
    settled: list[float] = []
    for beat in layout.beats:
        end = pop_end(beat, look)
        settled.append(max(end, settled[-1] + 10 if settled else end))
    gone = [leave + wave_step(layout) * i for i in range(len(layout.beats))]
    return Rest(tuple(min(s, g - 10) for s, g in zip(settled, gone, strict=True)), tuple(gone))



# ── Pieces ────────────────────────────────────────────────────────────────────


def line_sprite(stage: Stage, layout: Layout, layer: int, start: float, end: float) -> Sprite:
    """Open an event that carries the whole line in its place."""
    return stage.at(layer, start, end).set(an="7").pos(layout.left, layout.top).set(fs=layout.fontsize)


def beat_sprite(stage: Stage, layout: Layout, beat: Beat, layer: int, start: float, end: float) -> Sprite:
    """Open an event that carries one syllable, ready to grow around its middle."""
    sprite = stage.at(layer, start, end).set(an="5")
    return sprite.pos(beat.center, layout.top + layout.fontsize / 2).set(fs=layout.fontsize)


def beat_body(layout: Layout, beat: Beat) -> str:
    """Write one syllable."""
    return layout.body(beat.first, beat.last)


def rest_sprite(stage: Stage, layout: Layout, rest: Rest, index: int, layer: int) -> Sprite:
    """Open an event that carries one syllable from its arrival to its exit."""
    sprite = stage.at(layer, rest.settled[index], rest.gone[index]).set(an="7")
    return sprite.pos(layout.beats[index].left, layout.top).set(fs=layout.fontsize)


def tinted(sprite: Sprite, scene: Scene, look: Callable[[Palette], dict[str, float | str]]) -> Sprite:
    """Give a sprite the colours of its shot and let them flow when the shot changes."""
    sprite.set(**look(scene.at(sprite.start)))
    for t, palette in scene.turns(sprite.start, sprite.end):
        sprite.to(t, t + _TURN_MS, **look(palette))
    return sprite


# ── Resting line ──────────────────────────────────────────────────────────────


def draw_line(stage: Stage, line: SungLine, layout: Layout, scene: Scene, rest: Rest, look: Look) -> None:
    """Draw the waiting line and the resting one: shadow, glow, outline, painted letters."""
    draw_backing(stage, line, layout, scene, rest, look)
    draw_fill(stage, layout, scene, rest, look)


def draw_backing(stage: Stage, line: SungLine, layout: Layout, scene: Scene, rest: Rest, look: Look) -> None:
    """Draw everything of the line except the paint of its letters; only the glow follows the colours of the shots."""
    paint = paint_of(layout, scene)
    for i, beat in enumerate(layout.beats):
        body = beat_body(layout, beat)
        arrive = line.enter + wave_step(layout) * i
        ghost = stage.at(GHOST, max(line.enter, min(arrive, beat.start - 60)), beat.start + 10).set(an="7").pos(beat.left, layout.top).set(fs=layout.fontsize)
        ghost.fade(240, 0).set(a1=alpha(0.74), a3=alpha(0.66), bord=2.6, blur=0.8)
        ghost.set(c1=paint.tone(0.92, 0.8), c3=paint.tone(look.ink * 1.3, 0.85)).text(body)
        halo = rest_sprite(stage, layout, rest, i, HALO).set(a1="&HFF&", c3=paint.tone(look.ink * 0.6, 0.9), bord=8.0, blur=11.0)
        tinted(halo, scene, lambda p: {"a3": alpha(0.4 + 0.3 * p.backdrop)}).text(body)
        shine = rest_sprite(stage, layout, rest, i, GLOW).set(a1="&HFF&", a3=alpha(0.8), bord=4.6, blur=5.0)
        tinted(shine, scene, lambda p: {"c3": p.tone(look.glow)}).text(body)
        edge = rest_sprite(stage, layout, rest, i, INK).set(bord=3.0, blur=0.6, shad=3.2, a4=alpha(0.55))
        edge.set(c1=paint.tone(look.ink, 0.95), c3=paint.tone(look.ink, 0.95), c4=paint.tone(look.ink * 0.5, 0.9)).text(body)


def paint_of(layout: Layout, scene: Scene) -> Palette:
    """Return the colours one line is painted with: those that rule for most of its syllables."""
    seen = [scene.at(b.start) for b in layout.beats]
    return max(seen, key=lambda p: sum((q.main, q.accent) == (p.main, p.accent) for q in seen))


def draw_fill(stage: Stage, layout: Layout, scene: Scene, rest: Rest, look: Look) -> None:
    """Paint the resting letters with a vertical blend."""
    high, low = layout.baseline - _CAP * layout.size, layout.baseline + 0.06 * layout.size
    paint = paint_of(layout, scene)
    for i in range(_STRIPS):
        y0 = layout.top - 30 if i == 0 else high + (low - high) * i / _STRIPS
        y1 = layout.bottom + 30 if i == _STRIPS - 1 else high + (low - high) * (i + 1) / _STRIPS
        tint = paint.blend(look.stops, i / (_STRIPS - 1))
        for k, beat in enumerate(layout.beats):
            sprite = rest_sprite(stage, layout, rest, k, FILL).set(c1=tint, bord=0.0, blur=0.3)
            sprite.clip(beat.left - _SPILL, y0, beat.right + _SPILL, y1).text(beat_body(layout, beat))


def draw_bokeh(stage: Stage, palette: Palette, rng: random.Random, t: float, at: Point) -> None:
    """Let one soft disc of light rise and fade."""
    life = rng.uniform(600, 1200)
    size = rng.uniform(4, 13)
    s = stage.at(BACK + 3, t, t + life).move(at, (at[0] + rng.uniform(-60, 60), at[1] - rng.uniform(10, 80))).fade(life * 0.3, life * 0.5)
    s.set(c1=palette.flare(rng.uniform(0.6, 0.85), second=rng.random() < 0.45), a1=alpha(rng.uniform(0.35, 0.7)), bord=0.0, blur=size * rng.uniform(0.2, 0.6))
    s.draw(disc(size))


def draw_gleam(stage: Stage, layout: Layout, rest: Rest, lag: float, wide: float) -> None:
    """Send a band of light through the letters behind the voice."""
    top, bottom = layout.top - 20, layout.bottom + 20
    path = [(max(t + lag, rest.settled[0]), x) for t, x in layout.path()]
    path = [(t, x) for t, x in path if t < rest.gone[0] - 20]
    path.append((min(rest.gone[0], path[-1][0] + 420) if path else rest.gone[0], layout.right + 2 * wide))
    if len(path) < 3 or path[-1][0] - path[0][0] < 200:
        return
    for inset, seen in ((0.0, 0.45), (wide * 0.3, 0.65)):
        s = line_sprite(stage, layout, FILL + 2, path[0][0], path[-1][0]).set(c1=WHITE, a1=alpha(seen), bord=0.0, blur=1.0)
        x = path[0][1] - wide
        s.clip(x + inset, top, x + wide - inset, bottom)
        for (t0, _), (t1, x1) in zip(path, path[1:], strict=False):
            if t1 - t0 >= 10:
                s.clip_to(t0, t1, x1 - wide + inset, top, x1 - inset, bottom)
        s.text(layout.body())


def draw_twinkles(stage: Stage, layout: Layout, scene: Scene, rest: Rest, every: float, rng: random.Random) -> None:
    """Let small lights flash on the edges of the resting letters."""
    t = rest.settled[0]
    while t < rest.gone[0] - 100:
        ready = [w for w in layout.letters if rest.settled[w.beat] <= t]
        letter = rng.choice(ready)
        arm = rng.uniform(11, 24)
        s = stage.at(FRONT, t, t + 380).pos(letter.left + rng.random() * letter.width, layout.baseline - rng.uniform(0.0, 0.66) * layout.size)
        s.set(c1=WHITE, c3=scene.at(t).flare(0.65), a3=alpha(0.7), bord=1.0, blur=1.0, fscx=4.0, fscy=4.0)
        s.to(t, t + 130, fscx=100.0, fscy=100.0, frz=20.0).to(t + 130, t + 380, fscx=4.0, fscy=4.0, frz=65.0).draw(glint(arm, arm, 1.8))
        t += every * rng.uniform(0.6, 1.4)


# ── Sung syllable ─────────────────────────────────────────────────────────────


def draw_pop(stage: Stage, layout: Layout, beat: Beat, palette: Palette, paint: Palette, look: Look, force: float, tilt: float) -> None:
    """Let one syllable jump out white-hot and cool into the paint of the line."""
    a, b = beat.start, pop_end(beat, look)
    peak = 100 + ((look.held_peak if beat.held else look.peak) - 100) * force
    after = look.held if beat.held else 100.0
    calm = a + look.rise + (190 if beat.held else max(120.0, (b - a - look.rise) * 0.8))

    def grow(s: Sprite) -> Sprite:
        if look.first < 100:
            s.set(frz=-tilt).fade(50, 0)
        s.set(fscx=look.first, fscy=look.first).to(a, a + look.rise, 0.6, fscx=peak, fscy=peak, frz=tilt)
        if look.bounce:
            s.to(a + look.rise, a + look.rise + 120, fscx=after * 0.95, fscy=after * 0.95, frz=-tilt * 0.35)
            s.to(a + look.rise + 120, a + look.rise + 200, fscx=after, fscy=after, frz=0.0)
        else:
            s.to(a + look.rise, calm, 0.7, fscx=after, fscy=after, frz=0.0)
        return s.to(b - 180, b - 10, fscx=100.0, fscy=100.0) if beat.held else s

    body = beat_body(layout, beat)
    glow = beat_sprite(stage, layout, beat, POP, a, b).set(a1="&HFF&", c3=palette.tone(look.glow), a3=alpha(0.8), bord=8.0, blur=11.0)
    grow(glow).text(body)
    edge = beat_sprite(stage, layout, beat, POP + 3, a, b).set(c1=palette.tone(look.ink), c3=palette.tone(look.ink, 0.95), bord=3.4, blur=0.8)
    grow(edge).text(body)
    middle = layout.top + layout.fontsize / 2
    high, low = layout.baseline - _CAP * layout.size, layout.baseline + 0.06 * layout.size
    bands = 5 if beat.held or b - a > 380 else 3
    for i in range(bands):
        tint = paint.blend(look.stops, i / (bands - 1))
        fill = beat_sprite(stage, layout, beat, POP + 6, a, b).set(c1=WHITE, bord=0.0, blur=0.8)
        y0, y1 = (-60.0 if i == 0 else high + (low - high) * i / bands), (1080.0 if i == bands - 1 else high + (low - high) * (i + 1) / bands)

        def edges(size: float, y0: float = y0, y1: float = y1) -> tuple[float, float]:
            return middle + (y0 - middle) * size / 100, middle + (y1 - middle) * size / 100

        fill.clip(-100, edges(look.first)[0], 4000, edges(look.first)[1])
        grow(fill)
        for t0, t1, size in ((a, a + look.rise, peak), (a + look.rise, calm, after), *(((b - 180, b - 10, 100.0),) if beat.held else ())):
            fill.clip_to(t0, t1, -100, edges(size)[0], 4000, edges(size)[1])
        fill.to(a + look.rise, a + look.rise + (420 if beat.held else 200), c1=tint).text(body)


def beats_with_burst(layout: Layout, apart: float) -> set[int]:
    """Choose the syllables that carry the big effect: the longest one and held notes with room between them."""
    longest = max(range(len(layout.beats)), key=lambda i: layout.beats[i].end - layout.beats[i].start)
    chosen: set[int] = {longest}
    last = -1e9
    for i, beat in enumerate(layout.beats):
        if beat.held and beat.start - last >= apart:
            chosen.add(i)
            last = beat.start
    return chosen
