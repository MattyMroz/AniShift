"""Habits of the Shisha group on their own files: shisha.py -> shisha.json (kinds of typefaces, outline, shadow, blur, turns, lines)"""
from typing import Final
import collections
import json
import re
import statistics

import baza

ROOT: Final = baza.SCRATCH / "big-features/kfx/wzorce"
"""Folder with the collected fansub files."""
KINDS: Final = [
    ("pędzlowe", r"sosho|brush|gyosho|kaisho|cezanne|calligr|shodo|kouzan|aoyagi|reisho|mistral|ink ?wash|zapf|corsiva|chancery|kafu(?! techno)|skrypt|script|lucida hand|vivaldi|vladimir|dancing|great vibes|lobster"),
    ("odręczne", r"hand|naturalist|crayon|pencil|chalk|marker|writ|print(?!ing)|scrawl|note|diary|love me|telescope|peas|kid|child|segoe pri|journal|letter(?!gothic)|pen\b|annie|dear|gloria|indie|shadows|coming soon|patrick|painty|doodle|scribbl|sketch|young forever|ink free|teacher|kg |dk |dakota|mali|kalam|caveat|amatic|just me|reenie|architect"),
    ("komiksowe", r"comic|manga|bubble|pop\b|poptai|cartoon|anime ace|wild words|happy|skip|bokutoh|mystery|reggae|funky|bangers|badaboom|cute|candy|cookie|kawaii|balloon|digi ?strip|komika|yusei|hachi|mikachan|chalkboard|grobold|burbank|luckiest|fredoka|baloo"),
    ("techniczne", r"digital|lcd|led\b|pixel|mono\b|conso[l]|courier|terminal|ocr|techno|cascadia|typewriter|8.?bit|code|square|eurostile|bank ?gothic|agency|orbitron|dot|matrix|computer|system"),
    ("zaokrąglone", r"rounded|seurat|maru|nunito|varela|round|quicksand|comfortaa|vag|dosis|m\+ ?1c|jun\b|folk|soft|gummy|sf pro r|hiragino maru|kurokane|slump|popjoy"),
    ("wąskie", r"cond|narrow|compress|impact|haettensch|bebas|oswald|league gothic|tight|antonio|din 1451"),
    ("szeryfowe", r"mincho|matisse|minori|garamond|times|gentium|arno|high ?tower|palatino|georgia|cambria|antiqua|bookman|century(?! gothic)|basker|caslon|trajan|(?<!sans )(?<!sans-)serif|adobe (?!gothic|clean|fan)|minion|roman|didot|bodoni|constantia|sylfaen|fontin(?! sans)|goudy|perpetua|rockwell|slab|cooper|book ?old|alegreya(?! sans)|merriweather|lora|playfair|althea|felix|castellar|sanford|magendfret|ryumin|hon|song\b|ming|libre b|crimson|cardo|cormorant|cinzel|optima|albertus|tw cen(?!.*mt)|kozmin|koz min|shuei"),
    ("bezszeryfowe", r"gothic|rodin|arial|helvet|lato|calibri|sans|lao ui|segoe ui|tahoma|verdana|trebuchet|franklin|myriad|roboto|futura|gill|corbel|candara|univers|frutiger|meiryo|yu ?go|ud ?shin|shin ?go|newrodin|open|noto|source|montserrat|poppins|raleway|ubuntu|jaapokki|kozgo|officina|avenir|gotham|proxima|swis|akzidenz|interstate|din|tw cen|berlin|microsoft|fira|titillium|exo|dejavu|droid|hei\b|gabarito|encode|barlow|inter\b|quorum|euphemia|leelawadee|malgun|ebrima|humnst|maven|bahnschrift|neue|text|sf "),
]
"""Kinds of typefaces with the names that reveal them."""


def kind_of(name):
    low = name.lower()
    return next((kind for kind, words in KINDS if re.search(words, low)), "nieznane")


def number(tag, text):
    found = re.findall(r"\\" + tag + r"(-?[\d.]+)", text)
    return float(found[-1]) if found else None


