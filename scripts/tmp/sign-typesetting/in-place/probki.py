"""Crops of Japanese texts of the working part for the truth about the kind of lettering: probki.py <count> -> pismo-probki.json, probki-N.jpg"""
import json
import random
import sys
from concurrent.futures import ThreadPoolExecutor

import baza
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from silnik import Place


def crop(name, key, points, high=120, wide=620):
    """The line turned level, cut with a margin and scaled to one height; a vertical line lies on its side of the page as it is."""
    p = Place(points)
    image = baza.frame(name, float(key))
    tall = p.h > 1.3 * p.w
    m = 0.25 * min(p.w, p.h)
    a, b, c, d = (np.array(q) for q in p.grown(m, m))
    w, h = int(p.w + 2 * m), int(p.h + 2 * m)
    flat = image.transform((w, h), Image.Transform.QUAD, (*a, *d, *c, *b), Image.Resampling.BICUBIC)
    if tall:
        part = min(1.0, 3.6 * w / h)
        flat = flat.crop((0, 0, w, int(h * part)))
        scale = 260 / flat.height
    else:
        scale = min(high / flat.height, 3.0)
    flat = flat.resize((max(8, int(flat.width * scale)), max(8, int(flat.height * scale))), Image.Resampling.LANCZOS)
    return flat.crop((0, 0, min(wide, flat.width), flat.height))


if __name__ == "__main__":
    count, tail = int(sys.argv[1]), sys.argv[2] if len(sys.argv) > 2 else ""
    used = {r["text"] for r in json.loads((baza.HERE / "pismo-probki.json").read_text(encoding="utf-8"))} if tail else set()
    series = json.loads((baza.HERE / "podzial.json").read_text(encoding="utf-8"))["robocza"]
    pick, rows, seen, films = random.Random(71 + len(tail)), [], used, {}
    all_ = [r for r in json.loads((baza.HERE / "etap1.json").read_text(encoding="utf-8")) if r["series"] in series and r["lines"] and r["size"] >= 34]
    pick.shuffle(all_)
    for r in all_:
        read = json.loads((baza.HERE / "odczyt" / f"{r['film']}.json").read_text(encoding="utf-8"))["read"][r["at"]]
        n = max(r["lines"], key=lambda k: len(read[k]["text"]))
        text = read[n]["text"]
        if len(text) < 2 or text in seen or films.get(r["film"], 0) >= 3 or sum(x["series"] == r["series"] for x in rows) >= (count // 4 if tail else count // 6):
            continue
        seen.add(text)
        films[r["film"]] = films.get(r["film"], 0) + 1
        rows.append(dict(film=r["film"], row=next(k for k, x in enumerate(json.loads((baza.HERE / "pary" / f"{r['film']}.json").read_text(encoding="utf-8"))["rows"]) if x["events"] == r["events"]), at=r["at"], line=n, text=text, points=read[n]["points"], hand=read[n]["hand"], series=r["series"], pl=r["pl"], mean=r["mean"]))
        if len(rows) == count:
            break
    (baza.HERE / f"pismo-probki{tail}.json").write_text(json.dumps(rows, ensure_ascii=False, indent=0), encoding="utf-8")
    with ThreadPoolExecutor(3) as pool:
        crops = list(pool.map(lambda r: crop(r["film"], r["at"], r["points"]), rows))
    font = ImageFont.truetype(baza.LABEL, 22)
    for page in range(0, len(rows), 40):
        part = crops[page:page + 40]
        columns, cell = 4, 640
        lines, y = [part[k:k + columns] for k in range(0, len(part), columns)], 0
        out = Image.new("RGB", (columns * cell, sum(max(c.height for c in line) + 34 for line in lines)), (60, 60, 66))
        pen = ImageDraw.Draw(out)
        for k, line in enumerate(lines):
            for j, c in enumerate(line):
                pen.text((j * cell + 4, y), f"{page + k * columns + j}", font=font, fill=(255, 220, 120))
                out.paste(c, (j * cell + 4, y + 28))
            y += max(c.height for c in line) + 34
        out.save(baza.HERE / f"probki{tail}-{page // 40 + 1}.jpg", quality=90)
    print(len(rows), {s: sum(r["series"] == s for r in rows) for s in series})
