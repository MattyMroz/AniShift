"""One picture (source, today, new) for every moment with changed signs, plus a page per film: gallery.py <folder> <changes.json> <out folder>"""
from typing import Final
import collections, json, sys
from concurrent.futures import ThreadPoolExecutor
import numpy as np
from PIL import Image, ImageDraw, ImageFont
import lab
from triple import path

new, changes, out = sys.argv[1], sys.argv[2], lab.OUT / sys.argv[3]
out.mkdir(parents=True, exist_ok=True)
FONT: Final = ImageFont.truetype("C:/Windows/Fonts/arialbd.ttf", 22)
"""Typeface of the labels."""
shots = {}
for x in json.loads((lab.HERE / changes).read_text(encoding="utf-8")):
    shots.setdefault((x["file"], x["source"]), x)
moments = collections.OrderedDict()
for x in sorted(shots.values(), key=lambda x: (x["file"], x["start"])):
    if x["file"] in lab.index():
        moments.setdefault((x["file"], round(min((x["start"] + x["end"]) / 2000, x["start"] / 1000 + 2.5), 2)), x)
for name in {k[0] for k in moments}: lab.folder(name)


def one(item):
    (name, t), x = item
    try:
        frames = [lab.frame(name, t, path(f, name), width=1280) for f in ("src", "base", new)]
    except RuntimeError as error:
        return name, t, None, str(error)
    if not (np.abs(np.asarray(frames[1], int) - np.asarray(frames[2], int)).max(2) > 24).any():
        return name, t, None, "not visible"
    s = Image.new("RGB", (640 * 3 + 12, 360 + 28), (12, 12, 12)); d = ImageDraw.Draw(s)
    for n, (f, label) in enumerate(zip(frames, (f"ORYGINAŁ  {name[:3]}  {int(t // 60)}:{t % 60:04.1f}", "DZIŚ", "NOWE"))):
        d.text((n * 646 + 6, 2), label, font=FONT, fill=(255, 220, 120)); s.paste(f.resize((640, 360), Image.LANCZOS), (n * 646, 28))
    return name, t, s, None


with ThreadPoolExecutor(6) as pool:
    done = list(pool.map(one, moments.items()))
pages = collections.defaultdict(list)
for name, t, s, why in done:
    if s is not None: pages[name].append(s)
for name, group in pages.items():
    for p in range(0, len(group), 12):
        part = group[p:p + 12]
        sheet = Image.new("RGB", (part[0].width, sum(g.height + 4 for g in part)))
        for n, g in enumerate(part): sheet.paste(g, (0, n * (g.height + 4)))
        sheet.save(out / f"{name[:3]}-{p // 12 + 1}.jpg", quality=88)
print("moments", len(moments), "shown", sum(map(len, pages.values())), "hidden", collections.Counter(w for *_, w in done if w), "pages", len(list(out.glob("*.jpg"))))
