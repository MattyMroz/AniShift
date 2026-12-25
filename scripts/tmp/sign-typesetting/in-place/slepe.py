"""Pairs for a blind judge: slepe.py <label> -> slepe/pary/NNN.png (the picture above, versions A and B below) and slepe/klucz.json

All changed texts, or 60 of them drawn with a fixed seed when there are more; texts paired with English lines are added and marked in the key only.
Nothing of the key is in the names or on the pictures.
"""
import json
import pickle
import random
import sys

import baza
import przebieg
import wmiejscu
from PIL import Image, ImageDraw, ImageFont

WIDE, HIGH, TOP, GAP = 1280, 720, 60, 12
MOST, SEED = 60, 20261225


def moment(r, row):
    """A moment at which the original and both versions are fully there: the one that was judged, moved out of a fade."""
    fade = r["plan"].fade
    low, high = max(r["span"][0] + fade[0] / 1000, row["start"] / 1000) + 0.05, min(r["span"][1] - fade[1] / 1000, row["end"] / 1000) - 0.05
    return min(max(r["t"], low), high) if low < high else r["t"]


def page(text, original, left, right):
    out = Image.new("RGB", (2 * WIDE + GAP, 2 * (HIGH + TOP)), (17, 17, 20))
    pen, big = ImageDraw.Draw(out), ImageFont.truetype(baza.LABEL, 36)
    line = "Oryginał. Szyld: " + " ".join(text.split())
    while pen.textlength(line, font=big) > 2 * WIDE - 40:
        line = line[:-2] + "…"
    pen.text((14, 8), line, font=big, fill=(255, 214, 102))
    out.paste(original.resize((WIDE, HIGH), Image.LANCZOS), ((2 * WIDE + GAP - WIDE) // 2, TOP))
    for n, (name, p) in enumerate((("A", left), ("B", right))):
        x = n * (WIDE + GAP)
        pen.text((x + 14, HIGH + TOP + 8), name, font=big, fill=(245, 245, 245))
        out.paste(p.resize((WIDE, HIGH), Image.LANCZOS), (x, HIGH + 2 * TOP))
    return out


if __name__ == "__main__":
    label = sys.argv[1]
    folder = baza.HERE / "slepe" / "pary"
    folder.mkdir(parents=True, exist_ok=True)
    rows, found = [], {}
    for name in sorted({r["film"] for r in json.loads((baza.HERE / f"wynik-{label}.json").read_text(encoding="utf-8"))["rows"]}):
        found[name] = pickle.loads(przebieg.store(label, name).read_bytes())
        rows += [r for r in found[name] if r["rung"] < 4]
    pick = random.Random(SEED)
    japanese, english = [r for r in rows if not r.get("latin")], [r for r in rows if r.get("latin")]
    chosen = (pick.sample(japanese, MOST) if len(japanese) > MOST else japanese) + english
    pick.shuffle(chosen)
    key = {}
    for n, r in enumerate(chosen, 1):
        row = json.loads(baza.pairs(r["film"]).read_text(encoding="utf-8"))["rows"][r["row"]]
        t = moment(r, row)
        today, new = baza.frame(r["film"], t, baza.today(r["film"])), baza.frame(r["film"], t, wmiejscu.written(r["film"], found[r["film"]]).subs)
        first = pick.random() < 0.5
        page(r["pl"], baza.frame(r["film"], t), new if first else today, today if first else new).save(folder / f"{n:03d}.png", optimize=True)
        key[f"{n:03d}.png"] = dict(nowe="A" if first else "B", film=r["film"], row=r["row"], series=baza.films()[r["film"]]["series"], t=round(t, 3), pl=r["pl"], angielski=bool(r.get("latin")))
    (baza.HERE / "slepe" / "klucz.json").write_text(json.dumps(key, ensure_ascii=False, indent=1), encoding="utf-8")
    print("changed", len(rows), "with English", len(english), "pairs", len(key))
