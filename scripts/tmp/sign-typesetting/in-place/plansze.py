"""Title cards of every series set around the Japanese title: plansze.py <out.png> [film ...]. No paid model, no covering."""
from typing import Final
import collections
import copy
import json
import re
import sys

import baza
import numpy as np
import pismo
from PIL import Image, ImageDraw, ImageFont

CARD: Final = re.compile(r"第\s*.{1,5}\s*[話幕章回夜]")
"""Number of an episode or chapter in a Japanese title."""
ALONE: Final = re.compile(r"\W*第\s*.{1,5}\s*[話幕章回夜]\W*")
"""Text that holds only the number of an episode or chapter."""
JAPANESE: Final = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff]")
"""Kana and kanji, the mark of a Japanese text."""
SPLIT: Final = re.compile(r"^\W*((?:odcinek|rozdział)\s+\w+)\s*[:.–-]?\s+(.+)$", re.I | re.S)
"""Polish title split into its number and its name."""
FACES: Final = {True: ("Georgia", "C:/Windows/Fonts/georgia.ttf"), False: ("IBM Plex Sans", None)}
"""Family and file of the face with and without serifs."""
EDGE: Final = 60
"""Smallest distance of a text from the edge of the frame."""


def box(r):
    p = np.asarray(r["points"], float)
    return *p.min(0), *p.max(0)


def calm(text):
    """Capitals only become a normal sentence."""
    letters = [c for c in text if c.isalpha()]
    if sum(c.isupper() for c in letters) > 0.9 * len(letters):
        text = text[:1].upper() + text[1:].lower()
    return text


def cards():
    films = json.loads((baza.HERE / "filmy.json").read_text(encoding="utf-8"))
    out = collections.OrderedDict()
    for r in json.loads((baza.HERE / "napisy.json").read_text(encoding="utf-8")):
        words = SPLIT.match(re.sub(r"[\u200e\u200f]", "", r["pl"]).strip())
        if not words or r["film"] in out or r["where"] == "przy":
            continue
        read = json.loads((baza.HERE / "odczyt" / f"{r['film']}.json").read_text(encoding="utf-8"))["read"]
        seen = {float(t): v for t, v in read.items() if r["start"] / 1000 <= float(t) <= r["end"] / 1000 and any(CARD.search(x["text"]) for x in v)}
        if seen:
            out[r["film"]] = dict(r, series=films[r["film"]]["series"], number=calm(words[1]), title=calm(words[2]), seen=seen)
    return out


def looks(name, seen):
    """The moment with the strongest letters, their color and whether they have serifs."""
    best = None
    for t, lines in seen.items():
        lines = [x for x in lines if JAPANESE.search(x["text"]) and x["conf"] > 0.5]
        head = next(x for x in lines if CARD.search(x["text"]))
        high = box(head)[3] - box(head)[1]
        near = [x for x in lines if x is not head and abs((box(x)[1] + box(x)[3]) / 2 - (box(head)[1] + box(head)[3]) / 2) < 3.2 * max(high, box(x)[3] - box(x)[1]) and box(x)[1] > box(head)[1]]
        title = max(near, key=lambda x: box(x)[2] - box(x)[0], default=None) if ALONE.fullmatch(head["text"]) else None
        m = pismo.measure(baza.frame(name, t), (title or head)["points"], (title or head)["text"])
        gap = float(np.linalg.norm(np.subtract(m["ink"], m["rim"]))) if m else 0.0
        if best is None or gap > best[0]:
            best = gap, t, head, title, m
    return best[1:]


def lines_of(text, font, size, room, most=2):
    """The title in one line, or in two of a similar length when one does not fit."""
    wide = lambda s: font.getlength(s) * size / 100
    if wide(text) <= room:
        return [text], size
    words = text.split()
    cut = min(range(1, len(words)), key=lambda n: max(wide(" ".join(words[:n])), wide(" ".join(words[n:]))))
    parts = [" ".join(words[:cut]), " ".join(words[cut:])]
    return parts, min(size, size * room / max(map(wide, parts)))


