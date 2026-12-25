"""Effect 2: glass shards fly together into the sung letters, light breaks in them, the line shatters."""

from __future__ import annotations

from typing import Final
import random
from dataclasses import dataclass

from .ass import Point, Shape, Stage, alpha, polygon
from .character import Character
from .color import WHITE, Palette, Scene, Stop
from .lettering import (
    BACK,
    FILL,
    FRONT,
    POP,
    Look,
    Rest,
    beat_body,
    beats_with_burst,
    draw_gleam,
    draw_line,
    draw_pop,
    draw_twinkles,
    paint_of,
    pop_end,
    rest_times,
)
from .shapes import center, disc, glint, needle, polar, ring, shards, turned
from .voice import Beat, Layout, Letter, SungLine

# ── Constants ─────────────────────────────────────────────────────────────────


_FLIGHT_MS: Final[float] = 430.0
"""Time the shards need to meet."""

_LOOK: Final[Look] = Look(
    stops=(Stop(0.0, 0.0, 0.93), Stop(0.24, 0.0, 0.8), Stop(0.44, 0.1, 0.66), Stop(0.7, 0.9, 0.7), Stop(0.84, 1.0, 0.78), Stop(1.0, 1.0, 0.92)),
    ink=0.15,
    glow=0.6,
    shortest=260,
    peak=126,
    held_peak=134,
    held=112,
    rise=60,
)
"""Cut glass that breaks the light from one hue into the other."""

_FACETS: Final[tuple[tuple[str, float], ...]] = (("light", 0.3), ("light", 0.12), ("dark", 0.14), ("second", 0.2), ("light", 0.03))
"""Light and shade laid over the glass, facet by facet, with their opacity."""

# ── Line ──────────────────────────────────────────────────────────────────────


def crystal(stage: Stage, line: SungLine, layout: Layout, scene: Scene, song: Character, rng: random.Random) -> None:
    """Draw one line made of glass."""
    rest = rest_times(layout, line.leave, _LOOK)
    draw_line(stage, line, layout, scene, rest, _LOOK)
    draw_gleam(stage, layout, rest, 520, 60)
    draw_twinkles(stage, layout, scene, rest, 240 - 100 * song.energy, rng)
    paint = paint_of(layout, scene)
    big = beats_with_burst(layout, 1100 - 400 * song.energy)
    for i, beat in enumerate(layout.beats):
        palette, force = paint.lit(scene.at(beat.start)), song.force(beat.start)
        draw_pop(stage, layout, beat, palette, paint, _LOOK, force, 0.0)
        _strike(stage, layout, beat, palette, force)
        if i in big:
            _spikes(stage, layout, beat, palette, force, rng)
    for letter in layout.letters:
        pieces = _pieces(layout, letter, paint, rng)
        _assemble(stage, layout, letter, pieces, rng, line.enter)
        for piece in pieces:
            facet = stage.at(FILL + 1, rest.settled[letter.beat], rest.gone[letter.beat] + 10).pos(*piece.place)
            facet.set(c1=piece.shade, a1=alpha(piece.seen), c3=WHITE, a3=alpha(0.55), bord=0.5, blur=0.4).draw(piece.shape)
        _shatter(stage, layout, letter, pieces, rest, rng)


# ── Glass ─────────────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class _Piece:
    place: Point
    shape: Shape
    tint: str
    shade: str
    seen: float


def _pieces(layout: Layout, letter: Letter, palette: Palette, rng: random.Random) -> list[_Piece]:
    size = layout.size
    outline = tuple(tuple((x * size, y * size) for x, y in c) for c in layout.font.outline(letter.char))
    out: list[_Piece] = []
    order = rng.sample(_FACETS, len(_FACETS))
    for i, ((x, y), shape) in enumerate(shards(outline, 5 if letter.width > 0.34 * size else 3, rng)):
        kind, seen = order[i % len(order)]
        shade = {"light": WHITE, "dark": palette.tone(0.25), "second": palette.second(0.85)}[kind]
        depth = min(1.0, max(0.0, 1 + y / (0.7 * size)))
        out.append(_Piece((letter.left + x, layout.baseline + y), shape, palette.blend(_LOOK.stops, depth), shade, seen))
    return out


