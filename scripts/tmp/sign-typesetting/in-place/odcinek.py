"""One subtitle file of a whole episode with every accepted sign: odcinek.py <film number> -> odcinek-<number>.ass

Prints the number of changed signs, the events and the size that they add.
"""
import json
import pickle
import sys

import stol
import nowy
import proba
from silnik import Script

number = sys.argv[1]
sample = f"film:{number}"
count = len(json.loads((stol.HERE / f"para-film-{number}-B.json").read_text(encoding="utf-8"))["scenes"])
s, done, events, size = Script(number), set(), 0, 0
before = len(s.subs.to_string("ass").encode())
for e in s.subs.events:
    e.layer += 100
for n in range(count):
    scene, decisions = pickle.loads(proba.store(sample, n).read_bytes())
    for d in decisions:
        g = scene["signs"][d["sign"]]
        if d["why"] or done & set(g["events"]):
            continue
        done |= set(g["events"])
        more, _ = nowy.put(s, g, d)
        events += more
out = stol.HERE / f"odcinek-{number}.ass"
s.save(out)
print(out.name, "signs", len(done), "events", events, "KB before", round(before / 1024), "after", round(out.stat().st_size / 1024))
