"""Cut a short film of the scenes with added signs, with sound and a verdict in the corner."""

from typing import Final
import subprocess

from common import FFMPEG, ROOT, WORK, video_of

SCENES: Final = [
    ("series-24", 1002.4, 1006.9, "1. DOBRY"),
    ("series-09", 171.6, 176.4, "2. DOBRY"),
    ("series-09", 634.0, 637.0, "3. DOBRY"),
    ("series-09", 339.2, 345.5, "4. ZNOŚNY"),
    ("series-09", 1400.6, 1407.6, "5. ZNOŚNY"),
    ("series-09", 293.2, 298.1, "6. ZŁY"),
    ("series-24", 34.6, 37.7, "7. ZŁY"),
]
"""Scenes of the film: source, times, verdict or label and note."""


def stamp(at):
    return f"{int(at // 3600)}:{int(at // 60 % 60):02d}:{at % 60:05.2f}"


folder = WORK / "render"
listing = []
for number, (name, start, end, label) in enumerate(SCENES):
    script = (folder / f"after-{name}.ass").read_text(encoding="utf-8-sig")
    height = 360 / 1080
    script += (f"\nDialogue: 9,{stamp(start - 1)},{stamp(end + 1)},AutoSign,,0,0,0,,{{\\an7\\pos({36 * height:.1f},{30 * height:.1f})\\fnSegoe UI Semibold\\fs{66 * height:.1f}"
               f"\\bord{5 * height:.1f}\\3c&H000000&\\1c&H50D0F0&}}{label}\n")
    (folder / "clip.ass").write_text(script, encoding="utf-8-sig", newline="\n")
    part = folder / f"clip-{number}.mp4"
    subprocess.run(
        [FFMPEG, "-v", "error", "-y", "-copyts", "-ss", f"{start - 0.5:.3f}", "-t", f"{end - start + 1:.3f}", "-i", video_of(name),
         "-filter_complex", f"[0:v:0]ass=clip.ass:fontsdir=fonts,trim=start={start}:end={end},setpts=PTS-STARTPTS[v];"
         f"[0:a:0]atrim=start={start}:end={end},asetpts=PTS-STARTPTS,aresample=48000[a]",
         "-map", "[v]", "-map", "[a]", "-r", "24000/1001", "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv", "-c:a", "aac", "-ac", "2", "-b:a", "160k", part],
        check=True, cwd=folder)
    listing.append(f"file '{part.name}'")
(folder / "clips.txt").write_text("\n".join(listing), encoding="utf-8")
target = ROOT / "scripts/tmp/raport/63-typesetting.mp4"
subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "concat", "-i", "clips.txt", "-c", "copy", "-movflags", "+faststart", target], check=True, cwd=folder)
print(target, round(sum(end - start for _, start, end, _ in SCENES), 1), "s")
