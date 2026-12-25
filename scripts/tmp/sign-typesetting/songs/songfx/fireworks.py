"""Effect 1: a sparkler writes the line, held notes burst into fireworks, the line burns away as embers."""

from __future__ import annotations

from typing import Final
import random

from .ass import Point, Shape, Stage, alpha
from .character import Character
from .color import WHITE, Palette, Scene, Stop
from .font import ink_points
from .lettering import BACK, FRONT, POP, Look, Rest, beats_with_burst, draw_bokeh, draw_gleam, draw_line, draw_pop, draw_twinkles, paint_of, rest_times
from .shapes import disc, flame, glint, polar, shell, sparkler
from .voice import Beat, Layout, SungLine

# ── Constants ─────────────────────────────────────────────────────────────────

_SPARK_MS: Final[float] = 62.0
"""Time between two throws of the sparkler in a calm song."""


_LOOK: Final[Look] = Look(
    stops=(Stop(0.0, 0.0, 0.96), Stop(0.34, 0.0, 0.84), Stop(0.5, 0.1, 0.68), Stop(0.64, 0.5, 0.8), Stop(1.0, 1.0, 0.64)),
    ink=0.11,
    glow=0.55,
    shortest=300,
    peak=138,
    held_peak=148,
    held=114,
    rise=70,
)
"""Molten metal with a horizon line."""

# ── Line ──────────────────────────────────────────────────────────────────────


def fireworks(stage: Stage, line: SungLine, layout: Layout, scene: Scene, song: Character, rng: random.Random) -> None:
    """Draw one line written by a sparkler."""
    rest = rest_times(layout, line.leave, _LOOK)
    draw_line(stage, line, layout, scene, rest, _LOOK)
    draw_gleam(stage, layout, rest, 700, 70)
    draw_twinkles(stage, layout, scene, rest, 260 - 120 * song.energy, rng)
    paint = paint_of(layout, scene)
    big = beats_with_burst(layout, 500 - 300 * song.energy)
    for i, beat in enumerate(layout.beats):
        palette, force = paint.lit(scene.at(beat.start)), song.force(beat.start)
        draw_pop(stage, layout, beat, palette, paint, _LOOK, force, rng.uniform(-7, 7) * force)
        _flames(stage, layout, beat, palette, force, rng)
        if i in big:
            _burst(stage, layout, beat, palette, force, rng)
    _write(stage, layout, scene, _SPARK_MS - 20 * song.energy, rng)
    _burn(stage, layout, rest, scene, rng)


# ── Syllable ──────────────────────────────────────────────────────────────────


def _flames(stage: Stage, layout: Layout, beat: Beat, palette: Palette, force: float, rng: random.Random) -> None:
    width = beat.right - beat.left
    count = max(2, round(width / 26))
    for i in range(count):
        x = beat.left + width * (i + rng.uniform(0.2, 0.8)) / count
        start = beat.start + rng.uniform(0, 90)
        life = rng.uniform(320, 460)
        tongue = flame(44, rng.uniform(70, 125) * force, rng.uniform(-14, 14))
        for layer, tone, size, blur, seen in ((BACK + 4, 0.5, 100.0, 7.0, 0.75), (BACK + 5, 0.72, 62.0, 4.0, 0.8)):
            f = stage.at(layer, start, start + life).move((x, layout.baseline + 8), (x + rng.uniform(-6, 6), layout.baseline - 26))
            f.set(c1=palette.tone(tone, mix=0.4 * rng.random()), a1=alpha(seen), bord=0.0, blur=blur, fscx=0.6 * size, fscy=20.0)
            f.to(start, start + life * 0.55, 0.6, fscx=size, fscy=size)
            f.to(start + life * 0.45, start + life, fscx=20.0, fscy=1.25 * size, a1="&HFF&").draw(tongue)


# ── Sparkler ──────────────────────────────────────────────────────────────────


