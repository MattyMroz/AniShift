"""Print shots of films: pokaz.py 001 002 ..."""
from typing import Final
import json
import re
import sys
from pathlib import Path

HERE: Final = Path(__file__).parent
"""Folder of this script."""
shots = json.loads((HERE / "ujecia.json").read_text(encoding="utf-8"))
seen = set()
for r in shots:
    if r["file"][:3] in sys.argv[1:]:
        text = r["pl"].replace("\n", " / ")
        if (r["file"], text) in seen:
            continue
        seen.add((r["file"], text))
        tags = " ".join(re.findall(r"\{([^}]*)\}", r["raw"]))[:95]
        print(r["file"][:3], r["i"], r["t"], f"[{r['style'][:18]}]", text[:75], "|", tags)
