"""Count the blind votes against the key."""
from typing import Final
import collections, json
import lab
ONE: Final = "A1 =1 A2 A2 B2 B1 A2 B2 B1 A1 =1 B2 B1 B1 A1 B1 B2 =1 A2 A2 B1 B2 A2 A1 B3 B3 A1 A1 A1 A1 A1 B1 A2 =1 B1 B2 B1 B1 =1 B2 A1 B1 B2 =1 A1 =1 A1 B2 B1 =1 A1 B1".split()
"""Votes of the first judge, one for each pair."""
TWO: Final = "A1 B1 A2 A1 B1 B1 A2 B2 A1 A1 A1 B1 B1 B1 A1 B1 B2 A1 A2 A2 B1 B2 A1 A1 B3 B3 A1 A1 A1 A1 A1 B1 A3 B1 A2 B2 B1 B1 =1 B2 B1 B1 B2 B1 A1 =1 A1 B2 B2 B1 B1 B1".split()
"""Votes of the second judge, one for each pair."""
key = {k["n"]: k for k in json.loads((lab.HERE / "pairs/blind.key.json").read_text(encoding="utf-8"))}
table = collections.defaultdict(lambda: [0, 0, 0, 0])
for votes in (ONE, TWO):
    assert len(votes) == 52
    for n, v in enumerate(votes):
        k = key[n]; t = table[k["kind"], k["font"]]
        t[0 if v[0] == k["new"] else 1 if v[0] == "=" else 2] += 1
        t[3] += 0 if v[0] == "=" else int(v[1]) if v[0] == k["new"] else -int(v[1])
print("new better / same / today better / weighted")
for k, t in sorted(table.items()): print(k, t)
for n, k in key.items():
    print(n, k["kind"], k["font"][:8], k["file"][:3], k["i"], "new" if ONE[n][0] == k["new"] else "=" if ONE[n][0] == "=" else "OLD", "new" if TWO[n][0] == k["new"] else "=" if TWO[n][0] == "=" else "OLD", k["polish"][:40])
