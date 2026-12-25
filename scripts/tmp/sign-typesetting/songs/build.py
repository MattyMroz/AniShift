"""Prototype runner: real lyrics and pictures -> ASS files.

build.py cut                     cut the 3 test openings to work/<song>.mp4
build.py ass [effect ...]        write out/ass/<effect>-<song>.ass
build.py shots <effect> <song> <start> <step ms> <count> [crop height]
"""

from typing import Final
import os
import json
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT: Final = Path(__file__).parent
"""Root folder that the paths of this script start from."""
sys.path.insert(0, str(ROOT))
from songfx import song as fx
from songfx.character import SOUND_RATE, Character, choose, hear, measure
from songfx.color import PICTURE, PICTURE_MS, follow_scene
from songfx.voice import Canvas, parse_karaoke

BIG: Final = ROOT.parent
"""Folder above this script with the shared data."""
READY: Final = Path(os.environ["ANISHIFT_WORKSPACE_ROOT"]) / "ready"
"""Folder with the finished episodes."""
FF: Final = str(Path(__file__).resolve().parents[4] / "external/bin/ffmpeg/ffmpeg.exe")
"""FFmpeg binary of the project."""
WORK, OUT = ROOT / "work", ROOT / "out"
FONTS: Final = ROOT / "fonts-src"
"""Folder of the song typefaces."""
# name: file part, opening start, karaoke file, translation, clip start and end inside the opening
SONGS: Final = {
    "song-01": ("SERIES 01 - S04E17", 104.0809, "karaoke-id-01", "song-01-op2", 48.7, 83.7),
    "song-02": ("SERIES 02 - S02E09", 73.9801, "karaoke-id-02", "song-02-op1", 47.3, 80.3),
    "song-03": ("SERIES 03 - S02E09", 106.927, "karaoke-id-03", "song-03-op1-romaji", 59.9, 90.2),
    "song-04": ("SERIES 04 - S01E09", 1350.12, "karaoke-id-04", "song-04-ed1", 9.0, 40.6),
    "song-05": ("SERIES 05 - S02E13", 21.0391, "karaoke-id-05", "song-05-op1", 51.8, 82.0),
}
"""Songs: file part, opening start, karaoke file, translation and clip."""


def cut(name):
    part, at, _, _, a, b = SONGS[name]
    src = next(f for f in READY.glob("*.mkv") if part in f.name)
    subprocess.run([FF, "-v", "error", "-y", "-ss", f"{at + a:.3f}", "-t", f"{b - a:.3f}", "-i", src, "-map", "0:v:0", "-map", "0:a:0", "-sn", "-vf", "scale=1920:1080,format=yuv420p", "-c:v", "libx264", "-preset", "veryfast", "-crf", "12", "-c:a", "aac", "-b:a", "192k", "-ac", "2", WORK / f"{name}.mp4"], check=True)


def lyrics(name):
    """Lines of the clip, times in ms from the clip start."""
    _, _, km, tr, a, b = SONGS[name]
    if name == "song-01":
        song = next(s for s in json.loads((BIG.parent / "song-build/trial-nowy-tekst/171110.json").read_text(encoding="utf8"))["songs"] if s["name"] == "OP2")
        got = [(l["polish"], tuple(fx.Syllable(s, s + n) for s, n, _ in l["syllables"])) for l in song["lines"] if l["start_ms"] >= a * 1000 and l["end_ms"] <= (b + 0.5) * 1000]
        return timed(got, a)
    rows = json.loads((BIG / "judge-songs/tr" / f"{tr}.json").read_text(encoding="utf8"))["rows"]
    raw = {}
    for l in (BIG / "songs/data/km" / f"{km}.ass").read_text(encoding="utf-8-sig").splitlines():
        if l.startswith("Comment:"):
            p = l.split(",", 9)
            if p[8].strip().lower() == "karaoke":
                s, e = (round((int(x[0]) * 3600 + int(x[2:4]) * 60 + float(x[5:])) * 1000) for x in (p[1].strip(), p[2].strip()))
                raw[round(s / 1000, 2), re.sub(r"\{[^}]*\}", "", p[9]).strip()] = (p[9], s, e)
    got = []
    for s, e, romaji, polish in rows:
        if s >= a and e <= b + 0.5 and polish and polish not in {"Przykład, przykład"}:
            t, s0, e0 = raw[round(s, 2), romaji] if (round(s, 2), romaji) in raw else next(v for (_, r), v in raw.items() if r == romaji and abs(v[1] / 1000 - s) < 2.5)
            got.append((polish, parse_karaoke(t, s0, e0)))
    return timed(got, a)


