"""Title cards set around the Japanese title, like Shisha does: tytuly.py <out.png>. The boxes come from OneOCR, the words from the owner's files."""
from typing import Final
import copy
import json
import re
import sys

import baza
from PIL import Image, ImageDraw, ImageFont
from shisha_obok import FILMS, theirs

FACE: Final = "Georgia"
"""Face of the titles."""
WIDE, HIGH, HEAD, LINE = 850, 478, 48, 14


def box(lines):
    points = [p for r in lines for p in r["points"]]
    return min(p[0] for p in points), min(p[1] for p in points), max(p[0] for p in points), max(p[1] for p in points)


def around(name, subs, event):
    """The number above the Japanese number, the title under the Japanese title, on its axis."""
    read = json.loads((baza.HERE / "odczyt" / f"{name}.json").read_text(encoding="utf-8"))["read"]
    seen = [v for t, v in read.items() if event.start / 1000 <= float(t) <= event.end / 1000]
    lines = [r for r in seen[-1] if re.search(r"[\u3040-\u30ff\u4e00-\u9fff]", r["text"])]
    number = box([r for r in lines if re.match(r"第.*[幕話]", r["text"])])
    title = box([r for r in lines if not re.match(r"第.*[幕話]", r["text"])])
    first, second = (re.sub(r"\{[^}]*\}", "", part).strip().rstrip(":") for part in event.text.split("\\N", 1))
    high, low = number[3] - number[1], title[3] - title[1]
    axis = (title[0] + title[2]) / 2
    size = 0.62 * low
    face = ImageFont.truetype("C:/Windows/Fonts/georgia.ttf", 100)
    room = 2 * min(axis, 1920 - axis) - 60
    size = min(size, 100 * room / face.getlength(second))
    out = copy.copy(subs)
    out.info = dict(subs.info, PlayResX="1920", PlayResY="1080")
    out.events = []
    fade = "\\fad(250,250)"
    for text, spot, anchor, fs, bold in ((first, number[1] - 10, 2, 0.86 * high, 1), (second, title[3] + 8, 8, size, 0)):
        new = copy.copy(event)
        new.text = f"{{\\an{anchor}\\pos({axis:.0f},{spot:.0f})\\fn{FACE}\\fs{fs:.0f}\\b{bold}\\bord0\\shad0\\blur0\\1c&HFFFFFF&\\1a&H00&{fade}}}{text}"
        out.events.append(new)
    return out


def main(out):
    big = ImageFont.truetype(baza.LABEL, 27)
    page = Image.new("RGB", (3 * WIDE + 4 * 10, HEAD + len(FILMS) * (HIGH + LINE)), (18, 18, 22))
    pen = ImageDraw.Draw(page)
    for n, title in enumerate(("dziś u nas", "nowy układ, automat", "Shisha (czcionka zastępcza)")):
        pen.text((14 + n * (WIDE + 10), 8), title, font=big, fill=(255, 214, 102))
    for n, (episode, name) in enumerate(FILMS.items()):
        subs = baza.today(name)
        event = next(e for e in subs.events if e.type == "Dialogue" and e.style.startswith("Episode_Title") and "Odcinek" in e.text)
        only = copy.copy(subs)
        only.events = [event]
        t = event.start / 1000 + 0.62 * (event.end - event.start) / 1000
        made = around(name, subs, event)
        for k, s in enumerate((only, made, theirs(episode))):
            page.paste(baza.frame(name, t, s).resize((WIDE, HIGH), Image.LANCZOS), (10 + k * (WIDE + 10), HEAD + n * (HIGH + LINE)))
        print(episode, round(t, 2), [e.text[:150] for e in made.events])
    page.save(baza.HERE.parent / "raport" / out, optimize=True)


if __name__ == "__main__":
    main(sys.argv[1])
