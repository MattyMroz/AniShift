"""Enlarged look at chosen texts, original beside new: lupa.py <label> <out.jpg> <film:row> ..."""
import pickle
import sys

import baza
import numpy as np
import przebieg
import wmiejscu
from PIL import Image, ImageDraw, ImageFont

label, out, picks = sys.argv[1], sys.argv[2], sys.argv[3:]
font, tiles = ImageFont.truetype(baza.LABEL, 18), []
for pick in picks:
    name, row = pick.split(":")
    r = next(r for r in pickle.loads(przebieg.store(label, name).read_bytes()) if r["row"] == int(row))
    before = np.asarray(baza.frame(name, r["t"])).copy()
    if r["rung"] == 4:
        print(pick, r["why"], r.get("parts"))
        continue
    g = r["plan"].ground
    x0, y0, x1, y1 = Place_box = max(0, g.x0 - 40), max(0, g.y0 - 40), min(1920, g.x1 + 40), min(1080, g.y1 + 40)
    edges = np.zeros((1080, 1920), bool)
    edges[g.y0:g.y1, g.x0:g.x1] = g.body & ~wmiejscu.ndimage.binary_erosion(g.body, iterations=2)
    ban = np.zeros((1080, 1920), bool)
    ban[g.y0:g.y1, g.x0:g.x1] = g.obstacle & g.body
    map_ = before.copy()
    map_[edges] = (255, 0, 0)
    map_[ban] = (map_[ban] * 0.5 + np.array([0, 0, 255]) * 0.5).astype(np.uint8)
    after = Image.open(wmiejscu.picture(label, name, r["t"])).convert("RGB")
    row_ = [Image.fromarray(before).crop(Place_box), Image.fromarray(map_).crop(Place_box), after.crop(Place_box)]
    k = min(620 / row_[0].width, 420 / row_[0].height)
    row_ = [p.resize((int(p.width * k), int(p.height * k)), Image.LANCZOS) for p in row_]
    tile = Image.new("RGB", (1880, row_[0].height + 26), (20, 20, 24))
    ImageDraw.Draw(tile).text((4, 2), f"{pick} {r.get('kind')} {r.get('face')} cap {r.get('cap')} size {r.get('size')} {r['pl'][:50]!r} {r.get('parts')}", font=font, fill=(255, 220, 120))
    for n, p in enumerate(row_):
        tile.paste(p, (n * 626, 26))
    tiles.append(tile)
page = Image.new("RGB", (1880, sum(t.height + 6 for t in tiles)), (0, 0, 0))
y = 0
for t in tiles:
    page.paste(t, (0, y))
    y += t.height + 6
page.save(baza.HERE / out, quality=90)