def timed(got, a):
    """Give the lines their stay on the picture, counted from the clip start."""
    lines = []
    left = None
    for i, (polish, sung) in enumerate(got):
        after = got[i + 1][1][0].start if i + 1 < len(got) else None
        line = fx.plan(polish, sung, left, after)
        left = line.leave
        lines.append(fx.shift(line, -round(a * 1000)))
    return lines


def watch(name):
    """Colours in time and loudness of a clip, with the time they cost."""
    t0 = time.perf_counter()
    raw = subprocess.run([FF, "-v", "error", "-i", WORK / f"{name}.mp4", "-vf", f"fps={1000 / PICTURE_MS},scale={PICTURE[0]}:{PICTURE[1]}:flags=area", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, check=True).stdout
    t1 = time.perf_counter()
    scene = follow_scene(raw)
    t2 = time.perf_counter()
    sound = subprocess.run([FF, "-v", "error", "-i", WORK / f"{name}.mp4", "-vn", "-ac", "1", "-ar", str(SOUND_RATE), "-f", "s16le", "-"], capture_output=True, check=True).stdout
    loud, drive = hear(sound)
    return scene, loud, drive, (t1 - t0, t2 - t1, time.perf_counter() - t2)


def judge(name, mood=None):
    """Traits of a song, its own effect and energy."""
    scene, loud, drive, cost = watch(name)
    traits = measure([l.syllables for l in lyrics(name)], drive, scene, closing=name == "song-04")
    return scene, loud, traits, choose(traits, mood), cost


def write(effect_name, name, canvas=Canvas(1920, 1080)):
    scene, loud, _, (own, energy), _ = judge(name)
    effect = fx.EFFECTS[own if effect_name == "auto" else effect_name]
    font = fx.load_font(effect, energy, FONTS)
    lines = lyrics(name)
    song = Character(energy, loud)
    t0 = time.perf_counter()
    events = [e for line in lines for e in fx.line_events(line, effect, font, scene, song, canvas, 7)]
    t1 = time.perf_counter()
    text = fx.script(events, [font], canvas)
    path = OUT / "ass" / f"{effect_name}-{name}{'' if canvas.height == 1080 else f'-{canvas.height}'}.ass"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf8", newline="\n")
    print(path.name, len(lines), "lines", len(events), "events", f"{len(text) / 1e6:.2f} MB {t1 - t0:.2f} s")


def shots(effect, name, start, step, count, height=400, cols=3, out="shots.png", y=0):
    subprocess.run([FF, "-v", "error", "-y", "-ss", f"{start:.3f}", "-copyts", "-i", WORK / f"{name}.mp4", "-vf", f"ass=out/ass/{effect}-{name}.ass,select='gte(t,{start}+selected_n*{step / 1000})',crop=1920:{height}:0:{y},scale=960:-2,tile={cols}x{-(-count // cols)}", "-frames:v", "1", "-fps_mode", "passthrough", f"work/{out}"], check=True, cwd=ROOT)


if __name__ == "__main__":
    cmd, *a = sys.argv[1:]
    if cmd == "cut":
        for n in a or SONGS:
            cut(n)
    if cmd == "ass":
        for e in a or fx.EFFECTS:
            for n in SONGS:
                write(e, n)
    if cmd == "shots":
        shots(a[0], a[1], float(a[2]), float(a[3]), int(a[4]), int(a[5]) if len(a) > 5 else 400, int(a[6]) if len(a) > 6 else 3, a[7] if len(a) > 7 else "shots.png")
    if cmd == "traits":
        for n in a or SONGS:
            scene, _, traits, own, cost = judge(n)
            print(n, traits, own, "cost s", [round(c, 2) for c in cost])
            print("   ", " ".join(f"{t / 1000:.1f}:{p.main * 360:.0f}/{p.accent * 360:.0f}/{p.backdrop:.2f}" for t, p in scene.keys))
