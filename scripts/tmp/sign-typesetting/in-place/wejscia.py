"""The first and last moments of new texts: wejscia.py <label> <out.jpg> <film:row> ...   two frames before, the first two, the middle, the last two, one after"""
import pickle
import sys

import baza
import przebieg
import slizg
import stol
import wmiejscu

label, out, picks = sys.argv[1], sys.argv[2], sys.argv[3:]
pictures, labels = [], []
for pick in picks:
    name, row = pick.split(":")
    rows = pickle.loads(przebieg.store(label, name).read_bytes())
    r = next(r for r in rows if r["row"] == int(row))
    if r["rung"] == 4:
        print(pick, r["why"], r.get("czas"))
        continue
    subs = wmiejscu.written(name, rows).subs
    a, b = slizg.first_frame(r["span"][0]), slizg.first_frame(r["span"][1])
    x0, y0, x1, y1 = (lambda g: (g.x0, g.y0, g.x1, g.y1))(r["plan"].ground)
    k = 1 / stol.FPS
    for title, t in (("-1", a - k), ("start", a), ("+1", a + k), ("srodek", (a + b) / 2), ("ostatnia", b - k), ("po", b)):
        p = baza.frame(name, max(0, t - 0.004), subs).crop((max(0, x0 - 60), max(0, y0 - 60), min(1920, x1 + 60), min(1080, y1 + 60)))
        q = baza.Image.new("RGB", (480, 270))
        z = min(480 / p.width, 270 / p.height)
        q.paste(p.resize((int(p.width * z), int(p.height * z))), (0, 0))
        pictures.append(q)
        labels.append(f"{pick} {title} {t:.2f}")
    print(pick, r["pl"][:30], "span", r["span"], r.get("czas"))
baza.sheet(pictures, labels, 6, str(baza.HERE / out), cell=420, quality=84)
