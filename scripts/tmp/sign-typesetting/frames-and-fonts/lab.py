"""Shared bench: episodes, Polish texts taken from the finished products, fonts and the layout of the checked-out code."""
from typing import Final
import json, re, sys, hashlib
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
SCRATCH: Final = Path(__file__).resolve().parents[2]
"""Folder above this script with the shared data."""
PARTS: Final = SCRATCH / "sign-parts"
"""Folder with the source tracks and their index."""
HERE: Final = Path(__file__).resolve().parent
"""Folder of this script."""
OUT: Final = HERE.parent / "signs"
"""Folder of the laid-out files."""
ROOT: Final = Path(__file__).resolve().parents[4]
"""Root folder that the paths of this script start from."""
OFFICINA: Final = ROOT / "external/fonts/video/ITC Officina Sans Std PL - Bold.ttf"
"""Typeface of the dialogue."""
FFMPEG: Final = str(ROOT / "external/bin/ffmpeg/ffmpeg.exe")
"""FFmpeg binary of the project."""
FILMS: Final = HERE / "films"
"""Work folders of the films."""
LOCK: Final = __import__("threading").Lock()
"""Lock that keeps threads from filling one cache folder twice."""


def index():
    return json.loads((PARTS / "src/index.json").read_text(encoding="utf-8"))


def film(name):
    return Path(index()[name]["mkv"])


def answers(name):
    path = PARTS / "work" / f"answers-{name[:3]}.json"
    return json.loads(path.read_text(encoding="utf-8"))[name] if path.exists() else []


def folder(name):
    """Work folder of a film with its attached fonts extracted once."""
    import shutil, subprocess
    place = FILMS / name[:3]
    if not (place / "fonts").is_dir():
        (place / "fonts").mkdir(parents=True)
        subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-dump_attachment:t", "", "-i", str(film(name)), "-t", "0", "-f", "null", "-"], cwd=place / "fonts", capture_output=True)
        (place / "all").mkdir()
        for p in (place / "fonts").iterdir():
            shutil.copy(p, place / "all" / p.name)
        for p in OFFICINA.parent.glob("*.ttf"):
            shutil.copy(p, place / "all" / p.name)
    return place


def quiet():
    from loguru import logger
    logger.remove()


def load(name):
    """Return the split source, the Polish text per Dialogue index and the finished product."""
    from anishift.services.subtitles import load_subtitles, sign_parts, split_subtitles, visible_text
    subs = load_subtitles(PARTS / "src" / name)
    split = split_subtitles(subs, kind="ass")
    product = load_subtitles(film(name).with_suffix(".pl.ass"))
    ours = [e for e in subs.events if e.type == "Dialogue"]
    theirs = [e for e in product.events if e.type == "Dialogue"]
    texts, lost = {}, []
    pairs = matched(ours, theirs)
    extra = json.loads((HERE / "extra.json").read_text(encoding="utf-8")) if (HERE / "extra.json").exists() else {}
    if pairs:
        known = {}
        for order, kind, source, text in answers(name):
            known.setdefault(order, []).append(text)
        known = {visible_text(ours[o].text): v[0] if len(v) == 1 else "\n".join(" ".join(t.split()) for t in v) for o, v in known.items()}
        for i, a in enumerate(ours):
            b = pairs.get(i)
            if b is None or visible_text(a.text) in known:
                said = known.get(visible_text(a.text)) or extra.get(visible_text(a.text))
                if said:
                    texts[i] = said
                elif split.decisions[i] == "displayed" and visible_text(a.text).strip():
                    lost.append(i)
                continue
            shown = visible_text(b.text)
            parts = sign_parts(a, subs.styles.get(a.style)) if split.decisions[i] == "displayed" else (a,)
            if len(parts) > 1:
                mine = sign_parts(b, product.styles.get(b.style))
                if visible_text(a.text) in extra:
                    texts[i] = extra[visible_text(a.text)]
                elif len(mine) == len(parts):
                    texts[i] = "\n".join(" ".join(visible_text(p.text).split()) for p in mine)
                elif visible_text(a.text) in known and known[visible_text(a.text)].count("\n") == len(parts) - 1:
                    texts[i] = known[visible_text(a.text)]
                else:
                    lost.append(i)
                    texts[i] = " ".join(shown.split())
            else:
                texts[i] = " ".join(shown.split())
    return split, texts, product, lost


def matched(ours, theirs):
    """Pair the source events with the product events by time, in file order, then the rest by the nearest time."""
    import difflib
    from anishift.services.subtitles.text import is_drawing
    if len(ours) == len(theirs):
        return dict(enumerate(theirs))
    key = lambda e: (e.start, e.end, is_drawing(e.text))
    pairs = {}
    for a, b, n in difflib.SequenceMatcher(None, [key(e) for e in ours], [key(e) for e in theirs], autojunk=False).get_matching_blocks():
        pairs |= {a + k: theirs[b + k] for k in range(n)}
    used = {id(e) for e in pairs.values()}
    for i, e in enumerate(ours):
        if i in pairs:
            continue
        near = [t for t in theirs if id(t) not in used and is_drawing(t.text) == is_drawing(e.text) and abs(t.start - e.start) <= 150 and abs(t.end - e.end) <= 400 and t.style.split(" (dialog")[0] == e.style]
        if near:
            pairs[i] = near[0]
            used.add(id(near[0]))
    return pairs


def lay(name, split, texts, **more):
    from anishift.services.fonts import system_font_paths
    from anishift.services.subtitles import FontSources, layout_translated
    from anishift.services.subtitles.restyle import DialogueFont
    fonts = tuple((folder(name) / "fonts").iterdir())
    return layout_translated(split, texts, fonts=FontSources(fonts, system_font_paths()), dialogue_font=DialogueFont.from_file(OFFICINA), **more)


def frame(name, moment, ass=None, fonts="all", width=1920, out=None):
    """One frame of the film, with the file drawn on it when given, as an RGB picture."""
    import io, shutil, subprocess
    from PIL import Image
    place = folder(name)
    chain = f"scale={width}:-2"
    if ass is not None:
        key = hashlib.sha1(str(ass).encode()).hexdigest()[:10] + ".ass"
        with LOCK:
            stamp = Path(ass).stat().st_mtime
            if not (place / key).exists() or (place / key).stat().st_mtime != stamp:
                shutil.copy2(ass, place / key)
        chain = f"subtitles={key}:fontsdir={fonts}," + chain
    done = subprocess.run([FFMPEG, "-loglevel", "error", "-ss", f"{max(0.0, moment):.3f}", "-copyts", "-i", str(film(name)), "-vf", chain, "-frames:v", "1", "-f", "image2pipe", "-c:v", "png", "-"], cwd=place, capture_output=True)
    if not done.stdout:
        raise RuntimeError(done.stderr.decode(errors="replace")[:500])
    return Image.open(io.BytesIO(done.stdout)).convert("RGB")
