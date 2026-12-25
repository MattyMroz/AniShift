"""The page for the owner: kolaz.py <label> <choice.json> <out.png>

choice.json: {"title": "...", "rows": [["film", row, "name", "lepiej", "why"]]}
"""
from typing import Final
import json
import sys

import baza
import przebieg
from PIL import Image, ImageDraw, ImageFont

CELL, GAP, BACK = 940, 14, (17, 17, 20)
WHITE, YELLOW = (245, 245, 245), (255, 214, 102)
MARKS: Final = {"lepiej": (140, 225, 150), "bez różnicy": (200, 200, 205), "gorzej": (255, 120, 110)}
"""Color of each verdict."""
TITLE, BIG, SMALL = (ImageFont.truetype(baza.LABEL, n) for n in (46, 34, 28))

if __name__ == "__main__":
    label, choice, target = sys.argv[1:]
    told = json.loads(baza.Path(choice).read_text(encoding="utf-8"))
    rows = {(r["film"], r["row"]): r for r in json.loads((baza.HERE / f"wynik-{label}.json").read_text(encoding="utf-8"))["rows"]}
    high = CELL * 9 // 16
    page = Image.new("RGB", (2 * CELL + 3 * GAP, 76 + len(told["rows"]) * (high + 92)), BACK)
    pen = ImageDraw.Draw(page)
    pen.text((GAP, 10), told["title"], font=TITLE, fill=WHITE)
    y = 76
    for film, row, name, mark, why in told["rows"]:
        r = rows[film, row]
        pen.text((GAP, y), name, font=BIG, fill=YELLOW)
        pen.text((GAP, y + 46), "DZIŚ", font=SMALL, fill=WHITE)
        pen.text((GAP * 2 + CELL, y + 46), f"NOWE: {mark}" + (f", {why}" if why else ""), font=SMALL, fill=MARKS[mark])
        for x, p in ((GAP, baza.frame(film, r["t"], baza.today(film))), (GAP * 2 + CELL, Image.open(przebieg.picture(label, film, r["t"])).convert("RGB"))):
            page.paste(p.resize((CELL, high), Image.LANCZOS), (x, y + 82))
        y += high + 92
    page.save(target, optimize=True)
    print(target, page.size)