def _assemble(stage: Stage, layout: Layout, letter: Letter, pieces: list[_Piece], rng: random.Random, enter: float) -> None:
    hit = layout.beats[letter.beat].start + 0.35 * (letter.onset - layout.beats[letter.beat].start)
    for piece in pieces:
        (x, y), shape = piece.place, piece.shape
        start = max(enter - 60, hit - _FLIGHT_MS * rng.uniform(0.75, 1.1))
        dx, dy = polar(rng.uniform(90, 260), rng.uniform(0, 360))
        middle = (x + dx * 0.5, y + dy * 0.45 + 18)
        half = start + (hit - start) * 0.45
        spin = (rng.uniform(-220, 220), rng.uniform(-220, 220), rng.uniform(-160, 160))
        look: dict[str, float | str] = {"c1": piece.tint, "c3": WHITE, "bord": 1.0, "blur": 0.5}
        a = stage.at(POP + 8, start, half).move((x + dx, y + dy * 0.8), middle).set(**look, frx=spin[0], fry=spin[1], frz=spin[2], fscx=230.0, fscy=230.0)
        a.fade(120, 0).to(start, half, frx=spin[0] * 0.5, fry=spin[1] * 0.5, frz=spin[2] * 0.5, fscx=180.0, fscy=180.0).draw(shape)
        b = stage.at(POP + 8, half, hit + 40).move(middle, (x, y), half, hit)
        b.set(**look, frx=spin[0] * 0.5, fry=spin[1] * 0.5, frz=spin[2] * 0.5, fscx=180.0, fscy=180.0)
        b.to(half, hit, 1.5, frx=0.0, fry=0.0, frz=0.0, fscx=100.0, fscy=100.0).to(hit - 60, hit, c1=WHITE).draw(shape)


def _shatter(stage: Stage, layout: Layout, letter: Letter, pieces: list[_Piece], rest: Rest, rng: random.Random) -> None:
    t = rest.gone[letter.beat]
    push = (letter.center - (layout.left + layout.right) / 2) / max(1.0, layout.right - layout.left)
    for piece in pieces:
        (x, y), shape, tint = piece.place, piece.shape, piece.tint
        life = rng.uniform(520, 860)
        dx = push * 260 + rng.uniform(-90, 90)
        up = rng.uniform(-70, 40)
        peak = t + life * 0.38
        middle = (x + dx * 0.5, y + up)
        fall = (x + dx, y + up + rng.uniform(90, 230))
        spin = (rng.uniform(-300, 300), rng.uniform(-300, 300), rng.uniform(-200, 200))
        look: dict[str, float | str] = {"c3": WHITE, "bord": 1.0, "blur": 0.5}
        a = stage.at(POP + 8, t, peak).move((x, y), middle).set(c1=WHITE, **look).to(t, t + 160, c1=tint)
        a.to(t, peak, 0.7, frx=spin[0] * 0.5, fry=spin[1] * 0.5, frz=spin[2] * 0.5, fscx=170.0, fscy=170.0).draw(shape)
        b = stage.at(POP + 8, peak, t + life).move(middle, fall).set(c1=tint, **look, frx=spin[0] * 0.5, fry=spin[1] * 0.5, frz=spin[2] * 0.5, fscx=170.0, fscy=170.0)
        b.to(peak, t + life, frx=spin[0], fry=spin[1], frz=spin[2], fscx=120.0, fscy=120.0).to(peak + 60, t + life, alpha="&HFF&").draw(shape)


# ── Light ─────────────────────────────────────────────────────────────────────


