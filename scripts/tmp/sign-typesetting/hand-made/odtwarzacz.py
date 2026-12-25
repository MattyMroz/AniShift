"""Draw the saved files in the player of the owner: odtwarzacz.py -> z-mpv.jpg"""
from typing import Final
import shutil
import subprocess
from pathlib import Path

import baza
from PIL import Image

MPV: Final = str(Path.home() / "Videos/mpv/mpv.com")
"""Player used to draw the files."""
JOBS: Final = [("sign02-B", "056", (911.50, 911.62, 912.90)), ("sign20-B", "008", (1243.05, 1243.30, 1244.99)), ("sign03-B", "108", (553.17, 554.25, 555.33)), ("sign09-B", "057", (476.17, 476.94, 477.70)), ("sign14-B", "006", (490.44, 492.5, 494.55))]
"""Files to draw with the moments of each."""


def shot(stem, name, t):
    out = baza.CACHE / "mpv"
    shutil.rmtree(out, ignore_errors=True)
    subprocess.run([MPV, baza.film(name), "--no-config", f"--sub-file={stem}.ass", "--sub-auto=no", "--vo=image", "--vo-image-format=png", "--vo-image-outdir=mpv", "--no-audio", "--frames=1", f"--start={t}", "--hr-seek=yes", f"--sub-fonts-dir=fonts-{name}"], cwd=baza.CACHE, capture_output=True)
    return Image.open(sorted(Path(out).glob("*.png"))[0]).convert("RGB")


pictures, labels = [], []
for stem, name, moments in JOBS:
    for t in moments:
        pictures.append(shot(stem, name, t))
        labels.append(f"mpv {stem} {t}")
baza.sheet(pictures, labels, 3, baza.HERE / "z-mpv.jpg", cell=760)
