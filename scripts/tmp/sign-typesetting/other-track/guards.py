"""Tell which of the first control ratings the final rules still show and which they removed."""

import json
import sys
from collections import Counter
from pathlib import Path

from pairing import folder_like
from signs import WORK

sys.stdout.reconfigure(encoding="utf-8")
ratings = json.loads((Path(__file__).parent / "ratings.json").read_text(encoding="utf-8"))
kept, removed = Counter(), Counter()
for prefix, rating in ratings.items():
    folder = folder_like(prefix).name
    rows, old = ({row["number"]: row for row in json.loads((WORK / name / folder / "report.json").read_text(encoding="utf-8"))["rows"]} for name in ("out", "out-v1"))
    for verdict, numbers in (("lepiej", rating["lepiej"]), ("bez różnicy", rating["bez różnicy"]), ("gorzej", [int(number) for number in rating["gorzej"]])):
        for number in numbers:
            if not old[number]["typeset"]:
                continue
            (kept if number in rows else removed)[verdict] += 1
            if verdict == "gorzej" and number in rows:
                print("still shown", prefix[:30], number, rows[number]["pl"][:70].replace("\n", " "), "|", rating["gorzej"][str(number)])
print("shown", dict(kept), "removed", dict(removed))