def _strike(stage: Stage, layout: Layout, beat: Beat, palette: Palette, force: float) -> None:
    a, b = beat.start, pop_end(beat, _LOOK)
    peak = 100 + ((_LOOK.held_peak if beat.held else _LOOK.peak) - 100) * force
    after = _LOOK.held if beat.held else 100.0
    calm = a + 250 if beat.held else b - 10
    split = (9.0 if beat.held else 6.0) * force
    for i, (tint, side) in enumerate((("&HFFFF40&", -1), ("&HFF40FF&", 1), ("&H40FFFF&", 0))):
        s = stage.at(POP + 1 + i % 2, a, min(b, a + 420)).set(an="5").fade(0, 160)
        y = layout.top + layout.fontsize / 2
        s.move((beat.center + side * split * 1.6, y + (0 if side else split)), (beat.center, y), a + 30, min(b, a + 420))
        s.set(fs=layout.fontsize, c1=tint, a1=alpha(0.55), bord=0.0, blur=1.6, fscx=100.0, fscy=100.0)
        s.to(a, a + 60, fscx=peak, fscy=peak).to(a + 60, calm, 0.7, fscx=after, fscy=after).text(beat_body(layout, beat))
    reach = (300 + min(700.0, beat.end - beat.start) * 0.7) * force
    for layer, tall, tint, seen, blur in ((BACK + 6, 15.0, palette.flare(0.6), 0.75, 6.0), (BACK + 7, 3.4, WHITE, 0.95, 1.4)):
        beam = polygon(((-reach, 0), (0, -tall / 2), (reach, 0), (0, tall / 2)))
        s = stage.at(layer, a - 20, a + 420).pos(beat.center, layout.middle).set(c1=tint, a1=alpha(seen), bord=0.0, blur=blur, fscx=10.0)
        s.to(a - 20, a + 130, 0.5, fscx=100.0).to(a + 130, a + 420, fscx=130.0, fscy=20.0, alpha="&HFF&").draw(beam)
    for x, y, arm in ((beat.right - 6, layout.baseline - 0.62 * layout.size, 46.0), (beat.left + 4, layout.baseline - 4, 26.0)):
        s = stage.at(FRONT + 2, a + 10, a + 400).pos(x, y).set(c1=WHITE, c3=palette.tone(0.72), a3=alpha(0.8), bord=1.4, blur=1.6, fscx=10.0, fscy=10.0)
        s.to(a + 10, a + 110, 0.6, fscx=110.0, fscy=110.0, frz=20.0).to(a + 110, a + 400, fscx=5.0, fscy=5.0, frz=70.0).draw(glint(arm, arm, 2.4))


def _spikes(stage: Stage, layout: Layout, beat: Beat, palette: Palette, force: float, rng: random.Random) -> None:
    t = beat.start
    length = beat.end - beat.start
    power = min(1.0, length / 1400)
    stay = t + min(1500.0, max(380.0, length * 0.9))
    x, y = beat.center, layout.middle
    count = 13 + round(6 * power)
    light, dark, spine = Shape(()), Shape(()), Shape(())
    turn = rng.uniform(0, 360)
    for i in range(count):
        angle = turn + (i + rng.uniform(-0.3, 0.3)) * 360 / count
        far = (105 + 80 * power) * force * (rng.uniform(1.0, 1.45) if i % 2 else rng.uniform(0.6, 0.85)) * (1 + 0.35 * abs(polar(1, angle)[0]))
        half = far * rng.uniform(0.075, 0.12)
        waist = far * rng.uniform(0.55, 0.72)
        root, tip = (34 + 0.12 * far, 0.0), (far, 0.0)
        for side, target in ((-1, "light"), (1, "dark")):
            part = turned(polygon((root, (waist, side * half), tip, (waist * 0.95, half * 0.15))), angle)
            if target == "light":
                light += part
            else:
                dark += part
        spine += turned(polygon((root, (waist * 0.95, half * 0.15 - 0.8), tip, (waist * 0.95, half * 0.15 + 0.8))), angle)
    whole = light + dark
    layers: tuple[tuple[int, Shape, dict[str, float | str]], ...] = (
        (0, whole, {"c1": palette.flare(0.55), "a1": alpha(0.85), "bord": 0.0, "blur": 9.0}),
        (1, dark, {"c1": palette.flare(0.72, second=True), "a1": alpha(0.56), "bord": 0.0, "blur": 0.5}),
        (1, light, {"c1": palette.tone(0.9), "a1": alpha(0.56), "c3": WHITE, "bord": 0.9, "blur": 0.6}),
        (2, spine, {"c1": WHITE, "bord": 0.0, "blur": 0.7}),
        (3, disc(36 + 24 * power), {"c1": palette.flare(0.75), "a1": alpha(0.4), "bord": 0.0, "blur": 18.0}),
    )
    for layer, shape, look in layers:
        if layer in {0, 3}:
            stage.at(BACK + layer, t - 20, stay + 340).pos(x, y).set(**look).fade(150, 340).draw(shape)
            continue
        s = stage.at(BACK + layer, t - 30, stay + 340).pos(x, y).set(**look, fscx=5.0, fscy=5.0, frz=-10.0)
        s.to(t - 30, t + 130, 0.5, fscx=108.0, fscy=108.0, frz=2.0).to(t + 130, t + 260, fscx=100.0, fscy=100.0, frz=0.0)
        s.to(stay, stay + 340, 0.6, fscx=122.0, fscy=122.0, alpha="&HFF&").draw(shape)
    _chips(stage, (x, y), t, palette, rng, 14)
    _chips(stage, (x, y), stay, palette, rng, 22)
    _rays(stage, layout, beat, palette, rng)


