"""Polish text only in the place of the Japanese one: wmiejscu.py <label> <film> ... | robocza | kontrolna

wynik-<label>.json, nowe-<label>/NNN.ass and one new frame for every changed text in klatki/. A text without a sure plan keeps today's look.
"""
from typing import Final
import collections
import functools
import html
import json
import math
import pickle
import re
import sys
import time
from concurrent.futures import ProcessPoolExecutor

import baza
import drabina
import kolor
import nowy
import numpy as np
import przebieg
import shisha
import silnik
import slizg
import stol
import wnetrze
import zjawia
from scipy import ndimage
from silnik import Place, Script

HERE: Final = baza.HERE
"""Folder of this script."""
S: Final = drabina.S
"""Scale of the frame taken from the ladder."""


HIDDEN: Final = re.compile("[\u200b-\u200f\u202a-\u202e\u2060\ufeff]")
"""Invisible characters that carry no text."""
SHORT: Final = ("USA", "U\x45", "FX", "DVD", "TV", "PC", "VIP", "SMS", "CEO", "DJ", "USD", "JPY", "EUR", "PLN", "NASDAQ", "NBP", "GPS", "ID", "OK", "SOS", "BBQ", "PS", "VR", "AI")
"""Abbreviations that keep their capitals."""
MONTHS: Final = ("styczni", "lut", "mar", "kwie", "maj", "czerw", "lip", "sierp", "wrze", "paźdz", "listopad", "grud")
"""Stems of the Polish month names."""
WORDS: Final = {1: "pierwsz|jeden|jedn", 2: "drug|dwa|dwó|dwie|dwud", 3: "trzec|trzy|trze", 4: "czwart|czter", 5: "piąt|pięć|pięci", 6: "szóst|sześ", 7: "siódm|siedem|siedm", 8: "ósm|osiem|ośmi", 9: "dziewią|dziewię", 10: "dziesią|dziesię", 11: "jedenas", 12: "dwunas"}
"""Stems of the Polish number words."""


@functools.cache
def names_of(name):
    """Names from the dialogue of every film of the series, by their form in small letters: inside a sentence, or never written small."""
    inside, first, small = set(), collections.Counter(), set()
    series = baza.films()[name]["series"]
    for film_, f in baza.films().items():
        if f["series"] != series:
            continue
        for e in stol.events_of(film_):
            text = e.plaintext.replace("\n", " ")
            letters = [c for c in text if c.isalpha()]
            if sum(c.isupper() for c in letters) > 0.5 * len(letters):
                continue
            inside |= set(re.findall(r"(?<=[a-ząćęłńóśźż,] )[A-ZĄĆĘŁŃÓŚŹŻ][a-ząćęłńóśźż]{2,}", text))
            first.update(re.findall(r"\b[A-ZĄĆĘŁŃÓŚŹŻ][a-ząćęłńóśźż]{2,}", text))
            small |= set(re.findall(r"\b[a-ząćęłńóśźż]{3,}", text))
            inside |= {w for w in re.findall(r"\b[A-Z]{2,5}\b", text)}
    known = {w.casefold(): w for w in SHORT}
    known |= {w.casefold(): w for w, n in first.items() if n >= 3 and w.casefold() not in small}
    return known | {w.casefold(): w for w in inside if w.casefold() not in small or w.isupper()}


def numbers(text):
    flat = re.sub(r"(?<=\d)[ \u00a0.,](?=\d{3}(?!\d))", "", text)
    return set(re.findall(r"\d+", flat)) | set(re.findall(r"\d+", re.sub(r"(?<=\d)[.,:](?=\d)", "", text)))


def unsaid(read, polish):
    """Numbers of the Japanese text that the Polish one does not say, neither in digits nor as a month or a word."""
    low, out = polish.casefold(), set()
    for n in numbers(read) - numbers(polish):
        k = int(n)
        month = 1 <= k <= 12 and re.search(rf"(?<!\d){n}月", read) and re.search(r"\b" + MONTHS[k - 1], low)
        if not month and not (k in WORDS and re.search(r"\b(?:" + WORDS[k] + ")", low)):
            out.add(n)
    return out


