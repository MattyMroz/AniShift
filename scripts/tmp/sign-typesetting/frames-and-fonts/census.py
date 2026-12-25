"""Count drawings, sign fonts and plain white signs on the corpus: census.py <laid-out folder>"""
import collections, json, re, sys
from pathlib import Path
import lab

lab.quiet()
import pysubs2
from anishift.services.fonts import FontIndex, polish_missing, read_faces, system_font_paths
from anishift.services.subtitles import fitting as F, sign_parts, split_subtitles, load_subtitles
from anishift.services.subtitles.geometry import RenderProfile, measure_text, screen_rects
from anishift.services.subtitles.text import is_drawing, is_karaoke, visible_text
from anishift.services.subtitles.classifier import sung

base = Path(sys.argv[1])
system = system_font_paths()
rows, signs = [], []
why = collections.Counter()
for name in sorted(p.name for p in base.glob("*.ass")):
    source = load_subtitles(lab.PARTS / "src" / name)
    target = load_subtitles(base / name)
    split = split_subtitles(source, kind="ass")
    fonts = [p for p in (lab.folder(name) / "all").iterdir()]
    fonts_index = FontIndex.build(fonts, system)
    before, after = RenderProfile.from_subs(source, fonts_index), RenderProfile.from_subs(target, fonts_index)
    attached = {n for p in (lab.folder(name) / "fonts").iterdir() for f in read_faces(p) for n in f.family_names | f.full_names}
    decisions = iter(split.decisions)
    texts = []
    for i, (a, b) in enumerate(zip(source, target, strict=True)):
        if a.type != "Dialogue":
            continue
        d = next(decisions)
        if is_drawing(a.text):
            panel = F._panel(i, b, after)
            origin = F._panel(i, a, before)
            why["drawing"] += 1
            why["still panel" if panel else ("animated" if F._RE_ANIMATED.search(a.text) else "no pos/unmeasured")] += 1
            rows.append({"file": name, "i": i, "start": a.start, "end": a.end, "layer": a.layer, "text": a.text[:300], "style": a.style, "box": panel and [panel.rect.left, panel.rect.top, panel.rect.right, panel.rect.bottom], "was": origin and [origin.rect.left, origin.rect.top, origin.rect.right, origin.rect.bottom], "canvas": [after.play_res_x, after.play_res_y], "texts": []})
        elif d == "displayed" and visible_text(a.text).strip():
            texts.append((i, a, b))
    for i, a, b in texts:
        style = source.styles.get(a.style)
        if style is None:
            continue
        names = re.findall(r"\\fn([^\\}]+)", a.text) or [style.fontname]
        font = names[0].strip()
        match = fonts_index.match(font, weight=700 if style.bold else 400, italic=style.italic)
        exact = match is not None and match.exact
        signs.append({"file": name, "i": i, "start": a.start, "end": a.end, "style": a.style, "font": font, "attached": font.casefold() in attached, "exact": exact, "missing": polish_missing(match.face) if exact else None,
                      "sung": sung(a), "karaoke": is_karaoke(a.text), "source": visible_text(a.text), "polish": visible_text(b.text), "raw": a.text[:400], "out": b.text[:400], "parts": len(sign_parts(a, style)),
                      "color": [style.primarycolor.r, style.primarycolor.g, style.primarycolor.b], "outline": [style.outlinecolor.r, style.outlinecolor.g, style.outlinecolor.b], "canvas": [after.play_res_x, after.play_res_y]})
        for row in rows:
            if row["file"] == name and row["was"] and row["start"] < a.end and a.start < row["end"]:
                sr = F._union(screen_rects(a, a.text, before)); tr = F._union(screen_rects(b, b.text, after))
                if sr is None or tr is None:
                    continue
                share = F._area(F._intersection(sr, F.Rect(*row["was"]))) / max(1, F._area(sr))
                if share >= 0.5:
                    row["texts"].append({"i": i, "share": round(share, 2), "source": visible_text(a.text), "polish": visible_text(b.text), "src": [sr.left, sr.top, sr.right, sr.bottom], "pl": [tr.left, tr.top, tr.right, tr.bottom], "layer": b.layer})
(lab.HERE / "drawings.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
(lab.HERE / "signs.json").write_text(json.dumps(signs, ensure_ascii=False, indent=1), encoding="utf-8")
print(why, "files with drawings", len({r["file"] for r in rows}))
print("under text", sum(bool(r["texts"]) for r in rows))
print("signs", len(signs), "files", len({s["file"] for s in signs}))
fonts = collections.Counter((s["font"], s["attached"], s["exact"], bool(s["missing"])) for s in signs if not s["sung"] and not s["karaoke"])
for k, v in fonts.most_common(60):
    print(v, k, len({s["file"] for s in signs if s["font"] == k[0]}))
