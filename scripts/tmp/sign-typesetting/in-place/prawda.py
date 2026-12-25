"""Truth of the 34 scenes, written by eye before the model was asked, and the score of an answer: prawda.py <prompt>

A sign maps to the numbers of the readings; "p" after them means that the readings and the sign do not cover each other.
"""
from typing import Final
import json
import sys

import model
import stol

TRUTH: Final = {
    0: dict(a="0 1"), 1: dict(a="1"), 3: dict(a="1 2"), 4: dict(a="0", b="1 2 3", c="4 5 6", d="7 8 9"), 6: dict(a="1 p"),
    7: dict(a="10", b="3", c="9", d="6", e="5 p", f="8", g="1", h="2 p", i="7"), 9: dict(a="0"),
    10: dict(a="0 1"), 11: dict(a="0 1"), 12: dict(a="0 1"), 13: dict(a="0 1"), 14: dict(a="0 1"), 15: dict(a="0 1", b="2 3"), 16: dict(a="0 1"), 17: dict(a="0 1"), 18: dict(a="0 1"), 19: dict(a="0 1"),
    20: dict(a="0"), 21: dict(a="0", b="2", c="3", d="6", e="7", f="10", g="11"), 22: dict(a="0", b="2 p", c="5 p", d="1", e="3", f="4", g="7 p"),
    23: dict(a="0 1", b="2 3", c="4"), 24: dict(a="0", b="1"), 25: dict(a="8", b="10", c="12 13 15 18 21 24 25 29"),
    26: dict(a="1", b="2 3", c="4 5", d="6 7", e="8 9 10"), 27: dict(a="0"), 28: dict(a="1 3"), 29: dict(a="0 1 2", b="4 5 6 7", c="8 9 10 11 12"),
    30: dict(a="0"), 31: dict(a="4 p"), 32: dict(a="0"), 33: dict(a="3 p"), 34: dict(a="0", b="1", c="3", d="4"), 35: dict(a="0"), 36: dict(a="0"),
}
"""Readings that each sign of a scene translates, written by eye."""


def score(prompt, sample="truth"):
    scenes = json.loads((stol.HERE / f"para-{sample}-{prompt}.json").read_text(encoding="utf-8"))["scenes"]
    all_, good, wrong, chosen, chosen_good, exact, exact_wrong = 0, 0, [], 0, 0, 0, []
    for n, row in TRUTH.items():
        for mark, value in row.items():
            g = scenes[n]["signs"][next(k for k in range(60) if model.letter(k) == mark)]
            want, part = {int(v) for v in value.split() if v != "p"}, value.endswith("p")
            a = g.get("answer") or {}
            got = set(a.get("frames") or [])
            fine = got == want
            all_, good = all_ + 1, good + fine
            mine = bool(set(g["events"]) & set(scenes[n]["chosen"]))
            chosen, chosen_good = chosen + mine, chosen_good + (mine and fine)
            if a.get("match") == "exact" and a.get("sure") == "high":
                exact += 1
                if not fine or part:
                    exact_wrong.append(f"{n}{mark}")
            if not fine:
                wrong.append((f"{n}{mark}", sorted(want), sorted(got), a.get("match"), a.get("sure"), a.get("ja"), g["src"][:40]))
    print(prompt, f"right {good}/{all_}, chosen signs {chosen_good}/{chosen}, sure and exact {exact}, of them not exact {exact_wrong}")
    for w in wrong:
        print("  ", *w)


if __name__ == "__main__":
    for p in sys.argv[1:]:
        score(p)