def drawn_kind(name, g):
    """The kind of the typeface that the typesetter chose for the text; None for the typeface of the dialogue and for an unknown one."""
    e = stol.events_of(name)[g["now"][0]]
    found = re.findall(r"\\fn([^\\}]+)", e.text)
    face = found[-1] if found else stol.subs_of(name).styles[e.style].fontname
    kind = shisha.kind_of(face)
    return None if "Officina" in face or kind in ("nieznane", "bezszeryfowe") else kind


def kinds_of(name):
    path = HERE / "pismo" / f"{name}.json"
    return {int(k): v for k, v in json.loads(path.read_text(encoding="utf-8")).items()} if path.exists() else {}


class Place_(drabina.Film):
    """The film with its texts put in place one after another; `today` writes them in today's typeface instead of the matched one."""

    def run(self):
        self.names, self.kinds = names_of(self.name), kinds_of(self.name)
        for scene in drabina.scenes_of(self.name):
            lines = self.read[scene["key"]]
            image, shapes = np.asarray(baza.frame(self.name, scene["t"])), nowy.drawings(self.name, scene["t"])
            caps = nowy.capitals(self.name, scene["t"], scene["signs"])
            owners = collections.Counter(k for g in scene["signs"] for k in (g.get("answer") or {}).get("frames") or [])
            for n, g in enumerate(scene["signs"]):
                if g.get("answer"):
                    row = dict(film=self.name, row=g["row"], t=scene["t"], pl=g["pl"], where=g["where"], rung=4, why=None)
                    self.out.append(row)
                    self.one(scene, g, row, lines, image, shapes, caps[n], owners)
        return self.out

    def one(self, scene, g, row, lines, image, shapes, cap_today, owners):
        mine = g["answer"]["frames"]
        read = " ".join(lines[k]["text"] for k in mine)
        row["ja"] = read
        if g["answer"]["match"] != "exact":
            row["why"] = "para niepełna"
            return
        if any(owners[k] > 1 for k in mine):
            row["why"] = "dwa napisy na jeden tekst"
            return
        latin = [lines[k]["text"] for k in mine] if all(stol.latin(lines[k]["text"]) for k in mine) else None
        row["latin"] = bool(latin)
        said = (g["pl"] + " " + g["src"] + " " + str(self.meaning(g["row"]))).casefold()
        if unsaid(read, g["pl"] + " " + g["src"]):
            row["why"] = "liczba, której polski nie ma"
            return
        if not latin and any(v.casefold() not in said for v in re.findall(r"[A-Za-z]{2,}|[×✕✖○◯→←⇒]", read)):
            row["why"] = "znak, którego polski nie ma"
            return
        quads = [np.array(lines[k]["points"], float) for k in mine]
        sizes = [min(Place(q).w, Place(q).h) for q in quads]
        weights = [len(lines[k]["text"]) for k in mine]
        order = np.argsort(sizes)
        size = float(np.array(sizes)[order][np.searchsorted(np.cumsum(np.array(weights)[order]), sum(weights) / 2)])
        body = np.logical_or.reduce([Place(q).mask((1920, 1080)) for q in quads])
        if shapes[body].mean() > 0.15:
            row["why"] = "typesetter już zakrył japoński"
            return
        angles = [drabina.upright(lines[k]["points"]) for k in mine]
        if max(angles) - min(angles) > 7:
            row["why"] = "wiersze pod różnym kątem"
            return
        angle = float(np.average(angles, weights=weights))
        angle = 0.0 if abs(angle) < 0.6 else angle
        foreign, mates = np.zeros((1080, 1920), bool), []
        for k, r in enumerate(lines):
            if k in mine:
                continue
            p = Place(r["points"])
            kana = re.fullmatch(r"[\u3040-\u30ffー・\s]+", r["text"]) is not None
            if min(p.w, p.h) < 0.62 * size and kana and self.beside(p, quads, size):
                continue
            foreign |= p.mask((1920, 1080), 2, 2)
            if 0.7 < min(p.w, p.h) / size < 1.4 and p.w > p.h and abs(drabina.upright(r["points"]) - angle) < 3 and any(abs((p.center - Place(q).center) @ Place(q).down) < 1.9 * size and abs((p.center - Place(q).center) @ Place(q).right) < (p.w + Place(q).w) / 2 for q in quads):
                mates.append(np.array(r["points"], float))
        busy = self.busy(g)
        seen = self.kinds.get(g["row"], {})
        kind, third = seen.get("kind"), drawn_kind(self.name, g)
        kind = kind or (third if third and third in (seen.get("measured"), seen.get("model")) else None)
        small = " ".join(wnetrze.sentence(HIDDEN.sub("", html.unescape(g["pl"])).replace("\n", " ").replace("->", "→"), self.names, self.meaning(g["row"]), read).split())
        head, text = 1.0, nowy.bound(small)
        broken = [HIDDEN.sub("", html.unescape(v)) for v in nowy.lines_of(self.name, g)]
        title = re.match(r"((?:odcinek|rozdział|część|tom)\s+\d+)[\s:.,–-]+(\S.*)", " ".join(broken), re.I)
        if title and len(broken) == 1:
            broken = [title[1], title[2]]
        if len(broken) > 1 and (re.match(r"(?:odcinek|rozdział|część|tom|akt)\b", broken[0], re.I) or broken[0].endswith(":")) and nowy.plain("".join(broken)) == nowy.plain(small.upper() if g["pl"].isupper() else small):
            parts_ = [" ".join(broken[0].split()), " ".join(" ".join(broken[1:]).split())]
            parts_ = [wnetrze.sentence(v, self.names, self.meaning(g["row"]), read) for v in parts_]
            text = "\n".join(nowy.bound(v[:1].upper() + v[1:]) for v in parts_)
            rows_ = sorted(quads, key=lambda q: q.mean(0)[1])
            head = float(np.clip(min(Place(rows_[0]).w, Place(rows_[0]).h) / size, 0.6, 1.0)) if len(rows_) > 1 else 0.8
        if latin and sum(c.isupper() for c in read) > 0.9 * sum(c.isalpha() for c in read):
            text = text.upper()
        plan, why, parts = wnetrze.decide(image, quads, size, angle, text, kind, foreign, busy.repeat(S, 0).repeat(S, 1), most_lines=3, mates=mates, head=head, latin=latin)
        if latin and plan is not None:
            kind, size = plan.kind, plan.size
            row["alike"] = plan.look.alike
        row.update(size=round(size), angle=round(angle, 1), kind=kind, third=third, parts={k: round(v, 2) for k, v in parts.items() if v > 0.02})
        if plan is None:
            row["why"] = why
            return
        box = self.box_of(plan)
        stand = nowy.standing(self.name, scene["t"], box, g["start"], g["end"])
        lost, long, slide = 1.0, g["end"] - g["start"], None
        if stand is not None:
            a, b, last = stand
            lost = (max(0, a - g["start"] - 0.09) + max(0, last - b - 0.09)) / long
        others, there = 1 - math.prod(1 - v for v in parts.values()), None
        if lost > 0.12:
            there = zjawia.presence(self.name, scene["t"], box, plan, self.full(plan), g["start"], g["end"])
            if there is not None:
                row["czas"] = dict(late=round(there.late, 2), soon=round(there.soon, 2), absent=round(there.absent, 2), visible=round(there.visible, 2), long=round(long, 2), fade=there.fade, stays=round(there.end - there.start, 2))
                if there.visible / long < lost - 0.1:
                    a, b, last, lost, stand = there.start, there.end, g["end"], there.visible / long, (there.start, there.end, g["end"])
                else:
                    there = None
        if lost > 0.12 and others < wnetrze.MOST:
            slide = slizg.glide(self.name, scene["t"], box, g["start"], g["end"])
            if slide is not None and (max(0, slide.start - g["start"] - 0.09) + max(0, g["end"] - slide.end - 0.09)) / long < lost - 0.1:
                a, b, last = slide.start, slide.end, g["end"]
                lost, there = (max(0, a - g["start"] - 0.09) + max(0, last - b - 0.09)) / long, None
            else:
                slide = None
        if stand is None and slide is None:
            row["why"] = "obraz się rusza"
            return
        parts["obraz się rusza"] = wnetrze.harm("obraz się rusza", lost)
        total = 1 - math.prod(1 - v for v in parts.values())
        row.update(new=round(total, 2), parts={k: round(v, 2) for k, v in parts.items() if v > 0.02}, cap=round(plan.place.cap, 1), today=cap_today, face=plan.place.face, lines=plan.place.lines, stroke=round(plan.look.stroke, 3), outlined=plan.look.outlined, shade=plan.look.shade is not None, graded=plan.look.graded, lean=round(plan.look.lean, 1))
        if total >= wnetrze.MOST:
            row["why"] = max(parts, key=parts.get)
            return
        if there is not None:
            span, plan.fade = (a, b), there.fade
        elif slide is None:
            span = (g["start"] if a - g["start"] < 0.045 else a - 0.012, g["end"] if last - b < 0.02 else b - 0.012)
        else:
            span = (a + (0.005 if slide.shot[0] else 0.0), b - (0.005 if slide.shot[1] else 0.0))
            span = tuple(round(v * 100) / 100 for v in span)
            plan.drift = tuple(tuple(float(k) for k in slide.shift(v)) for v in span)
            row.update(speed=round(slide.speed), rest=round(slide.rest, 1))
        mask = self.mask_of(plan)
        if (mask & busy).sum() > 8:
            row["why"] = "inny napis w tym miejscu"
            return
        if slide is None:
            span = self.hold(g, scene["t"], box, mask, span)
        for v in self.taken:
            if v["span"][0] < span[0] < v["span"][1] < span[1] and (v["mask"] & mask).any():
                span = (v["span"][1], span[1])
        if there is not None and span[1] - span[0] < min(zjawia.needed(text), 0.95 * long):
            row["why"] = "za krótko na przeczytanie"
            return
        row.update(rung=1, plan=plan, span=span)
        self.taken.append(dict(events=g["events"], span=span, mask=mask))

    def meaning(self, k):
        if not hasattr(self, "means"):
            self.means = [r.get("mean", "") for r in json.loads(baza.pairs(self.name).read_text(encoding="utf-8"))["rows"]]
        return self.means[k] or ""

    @staticmethod
    def beside(p, quads, size):
        """A small line of kana that touches a line of the text: the reading of its signs."""
        c = p.center
        return any(abs((c - Place(q).center) @ Place(q).right) < Place(q).w / 2 + 0.7 * size and abs((c - Place(q).center) @ Place(q).down) < Place(q).h / 2 + 0.7 * size for q in quads)

    @staticmethod
    def full(plan):
        out = np.zeros((1080, 1920), bool)
        g = plan.ground
        out[g.y0:g.y1, g.x0:g.x1] = g.veil
        p = plan.place
        a = math.radians(p.angle)
        right, down = np.array([math.cos(a), -math.sin(a)]), np.array([math.sin(a), math.cos(a)])
        corner = lambda u, v: p.turned.middle + right * u + down * v
        m = 0.2 * p.cap
        out |= Place([corner(p.x - m, p.y - 2 * m), corner(p.x + p.w + m, p.y - 2 * m), corner(p.x + p.w + m, p.y + p.h + 2 * m), corner(p.x - m, p.y + p.h + 2 * m)]).mask((1920, 1080))
        return out

    def box_of(self, plan):
        x0, y0, x1, y1 = stol.box_of(self.full(plan))
        return max(0, x0 - 2), max(0, y0 - 2), min(1920, x1 + 2), min(1080, y1 + 2)

    def mask_of(self, plan):
        small = drabina.shrunk(self.full(plan).astype(float)) > 0.05
        if plan.drift is None:
            return small
        out, (one, two) = np.zeros_like(small), (np.array(v) for v in plan.drift)
        for part in np.linspace(0, 1, 9):
            dx, dy = np.round((one + (two - one) * part) / S).astype(int)
            out |= ndimage.shift(small, (dy, dx), order=0, cval=False)
        return ndimage.binary_closing(out, iterations=3) | out


