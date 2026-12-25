"""Drawings used by the effects, each around its own origin."""

from __future__ import annotations

from typing import Final
import math
import random
from collections.abc import Sequence

from .ass import Point, Shape, polygon
from .font import Contour

# ── Constants ─────────────────────────────────────────────────────────────────

_ARC: Final[float] = 0.5523
"""Handle length that turns 4 curves into a circle."""

# ── Basics ────────────────────────────────────────────────────────────────────


def polar(radius: float, degrees: float) -> Point:
    """Return a point on a circle, 0 to the right, clockwise on the picture."""
    a = math.radians(degrees)
    return radius * math.cos(a), radius * math.sin(a)


def disc(radius: float, *, reverse: bool = False) -> Shape:
    """Draw a filled circle; a reversed one cuts a hole."""
    r, k = radius, radius * _ARC
    side = -1 if reverse else 1
    points: tuple[tuple[Point, ...], ...] = (
        ((k, -r), (r, -k), (r, 0)),
        ((r, k), (k, r), (0, r)),
        ((-k, r), (-r, k), (-r, 0)),
        ((-r, -k), (-k, -r), (0, -r)),
    )
    curves = tuple(("b", tuple((side * x, y) for x, y in p)) for p in points)
    return Shape((("m", ((0.0, -r),)), *curves))


def ring(radius: float, thickness: float) -> Shape:
    """Draw a circle line."""
    return disc(radius) + disc(radius - thickness, reverse=True)


def star(points: int, outer: float, inner: float, turn: float = -90.0) -> Shape:
    """Draw a star with sharp points."""
    step = 180 / points
    return polygon(polar(inner if i % 2 else outer, turn + i * step) for i in range(2 * points))


def glint(length: float, breadth: float, waist: float) -> Shape:
    """Draw a 4-armed light reflection with hollow sides."""
    w = waist
    return Shape(
        (
            ("m", ((0, -breadth),)),
            ("b", ((w * 0.5, -w), (w, -w * 0.5), (length, 0))),
            ("b", ((w, w * 0.5), (w * 0.5, w), (0, breadth))),
            ("b", ((-w * 0.5, w), (-w, w * 0.5), (-length, 0))),
            ("b", ((-w, -w * 0.5), (-w * 0.5, -w), (0, -breadth))),
        )
    )


def needle(degrees: float, near: float, far: float, width: float) -> Shape:
    """Draw a ray that is widest close to its far end."""
    a = math.radians(degrees)
    c, s = math.cos(a), math.sin(a)
    belly = near + (far - near) * 0.8
    pts = ((near, 0.0), (belly, -width / 2), (far, 0.0), (belly, width / 2))
    return polygon((x * c - y * s, x * s + y * c) for x, y in pts)


# ── Fire ──────────────────────────────────────────────────────────────────────


def sparkler(rng: random.Random, rays: int, reach: float, width: float) -> Shape:
    """Draw the needles a sparkler throws in one moment."""
    out = Shape(())
    turn = rng.uniform(0, 360)
    for i in range(rays):
        far = reach * rng.uniform(0.35, 1.0) ** 0.8
        near = far * rng.uniform(0.15, 0.55)
        angle = turn + (i + rng.uniform(-0.4, 0.4)) * 360 / rays
        out += needle(angle, near, far, width * rng.uniform(0.6, 1.2))
        if rng.random() < 0.35:
            tip = polar(far, angle)
            for k in range(3):
                out += needle(angle + 40 * (k - 1) + rng.uniform(-15, 15), 1, reach * 0.16, width * 0.7).moved(*tip)
    return out


def _trail(angle: float, near: float, far: float, sag: float, width: float) -> Shape:
    upper: list[Point] = []
    lower: list[Point] = []
    nx, ny = polar(1.0, angle + 90)
    for i, half in enumerate((0.0, 0.3, 0.6, 1.0, 0.0)):
        p = i / 4
        x, y = polar(near + (far - near) * p, angle)
        y += sag * p * p
        upper.append((x + nx * half * width / 2, y + ny * half * width / 2))
        lower.append((x - nx * half * width / 2, y - ny * half * width / 2))
    return polygon([*upper, *reversed(lower[1:-1])])