def _write(stage: Stage, layout: Layout, scene: Scene, every: float, rng: random.Random) -> None:
    y = layout.baseline - 0.72 * layout.size
    path = layout.path()
    for (t0, x0), (t1, x1) in zip(path, path[1:], strict=False):
        if t1 - t0 < 10:
            continue
        palette = scene.at(t0)
        stage.at(BACK + 8, t0, t1).move((x0, y), (x1, y)).set(c1=palette.tone(0.55), a1=alpha(0.36), bord=0.0, blur=18.0).draw(disc(56))
        stage.at(BACK + 8, t0, t1).move((x0, y), (x1, y)).set(c1=WHITE, c3=palette.tone(0.6), bord=2.0, blur=3.0).draw(disc(5.5))
        turn = rng.uniform(0, 90)
        g = stage.at(BACK + 9, t0, t1).move((x0, y), (x1, y)).set(c1=WHITE, c3=palette.tone(0.7), bord=0.8, blur=1.4, frz=turn)
        g.to(t0, t1, frz=turn + rng.choice((-1, 1)) * 0.25 * (t1 - t0)).draw(glint(60, 60, 2.2))
    t = path[0][0] - 40
    while t < path[-1][0] + 120:
        palette = scene.at(t)
        x = layout.voice(t) + rng.uniform(-3, 3)
        life = rng.uniform(150, 210)
        s = stage.at(BACK + 9, t, t + life).pos(x, y).set(c1=palette.tone(0.95), c3=palette.flare(0.6), a3=alpha(0.65), bord=1.6, blur=1.8, fscx=30.0, fscy=30.0)
        s.to(t, t + life, 0.5, fscx=112.0, fscy=112.0).to(t + life * 0.5, t + life, alpha="&HFF&").draw(sparkler(rng, 9, 112, 3.6))
        for _ in range(rng.choice((1, 1, 2))):
            _ember(stage, palette, rng, t, (x + rng.uniform(-8, 8), y + rng.uniform(-10, 10)))
        if rng.random() < 0.5:
            draw_bokeh(stage, palette, rng, t, (x + rng.uniform(-20, 20), y + rng.uniform(-30, 20)))
        t += every


def _ember(stage: Stage, palette: Palette, rng: random.Random, t: float, at: Point) -> None:
    life = rng.uniform(420, 900)
    dot = disc(rng.uniform(1.8, 4.2))
    dx = rng.uniform(-70, 60)
    top = (at[0] + dx * 0.4, at[1] - rng.uniform(8, 46))
    peak = t + life * 0.3
    tint = palette.flare(rng.uniform(0.7, 0.9), second=rng.random() > 0.7)
    first = stage.at(FRONT + 1, t, peak).move(at, top).set(c1=WHITE, c3=tint, a3=alpha(0.6), bord=2.0, blur=2.2)
    first.to(t, peak, c1=tint).draw(dot)
    last = stage.at(FRONT + 1, peak, t + life).move(top, (at[0] + dx, at[1] + rng.uniform(60, 150)))
    last.set(c1=tint, c3=tint, a3=alpha(0.6), bord=2.0, blur=2.2).to(peak, t + life, 1.6, fscx=20.0, fscy=20.0).draw(dot)


# ── Shells ────────────────────────────────────────────────────────────────────


