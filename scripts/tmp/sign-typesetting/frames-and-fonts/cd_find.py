"""Find gradient signs that would have parts (C) and signs left in a plain white style (D)."""
from typing import Final
import collections, json, re
import lab
lab.quiet()
import pysubs2
from anishift.services.subtitles import parts as P
from anishift.services.subtitles import load_subtitles
from anishift.services.subtitles.text import has_tags_inside_words, visible_text, styled_verses
signs = json.loads((lab.HERE / "signs.json").read_text(encoding="utf-8"))
real = P.has_tags_inside_words
by = collections.defaultdict(list)
for s in signs: by[s["file"]].append(s)
grad = 0
for name, group in by.items():
    subs = load_subtitles(lab.PARTS / "src" / name)
    for s in group:
        e = subs[s["i"]]
        if s["sung"] or not has_tags_inside_words(e.text): continue
        grad += 1
        P.has_tags_inside_words = lambda t: False
        n = P.sign_parts(e, subs.styles.get(e.style)); P.has_tags_inside_words = real
        verses = visible_text(e.text)
        if "\\N" in e.text: print("GRAD", name, s["i"], f"{e.start/1000:.1f}", len(n), [visible_text(p.text) for p in n], "|", s["polish"][:80]); print("     ", e.text[:700])
print("gradient signs", grad)
RE_COLOR: Final = re.compile(r"\\(?:1?c|3c)&H", re.I)
"""Tag that sets the fill or outline color."""
white = []
for s in signs:
    if s["sung"]: continue
    r, g, b = s["color"]; o = s["outline"]
    placed = bool(re.search(r"\\(?:pos|move)\(", s["raw"]))
    if min(r, g, b) >= 0xE8 and max(o) <= 0x30 and not RE_COLOR.search(s["raw"]):
        white.append(s | {"placed": placed})
print("white", len(white), "placed", sum(w["placed"] for w in white), "files", len({w["file"] for w in white}), "distinct", len({(w["file"], w["source"]) for w in white}))
print(collections.Counter((w["file"], w["style"], w["font"], w["placed"]) for w in white).most_common(70))
(lab.HERE / "white.json").write_text(json.dumps(white, ensure_ascii=False, indent=1), encoding="utf-8")
