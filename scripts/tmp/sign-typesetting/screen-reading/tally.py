"""Add up the verdicts given to every screen by eye."""

import json

from common import EPISODES, HERE, WORK, clock

verdicts = json.loads((HERE / "verdicts.json").read_text(encoding="utf-8"))
total = {}
for name in EPISODES:
    rows = json.loads((WORK / "review" / f"{name}.json").read_text(encoding="utf-8"))
    given = {number: kind for kind, numbers in verdicts[name].items() for number in numbers}
    counts = {"T": 0, "N": 0, "M": 0, "Z": 0, "B": 0, "ruch": 0, "ruch_NM": 0}
    for row in rows:
        kind = given.pop(row["id"], "T")
        counts[kind] += 1
        counts["ruch"] += row["moving"] > 0
        counts["ruch_NM"] += row["moving"] > 0 and kind in "NM"
        if kind == "N":
            print("  potrzebny", name, clock(row["first"]), row["text"][:60], "| ruch", row["moving"])
    print(name, len(rows), counts, "zbędne numery" if given else "")
    for key, value in counts.items():
        total[key] = total.get(key, 0) + value
    total["ekrany"] = total.get("ekrany", 0) + len(rows)
print("razem", len(EPISODES), total)
