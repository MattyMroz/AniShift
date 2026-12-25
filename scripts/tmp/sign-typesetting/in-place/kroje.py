"""List the fonts of the disk that have every Polish letter: kroje.py -> kroje.json (file, family, style, weight, license)"""
from typing import Final
import os
import collections
import json
import sys
from pathlib import Path

import baza
from fontTools.ttLib import TTCollection, TTFont

NEED: Final = "ĄĆĘŁŃÓŚŹŻąćęłńóśźż0123456789!?.,:-ABCabc"
"""Characters that a font must have."""
PLACES: Final = [Path("C:/Windows/Fonts"), Path(os.environ["LOCALAPPDATA"]) / "Microsoft/Windows/Fonts", baza.ROOT / "workspace/.quality", baza.ROOT / "external/fonts", baza.SCRATCH / "szyldy/tracks"]
"""Folders searched for fonts."""

if __name__ == "__main__":
    out, seen = [], set()
    for place in PLACES:
        for path in sorted(p for p in place.rglob("*") if p.suffix.lower() in (".ttf", ".otf", ".ttc")):
            try:
                fonts = TTCollection(str(path)).fonts if path.suffix.lower() == ".ttc" else [TTFont(str(path), lazy=True)]
                for index, f in enumerate(fonts):
                    cmap = f.getBestCmap() or {}
                    if any(ord(c) not in cmap for c in NEED):
                        continue
                    n = f["name"]
                    key = (n.getDebugName(4), f["OS/2"].usWeightClass)
                    if key in seen:
                        continue
                    seen.add(key)
                    out.append(dict(file=str(path), index=index, family=n.getDebugName(1), full=n.getDebugName(4), weight=f["OS/2"].usWeightClass, license=(n.getDebugName(13) or "")[:90]))
            except Exception as error:  # noqa: BLE001 - a broken font of a release is only skipped in this list
                print("skipped", path.name, type(error).__name__, file=sys.stderr)
    (baza.HERE / "kroje.json").write_text(json.dumps(out, ensure_ascii=False, indent=0), encoding="utf-8")
    by = collections.defaultdict(list)
    for r in out:
        by["windows" if "Windows/Fonts" in r["file"].replace("\\", "/") else "inne"].append(r["full"])
    for k, v in by.items():
        print(k, len(v), "; ".join(sorted(set(map(str, v)))))
