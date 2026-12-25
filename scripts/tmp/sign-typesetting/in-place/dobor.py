"""Eight signs, three frames each: the picture, today's typeface in place, the matched typeface in place: dobor.py <label> <choice.json> <out.png>"""
from typing import Final
import copy
import json
import pickle
import sys

import baza
import numpy as np
import przebieg
import wmiejscu
import wnetrze
from PIL import Image, ImageDraw, ImageFont
from polka import SHELF

WIDE, HIGH, HEAD, LINE = 840, 472, 54, 46
FREE: Final = {name: free for names, free in SHELF.values() for name in names}
"""Free typeface that stands for each face of the shelf."""


def as_today(plan):
    """The same place, colors, line and softness with the typeface of the owner's dialogue."""
    new = copy.copy(plan)
    blocked = plan.blocked.repeat(3, 0).repeat(3, 1)
    new.place = wnetrze.place_text(plan.ground, kind=wnetrze.TODAY, blocked=blocked, **plan.again)
    if new.place is None:
        raise SystemExit("today's typeface does not fit")
    return new


def window(plan, zoom):
    """A 16:9 part of the frame around the sign."""
    mask = wmiejscu.Place_.full(plan)
    ys, xs = np.nonzero(mask)
    cx, cy = (xs.min() + xs.max()) / 2, (ys.min() + ys.max()) / 2
    w = min(1920, max(620, (xs.max() - xs.min()) * zoom, (ys.max() - ys.min()) * zoom * 16 / 9))
    h = w * 9 / 16
    x, y = float(np.clip(cx - w / 2, 0, 1920 - w)), float(np.clip(cy - h / 2, 0, 1080 - h))
    return round(x), round(y), round(x + w), round(y + h)


def main(label, choice, out):
    picks = json.loads((baza.HERE / choice).read_text(encoding="utf-8"))
    big, small = ImageFont.truetype(baza.LABEL, 27), ImageFont.truetype("C:/Windows/Fonts/segoeui.ttf", 24)
    page = Image.new("RGB", (3 * WIDE + 4 * 12, HEAD + len(picks) * (HIGH + LINE + 12)), (18, 18, 22))
    pen = ImageDraw.Draw(page)
    for n, title in enumerate(("oryginał bez polskiego", "w miejscu, dzisiejszy krój (Officina)", "w miejscu, dobrany krój")):
        pen.text((12 + n * (WIDE + 12) + 4, 9), title, font=big, fill=(255, 214, 102))
    for n, v in enumerate(picks):
        rows = pickle.loads(przebieg.store(label, v["film"]).read_bytes())
        r = next(r for r in rows if r["row"] == v["row"])
        box = window(r["plan"], v.get("zoom", 1.9))
        frames = [baza.frame(v["film"], r["t"])]
        for change in (as_today, None):
            s = wmiejscu.written(v["film"], rows, only={r["row"]}, change=change)
            s.subs.events = [e for e in s.subs.events if e.layer >= 150]
            frames.append(baza.frame(v["film"], r["t"], s.subs))
        y = HEAD + n * (HIGH + LINE + 12)
        for k, f in enumerate(frames):
            page.paste(f.crop(box).resize((WIDE, HIGH), Image.LANCZOS), (12 + k * (WIDE + 12), y))
        face = r["plan"].place.face
        kind = r["kind"] or "rodzaj niepewny: krój zwykły, grubość z pomiaru"
        pen.text((16, y + HIGH + 6), f"{n + 1}. {baza.films()[v['film']]['series']}: „{' '.join(r['plan'].place.lines)}”  |  {kind}  |  {v.get('nazwa', face)}, do produktu: {FREE[face]}", font=small, fill=(230, 230, 230))
    page.save(baza.HERE.parent / "raport" / out, optimize=True)


if __name__ == "__main__":
    main(*sys.argv[1:4])
