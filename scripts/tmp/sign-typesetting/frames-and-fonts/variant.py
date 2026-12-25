"""Lay out with the typesetter's font kept on signs whose letters are another kind than the owner's: variant.py <out> <processes> [name]..."""
import json, re, sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import lab


def kept_fonts(name, subs, stand_in=True):
    """Map each sign font of the file to the family it should be drawn with, or leave it out for the owner's font."""
    import shape as S
    from anishift.services.fonts import FontIndex, polish_missing, system_font_paths
    episode = tuple((lab.folder(name) / "fonts").iterdir())
    index = FontIndex.build(episode, system_font_paths())
    base = S.shape(lab.OFFICINA)

    def choose(font, bold, italic):
        match = index.match(font, weight=700 if bold else 400, italic=italic)
        if match is None or not match.exact:
            return None
        try:
            far = S.shape(match.face.path, match.face.face_index).far(base)
        except Exception:
            return None
        return None if far < 0.5 or polish_missing(match.face) else font
    return choose


def one(job):
    name, out = job
    lab.quiet()
    import anishift.services.subtitles.service as service
    from anishift.services.subtitles.text import RE_TAG_BLOCK
    real = getattr(service, "first_restyle", service.restyle_signs)
    service.first_restyle = real
    split, texts, product, lost = lab.load(name)
    if not texts:
        return name, 0
    choose = kept_fonts(name, split.subs)
    count = [0]

    def restyle(subs, decisions, font):
        source, plain = real(subs, decisions, font)
        dialogue = [e for e in subs.events if e.type == "Dialogue"]
        for i in list(plain):
            e = dialogue[i]; style = subs.styles[e.style]
            tags = "".join(RE_TAG_BLOCK.findall(e.text))
            names = {n.strip() for n in re.findall(r"\\fn([^\\}]+)", tags)}
            lead = re.match(r"(?:\{[^}]*\})*", e.text)[0]
            if "\\fn" not in lead or not names:
                names.add(style.fontname)
            bold = bool(re.search(r"\\b1", tags)) or style.bold
            if all(choose(n, bold, style.italic) for n in names):
                del plain[i]; count[0] += 1
        return source, plain
    service.restyle_signs = restyle
    lab.lay(name, split, texts).subs.save(str(Path(out) / name))
    return name, count[0]


if __name__ == "__main__":
    out = Path(sys.argv[1]); out.mkdir(parents=True, exist_ok=True)
    names = sys.argv[3:] or sorted(p.name for p in (lab.HERE / "base").glob("*.ass"))
    with ProcessPoolExecutor(int(sys.argv[2])) as pool:
        done = dict(pool.map(one, [(n, str(out)) for n in names]))
    print("signs keeping the typesetter's font", sum(done.values()), "in", sum(v > 0 for v in done.values()), "files")
