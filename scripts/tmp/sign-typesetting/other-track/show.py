"""Print the report of one episode."""

import json
import sys

from pairing import folder_like
from signs import WORK

sys.stdout.reconfigure(encoding="utf-8")
for prefix in sys.argv[1:]:
    report = json.loads((WORK / "out" / folder_like(prefix).name / "report.json").read_text(encoding="utf-8"))
    print("\n===", report["video"], report["cost"])
    for row in report["rows"]:
        print(f"{row['start'] / 1000:7.1f}-{row['end'] / 1000:7.1f} {row['how'][:5]:5} {'' if row['typeset'] else 'PLAIN '}h{row['height']:.0f} {row['en']!r} -> {row['pl']!r}{'  ON ' + str(row['covers']) if row['covers'] else ''}")
    print("dropped", report["dropped"])
    print("kept", report["kept_captions"])
    print("refused", report["refused"])
