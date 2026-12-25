"""English texts of the screen with their Polish ones: the picture, today, new: angielskie.py <label> <choice.json> <out.png> (run with PARY=pary-l)

A row with "wymus" shows what the program refuses to write, made with the size rule lifted, and says so.
"""
import json
import sys

import baza
import drabina
import przebieg
import wmiejscu
import wnetrze
from PIL import Image, ImageDraw, ImageFont

WIDE, HIGH, HEAD, LINE = 840, 472, 54, 46


def forced(name, row):
    """The new frame of a refused text, with every text of the film but this one left as today."""
    whole, most = drabina.scenes_of, wnetrze.MOST
    data = json.loads(baza.pairs(name).read_text(encoding="utf-8"))["rows"][row]

    def only(film):
        scenes = [s for s in whole(film) if s["key"] == data["at"]]
        for s in scenes:
            for g in s["signs"]:
                if g["row"] != row:
                    g.pop("answer", None)
        return scenes

    drabina.scenes_of, wnetrze.MOST = only, 1.01
    try:
        rows = wmiejscu.Place_(name).run()
    finally:
        drabina.scenes_of, wnetrze.MOST = whole, most
    print(name, row, [(r["rung"], r["why"], r.get("parts"), r.get("cap"), r.get("face"), r.get("lines")) for r in rows])
    return baza.frame(name, float(data["at"]), wmiejscu.written(name, rows).subs)


def main(label, choice, out):
    picks = json.loads((baza.HERE / choice).read_text(encoding="utf-8"))
    big, small = ImageFont.truetype(baza.LABEL, 27), ImageFont.truetype("C:/Windows/Fonts/segoeui.ttf", 24)
    page = Image.new("RGB", (3 * WIDE + 4 * 12, HEAD + len(picks) * (HIGH + LINE + 12)), (18, 18, 22))
    pen = ImageDraw.Draw(page)
    for n, title in enumerate(("oryginał", "dziś", "nowe")):
        pen.text((12 + n * (WIDE + 12) + 4, 9), title, font=big, fill=(255, 214, 102))
    for n, v in enumerate(picks):
        t = float(json.loads(baza.pairs(v["film"]).read_text(encoding="utf-8"))["rows"][v["row"]]["at"] or v["at"])
        today = baza.frame(v["film"], t, baza.today(v["film"]))
        made = wmiejscu.picture(label, v["film"], t)
        new = forced(v["film"], v["row"]) if v.get("wymus") else Image.open(made).convert("RGB") if made.exists() else today
        y = HEAD + n * (HIGH + LINE + 12)
        for k, f in enumerate((baza.frame(v["film"], t), today, new)):
            page.paste(f.resize((WIDE, HIGH), Image.LANCZOS), (12 + k * (WIDE + 12), y))
        pen.text((16, y + HIGH + 6), f"{n + 1}. {v['opis']}", font=small, fill=(255, 150, 120) if v.get("wymus") else (230, 230, 230))
    page.save(baza.HERE.parent / "raport" / out, optimize=True)


if __name__ == "__main__":
    main(*sys.argv[1:4])