def shell(rng: random.Random, reach: float, kind: str) -> tuple[Shape, Shape, Shape]:
    """Draw a firework of a kind: long trails, their hot ends and the lights in front of them."""
    trails, ends, lights = Shape(()), Shape(()), Shape(())
    turn = rng.uniform(0, 360)
    rays = round((22 if kind == "ring" else 18) + reach / 10)
    sag = reach * {"peony": 0.1, "willow": 0.42, "ring": 0.04}[kind]
    width = 1.6 + reach * 0.011
    for i in range(rays):
        angle = turn + (i + rng.uniform(-0.3, 0.3)) * 360 / rays
        far = reach * (rng.uniform(0.94, 1.0) if kind == "ring" else rng.uniform(0.55, 1.0) ** 0.6)
        near = far * (0.62 if kind == "ring" else rng.uniform(0.12, 0.3))
        trails += _trail(angle, near, far, sag, width + 4.4)
        ends += _trail(angle, near + (far - near) * 0.5, far, sag * 0.75, width * 0.62).moved(0, sag * 0.25)
        x, y = polar(far * 1.02, angle)
        lights += star(4, width * rng.uniform(1.2, 2.2), width * 0.4).moved(x, y + sag)
    return trails, ends, lights


def flame(width: float, height: float, lean: float) -> Shape:
    """Draw one tongue of fire standing on its origin."""
    w, h = width / 2, height
    return Shape(
        (
            ("m", ((0, 0),)),
            ("b", ((-w * 1.1, 0), (-w * 1.2, -h * 0.34), (-w * 0.45, -h * 0.58))),
            ("b", ((-w * 0.1, -h * 0.72), (lean * 0.4, -h * 0.85), (lean, -h))),
            ("b", ((lean * 0.6 + w * 0.35, -h * 0.78), (w * 0.75, -h * 0.62), (w * 0.95, -h * 0.36))),
            ("b", ((w * 1.15, -h * 0.12), (w * 0.7, 0), (0, 0))),
        )
    )


# ── Flowers ───────────────────────────────────────────────────────────────────


def petal(length: float, breadth: float, notch: float = 0.12) -> Shape:
    """Draw a cherry petal standing on its origin."""
    b, h = breadth / 2, length
    return Shape(
        (
            ("m", ((0, 0),)),
            ("b", ((-b * 0.5, -h * 0.12), (-b * 1.25, -h * 0.55), (-b * 0.75, -h * 0.88))),
            ("b", ((-b * 0.5, -h * 1.04), (-b * 0.2, -h * 1.0), (0, -h * (1 - notch)))),
            ("b", ((b * 0.2, -h * 1.0), (b * 0.5, -h * 1.04), (b * 0.75, -h * 0.88))),
            ("b", ((b * 1.25, -h * 0.55), (b * 0.5, -h * 0.12), (0, 0))),
        )
    )


def turned(shape: Shape, degrees: float) -> Shape:
    """Turn a drawing around its origin."""
    a = math.radians(degrees)
    c, s = math.cos(a), math.sin(a)
    return Shape(tuple((cmd, tuple((x * c - y * s, x * s + y * c) for x, y in p)) for cmd, p in shape.commands))


def blossom(radius: float, petals: int = 5, gap: float = 0.1) -> Shape:
    """Draw an open flower."""
    leaf = petal(radius * (1 - gap), 1.75 * radius * math.sin(math.pi / petals), 0.13).moved(0, -radius * gap)
    out = Shape(())
    for i in range(petals):
        out += turned(leaf, i * 360 / petals)
    return out


def stamens(radius: float, petals: int = 5) -> Shape:
    """Draw the heart of a flower."""
    out = disc(radius * 0.1)
    for i in range(petals * 2):
        angle = i * 180 / petals + 9
        far = radius * (0.46 if i % 2 else 0.34)
        out += needle(angle, 0, far, radius * 0.03) + disc(radius * 0.045).moved(*polar(far, angle))
    return out


# ── Magic ─────────────────────────────────────────────────────────────────────


def _stroke(a: Point, b: Point, thickness: float) -> Shape:
    n = math.hypot(b[0] - a[0], b[1] - a[1])
    if n == 0:
        return Shape(())
    nx, ny = -(b[1] - a[1]) / n * thickness / 2, (b[0] - a[0]) / n * thickness / 2
    return polygon(((a[0] + nx, a[1] + ny), (b[0] + nx, b[1] + ny), (b[0] - nx, b[1] - ny), (a[0] - nx, a[1] - ny)))


