"""Effect 3: ribbons of light carry the voice, flowers open under the syllables, the line leaves as petals."""

from __future__ import annotations

from typing import Final
import math
import random

from .ass import Stage, alpha
from .character import Character
from .color import WHITE, Palette, Scene, Stop
from .lettering import (
    BACK,
    FRONT,
    POP,
    Look,
    Rest,
    beats_with_burst,
    draw_bokeh,
    draw_gleam,
    draw_line,
    draw_pop,
    draw_twinkles,
    paint_of,
    rest_times,
)
from .shapes import blossom, disc, glint, magic_circle, petal, polar, stamens, wave
from .voice import Beat, Layout, SungLine

# ── Constants ─────────────────────────────────────────────────────────────────


_CIRCLE_MS: Final[float] = 900.0
"""Shortest time between two circles of signs."""

_LOOK: Final[Look] = Look(
    stops=(Stop(0.0, 1.0, 0.7), Stop(0.3, 0.9, 0.86), Stop(0.5, 0.3, 0.95), Stop(0.72, 0.0, 0.84), Stop(1.0, 0.0, 0.66)),
    ink=0.17,
    glow=0.62,
    shortest=320,
    peak=131,
    held_peak=140,
    held=112,
    rise=110,
    bounce=True,
    first=62.0,
)
"""Petals: full colour at both ends, light in the middle."""

_PIECE: Final[float] = 42.0
"""Length of one piece of the ribbon; every piece lights up and fades on its own."""

_TAIL_MS: Final[float] = 1500.0
"""Time in which the ribbon fades behind the voice."""

# ── Line ──────────────────────────────────────────────────────────────────────


def bloom(stage: Stage, line: SungLine, layout: Layout, scene: Scene, song: Character, rng: random.Random) -> None:
    """Draw one line carried by flowers and light."""
    rest = rest_times(layout, line.leave, _LOOK)
    draw_line(stage, line, layout, scene, rest, _LOOK)
    draw_gleam(stage, layout, rest, 800, 90)
    draw_twinkles(stage, layout, scene, rest, 330 - 120 * song.energy, rng)
    _ribbons(stage, layout, scene, rng)
    paint = paint_of(layout, scene)
    big = beats_with_burst(layout, _CIRCLE_MS)
    for i, beat in enumerate(layout.beats):
        palette, force = paint.lit(scene.at(beat.start)), song.force(beat.start)
        draw_pop(stage, layout, beat, palette, paint, _LOOK, force, rng.choice((-1, 1)) * rng.uniform(5, 10) * force)
        _flower(stage, layout, beat, palette, force, rng, above=i % 2 == 0)
        if i in big:
            _circle(stage, layout, beat, palette, force, rng)
    _dust(stage, layout, scene, 50 - 22 * song.energy, rng)
    _wind(stage, layout, rest, scene, rng)


# ── Flowers ───────────────────────────────────────────────────────────────────


def _flower(stage: Stage, layout: Layout, beat: Beat, palette: Palette, force: float, rng: random.Random, *, above: bool) -> None:
    t = beat.start
    size = (rng.uniform(50, 66) + (26 if beat.held else 0)) * (0.5 + 0.5 * force)
    x = beat.center + rng.uniform(-14, 14)
    y = layout.middle + (-rng.uniform(34, 46) if above else rng.uniform(40, 58))
    life = 620 + min(900.0, beat.end - beat.start)
    turn = rng.uniform(0, 72)
    other = rng.random() < 0.4

    def tint(lightness: float) -> str:
        return palette.flare(lightness, second=other, depth=0.1)

    shape, heart = blossom(size), stamens(size)
    layers: tuple[tuple[int, float, dict[str, float | str]], ...] = (
        (4, 116.0, {"c1": tint(0.58), "a1": alpha(0.4), "bord": 0.0, "blur": 9.0}),
        (5, 100.0, {"c1": tint(0.86), "a1": alpha(0.95), "c3": tint(0.6), "bord": 1.5, "blur": 0.7}),
        (6, 74.0, {"c1": tint(0.72), "a1": alpha(0.6), "bord": 0.0, "blur": 5.0}),
        (7, 40.0, {"c1": tint(0.55), "a1": alpha(0.75), "bord": 0.0, "blur": 5.0}),
        (8, 100.0, {"c1": "&H8CE6FF&", "c3": tint(0.4), "a3": alpha(0.6), "bord": 0.8, "blur": 0.6}),
    )
    for layer, full, look in layers:
        s = stage.at(BACK + layer, t - 40, t + life).pos(x, y).set(fscx=4.0, fscy=4.0, frz=turn - 110, **look)
        s.to(t - 40, t + 260, 0.5, fscx=full * 1.08, fscy=full * 1.08, frz=turn).to(t + 260, t + 400, fscx=full, fscy=full)
        s.to(t + 260, t + life, frz=turn + 26).to(t + life - 330, t + life, fscx=full * 1.2, fscy=full * 1.2, alpha="&HFF&").draw(heart if layer == 8 else shape)
    for i in range(3 if beat.held else 2):
        start = t + life - 420 + 60 * i
        dx, dy = polar(size * 0.6, rng.uniform(0, 360))
        _petal(stage, palette, rng, start, (x + dx, y + dy), wind=rng.uniform(40, 150), rise=rng.uniform(-10, 40))


