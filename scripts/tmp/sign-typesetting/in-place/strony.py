"""Pages for the owner: strony.py <raport folder>

Reads oceny.json: {"final": {"045:112": ["lepiej", "why"]}, "najlepsze": [["final", "045:112", "name"]]}.
"""
from typing import Final
import json
import sys
from pathlib import Path

import arkusz
import stol
from PIL import Image, ImageDraw, ImageFont

WIDE, GAP, BACK = 1640, 12, (17, 17, 20)
WHITE, YELLOW = (245, 245, 245), (255, 214, 102)
MARKS: Final = {"lepiej": (140, 225, 150), "bez różnicy": (200, 200, 205), "gorzej": (255, 120, 110)}
"""Color of each verdict."""
TITLE, BIG, SMALL = (ImageFont.truetype(stol.baza.LABEL, n) for n in (50, 36, 30))


def load(sample):
    name = sample.replace(":", "-")
    rows = json.loads((stol.HERE / f"wynik-{name}.json").read_text(encoding="utf-8"))["rows"]
    scenes = json.loads((stol.HERE / f"para-{name}-B.json").read_text(encoding="utf-8"))["scenes"]
    return rows, scenes


def cut(pen, text, font, wide):
    while pen.textlength(text, font=font) > wide:
        text = text[:-2].rstrip() + "…"
    return text


def page(title, entries, target):
    """One page: every entry has a name, the pictures of today and after, a mark and its reason."""
    cell = (WIDE - 3 * GAP) // 2
    high = [round(e["today"].height * cell / e["today"].width) for e in entries]
    sheet = Image.new("RGB", (WIDE, 90 + sum(h + 122 for h in high)), BACK)
    pen = ImageDraw.Draw(sheet)
    pen.text((GAP + 4, 16), title, font=TITLE, fill=WHITE)
    y = 90
    for e, h in zip(entries, high):
        pen.text((GAP + 4, y), cut(pen, e["name"], BIG, WIDE - 40), font=BIG, fill=YELLOW)
        pen.text((GAP + 4, y + 50), "DZIŚ", font=SMALL, fill=WHITE)
        label = "PO" + (f": {e['mark']}" + (f", {e['why']}" if e["why"] else "") if e["mark"] else "")
        pen.text((GAP * 2 + cell + 4, y + 50), cut(pen, label, SMALL, cell - 8), font=SMALL, fill=MARKS.get(e["mark"], MARKS["lepiej"]))
        for x, p in ((GAP, e["today"]), (GAP * 2 + cell, e["after"])):
            sheet.paste(p.resize((cell, h), Image.LANCZOS), (x, y + 94))
        y += h + 122
    sheet.save(target)
    print(target, sheet.size, len(entries))


def entry(sample, code, name=None, marks=None):
    rows, scenes = load(sample)
    r = next(r for r in rows if not r["why"] and any(f"{r['film']}:{i}" == code for i in [r["event"], *r["chosen"], *scenes[r["scene"]]["signs"][r["sign"]]["events"]]))
    today, after = arkusz.pair(sample, r, scenes)
    mark, why = (marks or {}).get(code, [None, ""])
    return dict(name=name or r["pl"], today=today, after=after, mark=mark, why=why)


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    told = json.loads((stol.HERE / "oceny.json").read_text(encoding="utf-8"))
    codes = list(told["final"])
    pages = -(-len(codes) // 8)
    for n in range(pages):
        page(f"Wszystkie przyjęte ze 149, strona {n + 1} z {pages}", [entry("final", c, marks=told["final"]) for c in codes[n * 8:n * 8 + 8]], folder / f"67-parowanie-wszystkie-{n + 1}.png")
    page("Program sam postawił polski napis w miejscu japońskiego", [entry(*row) for row in told["najlepsze"]], folder / "67-parowanie-najlepsze.png")
