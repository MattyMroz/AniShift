"""What changed between two runs: roznice.py <old> <new>"""
import json
import sys

import baza

one, two = ({(r["film"], r["row"]): r for r in json.loads((baza.HERE / f"wynik-{label}.json").read_text(encoding="utf-8"))["rows"]} for label in sys.argv[1:3])
for title, test in (("LOST", lambda a, b: a["rung"] < 4 <= b["rung"]), ("GAINED", lambda a, b: b["rung"] < 4 <= a["rung"])):
    print("##", title)
    for k in sorted(one.keys() & two.keys()):
        a, b = one[k], two[k]
        if test(a, b):
            print("  ", *k, repr(b["pl"][:40]), "|", b.get("ja", "")[:24], "| was", a["why"], a.get("parts"), "| now", b["why"], b.get("parts"), "speed", b.get("speed"))