def _petal(stage: Stage, palette: Palette, rng: random.Random, t: float, at: tuple[float, float], *, wind: float, rise: float, layer: int = FRONT) -> None:
    life = rng.uniform(1000, 1700)
    size = rng.uniform(17, 30)
    other = rng.random() < 0.4

    def tint(lightness: float) -> str:
        return palette.flare(lightness, second=other, depth=0.12)

    light = rng.uniform(0.74, 0.87)
    shape = petal(size, size * 0.78).moved(0, size / 2)
    middle = t + life * 0.45
    over = (at[0] + wind * 0.5, at[1] - rise)
    land = (at[0] + wind * 1.3, at[1] - rise + rng.uniform(70, 190))
    flip = (rng.uniform(-420, 420), rng.uniform(-420, 420), rng.uniform(-200, 200))
    begin = rng.uniform(0, 360)
    a = stage.at(layer, t, middle).move(at, over).set(c1=tint(light), c3=tint(0.96), bord=0.9, blur=0.6, frz=begin).fade(90, 0)
    a.to(t, middle, 0.8, frx=flip[0] * 0.5, fry=flip[1] * 0.5, frz=begin + flip[2] * 0.5).draw(shape)
    b = stage.at(layer, middle, t + life).move(over, land)
    b.set(c1=tint(light), c3=tint(0.96), bord=0.9, blur=0.6, frx=flip[0] * 0.5, fry=flip[1] * 0.5, frz=begin + flip[2] * 0.5)
    b.to(middle, t + life, frx=flip[0], fry=flip[1], frz=begin + flip[2]).fade(0, 380).draw(shape)


# ── Light ─────────────────────────────────────────────────────────────────────


def _ribbons(stage: Stage, layout: Layout, scene: Scene, rng: random.Random) -> None:
    left, right = layout.left - 90, layout.right + 130
    y = layout.middle + 4
    paint = paint_of(layout, scene)
    phase = rng.uniform(0, 2 * math.pi)
    length = rng.uniform(420, 560)
    pieces = round((right - left) / _PIECE)
    passes = _passing(layout, [left + (right - left) * (i + 0.5) / pieces for i in range(pieces)])
    for k in range(2):
        for layer, thick, light, blur, seen in ((BACK + 1, 32.0, 0.58, 7.0, 0.75), (BACK + 2, 14.0, 0.82, 1.0, 0.95)):
            for i, part in enumerate(wave(left, right, 76.0, thick, length, phase + k * math.pi, pieces)):
                t = passes[i]
                s = stage.at(layer, t - 300, t + _TAIL_MS).pos(left + (right - left) * i / pieces, y)
                s.set(c1=paint.lit(scene.at(t)).flare(light, second=k == 1), a1=alpha(seen), bord=0.0, blur=blur).fade(400, _TAIL_MS * 0.8).draw(part)


def _passing(layout: Layout, places: list[float]) -> list[float]:
    path = layout.path()
    out: list[float] = []
    for x in places:
        if x <= path[0][1]:
            out.append(path[0][0] - 0.6 * (path[0][1] - x))
        elif x >= path[-1][1]:
            out.append(path[-1][0] + 1.6 * (x - path[-1][1]))
        else:
            (t0, x0), (t1, x1) = next((a, b) for a, b in zip(path, path[1:], strict=False) if x <= b[1])
            out.append(t0 + (t1 - t0) * (x - x0) / max(1e-6, x1 - x0))
    return out


