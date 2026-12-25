"""Choose the moments to read: chwile.py -> chwile.json, every text gets two moments (one when it is short, three when it is long)"""
from typing import Final
import collections
import json
from pathlib import Path

HERE: Final = Path(__file__).resolve().parent
"""Folder of this script."""


def moments(rows):
    out = []
    for r in sorted(rows, key=lambda r: (r["start"], r["end"])):
        a, b = r["start"] / 1000, r["end"] / 1000
        long = b - a
        for f in ((0.5,) if long < 1.2 else (0.3, 0.72) if long < 7 else (0.2, 0.5, 0.8)):
            t = a + f * long
            if not any(abs(t - v) < 0.35 and a + 0.1 < v < b - 0.1 for v in out):
                out.append(round(t, 3))
    return sorted(out)


if __name__ == "__main__":
    films = json.loads((HERE / "filmy.json").read_text(encoding="utf-8"))
    rows = collections.defaultdict(list)
    for r in json.loads((HERE / "napisy.json").read_text(encoding="utf-8")):
        rows[r["film"]].append(r)
    jobs = {name: dict(mkv=films[name]["mkv"], moments=moments(rows[name])) for name in films if rows[name]}
    (HERE / "chwile.json").write_text(json.dumps(jobs, ensure_ascii=False), encoding="utf-8")
    print(len(jobs), "films", sum(len(j["moments"]) for j in jobs.values()), "moments, most", max(len(j["moments"]) for j in jobs.values()))
