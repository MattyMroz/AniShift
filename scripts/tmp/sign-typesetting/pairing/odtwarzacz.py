"""Draw the file of a whole episode in the player of the owner: odtwarzacz.py <film number> <out.jpg> <second> ..."""
from typing import Final
import shutil
import subprocess
import sys

import stol
from PIL import Image

MPV: Final = str(stol.baza.Path.home() / "Videos/mpv/mpv.com")
"""Player used to draw the files."""
number, target, *moments = sys.argv[1:]
pictures, labels = [], []
for t in moments:
    for label, path in (("dzis", stol.OLD / "dzis" / f"{number}.ass"), ("po", stol.HERE / f"odcinek-{number}.ass")):
        out = stol.baza.CACHE / "mpv"
        shutil.rmtree(out, ignore_errors=True)
        subprocess.run([MPV, stol.baza.film(number), "--no-config", f"--sub-file={path}", "--sub-auto=no", "--vo=image", "--vo-image-format=png", "--vo-image-outdir=mpv", "--no-audio", "--frames=1", f"--start={t}", "--hr-seek=yes", f"--sub-fonts-dir=fonts-{number}"], cwd=stol.baza.CACHE, capture_output=True)
        pictures.append(Image.open(sorted(out.glob("*.png"))[0]).convert("RGB"))
        labels.append(f"mpv {label} {t}")
stol.baza.sheet(pictures, labels, 4, target, cell=700)