def written(name, rows, only=None, change=None):
    """Today's file with the taken texts in place; `change` may give a plan another look."""
    s = Script(name)
    s.subs.info.setdefault("YCbCr Matrix", "None")
    for e in s.subs.events:
        e.layer += 100
    data = json.loads(baza.pairs(name).read_text(encoding="utf-8"))["rows"]
    for r in rows:
        if r["rung"] == 4 or (only is not None and r["row"] not in only):
            continue
        events = data[r["row"]]["events"]
        for i in events:
            s.rows[i].type = "Comment"
        r["cost"] = wnetrze.write(s, events[0], change(r["plan"]) if change else r["plan"], r["span"])
    return s


def picture(label, name, t):
    return baza.CACHE / f"po-{label}-{name}-{t:.3f}.png"


def draw(label, name, rows, only=None):
    taken = sorted({r["t"] for r in rows if r["rung"] < 4 and (only is None or r["t"] in only)})
    if taken:
        s = written(name, rows)
        for t in taken:
            baza.frame(name, t, s.subs).save(picture(label, name, t))
    return [str(picture(label, name, t)) for t in taken]


def film(job):
    label, name = job
    began = time.time()
    rows = Place_(name).run()
    pictures = draw(label, name, rows)
    przebieg.store(label, name).write_bytes(pickle.dumps(rows))
    return name, rows, pictures, time.time() - began


