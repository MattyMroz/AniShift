"""Fuzzy rules for the kind of lettering: pismo_reguly.py [A|B] scores them on the truth (A made them, B only checks)

Every measure is little, medium or much against a plain gothic font with the same text; the numbers stand only in WORDS.
"""
import json
import sys
from concurrent.futures import ProcessPoolExecutor

import baza
import numpy as np
import pismo

WORDS = {
    "prosta": (0.62, 0.84),
    "krzywa": (0.80, 0.58),
    "kontrast": (1.02, 1.32),
    "duży kontrast": (1.22, 1.5),
    "bez kontrastu": (1.30, 1.10),
    "zmienna": (1.35, 1.9),
    "ostre końce": (-0.035, -0.07),
    "okrągłe końce": (0.004, 0.022),
    "tępe końce": (-0.09, -0.05),
    "gruba": (0.10, 0.125),
    "cienka": (0.125, 0.105),
    "pisana ręką": (0.3, 0.6),
}
"""First number: not at all; second: fully."""
SURE = 0.5
"""Degree from which a kind is chosen; below it the text keeps today's typeface."""


def word(name, value):
    low, high = WORDS[name]
    return float(np.clip((value - low) / (high - low), 0, 1))


def degrees(f, hand):
    q = f["rel"]
    straight, crooked = word("prosta", q["peak"]), word("krzywa", q["peak"])
    contrast, much, none = word("kontrast", q["contrast"]), word("duży kontrast", q["contrast"]), word("bez kontrastu", q["contrast"])
    vary = word("zmienna", q["vary"])
    sharp, round_, blunt = word("ostre końce", q["tip"]), word("okrągłe końce", (q["corner"] + q["tip"]) / 2), word("tępe końce", q["tip"])
    thick, thin, written = word("gruba", f["t"]), word("cienka", f["t"]), word("pisana ręką", hand)
    print_ = min(straight, none)
    return {
        "szeryfowe": min(max(min(much, thin), min(max(contrast, 0.55 * vary), max(sharp, 0.6 * vary), vary, thin)), 1 - written),
        "bezszeryfowe": min(print_, 1 - round_, blunt),
        "zaokrąglone": min(print_, round_),
        "odręczne": max(written, min(crooked, none, vary, thin, 1 - 0.6 * sharp)),
        "komiksowe": min(thick, max(crooked, vary), 1 - written, 1 - 0.7 * print_),
    }


def tell(f, hand):
    """The kind and its degree; no kind when no degree is high enough or two of them are close."""
    d = degrees(f, hand)
    first, second = sorted(d.values(), reverse=True)[:2]
    kind = max(d, key=d.get)
    return (kind if first >= SURE and first - second > 0.05 else None), round(first, 2), {k: round(v, 2) for k, v in d.items()}


def one(r):
    try:
        return pismo.measure(baza.frame(r["film"], float(r["at"])), r["points"], r["text"])
    except (ValueError, IndexError):
        return None


if __name__ == "__main__":
    tail = "" if sys.argv[1] == "A" else "B"
    rows = json.loads((baza.HERE / f"pismo-probki{tail}.json").read_text(encoding="utf-8"))
    truth = json.loads((baza.HERE / f"pismo-prawda{tail}.json").read_text(encoding="utf-8"))["prawda"]
    with ProcessPoolExecutor(4) as pool:
        f = list(pool.map(one, rows))
    known = [n for n in range(len(rows)) if truth[str(n)]]
    told = {n: tell(f[n], rows[n]["hand"]) if f[n] else (None, 0.0, {}) for n in known}
    sure = [n for n in known if told[n][0]]
    near = lambda n: told[n][0] in truth[str(n)] or (told[n][0] == "szeryfowe" and "pędzlowe" in truth[str(n)])
    print("texts", len(known), "sure", len(sure), "accepted", sum(near(n) for n in sure), "main kind", sum(told[n][0] == truth[str(n)][0] for n in sure), "not measured", sum(not f[n] for n in known))
    print("wrong:", [(n, truth[str(n)][0], told[n][0], told[n][1], rows[n]["text"][:6]) for n in sure if not near(n)])
    print("unsure:", [(n, truth[str(n)][0], told[n][2]) for n in known if not told[n][0]])
    (baza.HERE / f"pismo-reguly{tail}.json").write_text(json.dumps({n: dict(kind=told[n][0], degree=told[n][1]) for n in known}, ensure_ascii=False), encoding="utf-8")
