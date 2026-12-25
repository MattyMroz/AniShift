"""Compare the English track with the release's own human Polish track: sign fonts and panel sizes."""
from typing import Final
import collections, json, re, subprocess
from concurrent.futures import ThreadPoolExecutor
import lab
lab.quiet()
import pysubs2
from anishift.services.subtitles import fitting as F
from anishift.services.subtitles.geometry import RenderProfile
from anishift.services.subtitles.text import is_drawing, visible_text

PROBE: Final = lab.FFMPEG.replace("ffmpeg.exe", "ffprobe.exe")
"""FFprobe binary beside FFmpeg."""
out = lab.HERE / "human"; out.mkdir(exist_ok=True)


def extract(name):
    f = str(lab.film(name))
    said = subprocess.run([PROBE, "-v", "error", "-select_streams", "s", "-show_entries", "stream=index,codec_name:stream_tags=language", "-of", "csv=p=0", f], capture_output=True, text=True).stdout.split()
    track = [l.split(",")[0] for l in said if l.split(",")[1:] == ["ass", "pol"]]
    if not track: return name, False
    if not (out / name).exists():
        subprocess.run([lab.FFMPEG, "-y", "-loglevel", "error", "-i", f, "-map", f"0:{track[0]}", "-c", "copy", str(out / name)], capture_output=True)
    return name, True


with ThreadPoolExecutor(4) as pool:
    has = [n for n, ok in pool.map(extract, [n for n in lab.index() if lab.film(n).exists()]) if ok]
signs = json.loads((lab.HERE / "signs.json").read_text(encoding="utf-8"))
font = lambda subs, e: (re.findall(r"\\fn([^\\}]+)", e.text) or [subs.styles[e.style].fontname if e.style in subs.styles else "?"])[0]
pairs, sizes = collections.Counter(), collections.Counter()
examples = []
for name in has:
    a, b = pysubs2.load(str(lab.PARTS / "src" / name)), pysubs2.load(str(out / name))
    by = collections.defaultdict(list)
    for e in b:
        if e.type == "Dialogue": by[e.start, e.end, is_drawing(e.text)].append(e)
    pos = lambda e: tuple(re.findall(r"\\pos\(([^)]*)\)", e.text)[:1])
    pa, pb = RenderProfile.from_subs(a, None), RenderProfile.from_subs(b, None)
    mine = {s["i"] for s in signs if s["file"] == name and not s["sung"]}
    for i, e in enumerate(a):
        if e.type != "Dialogue": continue
        same = [x for x in by.get((e.start, e.end, is_drawing(e.text)), []) if x.style == e.style]
        near = [x for x in same if pos(x) == pos(e)] or (same if len(same) == 1 else [])
        if is_drawing(e.text):
            if not near: sizes["no match"] += 1; continue
            p, q = F._panel(i, e, pa), F._panel(i, near[0], pb)
            if p is None or q is None: continue
            w, v = p.rect.right - p.rect.left, q.rect.right - q.rect.left
            sizes["same" if abs(v / w - 1) < .02 else "wider" if v > w else "narrower"] += 1
            examples.append((name, i, round(w), round(v)))
        elif i in mine and near:
            f, g = font(a, e), font(b, near[0])
            pairs[f, "kept" if f == g else g] += 1
print("films with a human Polish ASS track", len(has))
print("panels", sizes, [x for x in examples if abs(x[2] - x[3]) > 2][:25])
print("sign fonts kept", sum(v for k, v in pairs.items() if k[1] == "kept"), "changed", sum(v for k, v in pairs.items() if k[1] != "kept"))
for k, v in pairs.most_common(20): print("  ", v, k)