def readable(r, lines):
    """Share of the Polish letters that OCR finds at the new place."""
    zone = Place_.full(r["plan"])
    got = []
    for line in lines:
        p = Place(line["points"])
        m = p.mask((1920, 1080), -0.1 * p.h, -0.1 * p.h)
        if (m & zone).sum() > 0.4 * max(1, m.sum()):
            got.append((round(p.center[1] / 30), p.center[0], line["text"]))
    text = "".join(v[2] for v in sorted(got))
    want = nowy.plain(" ".join(r["plan"].place.lines)).lower()
    found = sum(b.size for b in nowy.SequenceMatcher(None, want, nowy.plain(text).lower(), autojunk=False).get_matching_blocks()) / max(1, len(want))
    return round(found, 2), text[:60], bool(stol.JAPANESE.search(text))


def legible(label, name, r, after):
    """Whether OCR reads the Polish text on the new frame."""
    r["read"] = readable(r, after.get(str(picture(label, name, r["t"])), []))
    return r["read"][0] >= (0.45 if r["kind"] in ("odręczne", "pędzlowe") else 0.6)


def left_over(name, r, after):
    """Japanese of the pair that OCR still reads on the new frame: a part that was not covered."""
    old = json.loads((HERE / "odczyt" / f"{name}.json").read_text(encoding="utf-8"))["read"][json.loads(baza.pairs(name).read_text(encoding="utf-8"))["rows"][r["row"]]["at"]]
    quads, size = r["plan"].again["quads"], r["plan"].size
    near = np.logical_or.reduce([Place(q).mask((1920, 1080), 0.3 * size, 0.15 * size) for q in quads])
    others = [Place(v["points"]) for v in old if not any(np.hypot(*(np.mean(v["points"], 0) - np.mean(q, 0))) < 3 for q in quads)]
    for v in after:
        if not stol.JAPANESE.search(v["text"]):
            continue
        p = Place(v["points"])
        m = p.mask((1920, 1080))
        if (m & near).sum() > 0.5 * m.sum() and not any((m & o.mask((1920, 1080))).sum() > 0.4 * m.sum() for o in others):
            return v["text"]
    return None


