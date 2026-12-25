"""Final films: render.py clips [effect] | sheets | film"""

from typing import Final
import subprocess
import sys
from pathlib import Path

import build
from build import FF, OUT, ROOT, WORK

SONGS: Final = ("song-01", "song-02", "song-03")
"""Songs of the final films."""
TITLES: Final = {"fajerwerki": "1. Fajerwerki", "krysztal": "2. Kryształ", "kwiaty": "3. Kwiaty"}
"""Label of each effect."""
VIDEO: Final = ["-c:v", "h264_nvenc", "-preset", "p7", "-tune", "hq", "-multipass", "fullres", "-rc", "vbr", "-b:v", "4.7M", "-maxrate", "11M", "-bufsize", "18M", "-spatial-aq", "1", "-temporal-aq", "1", "-rc-lookahead", "32", "-bf", "3", "-pix_fmt", "yuv420p"]
"""Encoder options of the picture."""
SOUND: Final = ["-c:a", "aac", "-b:a", "160k", "-ac", "2", "-movflags", "+faststart"]
"""Encoder options of the sound."""


def run(*args):
    subprocess.run([FF, "-v", "error", "-y", *map(str, args)], check=True, cwd=ROOT)


def clip(effect, song):
    run("-i", WORK / f"{song}.mp4", "-vf", f"ass=out/ass/{effect}-{song}.ass", *VIDEO, *SOUND, OUT / f"{effect}-{song}.mp4")
    print(effect, song, round((OUT / f"{effect}-{song}.mp4").stat().st_size / 1e6, 1), "MB")


def caption(n, text):
    path = WORK / f"caption{n}.ass"
    path.write_text(
        "[Script Info]\nScriptType: v4.00+\nPlayResX: 1920\nPlayResY: 1080\n\n[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        "Style: C,Segoe UI Semibold,46,&H00FFFFFF,&H00FFFFFF,&H40000000,&H60000000,0,0,0,0,100,100,0,0,3,14,0,1,60,60,60,1\n\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        f"Dialogue: 0,0:00:00.00,0:01:00.00,C,,0,0,0,,{text}\n",
        encoding="utf8",
    )
    return f"work/caption{n}.ass"


def film():
    parts = [(e, "song-01", 22.0, 13.0, f"{t}  (ta sama piosenka)") for e, t in TITLES.items()]
    for song, start, length, what in (("song-05", 7.0, 12.0, "Szybka i jasna"), ("song-04", 0.2, 12.6, "Spokojny ending")):
        own = build.judge(song)[3][0]
        parts.append((own, song, start, length, f"{what}: program sam wybrał „{TITLES[own][3:]}”"))
    names = []
    for i, (effect, song, start, length, text) in enumerate(parts):
        name = WORK / f"film{i}.mp4"
        look = f"ass=out/ass/{effect}-{song}.ass,ass={caption(i, text)}:original_size=1920x1080,trim={start}:{start + length},setpts=PTS-STARTPTS,fps=24000/1001,fade=in:0:8,fade=out:st={length - 0.35}:d=0.35"
        run("-i", WORK / f"{song}.mp4", "-filter_complex", f"[0:v]{look}[v];[0:a]atrim={start}:{start + length},asetpts=PTS-STARTPTS,afade=in:d=0.2,afade=out:st={length - 0.4}:d=0.4,aresample=48000[a]", "-map", "[v]", "-map", "[a]", *VIDEO, "-b:v", "4.1M", *SOUND, name)
        names.append(name)
    (WORK / "film.txt").write_text("".join(f"file '{n.name}'\n" for n in names))
    run("-f", "concat", "-i", "work/film.txt", "-c", "copy", "-movflags", "+faststart", OUT / "porownanie.mp4")
    print("porownanie", round((OUT / "porownanie.mp4").stat().st_size / 1e6, 1), "MB")


def sheets():
    """Entry, singing and exit of one line on every song: 5 moments in a column, a song per column."""
    for effect in TITLES:
        names = []
        for c, (song, index) in enumerate((("song-01", 8), ("song-02", 2), ("song-03", 4))):
            line = build.lyrics(song)[index]
            a, b = line.start / 1000, line.end / 1000
            leave = line.leave / 1000
            for r, t in enumerate((a - 0.05, a + 0.25 * (b - a), a + 0.55 * (b - a), a + 0.9 * (b - a), leave + 0.28)):
                name = WORK / f"sheet{c}{r}.png"
                run("-ss", f"{t:.3f}", "-copyts", "-i", WORK / f"{song}.mp4", "-vf", f"ass=out/ass/{effect}-{song}.ass,crop=1920:620:0:0,scale=1100:-2:flags=lanczos", "-frames:v", "1", name)
                names.append((name, c, r))
        inputs = [x for n, _, _ in names for x in ("-i", n)]
        run(*inputs, "-filter_complex", f"xstack=inputs={len(names)}:layout={'|'.join(f'{c * 1106}_{r * 362}' for _, c, r in names)}", "-frames:v", "1", OUT / f"{effect}.png")


if __name__ == "__main__":
    what, *rest = sys.argv[1:]
    if what == "clips":
        for e in rest or TITLES:
            for s in SONGS:
                clip(e, s)
    if what == "sheets":
        sheets()
    if what == "film":
        film()
