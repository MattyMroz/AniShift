"""Size of the new files, and whether mpv draws the heaviest text in time: gladko.py <label>

mpv decodes ten seconds around the text and burns the subtitles in without a window; the time with the new file is compared with today's file.
"""
from typing import Final
import json
import subprocess
import sys
import time

import baza

MPV: Final = str(baza.Path.home() / "Videos/mpv/mpv.com")
"""Player used to time the drawing."""
label = sys.argv[1]
rows = [r for r in json.loads((baza.HERE / f"wynik-{label}.json").read_text(encoding="utf-8"))["rows"] if r["rung"] < 4]
grown = []
for name in sorted({r["film"] for r in rows}):
    old, new = (baza.HERE / "dzis" / f"{name}.ass").stat().st_size, (baza.HERE / f"nowe-{label}" / f"{name}.ass").stat().st_size
    grown.append((new - old, old, new, name))
grown.sort()
print("films", len(grown), "added KB: middle", round(grown[len(grown) // 2][0] / 1024), "most", round(grown[-1][0] / 1024), grown[-1][1:], "for a text", round(sum(g[0] for g in grown) / len(rows) / 1024, 1))
heavy = sorted((r for r in rows if r.get("cost")), key=lambda r: -r["cost"][1])[:2]
for r in heavy:
    print("heavy:", r["film"], r["row"], r["pl"][:40], "events", r["cost"][0], "KB", round(r["cost"][1] / 1024), "t", r["t"])
    start = max(0.0, r["span"][0] - 0.5)
    long = min(10.0, r["span"][1] - r["span"][0] + 1)
    for title, path in (("without subtitles", None), ("today", baza.HERE / "dzis" / f"{r['film']}.ass"), ("new", baza.HERE / f"nowe-{label}" / f"{r['film']}.ass"), ("today", baza.HERE / "dzis" / f"{r['film']}.ass"), ("new", baza.HERE / f"nowe-{label}" / f"{r['film']}.ass")):
        command = [MPV, "--no-config", "--no-audio", "--really-quiet", "--hwdec=no", f"--start={start:.2f}", f"--length={long:.2f}", f"--sub-fonts-dir={baza.fonts_of(r['film'])}", "--sid=no" if path is None else "--sid=1", "--vf=sub" if path else "--vf=", "--o=NUL", "--of=null", "--ovc=wrapped_avframe", baza.film(r["film"])]
        if path:
            command[-1:-1] = ["--no-sub-auto", f"--sub-files={path}"] if False else [f"--sub-file={path}", "--subs-with-matching-audio=no"]
        began = time.time()
        done = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace")
        print(f"  {title:18} {time.time() - began:5.1f} s for {long:.1f} s of film, code {done.returncode}", (done.stdout + done.stderr).strip()[:200])