def _chips(stage: Stage, at: Point, t: float, palette: Palette, rng: random.Random, count: int) -> None:
    for _ in range(count):
        dx, dy = polar(rng.uniform(150, 380), rng.uniform(0, 360))
        w = rng.uniform(8, 24)
        chip = polygon(((0, -w), (w * rng.uniform(0.4, 0.8), w * rng.uniform(-0.2, 0.5)), (-w * rng.uniform(0.2, 0.7), w * rng.uniform(0.4, 0.9))))
        c = center(chip)
        fly = rng.uniform(600, 1100)
        s = stage.at(BACK + 3, t, t + fly).move((at[0] + dx * 0.25, at[1] + dy * 0.25), (at[0] + dx, at[1] + dy * 0.8 + 50))
        s.set(c1=palette.flare(rng.uniform(0.7, 0.95), second=rng.random() < 0.45), a1=alpha(0.8), c3=WHITE, bord=0.9, blur=0.6)
        s.to(t, t + fly, 0.7, frx=rng.uniform(-500, 500), fry=rng.uniform(-500, 500), frz=rng.uniform(-200, 200)).to(t + fly * 0.5, t + fly, alpha="&HFF&")
        s.draw(chip.moved(-c[0], -c[1]))


def _rays(stage: Stage, layout: Layout, beat: Beat, palette: Palette, rng: random.Random) -> None:
    t = beat.start
    life = min(1700.0, 700 + (beat.end - beat.start) * 0.7)
    x, y = beat.center, layout.middle
    count = 26
    rays: list[Shape] = [Shape(()), Shape(())]
    turn = rng.uniform(0, 360)
    for i in range(count):
        rays[i % 2] += needle(turn + (i + rng.uniform(-0.4, 0.4)) * 360 / count, 80, rng.uniform(180, 380), rng.uniform(9, 26))
    for i, shape in enumerate(rays):
        tint = palette.flare(0.7, second=i == 1)
        s = stage.at(BACK + 1, t, t + life).pos(x, y).set(c1=tint, a1=alpha(0.5), bord=0.0, blur=5.0)
        s.fade(120 + 140 * i, life * 0.6).draw(shape)
    for radius, line, wait in ((150.0, 5.0, 0.0), (215.0, 2.5, 90.0)):
        s = stage.at(BACK + 2, t + wait, t + wait + 620).pos(x, y).set(c1=palette.tone(0.9), bord=0.0, blur=1.2, fscx=20.0, fscy=20.0)
        s.to(t + wait, t + wait + 620, 0.45, fscx=120.0, fscy=120.0).to(t + wait + 160, t + wait + 620, alpha="&HFF&").draw(ring(radius, line))
