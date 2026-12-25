"""List every displayed text of the corpus: spis.py -> spis.json"""
from typing import Final
import os
import json
import sys
from pathlib import Path

SF: Final = Path(os.environ["SIGN_TRIAL_DIR"]) / "big-features/signs-final"
"""Folder of the earlier trial whose helpers are reused."""
sys.path[:0] = [str(SF), str(Path(__file__).resolve().parents[4])]
import lab

lab.quiet()
from anishift.services.subtitles import load_subtitles, split_subtitles, visible_text
from anishift.services.subtitles.classifier import sung
from anishift.services.subtitles.text import is_drawing

HERE: Final = Path(__file__).parent
"""Folder of this script."""
rows = []
for f in sorted((HERE / "dzis").glob("*.ass")):
    src = load_subtitles(lab.PARTS / "src" / f.name)
    split = split_subtitles(src, kind="ass")
    a = [e for e in src.events if e.type == "Dialogue"]
    b = [e for e in load_subtitles(f).events if e.type == "Dialogue"]
    if len(a) != len(b):
        print(f.name, len(a), len(b))
        continue
    for i, (x, y) in enumerate(zip(a, b)):
        if split.decisions[i] != "displayed":
            continue
        rows.append(dict(file=f.name, i=i, start=x.start, end=x.end, srcstyle=x.style, style=y.style, draw=is_drawing(x.text), src=visible_text(x.text), pl=visible_text(y.text), raw=y.text, rawsrc=x.text, song=bool(sung(x))))
(HERE / "spis.json").write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
print(len(rows))