def light(rgb):
    c = np.asarray(rgb, float) / 255
    c = np.where(c <= 0.03928, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    return float(c @ [0.2126, 0.7152, 0.0722])


def apart(a, b):
    x, y = sorted((light(a), light(b)))
    return (y + 0.05) / (x + 0.05)


def paint(image, area, ink, rim):
    """The color of the letters and of their outline on this part of the picture; no outline on a calm ground."""
    x0, y0, x1, y1 = (int(max(0, v)) for v in area)
    ground = np.asarray(image.crop((x0, y0, x1, y1)), float).reshape(-1, 3)
    middle, rough = np.median(ground, 0), float(ground.std(0).mean())
    if apart(ink, rim) < 3:
        ink = (255, 255, 255) if light(middle) < 0.3 else (20, 20, 20)
        rim = middle
    worst = np.percentile([apart(ink, p) for p in ground[:: max(1, len(ground) // 400)]], 15)
    if worst >= 4 and rough < 40:
        return ink, None
    return ink, rim if apart(ink, rim) >= 4 else (0, 0, 0) if light(ink) > 0.3 else (255, 255, 255)


def digits(number, text):
    """The number of the episode as a figure, read from the Japanese title."""
    found = re.search(r"第\s*([0-9０-９]+)", text)
    return f"{number.split()[0]} {int(found[1])}" if found else number


def hexed(rgb):
    r, g, b = (int(round(v)) for v in rgb)
    return f"&H{b:02X}{g:02X}{r:02X}&"


def build(name, r):
    t, head, title, m = looks(name, r["seen"])
    ink, rim = (m["ink"], m["rim"]) if m else ((128, 128, 128), (128, 128, 128))
    also = pismo.measure(baza.frame(name, t), head["points"], head["text"])
    known = [v["rel"]["contrast"] for v in (m, also) if v]
    serif = not known or max(known) > 1.2
    r = dict(r, number=digits(r["number"], head["text"]))
    face, file = FACES[serif]
    if file is None:
        file = next(v["file"] for v in json.loads((baza.HERE / "kroje.json").read_text(encoding="utf-8")) if v["full"] == face)
    font = ImageFont.truetype(file, 100)
    a = box(head)
    b = box(title) if title else a
    tall = b[3] - b[1]
    size = float(np.clip(0.62 * tall, 42, 78))
    small = float(np.clip(0.84 * (a[3] - a[1]), 36, 58)) if title else size
    left = title is not None and abs(a[0] - b[0]) < 0.7 * tall and abs((a[0] + a[2]) - (b[0] + b[2])) / 2 > 0.6 * tall
    axis = b[0] if left else (b[0] + b[2]) / 2
    room = 1920 - EDGE - axis if left else 1920 - 2 * EDGE
    words = r["title"] if title else f"{r['number']}: {r['title']}"
    parts, size = lines_of(words, font, size, room)
    widest = max(font.getlength(p) for p in parts) * size / 100
    if not left:
        axis = float(np.clip(axis, EDGE + widest / 2, 1920 - EDGE - widest / 2))
    step = 1.12 * size
    side = 1 if left else 2
    low = b[3] + 8 + step * len(parts) > 1080 - 150
    put = []
    if low:
        y = a[1] - 10
        for p in reversed(parts):
            put.append((p, y, size, 0, side))
            y -= step
        if title:
            put.append((r["number"], y, small, 1, side))
    else:
        if title:
            put.append((r["number"], a[1] - 10, small, 1, side))
        put += [(p, b[3] + 8 + n * step, size, 0, side + 6) for n, p in enumerate(parts)]
    subs = copy.copy(baza.today(name))
    like = next(e for e in subs.events if e.type == "Dialogue")
    subs.info, subs.events = dict(subs.info, PlayResX="1920", PlayResY="1080"), []
    image, outlined = baza.frame(name, t), []
    for text, y, fs, bold, anchor in put:
        e = copy.copy(like)
        wide = font.getlength(text) * fs / 100
        x0 = axis if left else axis - wide / 2
        fill, edge = paint(image, (x0, y - fs if anchor < 4 else y, x0 + wide, y if anchor < 4 else y + fs), ink, rim)
        outlined.append(edge is not None)
        border = f"\\bord{0.055 * fs:.1f}\\blur0.6\\3a&H00&\\3c{hexed(edge)}" if edge is not None else "\\bord0\\blur0"

        e.start, e.end = r["start"], r["end"]
        e.text = f"{{\\an{anchor}\\pos({axis:.0f},{y:.0f})\\fn{face}\\fs{fs:.0f}\\b{bold}\\i0\\fscx100\\fscy100\\fsp0\\shad0\\1a&H00&\\1c{hexed(fill)}{border}\\fad(200,200)}}{text}"
        subs.events.append(e)
    return t, subs, dict(serif=serif, ink=ink, left=left, low=low, size=round(size), parts=len(parts), outlined=outlined)


def main(out, *wanted):
    found = cards()
    if not wanted:
        per = collections.defaultdict(list)
        for name, r in found.items():
            per[r["series"]].append(name)
        wanted = [v[len(v) // 2] for v in per.values()]
        print({k: len(v) for k, v in per.items()}, sum(map(len, per.values())))
    W, H, HEAD, GAP = 960, 540, 48, 40
    page = Image.new("RGB", (2 * W + 30, HEAD + len(wanted) * (H + GAP)), (18, 18, 22))
    pen, big, note = ImageDraw.Draw(page), ImageFont.truetype(baza.LABEL, 30), ImageFont.truetype(baza.LABEL, 22)
    pen.text((12, 6), "dziś", font=big, fill=(255, 214, 102))
    pen.text((W + 22, 6), "nowy układ, program sam", font=big, fill=(255, 214, 102))
    for n, name in enumerate(wanted):
        r = found[name]
        t, new, facts = build(name, r)
        today = copy.copy(baza.today(name))
        events = baza.spoken_free(today)
        today.events = [events[i] for i in r["events"]]
        y = HEAD + n * (H + GAP)
        for k, s in enumerate((today, new)):
            page.paste(baza.frame(name, t, s).resize((W, H), Image.LANCZOS), (10 + k * (W + 10), y))
        pen.text((14, y + H + 4), f"{n + 1}. {r['series']}", font=note, fill=(230, 230, 230))
        print(n + 1, name, r["series"], round(t, 2), facts, r["number"], "|", r["title"][:70])
    page.save(baza.HERE.parent / "raport" / out, optimize=True)


if __name__ == "__main__":
    main(*sys.argv[1:])