def _dust(stage: Stage, layout: Layout, scene: Scene, every: float, rng: random.Random) -> None:
    path = layout.path()
    t = path[0][0] - 60
    while t < path[-1][0] + 60:
        x = layout.voice(t) + rng.uniform(-16, 26)
        y = layout.middle + rng.uniform(-60, 60)
        life = rng.uniform(420, 900)
        tint = scene.at(t).flare(0.66, second=rng.random() < 0.4)
        s = stage.at(FRONT + 1, t, t + life).move((x, y), (x + rng.uniform(-50, 30), y + rng.uniform(-60, 40)))
        s.set(c1=WHITE, c3=tint, a3=alpha(0.75), bord=1.5, blur=1.5, fscx=5.0, fscy=5.0)
        peak = rng.uniform(70, 130)
        s.to(t, t + life * 0.3, fscx=peak, fscy=peak, frz=30.0).to(t + life * 0.3, t + life, fscx=3.0, fscy=3.0, frz=90.0)
        s.draw(glint(13, 13, 2.2) if rng.random() < 0.55 else disc(3.4))
        if rng.random() < 0.4:
            draw_bokeh(stage, scene.at(t), rng, t, (x, y))
        t += every * rng.uniform(0.7, 1.3)


def _circle(stage: Stage, layout: Layout, beat: Beat, palette: Palette, force: float, rng: random.Random) -> None:
    t = beat.start
    life = min(2600.0, 760 + (beat.end - beat.start))
    radius = (140 + min(50.0, (beat.end - beat.start) * 0.04)) * (0.5 + 0.5 * force)
    shape = magic_circle(rng, radius)
    turn = rng.uniform(0, 360)
    spin = rng.choice((-1, 1)) * life * 0.055
    for look, body, line in (
        ({"c1": palette.flare(0.6), "c3": palette.flare(0.52), "bord": 2.8, "blur": 4.5}, 0.5, 0.36),
        ({"c1": palette.flare(0.86), "bord": 0.0, "blur": 0.5}, 0.74, 0.0),
    ):
        s = stage.at(BACK, t, t + life).pos(beat.center, layout.middle + 22).set(**look, a1=alpha(body), a3=alpha(line), fscx=10.0, fscy=10.0, frz=turn - 60)
        s.to(t, t + 320, 0.45, fscx=104.0, fscy=104.0, frz=turn).to(t + 320, t + life, frz=turn + spin)
        s.to(t + life - 420, t + life, fscx=125.0, fscy=125.0, alpha="&HFF&").draw(shape)


# ── Exit ──────────────────────────────────────────────────────────────────────


def _wind(stage: Stage, layout: Layout, rest: Rest, scene: Scene, rng: random.Random) -> None:
    y = layout.top + layout.fontsize / 2
    palette = paint_of(layout, scene).lit(scene.at(rest.gone[0]))
    layers: tuple[dict[str, float | str], ...] = (
        {"a1": "&HFF&", "c3": palette.tone(0.6), "a3": alpha(0.8), "bord": 6.0, "blur": 8.0},
        {"c1": palette.tone(0.9), "c3": palette.tone(0.5), "bord": 1.6, "blur": 0.8},
    )
    for letter in layout.letters:
        t = rest.gone[letter.beat]
        lift, drift, spin = rng.uniform(20, 70), rng.uniform(50, 130), rng.uniform(-50, 50)
        for i, look in enumerate(layers):
            s = stage.at(POP + 6 * i, t, t + 400).set(an="5").move((letter.center, y), (letter.center + drift, y - lift)).set(fs=layout.fontsize, **look)
            s.to(t, t + 400, 1.3, frz=spin, fry=spin * 2.2, fscx=60.0, fscy=60.0, blur=5.0).to(t + 130, t + 400, alpha="&HFF&").text(letter.char)
        for _ in range(2):
            at = (letter.center + rng.uniform(-14, 14), layout.middle + rng.uniform(-22, 22))
            _petal(stage, palette, rng, t + rng.uniform(0, 160), at, wind=rng.uniform(120, 330), rise=rng.uniform(10, 80))
