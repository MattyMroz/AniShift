"""Cut a film of the same scenes under today's and the new subtitles, one above the other, with sound."""

from typing import Final
import subprocess

from collage import BAD, SERIES_A, GOOD, SERIES_B
from extract import READY, ROOT, WORK
from look import FFMPEG, prepare
from pairing import folder_like
from PIL import Image, ImageDraw, ImageFont

SERIES_D: Final = "SERIES D - S02E"
"""Start of the file names of one more series, to be filled in."""
SCENES: Final = [
    (SERIES_A, "12", 1208.9, 1221.0, GOOD, "opis sceny 1"),
    (SERIES_A, "12", 378.9, 381.9, GOOD, "opis sceny 2"),
    (SERIES_A, "12", 998.6, 1001.8, GOOD, "opis sceny 3"),
    (SERIES_B, "11", 769.4, 776.0, GOOD, "opis sceny 4"),
    (SERIES_A, "08", 276.1, 278.9, GOOD, "opis sceny 5"),
    (SERIES_A, "09", 229.8, 233.2, GOOD, "opis sceny 6"),
    (SERIES_A, "10", 248.9, 252.2, GOOD, "opis sceny 7"),
    (SERIES_D, "12", 1281.2, 1286.6, GOOD, "opis sceny 8"),
    (SERIES_A, "12", 1397.6, 1400.8, BAD, "opis sceny 9"),
]
"""Scenes of the film: source, times, verdict or label and note."""
WIDE, TALL, STRIP = 1440, 810, 64
FONT: Final = ImageFont.truetype("C:/Windows/Fonts/segoeuib.ttf", 40)
"""Typeface of the captions."""


def strip(target, parts):
    page = Image.new("RGB", (WIDE, STRIP), "#151515")
    draw, x = ImageDraw.Draw(page), 16
    for text, color in parts:
        draw.text((x, 5), text, font=FONT, fill=color)
        x += draw.textlength(text, font=FONT) + 18
    page.save(target)


def main():
    listing = []
    strip(WORK / "strip-today.png", [("DZIŚ", "#dddddd")])
    for number, (series, episode, start, end, (verdict, color), text) in enumerate(SCENES):
        out = prepare(folder_like(series + episode))
        video = next(path for path in READY.glob("*.mkv") if path.name.startswith(series + episode))
        strip(WORK / f"strip-{number}.png", [("PO ZMIANIE", "#dddddd"), (f"{number + 1}. {verdict}:", color), (text, "white")])
        part = WORK / f"clip-{number}.mp4"
        graph = (f"[0:v:0]trim=start={start}:end={end},split[a][b];"
                 + "".join(f"[{source}]ass={script}:fontsdir=fonts,setpts=PTS-STARTPTS,scale={WIDE}:{TALL}:flags=lanczos,setsar=1[{name}];" for source, script, name in (("a", "today.ass", "top"), ("b", "after.ass", "low")))
                 + "[1:v]setsar=1,format=yuv420p[s1];[2:v]setsar=1,format=yuv420p[s2];[s1][top][s2][low]vstack=4:shortest=1[v];"
                 + f"[0:a:0]atrim=start={start}:end={end},asetpts=PTS-STARTPTS,aresample=48000[snd]")
        subprocess.run([FFMPEG, "-v", "error", "-y", "-copyts", "-ss", f"{start - 0.5:.3f}", "-t", f"{end - start + 1:.3f}", "-i", video, "-loop", "1", "-r", "24000/1001", "-i", WORK / "strip-today.png",
                        "-loop", "1", "-r", "24000/1001", "-i", WORK / f"strip-{number}.png", "-filter_complex", graph, "-map", "[v]", "-map", "[snd]", "-t", f"{end - start:.3f}", "-r", "24000/1001",
                        "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p", "-threads", "4", "-c:a", "aac", "-ac", "2", "-b:a", "160k", part], check=True, cwd=out)
        listing.append(f"file '{part.name}'")
    (WORK / "clips.txt").write_text("\n".join(listing), encoding="utf-8")
    target = ROOT / "scripts/tmp/raport/68-szyldy-ze-sciezki.mp4"
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "concat", "-i", "clips.txt", "-c", "copy", "-movflags", "+faststart", target], check=True, cwd=WORK)
    print(target, round(sum(end - start for _, _, start, end, _, _ in SCENES), 1), "s")


if __name__ == "__main__":
    main()
