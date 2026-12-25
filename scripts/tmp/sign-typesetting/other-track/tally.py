"""Add up the ratings of the control signs, checking that every drawn sign has exactly one rating."""

import json
import sys
from collections import Counter
from pathlib import Path

from pairing import folder_like
from signs import WORK

sys.stdout.reconfigure(encoding="utf-8")
ratings = json.loads((Path(__file__).parent / sys.argv[1]).read_text(encoding="utf-8"))
results = WORK / sys.argv[2]
totals, reasons, by_way = {True: Counter(), False: Counter()}, Counter(), {}
for prefix, rating in ratings.items():
    out = results / folder_like(prefix).name
    report = json.loads((out / "report.json").read_text(encoding="utf-8"))
    rows = {row["number"]: row for row in report["rows"]}
    screens = json.loads((out / "screens.json").read_text(encoding="utf-8"))
    drawn = json.loads((out / "drawn.json").read_text(encoding="utf-8")) if (out / "drawn.json").exists() else range(len(screens))
    if "second" in sys.argv:
        shown = json.loads((out / "second.json").read_text(encoding="utf-8"))
    else:
        shown = sorted(sign for number in drawn for sign in screens[number]["numbers"])
    rated = {number: verdict for verdict in ("lepiej", "bez różnicy") for number in rating[verdict]} | {int(number): "gorzej" for number in rating["gorzej"]}
    if sorted(rated) != shown or len(rated) != sum(len(value) for value in rating.values()):
        sys.exit(f"{prefix}: rated {sorted(rated)} but shown {shown}")
    count = Counter(rated.values())
    print(f"{prefix[:46]:46} {count['lepiej']:3} / {count['bez różnicy']:3} / {count['gorzej']:3} of {len(rated)} rated, {len(rows)} added")
    reasons.update(rating["gorzej"].values())
    for number, verdict in rated.items():
        totals[rows[number]["typeset"]][verdict] += 1
        by_way.setdefault((rows[number]["typeset"], rows[number]["how"]), Counter())[verdict] += 1
for typeset, count in totals.items():
    total = sum(count.values())
    if total:
        print("placed signs" if typeset else "plain captions", total, {verdict: f"{number} ({number / total:.0%})" for verdict, number in count.items()})
print("reasons", dict(reasons.most_common()))
print("by way", {f"{'placed' if key[0] else 'plain'} {key[1]}": dict(value) for key, value in by_way.items()})
