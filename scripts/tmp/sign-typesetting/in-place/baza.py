"""Shared bench of the sign look prototype: films, frames with a subtitle file drawn on them, contact sheets."""
from typing import Final
import copy
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[4] / ".venv/Lib/site-packages"))
import pysubs2
from PIL import Image, ImageDraw, ImageFont

HERE: Final = Path(__file__).resolve().parent
"""Folder of this script."""
ROOT: Final = HERE.parents[2]
"""Root folder that the paths of this script start from."""
SCRATCH: Final = Path(os.environ["SIGN_TRIAL_DIR"])
"""Folder with the data of the trials, from SIGN_TRIAL_DIR."""
FILMS: Final = SCRATCH / "big-features/signs-final/films"
"""Work folders of the films."""
FFMPEG: Final = str(ROOT / "external/bin/ffmpeg/ffmpeg.exe")
"""FFmpeg binary of the project."""
INDEX: Final = json.loads((SCRATCH / "sign-parts/src/index.json").read_text(encoding="utf-8"))
"""Source file of every film."""
CACHE: Final = HERE / "klatki"
"""Folder of the cached frames."""
FONTS: Final = HERE / "fonty"
"""Folder of the extra fonts."""
LOCK: Final = threading.Lock()
"""Lock that keeps threads from filling one cache folder twice."""
LABEL: Final = "C:/Windows/Fonts/segoeuib.ttf"
"""Typeface of the labels."""


def films():
    if not _FILMS:
        _FILMS.update(json.loads((HERE / "filmy.json").read_text(encoding="utf-8")))
    return _FILMS


_FILMS: Final = {}
"""Films read once from disk."""


def film(name):
    return films()[name]["mkv"]


def pairs(name):
    """File with the pairs of the film: the one made with Latin lines when it exists and is asked for by PARY."""
    new = HERE / os.environ.get("PARY", "pary") / f"{name}.json"
    return new if new.exists() else HERE / "pary" / f"{name}.json"


def today(name):
    return pysubs2.load(str(HERE / "dzis" / (name + ".ass")))


def spoken_free(subs):
    return [e for e in subs.events if e.type == "Dialogue"]


def fonts_of(name):
    """Fonts of the film, the owner's dialogue font and the extra ones, in one folder."""
    place = CACHE / ("fonts-" + name)
    with LOCK:
        if not (place / "gotowe").exists():
            place.mkdir(parents=True, exist_ok=True)
            for source in (films()[name]["fonts"], ROOT / "external/fonts/video"):
                for p in sorted(Path(source).iterdir()) if source else ():
                    if not (place / p.name).exists():
                        shutil.copy(p, place / p.name)
            (place / "gotowe").touch()
        from polka import SHELF, fonts
        for p in {Path(fonts()[n]["file"]) for names, _ in SHELF.values() for n in names}:
            if not (place / p.name).exists():
                shutil.copy(p, place / p.name)
    return place


def shifted(value):
    """The color that mpv shows for a color of a file marked TV.601 on a BT.709 film (checked against mpv)."""
    b, g, r = (int(value[k : k + 2], 16) for k in (0, 2, 4))
    y, cb, cr = 0.299 * r + 0.587 * g + 0.114 * b, -0.168736 * r - 0.331264 * g + 0.5 * b, 0.5 * r - 0.418688 * g - 0.081312 * b
    out = (y + 1.8556 * cb, y - 0.187324 * cb - 0.468124 * cr, y + 1.5748 * cr)
    return "".join(f"{min(255, max(0, round(v))):02X}" for v in out)


def as_in_player(subs):
    """The file with the colors that mpv would show; FFmpeg 9 dims every color when the file names a matrix."""
    subs = copy.deepcopy(subs)
    if subs.info.get("YCbCr Matrix") == "TV.601":
        for e in subs.events:
            if e.style != "Czysty":
                e.text = re.sub(r"(\\\d?c&H)([0-9A-Fa-f]{6})", lambda m: m[1] + shifted(m[2]), e.text)
        for key, s in subs.styles.items():
            if key != "Czysty":
                for field in ("primarycolor", "outlinecolor", "backcolor"):
                    c = getattr(s, field)
                    v = shifted(f"{c.b:02X}{c.g:02X}{c.r:02X}")
                    setattr(s, field, pysubs2.Color(int(v[4:], 16), int(v[2:4], 16), int(v[:2], 16), c.a))
    subs.info["YCbCr Matrix"] = "None"
    return subs


def frame(name, moment, subs=None, width=1920):
    """One frame of the film at 1080p, with the subtitles drawn when given; cached on disk."""
    text = as_in_player(subs).to_string("ass") if subs is not None else ""
    key = hashlib.sha1(f"{name}{moment:.3f}{width}{text}".encode()).hexdigest()[:16]
    out = CACHE / (key + ".png")
    if out.exists():
        return Image.open(out).convert("RGB")
    place = fonts_of(name)
    chain = f"scale={width}:-2:flags=lanczos"
    ass = CACHE / (key + ".ass")
    if subs is not None:
        ass.write_text(text, encoding="utf-8")
        chain += f",subtitles={ass.name}:fontsdir={place.name}"
    for pause in (0, 2, 6):
        time.sleep(pause)
        done = subprocess.run([FFMPEG, "-loglevel", "error", "-ss", f"{max(0.0, moment):.3f}", "-copyts", "-i", film(name), "-vf", chain, "-frames:v", "1", "-f", "image2pipe", "-c:v", "png", "-"], cwd=CACHE, capture_output=True)
        if done.stdout:
            break
    ass.unlink(missing_ok=True)
    if not done.stdout:
        raise RuntimeError(f"{name} {moment} code {done.returncode} " + done.stderr.decode(errors="replace")[:600])
    out.write_bytes(done.stdout)
    return Image.open(io.BytesIO(done.stdout)).convert("RGB")


def sheet(images, labels, columns, out, cell=640, quality=90):
    """Contact sheet with a label above every picture."""
    font = ImageFont.truetype(LABEL, 20)
    pictures = [i.resize((cell, round(i.height * cell / i.width)), Image.LANCZOS) for i in images]
    high = max(p.height for p in pictures) + 28
    rows = -(-len(pictures) // columns)
    page = Image.new("RGB", (columns * (cell + 6), rows * (high + 4)), (15, 15, 18))
    pen = ImageDraw.Draw(page)
    for n, (p, label) in enumerate(zip(pictures, labels)):
        x, y = (n % columns) * (cell + 6), (n // columns) * (high + 4)
        pen.text((x + 4, y), label, font=font, fill=(255, 220, 120))
        page.paste(p, (x, y + 28))
    page.save(out, quality=quality) if str(out).endswith("jpg") else page.save(out)
