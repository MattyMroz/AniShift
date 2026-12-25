"""List fonts of this computer that have every Polish letter: fonty_lista.py"""
from typing import Final
import os
import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[4] / ".venv/Lib/site-packages"))
from fontTools.ttLib import TTCollection, TTFont

NEED: Final = set(map(ord, "ąćęłńóśźżĄĆĘŁŃÓŚŹŻ„”–"))
"""Code points of the Polish letters and marks that a font must have."""
places = [Path("C:/Windows/Fonts"), Path(os.environ["LOCALAPPDATA"]) / "Microsoft/Windows/Fonts", Path(__file__).resolve().parents[4].parent / "fonts", Path(__file__).resolve().parents[4] / "external/fonts"]
have, lack = {}, {}
for place in places:
    for p in place.rglob("*"):
        if p.suffix.lower() not in {".ttf", ".otf", ".ttc"}:
            continue
        try:
            fonts = TTCollection(str(p), lazy=True).fonts if p.suffix.lower() == ".ttc" else [TTFont(str(p), lazy=True)]
            for f in fonts:
                name = f["name"].getDebugName(4)
                missing = NEED - set(f.getBestCmap() or {})
                (lack if missing else have)[name] = (p.name, "".join(map(chr, sorted(missing))))
        except Exception as error:
            print(p, error)
print("POLSKIE:", "; ".join(f"{n} [{v[0]}]" for n, v in sorted(have.items(), key=lambda x: str(x[0]))))
print()
print("BRAK:", "; ".join(f"{n}({len(v[1])})" for n, v in sorted(lack.items(), key=lambda x: str(x[0]))))