def _burst(stage: Stage, layout: Layout, beat: Beat, palette: Palette, force: float, rng: random.Random) -> None:
    length = beat.end - beat.start
    power = min(1.0, length / 1400)
    swap = palette.backdrop > 0.6
    _shell(stage, palette, rng, beat.start, (beat.center, layout.middle + 14), (190 + 120 * power) * force, "peony", second=swap)
    side = rng.choice((-1, 1))
    for i in range(1 + round(2 * power) + int(max(0.0, length - 1400) / 330)):
        far = rng.uniform(150, 300) + 70 * (i // 3)
        place = (beat.center + side * far, layout.middle + rng.uniform(-10, 90))
        side = -side
        kind = rng.choice(("peony", "willow", "ring", "peony"))
        when = beat.start + 150 + (170 if i < 3 else 330) * i
        _shell(stage, palette, rng, when, place, rng.uniform(110, 190) * force, kind, second=(i % 2 == 0) != swap)


def _shell(stage: Stage, palette: Palette, rng: random.Random, t: float, at: Point, reach: float, kind: str, *, second: bool) -> None:
    def tint(lightness: float) -> str:
        return palette.flare(lightness, second=second)

    life = 850 + reach * 1.7
    trails, ends, lights = shell(rng, reach, kind)
    flash = stage.at(BACK, t, t + 260).pos(*at).set(c1=tint(0.8), a1=alpha(0.7), bord=0.0, blur=24.0, fscx=40.0, fscy=40.0)
    flash.to(t, t + 90, 0.5, fscx=130.0, fscy=130.0).to(t + 70, t + 260, a1="&HFF&").draw(disc(reach * 0.36))
    layers: tuple[tuple[Shape, float, dict[str, float | str]], ...] = (
        (trails, 0.4, {"c1": tint(0.53), "a1": alpha(0.8), "bord": 0.0, "blur": 1.7}),
        (ends, 0.36, {"c1": tint(0.93), "bord": 0.0, "blur": 0.6}),
        (lights, 0.55, {"c1": tint(1.0), "c3": tint(0.66), "a3": alpha(0.65), "bord": 1.8, "blur": 1.6}),
    )
    for i, (shape, fade, look) in enumerate(layers):
        s = stage.at(BACK + 1 + i, t, t + life).move(at, (at[0], at[1] + reach * 0.16), t + 260, t + life).set(fscx=6.0, fscy=6.0, **look)
        s.to(t, t + 400, 0.34, fscx=100.0, fscy=100.0)
        s.to(t + life * fade, t + life * 0.97, alpha="&HFF&").draw(shape)
    for _ in range(14):
        dx, dy = polar(reach * rng.uniform(0.3, 1.0), rng.uniform(0, 360))
        when = t + life * rng.uniform(0.4, 0.8)
        g = stage.at(BACK + 6, when, when + 200).pos(at[0] + dx, at[1] + dy + reach * 0.1)
        g.set(c1=WHITE, c3=tint(0.7), a3=alpha(0.6), bord=1.2, blur=1.4, fscx=10.0, fscy=10.0)
        g.to(when, when + 70, fscx=110.0, fscy=110.0).to(when + 70, when + 200, fscx=5.0, fscy=5.0)
        arm = rng.uniform(9, 20)
        g.draw(glint(arm, arm, 1.6))


# ── Exit ──────────────────────────────────────────────────────────────────────


def _burn(stage: Stage, layout: Layout, rest: Rest, scene: Scene, rng: random.Random) -> None:
    y = layout.top + layout.fontsize / 2
    palette = paint_of(layout, scene).lit(scene.at(rest.gone[0]))
    layers: tuple[dict[str, float | str], ...] = (
        {"a1": "&HFF&", "c3": palette.tone(0.5), "a3": alpha(0.65), "bord": 6.0, "blur": 8.0},
        {"c1": palette.tone(0.93), "c3": palette.tone(0.3), "bord": 1.6, "blur": 0.8},
    )
    for letter in layout.letters:
        t = rest.gone[letter.beat]
        for i, look in enumerate(layers):
            s = stage.at(POP + 6 * i, t, t + 340).set(an="5").move((letter.center, y), (letter.center + 10, y - 16)).set(fs=layout.fontsize, **look)
            s.to(t + 20, t + 300, c1=palette.tone(0.55), blur=8.0, fscx=108.0, fscy=118.0).to(t + 40, t + 300, 0.8, alpha="&HFF&").text(letter.char)
        for px, py in ink_points(layout.font.outline(letter.char), 6, rng):
            x0, y0 = letter.left + px * layout.size, layout.baseline + py * layout.size
            start = t + rng.uniform(0, 120)
            life = rng.uniform(450, 1000)
            tint = palette.flare(rng.uniform(0.66, 0.9), second=rng.random() < 0.3)
            e = stage.at(FRONT, start, start + life).move((x0, y0), (x0 + rng.uniform(20, 130), y0 - rng.uniform(20, 120)))
            e.set(c1=WHITE, c3=tint, a3=alpha(0.7), bord=1.8, blur=1.8).to(start, start + life * 0.4, c1=tint)
            e.to(start, start + life, 1.5, fscx=15.0, fscy=15.0).draw(disc(rng.uniform(2.2, 4.8)))
