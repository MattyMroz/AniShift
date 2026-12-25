"""Weight of lettering: strokes of the gothic yardstick and of the shelf, and the measured stroke of the texts put in place: waga.py <label>"""
import pickle
import sys

import baza
import pismo
import przebieg
from polka import SHELF, stroke_of

for n, (font, index) in enumerate(pismo.GOTHIC):
    if baza.Path(font).exists():
        print(baza.Path(font).name, [[round(pismo.drawn(t, font, index, False, soft)["t"], 3) for soft in (0.0, 3.0)] for t in ("例文見本", "これは例文です", "見本の例か", "例文は正常に表示されました")])
for kind, (names, _) in SHELF.items():
    print(kind, [(v, round(stroke_of(v)[0], 3)) for v in names])
for name in ("044", "045", "046", "048", "050", "093", "067", "010"):
    for r in pickle.loads(przebieg.store(sys.argv[1], name).read_bytes()):
        if r["rung"] < 4:
            p = r["plan"]
            print(name, r["row"], r["ja"][:14], "|", r["kind"], p.place.face, "stroke", round(p.look.stroke, 3), "cap/size", round(p.place.cap / p.size, 2), "cap", round(p.place.cap), "sigma", round(p.look.sigma, 2), "outlined", p.look.outlined)