if __name__ == "__main__":
    signs, fonts, series_kinds, unknown = [], collections.Counter(), collections.defaultdict(set), collections.Counter()
    for path in sorted(ROOT.rglob("*.ass")):
        if path.relative_to(ROOT).parts[0] not in ("shisha", "shisha-seri\x65"):
            continue
        try:
            subs = baza.pysubs2.load(str(path))
        except Exception:  # noqa: BLE001 - empty and broken files of the collection are left out, as in the count of the coordinator
            continue
        series, seen = path.relative_to(ROOT).parts[1], set()
        high = int(subs.info.get("PlayResY", 288) or 288)
        drawings = {(e.start, e.end) for e in subs.events if e.type == "Dialogue" and re.search(r"\\p[1-9]", e.text)}
        for e in subs.events:
            if e.type != "Dialogue" or ("\\pos(" not in e.text and "\\move(" not in e.text):
                continue
            text = e.plaintext.strip()
            if len(text) < 3 or "\\p1" in e.text or "\\k" in e.text or text in seen or re.search(r"op|ed|kara|song|romaji", e.style, re.I):
                continue
            seen.add(text)
            style = subs.styles.get(e.style)
            inline = re.findall(r"\\fn([^\\}]+)", e.text)
            name = (inline[-1] if inline else style.fontname if style else "?").strip()
            fs = number("fs", e.text) or (style.fontsize if style else 0) or 1
            scale = (number("fscy", e.text) or (style.scaley if style else 100)) / 100
            bord, shad = number("[xy]?bord", e.text), number("[xy]?shad", e.text)
            bord = bord if bord is not None else (style.outline if style else 0)
            shad = shad if shad is not None else (style.shadow if style else 0)
            blur = number("blur", e.text) or number("be", e.text) or 0
            kind = kind_of(name)
            fonts[name] += 1
            series_kinds[kind].add(series)
            unknown[name] += kind == "nieznane"
            signs.append(dict(kind=kind, bord=bord / (fs * max(scale, 0.05)), shad=abs(shad) / (fs * max(scale, 0.05)), blur=blur, blur_part=blur / fs, color=bool(re.search(r"\\1?c&", e.text)), line=bool(re.search(r"\\3c&", e.text)),
                              frz=abs(number("frz", e.text) or number("fr(?![xyz])", e.text) or 0) > 0.3, tilt=bool(re.search(r"\\fr[xy]-?(?!0\b)[\d.]", e.text)), fax=bool(re.search(r"\\fa[xy]-?(?!0\b)[\d.]", e.text)), mask=(e.start, e.end) in drawings, lines=text.count("\n") + 1, letters=len(text), size=fs * scale / high))
    n = len(signs)
    count = collections.Counter(s["kind"] for s in signs)
    print("signs", n, "typefaces", len(fonts))
    for kind, c in count.most_common():
        print(f"  {kind:13} {c:5} {100 * c / n:4.0f}%  series {len(series_kinds[kind])}")
    print("unknown most:", [(k, v) for k, v in unknown.most_common(30) if v])
    share = lambda key: round(100 * sum(bool(s[key]) for s in signs) / n)
    lined = [s["bord"] for s in signs if s["bord"] > 0.004]
    shaded = [s["shad"] for s in signs if s["shad"] > 0.004]
    blurred = [s["blur"] for s in signs if s["blur"] > 0]
    summary = dict(signs=n, kinds=dict(count), own_color=share("color"), own_line_color=share("line"), without_line=round(100 * (n - len(lined)) / n), line=[round(v, 3) for v in statistics.quantiles(lined, n=4)], shadow_share=round(100 * len(shaded) / n), shadow=[round(v, 3) for v in statistics.quantiles(shaded, n=4)],
                   blur_share=round(100 * len(blurred) / n), blur=[round(v, 2) for v in statistics.quantiles(blurred, n=4)], frz=share("frz"), frx_fry=share("tilt"), fax=share("fax"), mask=share("mask"),
                   lines={str(k): round(100 * v / n) for k, v in collections.Counter(min(4, s["lines"]) for s in signs).items()}, letters_in_line=[round(v) for v in statistics.quantiles([s["letters"] / s["lines"] for s in signs], n=10)])
    print(json.dumps(summary, ensure_ascii=False))
    (baza.HERE / "shisha.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
