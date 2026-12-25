"""Crop the picture under each panel, bare and with today's text, into sheets."""
import json, sys
from concurrent.futures import ThreadPoolExecutor
from PIL import Image, ImageDraw
import lab
rows = [r for r in json.loads((lab.HERE / "drawings.json").read_text(encoding="utf-8")) if r["box"] and r["texts"]]


def one(r):
    b, (cw, ch) = r["box"], r["canvas"]
    m = (r["start"] + r["end"]) / 2000
    k = 1920 / cw
    pad = 26
    crop = tuple(round(v * k) for v in (max(0, b[0] - pad), max(0, b[1] - pad), min(cw, b[2] + pad), min(ch, b[3] + pad)))
    a = lab.frame(r["file"], m).crop(crop); c = lab.frame(r["file"], m, lab.HERE / "base" / r["file"]).crop(crop)
    s = Image.new("RGB", (a.width * 2 + 8, a.height + 22), (0, 0, 0))
    ImageDraw.Draw(s).text((4, 4), f"{r['file'][:3]} {r['i']} {m:.1f}s", fill=(255, 255, 0))
    s.paste(a, (0, 22)); s.paste(c, (a.width + 8, 22))
    s.save(lab.HERE / "looks" / f"{r['file'][:3]}-{r['i']}.png")
    return s


(lab.HERE / "looks").mkdir(exist_ok=True)
for n in {r["file"] for r in rows}: lab.folder(n)
with ThreadPoolExecutor(5) as pool:
    done = list(pool.map(one, rows))
per = 16
for p in range(0, len(done), per):
    part = [d.resize((d.width // 2, d.height // 2)) for d in done[p:p + per]]
    w, h = max(d.width for d in part), max(d.height for d in part)
    sheet = Image.new("RGB", (w * 2 + 10, (h + 4) * ((len(part) + 1) // 2)), (60, 0, 60))
    for i, d in enumerate(part):
        sheet.paste(d, ((i % 2) * (w + 10), (i // 2) * (h + 4)))
    sheet.save(lab.HERE / "looks" / f"sheet{p // per}.png"); print(sheet.size)
