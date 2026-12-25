"""Check that the Japanese text stands still while its sign is shown: ruch.py"""
import json

import baza
import numpy as np
from silnik import Look, Place
from wersje import READ, SIGNS

for key, lines in {"sign01": (0, 2), "sign02": (0, 2, 5), "sign03": (0,), "sign04": (0, 1), "sign05": (0, 1), "sign06": (0,), "sign07": (0, 2), "sign08": (9,), "sign09": (0,), "sign10": (0,), "sign14": (0, 1), "sign20": (0, 1), "sign11": (0,), "sign13": (0,), "sign15": (0,)}.items():
    item = SIGNS[key][1]
    name, i = item.split(":")[:2]
    e = baza.spoken_free(baza.today(name))[int(i)]
    moments = [e.start / 1000 + 0.06, e.start / 1000 + 0.35, e.start / 1000 + 0.75, (e.start + e.end) / 2000, e.end / 1000 - 0.35, e.end / 1000 - 0.08]
    base = np.asarray(baza.frame(name, READ[item]["t"]), int)
    row = []
    for t in moments:
        p = np.asarray(baza.frame(name, t), int)
        worst = 0
        for n in lines:
            m = Place(READ[item]["lines"][n]["points"]).mask((1920, 1080))
            worst = max(worst, float((np.abs(p - base).max(2)[m] > 30).mean()))
        row.append(f"{100 * worst:.0f}%")
    print(f"{key:11}", round((e.end - e.start) / 1000, 1), "s", row)