def magic_circle(rng: random.Random, radius: float) -> Shape:
    """Draw a circle of signs with a star inside and buds around it."""
    r = radius
    out = ring(r, r * 0.026) + ring(r * 0.93, r * 0.012) + ring(r * 0.74, r * 0.018) + ring(r * 0.3, r * 0.016)
    points = rng.choice((5, 6, 7, 8))
    step = 3 if points > 6 else 2
    bud = petal(r * 0.15, r * 0.1, 0.0).moved(0, -r * 1.02)
    for i in range(points):
        a, b = polar(r * 0.735, -90 + i * 360 / points), polar(r * 0.735, -90 + (i + step) * 360 / points)
        out += _stroke(a, b, r * 0.016) + disc(r * 0.035).moved(*a)
        for side in (-14, 0, 14):
            out += turned(bud, i * 360 / points + side)
    signs = 22
    for i in range(signs):
        angle = i * 360 / signs
        mark = Shape(())
        h = r * 0.055
        for _ in range(3):
            mark += _stroke((rng.choice((-h, 0.0, h)), rng.choice((-h, h))), (rng.choice((-h, 0.0, h)), rng.choice((-h, 0.0, h))), r * 0.016)
        out += turned(mark, angle + 90).moved(*polar(r * 0.835, angle))
    return out


def wave(x0: float, x1: float, height: float, thickness: float, length: float, phase: float, pieces: int) -> list[Shape]:
    """Draw a silk ribbon that swells and narrows along a sine, cut into equal pieces that start at their own origin."""
    inner = 4
    steps = pieces * inner
    upper: list[Point] = []
    lower: list[Point] = []
    for i in range(steps + 1):
        x = x0 + (x1 - x0) * i / steps
        a = 2 * math.pi * x / length + phase
        y = height * (math.sin(a) + 0.28 * math.sin(1.7 * a + 1.3))
        ends = min(1.0, i / 9, (steps - i) / 12)
        half = ends * thickness * (0.12 + 0.88 * abs(math.cos(a * 0.5 + 0.6)) ** 1.4) / 2
        upper.append((x, y - half))
        lower.append((x, y + half))
    out: list[Shape] = []
    for i in range(pieces):
        a, b = i * inner, (i + 1) * inner + 1
        out.append(polygon([*upper[a:b], *reversed(lower[a:b])]).moved(-upper[a][0], 0))
    return out


# ── Glass ─────────────────────────────────────────────────────────────────────


def cut(contours: Sequence[Contour], cell: Sequence[Point]) -> Shape:
    """Return the part of an outline inside a convex cell."""
    out = Shape(())
    for contour in contours:
        piece = list(contour)
        for (ax, ay), (bx, by) in zip(cell, [*cell[1:], cell[0]], strict=True):
            piece = _cut_edge(piece, ax, ay, bx - ax, by - ay)
        if len(piece) > 2:
            out += polygon(piece)
    return out


def _cut_edge(points: list[Point], ax: float, ay: float, dx: float, dy: float) -> list[Point]:
    out: list[Point] = []
    for (x0, y0), (x1, y1) in zip(points, [*points[1:], *points[:1]], strict=True):
        s0 = dx * (y0 - ay) - dy * (x0 - ax)
        s1 = dx * (y1 - ay) - dy * (x1 - ax)
        if s0 >= 0:
            out.append((x0, y0))
        if (s0 >= 0) != (s1 >= 0):
            t = s0 / (s0 - s1)
            out.append((x0 + t * (x1 - x0), y0 + t * (y1 - y0)))
    return out


def center(shape: Shape) -> Point:
    """Return the middle of a drawing."""
    xs = [x for _, p in shape.commands for x, _ in p]
    ys = [y for _, p in shape.commands for _, y in p]
    return (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2


def shards(contours: Sequence[Contour], pieces: int, rng: random.Random) -> list[tuple[Point, Shape]]:
    """Break an outline around one crack; every piece comes with its place."""
    xs = [p[0] for c in contours for p in c]
    ys = [p[1] for c in contours for p in c]
    if not xs:
        return []
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    hub = (x0 + (x1 - x0) * rng.uniform(0.35, 0.65), y0 + (y1 - y0) * rng.uniform(0.35, 0.65))
    far = 3 * max(x1 - x0, y1 - y0)
    turn = rng.uniform(0, 360)
    spokes = [turn + (i + rng.uniform(-0.28, 0.28)) * 360 / pieces for i in range(pieces)]
    out: list[tuple[Point, Shape]] = []
    for a, b in zip(spokes, [*spokes[1:], spokes[0] + 360], strict=True):
        p, q = polar(far, a), polar(far, b)
        part = cut(contours, (hub, (hub[0] + p[0], hub[1] + p[1]), (hub[0] + q[0], hub[1] + q[1])))
        if part.commands:
            c = center(part)
            out.append((c, part.moved(-c[0], -c[1])))
    return out
