"""The ground found under chosen Japanese texts, also the refused ones: dno.py <out.jpg> <film:row> ...   red: edge of the surface, blue: obstacles, green: letters to cover"""
import json
import sys

import baza
import numpy as np
import wnetrze
from PIL import Image, ImageDraw, ImageFont
from scipy import ndimage
from silnik import Place

font, tiles = ImageFont.truetype(baza.LABEL, 17), []
for pick in sys.argv[2:]:
    name, row = pick.split(":")
    r = json.loads(baza.pairs(name).read_text(encoding="utf-8"))["rows"][int(row)]
    lines = json.loads((baza.HERE / "odczyt" / f"{name}.json").read_text(encoding="utf-8"))["read"][r["at"]]
    image = np.asarray(baza.frame(name, float(r["at"])))
    quads = [np.array(lines[k]["points"], float) for k in r["lines"]]
    size = float(np.median([min(Place(q).w, Place(q).h) for q in quads]))
    foreign = np.zeros((1080, 1920), bool)
    for k, line in enumerate(lines):
        if k not in r["lines"]:
            foreign |= Place(line["points"]).mask((1920, 1080), 2, 2)
    g = wnetrze.surface_of(image, quads, size, foreign)
    if g is None:
        print(pick, "none")
        continue
    a = image.copy()
    part = a[g.y0:g.y1, g.x0:g.x1]
    part[g.obstacle & g.body] = (part[g.obstacle & g.body] * 0.4 + np.array([0, 0, 255]) * 0.6).astype(np.uint8)
    part[g.erase] = (0, 200, 0)
    part[g.body & ~ndimage.binary_erosion(g.body, iterations=3)] = (255, 0, 0)
    box = max(0, g.x0 - 30), max(0, g.y0 - 30), min(1920, g.x1 + 30), min(1080, g.y1 + 30)
    pair = [Image.fromarray(v).crop(box) for v in (image, a)]
    k = min(460 / pair[0].width, 330 / pair[0].height)
    tile = Image.new("RGB", (940, 356), (20, 20, 24))
    ImageDraw.Draw(tile).text((4, 2), f"{pick} {r['pl'][:34]} even {g.even:.2f} covered {g.covered:.2f} touch {g.touching:.3f} rough {g.rough:.1f}", font=font, fill=(255, 220, 120))
    for n, p in enumerate(pair):
        tile.paste(p.resize((int(p.width * k), int(p.height * k)), Image.LANCZOS), (n * 470, 26))
    tiles.append(tile)
page = Image.new("RGB", (1890, 360 * -(-len(tiles) // 2)))
for n, t in enumerate(tiles):
    page.paste(t, (n % 2 * 950, n // 2 * 360))
page.save(baza.HERE / sys.argv[1], quality=88)
