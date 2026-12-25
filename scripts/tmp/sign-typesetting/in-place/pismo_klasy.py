"""Tell the kind of lettering from the measures and score it on the truth: pismo_klasy.py

The rule is a linear discriminant on the measures related to the gothic yardstick. It is scored on samples it has not seen (leave one film out).
"""
from typing import Final
import json
import math

import baza
import numpy as np

KINDS: Final = ["szeryfowe", "bezszeryfowe", "zaokrąglone", "odręczne", "komiksowe"]
"""Kinds of lettering that the rule tells apart."""
CLOSE = {"pędzlowe": "szeryfowe"}
"""Too few brush samples for a kind of its own; a serif face is the accepted neighbor in the truth."""


def vector(f, hand):
    q = f["rel"]
    log = lambda v, low, high: math.log(min(high, max(low, v)))
    return np.array([log(q["contrast"], 0.5, 3), q["peak"] * 1.5, log(q["vary"], 0.6, 6), q["corner"] * 10, q["tip"] * 10, q["inner"] * 10, log(f["t"], 0.04, 0.2) * 1.5, float(f["outlined"]), min(1.0, hand * 1.5), log(f["contrast"], 0.5, 3)])


def fit(x, y, soften=0.35):
    """Means of the kinds and one shared spread, pulled toward the plain one because the samples are few."""
    kinds = sorted(set(y))
    scale = x.std(0) + 1e-6
    z = x / scale
    means = np.array([z[[k == v for v in y]].mean(0) for k in kinds])
    rest = np.concatenate([z[[k == v for v in y]] - m for k, m in zip(kinds, means)])
    spread = rest.T @ rest / max(1, len(z) - len(kinds))
    spread = (1 - soften) * spread + soften * np.eye(len(scale)) * np.trace(spread) / len(scale)
    prior = np.array([max(0.08, sum(v == k for v in y) / len(y)) for k in kinds])
    return dict(kinds=kinds, scale=scale, means=means, inverse=np.linalg.inv(spread), prior=prior)


def tell(rule, x):
    """The kind, its certainty from 0 to 1, and the certainty of every kind."""
    d = x / rule["scale"] - rule["means"]
    score = -0.5 * np.einsum("ij,jk,ik->i", d, rule["inverse"], d) + np.log(rule["prior"])
    p = np.exp(score - score.max())
    p /= p.sum()
    n = int(p.argmax())
    return rule["kinds"][n], float(p[n]), dict(zip(rule["kinds"], p.round(2)))


def samples():
    rows = json.loads((baza.HERE / "pismo-probki.json").read_text(encoding="utf-8"))
    truth = json.loads((baza.HERE / "pismo-prawda.json").read_text(encoding="utf-8"))["prawda"]
    f = json.loads((baza.HERE / "pismo-pomiar.json").read_text(encoding="utf-8"))
    out = [(n, rows[n], truth[str(n)], f[n]) for n in range(len(rows)) if truth[str(n)]]
    return out


if __name__ == "__main__":
    all_ = samples()
    good = [s for s in all_ if s[3] and "error" not in s[3]]
    x = np.array([vector(s[3], s[1]["hand"]) for s in good])
    y = [CLOSE.get(s[2][0], s[2][0]) for s in good]
    told = []
    for film in {s[1]["film"] for s in good}:
        train = [k for k, s in enumerate(good) if s[1]["film"] != film]
        rule = fit(x[train], [y[k] for k in train])
        told += [(k, *tell(rule, x[k])) for k, s in enumerate(good) if s[1]["film"] == film]
    ok = lambda k, kind: kind in good[k][2] or kind == y[k]
    print("not measured", len(all_) - len(good), "of", len(all_))
    print("main kind", sum(kind == y[k] for k, kind, _, _ in told), "accepted kind", sum(ok(k, kind) for k, kind, _, _ in told), "of", len(all_))
    for limit in (0.5, 0.6, 0.7, 0.8, 0.9):
        sure = [t for t in told if t[2] >= limit]
        print("sure from", limit, ":", len(sure), "accepted", sum(ok(k, kind) for k, kind, _, _ in sure))
    print("wrong:", sorted((good[k][0], y[k], kind, round(p, 2), good[k][1]["text"][:6]) for k, kind, p, _ in told if not ok(k, kind)))
    rule = fit(x, y)
    (baza.HERE / "pismo-regula.json").write_text(json.dumps({k: v.tolist() if hasattr(v, "tolist") else v for k, v in rule.items()}, ensure_ascii=False), encoding="utf-8")
