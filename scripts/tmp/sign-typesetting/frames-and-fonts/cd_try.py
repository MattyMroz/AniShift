"""C: the one gradient list with and without parts. D: plain white captions tinted from the picture under them."""
import collections, colorsys, json, random, re
import numpy as np
import pysubs2
import lab
lab.quiet()
from anishift.services.subtitles import parts as P, service, visible_text
from anishift.services.subtitles.geometry import RenderProfile, screen_rects
from anishift.services.fonts import FontIndex, system_font_paths

# C
split, texts, product, lost = lab.load("047.ass")
lines = ["Przykładowy wiersz OK", "1000 jenów/h", "Drugi przykład", "+ Trzeci przykładowy dopisek"]
order = next(k for k, e in enumerate(e for e in split.subs if e.type == "Dialogue") if visible_text(e.text).startswith("Example line OK"))
(lab.HERE / "c-old").mkdir(exist_ok=True); (lab.HERE / "c-new").mkdir(exist_ok=True)
lab.lay("047.ass", split, texts | {order: " ".join(lines)}).subs.save(str(lab.HERE / "c-old/047.ass"))
real = P.has_tags_inside_words
P.has_tags_inside_words = lambda t: False
lab.lay("047.ass", split, texts | {order: "\n".join(lines)}).subs.save(str(lab.HERE / "c-new/047.ass"))
P.has_tags_inside_words = real

# D
white = [w for w in json.loads((lab.HERE / "white.json").read_text(encoding="utf-8")) if not w["placed"] and w["style"] not in ("Creditsv2", "Illustration_by_") and "sing" not in w["style"] and w["polish"] != w["source"] and "Redakcja" not in w["polish"] and w["end"] - w["start"] > 1000]
rnd = random.Random(3); by = collections.defaultdict(list)
for w in white: by[w["file"]].append(w)
files = sorted(by); rnd.shuffle(files)
picked = [rnd.choice(by[f]) for f in files[:14]]
(lab.HERE / "tint").mkdir(exist_ok=True); rows = []
for w in picked:
    subs = pysubs2.load(str(lab.HERE / "base" / w["file"])); e = subs[w["i"]]
    profile = RenderProfile.from_subs(subs, FontIndex.build(tuple((lab.folder(w["file"]) / "all").iterdir()), system_font_paths()))
    r = screen_rects(e, e.text, profile)[0]; k = 1920 / profile.play_res_x
    picture = lab.frame(w["file"], min((w["start"] + w["end"]) / 2000, w["start"] / 1000 + 2.5))
    region = np.asarray(picture.crop([round(v * k) for v in (max(0, r.left - 20), max(0, r.top - 10), r.right + 20, r.bottom + 10)]).resize((80, 30)).convert("HSV"), float).reshape(-1, 3) / 255
    weight = region[:, 1] * region[:, 2] + 1e-3
    angle = np.angle((weight * np.exp(2j * np.pi * region[:, 0])).sum()) / (2 * np.pi) % 1
    sat = float((region[:, 1] * weight).sum() / weight.sum())
    code = lambda h, s, v: "&H%02X%02X%02X&" % tuple(round(255 * c) for c in reversed(colorsys.hsv_to_rgb(h, s, v)))
    e.text = "{\\1c" + code(angle, min(0.18, sat / 2), 1.0) + "\\3c" + code(angle, min(0.85, sat * 1.2), 0.25) + "\\shad0}" + e.text
    subs.save(str(lab.HERE / "tint" / w["file"]))
    rows.append(w | {"font": "tint"})
(lab.HERE / "tintchanged.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
print("white unplaced captions", len(white), "tinted", len(rows))
