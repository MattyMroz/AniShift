"""Group the signs into shots and count their looks: licz.py -> ujecia.json"""
from typing import Final
import collections
import json
import re
from pathlib import Path

HERE: Final = Path(__file__).parent
"""Folder of this script."""
rows = [r for r in json.loads((HERE / "spis.json").read_text(encoding="utf-8")) if not r["draw"] and not r["song"] and r["pl"].strip()]
shots = {}
for r in rows:
    key = (r["file"], r["pl"], r["start"] // 4000)
    shots.setdefault(key, dict(r, n=0))["n"] += 1
out = list(shots.values())
for r in out:
    tags = "".join(re.findall(r"\{([^}]*)\}", r["raw"]))
    r["tags"] = sorted(set(re.findall(r"\\(\d?[a-z]+)", tags)))
    r["t"] = round(min((r["start"] + r["end"]) / 2000, r["start"] / 1000 + 2.5), 2)
(HERE / "ujecia.json").write_text(json.dumps(out, ensure_ascii=False, indent=0), encoding="utf-8")
print(len(rows), len(out))
print(collections.Counter(r["file"] for r in out).most_common(100))
have = collections.Counter()
for r in out:
    t = r["raw"]
    have["pos"] += "\\pos" in t or "\\move" in t
    have["blur"] += "\\blur" in t or "\\be" in t
    have["fn"] += "\\fn" in t
    have["1c"] += "\\c&" in t or "\\1c" in t
    have["bord"] += "\\bord" in t
    have["frz"] += "\\fr" in t
    have["bare"] += not r["tags"]
print(have)
