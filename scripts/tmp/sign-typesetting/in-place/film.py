"""One film of the best stretches of an episode, today above and new below: film.py <label> <film> <out.mp4> [most seconds]"""
import json
import subprocess
import sys

import baza
from PIL import Image, ImageDraw, ImageFont

BEFORE, AFTER = 0.5, 0.4


def stretches(rows, most):
    """Joined windows around the changed texts, the densest first, back in the order of the episode."""
    windows = []
    for a, b in sorted((max(0.0, r["span"][0] - BEFORE), min(r["span"][1], r["span"][0] + 4.5) + AFTER) for r in rows):
        if windows and a - windows[-1][1] < 0.8:
            windows[-1] = [windows[-1][0], max(windows[-1][1], b), windows[-1][2] + 1]
        else:
            windows.append([a, b, 1])
    out, total = [], 0.0
    for w in sorted(windows, key=lambda w: -w[2] / (w[1] - w[0])):
        if total + w[1] - w[0] <= most:
            out.append(w)
            total += w[1] - w[0]
    return sorted(out)


if __name__ == "__main__":
    label, name, target = sys.argv[1:4]
    most = float(sys.argv[4]) if len(sys.argv) > 4 else 58.0
    rows = [r for r in json.loads((baza.HERE / f"wynik-{label}.json").read_text(encoding="utf-8"))["rows"] if r["film"] == name and r["rung"] < 4]
    place = baza.fonts_of(name)
    for kind, path in (("dzis", baza.HERE / "dzis" / f"{name}.ass"), ("nowe", baza.HERE / f"nowe-{label}" / f"{name}.ass")):
        subs = baza.pysubs2.load(str(path))
        if kind == "nowe" and subs.info.get("YCbCr Matrix") == "TV.601":
            for e in subs.events:
                if e.style == "Czysty":
                    e.text = baza.re.sub(r"(\\\d?c&H)([0-9A-Fa-f]{6})", lambda m: m[1] + baza.shifted(m[2]), e.text)
        (baza.CACHE / f"film-{kind}.ass").write_text(baza.as_in_player(subs).to_string("ass"), encoding="utf-8")
        tag = Image.new("RGBA", (150, 44), (0, 0, 0, 170))
        ImageDraw.Draw(tag).text((12, 0), "DZIŚ" if kind == "dzis" else "NOWE", font=ImageFont.truetype(baza.LABEL, 32), fill=(255, 214, 102))
        tag.save(baza.CACHE / f"film-{kind}.png")
    parts = stretches(rows, most)
    for n, (a, b, _) in enumerate(parts):
        graph = (f"[0:v]scale=1920:1080:flags=lanczos,split[x][y];[x]subtitles=film-dzis.ass:fontsdir={place.name},scale=1280:720[t];[y]subtitles=film-nowe.ass:fontsdir={place.name},scale=1280:720[n];"
                 "[t][1:v]overlay=8:8[t2];[n][2:v]overlay=8:8[n2];[t2][n2]vstack,setpts=PTS-STARTPTS,format=yuv420p[v];[0:a:0]asetpts=PTS-STARTPTS,aformat=channel_layouts=stereo:sample_rates=48000[a]")
        subprocess.run([baza.FFMPEG, "-y", "-loglevel", "error", "-ss", f"{a:.3f}", "-t", f"{b - a:.3f}", "-copyts", "-i", baza.film(name), "-i", "film-dzis.png", "-i", "film-nowe.png", "-filter_complex", graph, "-map", "[v]", "-map", "[a]",
                        "-c:v", "libx264", "-crf", "21", "-preset", "fast", "-r", "24000/1001", "-c:a", "aac", "-b:a", "128k", f"film-{n}.mp4"], cwd=baza.CACHE, check=True)
    (baza.CACHE / "film.txt").write_text("".join(f"file 'film-{n}.mp4'\n" for n in range(len(parts))), encoding="utf-8")
    subprocess.run([baza.FFMPEG, "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", "film.txt", "-c", "copy", "-movflags", "+faststart", target], cwd=baza.CACHE, check=True)
    print(len(parts), "stretches", round(sum(b - a for a, b, _ in parts), 1), "s, changed texts inside", sum(w[2] for w in parts), "of", len(rows))