def main(label, words):
    began = time.time()
    names = [n for w in words for n in przebieg.films_of(w)]
    if label != "kontrolna" and set(names) & set(przebieg.films_of("kontrolna")):
        raise SystemExit("a film of the control part in a working run")
    with ProcessPoolExecutor(4) as pool:
        done = list(pool.map(film, [(label, n) for n in names]))
    after = stol.read([p for _, _, pictures, _ in done for p in pictures])
    again = {}
    for name, rows, _, _ in done:
        for r in rows:
            if r["rung"] < 4 and not legible(label, name, r, after) and kolor.far(r["plan"].look.ink, silnik.firm(r["plan"].look.raw, r["plan"].look.surface, 2.8)) > 3:
                r["plan"].look.ink, r["pushed"] = silnik.firm(r["plan"].look.raw, r["plan"].look.surface, 2.8), True
                again.setdefault(name, set()).add(r["t"])
        if name in again:
            draw(label, name, rows, again[name])
    after |= stol.read([str(picture(label, name, t)) for name, moments in again.items() for t in moments])
    (HERE / f"nowe-{label}").mkdir(exist_ok=True)
    out, seconds = [], {}
    for name, rows, _, spent in done:
        seconds[name], redo = round(spent, 1), set()
        for r in rows:
            if r["rung"] < 4:
                r.update(ink=[round(float(v)) for v in r["plan"].look.ink], raw=[round(float(v)) for v in r["plan"].look.raw])
                if not legible(label, name, r, after):
                    r.update(rung=4, why="nie czyta się po zmianie")
                    redo.add(r["t"])
                    continue
                r["left"] = left_over(name, r, after.get(str(picture(label, name, r["t"])), []))
                if r["left"]:
                    r.update(rung=4, why="zostały resztki japońskiego")
                    redo.add(r["t"])
        if redo:
            draw(label, name, rows, redo)
        if any(r["rung"] < 4 for r in rows):
            written(name, rows).save(HERE / f"nowe-{label}" / f"{name}.ass")
        przebieg.store(label, name).write_bytes(pickle.dumps(rows))
        out += [{k: v for k, v in r.items() if k != "plan"} | dict(series=baza.films()[name]["series"]) for r in rows]
    (HERE / f"wynik-{label}.json").write_text(json.dumps(dict(summary=dict(seconds=round(time.time() - began, 1), films={n: dict(seconds=v) for n, v in seconds.items()}), rows=out), ensure_ascii=False, indent=0, default=lambda v: v.tolist() if hasattr(v, "tolist") else float(v)), encoding="utf-8")
    count = collections.Counter(baza.films()[n]["series"] for n in names)
    print(label, len(names), "films", len(out), "texts with Japanese, in place", sum(r["rung"] < 4 for r in out), "seconds", round(time.time() - began), "slowest", max((v, k) for k, v in seconds.items()))
    for series, n in count.items():
        ours = [r for r in out if r["series"] == series]
        print(f"  {series:16} films {n:2} texts/film {len(ours) / n:5.1f} in place/film {sum(r['rung'] < 4 for r in ours) / n:5.1f}")
    print(collections.Counter(r["why"] for r in out if r["rung"] == 4).most_common())
    print("kinds", collections.Counter(r.get("kind") for r in out if r["rung"] < 4).most_common(), "faces", collections.Counter(r.get("face") for r in out if r["rung"] < 4).most_common())


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2:])
