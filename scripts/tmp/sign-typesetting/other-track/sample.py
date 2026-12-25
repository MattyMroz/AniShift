"""Draw random screens of a control episode until enough signs are drawn, and print their texts for the judge."""

from typing import Final
import json
import random
import sys

from pairing import folder_like
from signs import WORK

ENOUGH: Final = 40
"""Number of signs to draw."""
sys.stdout.reconfigure(encoding="utf-8")
for prefix in sys.argv[1:]:
    out = WORK / "out" / folder_like(prefix).name
    screens = json.loads((out / "screens.json").read_text(encoding="utf-8"))
    rows = {row["number"]: row for row in json.loads((out / "report.json").read_text(encoding="utf-8"))["rows"]}
    order = list(range(len(screens)))
    random.Random(68).shuffle(order)
    drawn, signs = [], 0
    for number in order:
        if signs >= ENOUGH:
            break
        drawn.append(number)
        signs += len(screens[number]["numbers"])
    drawn.sort()
    (out / "drawn.json").write_text(json.dumps(drawn), encoding="utf-8")
    print(f"\n=== {prefix}: {len(drawn)} of {len(screens)} screens, {signs} signs of {len(rows)}: {' '.join(map(str, drawn))}")
    for number in drawn:
        for sign in screens[number]["numbers"]:
            row = rows[sign]
            print(f"#{number} s{sign} {row['how']} {(row['end'] - row['start']) / 1000:.1f}s {row['en']!r} -> {row['pl']!r}")
