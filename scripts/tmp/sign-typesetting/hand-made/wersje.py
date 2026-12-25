"""The chosen signs and their new looks: wersje.py <out.png> <sign>... draws today, A and B next to each other."""
from typing import Final
import json
import sys
from concurrent.futures import ProcessPoolExecutor

import baza
import numpy as np
import silnik
from silnik import Look, Place, Script

READ: Final = json.loads((baza.HERE / "ocr.json").read_text(encoding="utf-8"))
"""Readings of the chosen signs."""


class Shot:
    """One frame, the Japanese lines read from it and today's subtitles."""

    def __init__(self, item, crop):
        d = READ[item]
        self.film, self.t, self.crop = d["film"], d["t"], crop
        self.picture = baza.frame(self.film, self.t)
        self.places = [Place(x["points"]) for x in d["lines"]]

    def look(self, n, **more):
        return Look(self.picture, self.places[n] if isinstance(n, int) else n, **more)

    def script(self):
        return Script(self.film)

    def today(self):
        return self.draw(baza.today(self.film))

    def draw(self, subs):
        return baza.frame(self.film, self.t, subs)


def along(place, dx=0.0, dy=0.0):
    return place.center + place.right * dx + place.down * dy


def mix(a, b, part):
    return np.asarray(a, float) * (1 - part) + np.asarray(b, float) * part


# ── Signs ─────────────────────────────────────────────────────────────────────
def sign01(s):
    a, b = s.look(0), s.look(2)
    B = s.script()
    B.hide(211, 212)
    for i, k, text, room in ((211, a, "Ale się dzieje...", 640), (212, b, "Zobaczymy, jak wróci rano...", 1130)):
        B.erase(i, k)
        B.write(i, text, "ui", k.place.q[[0, 3]].mean(0) + (4, 0), k.place.h * 0.50, k.ink, 0, k.sigma, wide=room, align=-1)
    A = s.script()
    A.hide(211, 212)
    for i, k, text, y in ((211, a, "Ale się dzieje...", 96), (212, b, "Zobaczymy, jak wróci rano...", 662)):
        sky = np.asarray(s.picture.getpixel((1400, y)), float)
        A.write(i, text, "uisemi", (k.place.q[0][0] - 12, y), 34, mix(k.ink, (20, 40, 60), 0.4), 0, k.sigma, align=-1, halo=(mix(sky, (255, 255, 255), 0.5), 0.35, 90))
    return {"A": A, "B": B}


def sign02(s):
    a, b, c = s.look(0), s.look(2), s.look(5)
    B = s.script()
    B.hide(197, 198)
    for i, k, text, room in ((197, a, "Przykładowa wiadomość o długim dniu", 850), (197, b, "Gdzie teraz jesteś, Olu?", 620), (198, c, "Właśnie idę do sklepu za rogiem!", 1080)):
        B.erase(i, k)
        B.write(i, text, "ui", k.place.center, 42, k.ink, 0, k.sigma, wide=room)
    return {"B": B}


def sign03(s):
    p = Place([[455, 372], [1558, 363], [1553, 706], [458, 719]])
    k = s.look(p, margin=0.03, grow=4)
    text = "Czytelnia"
    A = s.script()
    A.hide(185)
    A.write(185, text, "printb", (1000, 330), 42, k.ink, 0.6, k.sigma, spacing=0.05)
    B = s.script()
    B.hide(185)
    B.erase(185, k)
    B.write(185, text, "printb", (1010, 535), 140, k.ink, 0.6, k.sigma, wide=1000)
    return {"A": A, "B": B}


def sign04(s):
    a, b = s.look(0), s.look(1)
    A = s.script()
    A.hide(284, 285)
    A.write(284, "Łatwe do umycia", "frank", (398, 404), 44, a.ink, a.place.angle, a.sigma)
    A.write(285, "Krzesło", "frank", (205, 622), 62, b.ink, b.place.angle, b.sigma, spacing=0.04)
    a = s.look(Place([[229, 460], [579, 453], [581, 531], [231, 540]]), margin=0.0, grow=4)
    B = s.script()
    B.hide(284, 285)
    B.erase(284, a)
    B.erase(285, b)
    B.write(284, "Łatwe do umycia", "frank", along(a.place), 40, a.ink, a.place.angle, a.sigma, wide=335)
    B.write(285, "Krzesło", "frank", along(b.place, 10), 86, b.ink, b.place.angle, b.sigma, wide=380)
    return {"A": A, "B": B}


def sign05(s):
    a, b = s.look(0), s.look(1)
    A = s.script()
    A.hide(80, 81)
    for i, k, text, y in ((80, a, "Jan Kowal", -122), (81, b, "Kupiec", -118)):
        A.write(i, text, "censb", along(k.place, 0, y), 42, k.ink, 1.4, k.sigma)
    B = s.script()
    B.hide(80, 81)
    for i, k, text in ((80, a, "Jan Kowal"), (81, b, "Kupiec")):
        B.erase(i, k)
        B.write(i, text, "censb", along(k.place, -25 if i == 80 else -38), 80, k.ink, 1.4, k.sigma, wide=600)
    return {"A": A, "B": B}


def sign06(s):
    a, b = s.look(0), s.look(2)
    A = s.script()
    A.hide(17, 18, 19)
    A.write(17, "Spirala wydatków", "censb", along(a.place, 0, -93), 38, a.ink, a.place.angle, a.sigma)
    A.write(18, "Pani Anna Przykład", "print", along(b.place, -48, -68), 30, b.ink, b.place.angle, b.sigma)
    A.write(19, "podpis", "print", (1500, 716), 34, b.ink, b.place.angle, b.sigma)
    B = s.script()
    B.hide(17, 18, 19)
    B.erase(17, a)
    B.write(17, "Spirala wydatków", "censb", along(a.place), 62, a.ink, a.place.angle, a.sigma, wide=620)
    name = Place([[497, 562], [1011, 493], [1020, 563], [507, 632]])
    c = s.look(name)
    B.erase(17, c)
    B.write(18, "Pani Anna Przykład", "print", along(name), 42, c.ink, name.angle, c.sigma, wide=520)
    B.write(19, "podpis", "print", (1500, 716), 34, b.ink, b.place.angle, b.sigma)
    return {"A": A, "B": B}


def sign07(s):
    a, b = s.look(0), s.look(2)
    A = s.script()
    A.hide(307)
    A.write(307, "Wszystkiego dobrego", "print", (762, 246), 44, a.ink, 14, a.sigma)
    B = s.script()
    B.hide(307)
    both = s.look(Place([[462, 356], [1140, 187], [1200, 402], [520, 572]]), margin=0.02)
    B.erase(307, both, tones=1)
    B.write(307, "Wszystkiego\ndobrego", "print", (800, 412), 62, a.ink, 14, a.sigma, gap=2.1)
    return {"A": A, "B": B}


def sign08(s):
    k = s.look(9)
    A = s.script()
    A.hide(72)
    A.write(72, "Piekarenka", "printb", (632, 686), 46, k.ink, -6.5, k.sigma, extra="\\1a&H18&")
    k = s.look(Place([[444, 726], [756, 741], [750, 960], [439, 946]]), margin=0.0)
    B = s.script()
    B.hide(72)
    B.erase(72, k)
    B.write(72, "Piekarenka", "printb", (596, 812), 84, silnik.firm(k.ink, k.surface, 4.6), -5.5, k.sigma, wide=318)
    return {"A": A, "B": B}


def sign09(s):
    k = s.look(0)
    A = s.script()
    A.hide(87)
    A.write(87, "Gabinet Przykładowych Badań", "ui", (720, 252), 36, k.ink, 0, k.sigma, spacing=0.06)
    B = s.script()
    B.hide(87)
    B.erase(87, k)
    B.write(87, "Gabinet Przykładowych Badań", "uisemi", along(k.place), 74, k.ink, 0, k.sigma, wide=1230, spacing=0.03)
    return {"A": A, "B": B}


def sign10(s):
    k = s.look(0)
    A = s.script()
    A.hide(127, 128)
    A.write(127, "Przykładowe Łaźnie Las", "printb", (850, 186 - 28), 34, k.ink, 13.9, 1.0, halo=(mix(k.surface, (255, 190, 110), 0.35), 0.35, 110))
    noren = np.asarray(s.picture.getpixel((762, 640)), float)
    A.write(128, "Sauna", "printb", (760, 598), 40, (120, 112, 100), 0, 1.4)
    k = s.look(Place([[622, 236], [1106, 116], [1134, 220], [650, 340]]), margin=0.0, reach=0.3, grow=4)
    B = s.script()
    B.hide(127)
    B.erase(127, k, tones=24)
    B.write(127, "Przykładowe Łaźnie Las", "printb", along(k.place), 50, k.ink, 13.9, 1.0, wide=490)
    return {"A": A, "B": B}


def sign11(s):
    glow, dark = (255, 232, 205), (62, 52, 50)
    A = s.script()
    A.hide(99, 100, 101)
    for i, text, at, cap, angle in ((99, "Zupa", (300, 835), 46, 19), (100, "Noc", (745, 690), 74, 8), (101, "Zupa", (1530, 630), 74, 5.1)):
        A.write(i, text, "scriptb" if "scriptb" in silnik.FACES else "script", at, cap, glow, angle, 1.4, halo=((255, 120, 40), 0.45, 120))
    B = s.script()
    B.hide(99, 100, 101)
    return {"A": A}


def sign12(s):
    pencil = silnik.firm((112, 118, 134), (222, 228, 236), 7.5)
    A = s.script()
    for i, text, at in ((119, "prze-", (512, 110)), (120, "dom", (232, 690)), (121, "prze-", (775, 520)), (122, "do", (1140, 346)), (123, "przy-", (460, 1030)), (124, "spać", (1455, 608)), (125, "przykład?", (955, 944))):
        A.hide(i)
        A.write(i, text, "print", (at[0] - 4, at[1] - 10), 29, pencil, 19.5, 1.0)
    return {"A": A}


# ── Bare signs that take the look of the Japanese text ────────────────────────
def sign13(s):
    a, b = s.look(0), s.look(1)
    A = s.script()
    A.hide(79)
    A.write(79, "POŁUDNIOWA BRAMA\nPRZYKŁADOWEGO MIASTA", "censb", (500, 330), 42, a.ink, -5, a.sigma, align=-1, halo=((30, 110, 170), 0.3, 140))
    return {"A": A}


def sign14(s):
    a, b = s.look(0), s.look(1)
    a = s.look(Place([[566, 206], [990, 308], [962, 451], [532, 353]]), margin=0.0, both=True, grow=4, reach=0.12)
    b = s.look(Place([[508, 432], [1502, 648], [1468, 812], [450, 606]]), margin=0.0, both=True, grow=4, reach=0.12)
    B = s.script()
    B.hide(110)
    B.erase(110, a, tones=24)
    B.erase(110, b, tones=24)
    for n, (text, at, cap) in enumerate((("W PIERWSZEJ DZIELNICY\nPRZYKŁADOWEJ", (790, 318), 44), ("PRZYSTANEK POCIĄGÓW\nPODMIEJSKICH", (985, 628), 56))):
        B.write(110, text, "uib", (at[0] + 3, at[1] + 10), cap, (22, 24, 28), -12.5, 1.6, layer=58, gap=1.5)
        B.write(110, text, "uib", at, cap, a.ink, -12.5, a.sigma, gap=1.5)
    return {"B": B}


def sign15(s):
    a = s.look(0)
    A = s.script()
    A.hide(49)
    A.write(49, "TRUDNO ZGADNĄĆ,\nCO TU JEST", "printb", (306, 464), 36, a.ink, 12.5, a.sigma, gap=1.75, halo=((255, 255, 255), 0.4, 40), drift=(-22, -35))
    return {"A": A}


def sign16(s):
    a = s.look(3)
    A = s.script()
    A.hide(289)
    A.write(289, "PRZYKŁAD\nZATRZYMANY", "printb", (238, 622), 38, a.ink, 4, a.sigma, gap=1.7, halo=((255, 255, 255), 0.4, 20))
    return {"A": A}


def sign17(s):
    a = s.look(0)
    A = s.script()
    A.hide(165)
    A.write(165, "EXAMPLE CITY", "uisemi", (a.place.q[0][0] + 4, 895), 46, a.ink, 0, a.sigma, align=-1, spacing=0.1, halo=((20, 30, 10), 0.3, 50))
    return {"A": A}


def sign18(s):
    a = s.look(0)
    red = s.look(Place([[415, 872], [945, 872], [945, 1040], [415, 1040]]))
    A = s.script()
    A.hide(147)
    A.write(147, "PRZEDSTAWICIEL", "arialb", (118, 640), 58, red.ink, 0, a.sigma, align=-1, spacing=0.02)
    A.write(147, "DELEGACJI PRZYKŁADU", "arialb", (118, 720), 40, a.ink, 0, a.sigma, align=-1, spacing=0.02)
    return {"A": A}


def sign20(s):
    B = s.script()
    B.hide(285, 286)
    x0, y0, x1, y1 = 121, 560, 646, 696
    clean = np.asarray(s.picture, float)
    light, dark = np.median(clean[578:594, 138:150].reshape(-1, 3), 0), np.median(clean[620:636, 164:175].reshape(-1, 3), 0)
    fade = "\\fad(450,1)"
    head = f"{{\\an7\\pos(0,0)\\bord0\\shad0\\fscx{100 * B.kx:.4f}\\fscy{100 * B.ky:.4f}{fade}"
    B.add(286, head + f"\\1c{silnik.ass(light)}\\p1}}m {x0} {y0} l {x1} {y0} {x1} {y1} {x0} {y1}", 50)
    half, tall = 25.37, 42.2
    shapes = []
    for row in (-1, 0, 1):
        for n in range(-1, 13):
            x, y = 90 + 239 / 3 + 2 * half * n, 520 + 323 / 3 + 2 * tall * row
            shapes.append(f"m {x - half:.1f} {y:.1f} l {x:.1f} {y - tall:.1f} {x + half:.1f} {y:.1f} {x:.1f} {y + tall:.1f}")
    clip = f"\\clip({x0 * B.kx:.2f},{y0 * B.ky:.2f},{x1 * B.kx:.2f},{y1 * B.ky:.2f})"
    B.add(286, head + f"{B.blur(0.6)}{clip}\\1c{silnik.ass(dark)}\\p1}}" + " ".join(shapes), 51)
    for text, y, cap, room in (("Przykładowy opis postaci pod jej imieniem", 596, 20, 480), ("Przemek", 648, 40, 480)):
        B.write(286, text, "palab", (386, y + 3), cap, (0, 38, 40), 0, 0.8, layer=58, wide=room, extra=fade)
        B.write(286, text, "palab", (383, y), cap, (244, 247, 247), 0, 0.7, wide=room, extra=fade)
    return {"B": B}


def sign21(s):
    k = s.look(12)
    A = s.script()
    A.hide(15)
    for text, y in (("PRZYKŁADOWA", 52), ("OPOWIEŚĆ O BARDZO DŁUGIM TYTULE", 108)):
        A.write(15, text, "times", (960, y), 30, silnik.firm(k.ink, k.surface, 11), 0, k.sigma, spacing=0.14)
    return {"A": A}


def sign22(s):
    ink = np.median(np.asarray(s.picture, float)[600:700, 900:910].reshape(-1, 3), 0)
    A = s.script()
    A.hide(5)
    A.write(5, "Przykład jak żaden inny", "censb", (128, 1000), 32, (66, 46, 40), 0, 1.0, align=-1)
    return {"A": A}


def sign23(s):
    A = s.script()
    A.hide(271)
    x0, y0, x1, y1 = 1622, 612, 1904, 700
    fade = "\\fad(860,0)"
    head = f"{{\\an7\\pos(0,0)\\bord0\\shad0\\fscx{100 * A.kx:.4f}\\fscy{100 * A.ky:.4f}{fade}{A.blur(0.7)}"
    for grow, tone in ((5, (20, 20, 20)), (0, (250, 250, 248)), (-5, (20, 20, 20)), (-7, (250, 250, 248))):
        a, b, c, d = x0 - grow, y0 - grow, x1 + grow, y1 + grow
        A.add(271, head + f"\\1c{silnik.ass(tone)}\\p1}}m {a} {b} l {c} {b} {c} {d} {a} {d}", 50)
    A.write(271, "Przykładowa Kraina\nTestowo", "censb", ((x0 + x1) / 2, (y0 + y1) / 2), 20, (25, 25, 25), 0, 0.8, gap=1.75, extra=fade)
    return {"A": A}


def sign19(s):
    a, b = s.look(0), s.look(1)
    A = s.script()
    A.hide(331, 332)
    A.write(331, "Nowak", "ui", (1112, 340), 30, a.ink, -22.6, a.sigma)
    A.write(332, "Przykładowy komunikat", "ui", (1030, 508), 19, b.ink, -22.6, b.sigma)
    return {"A": A}


SINCE = {"sign01": 952.24, "sign02": 911.58}
"""Moment in seconds from which the Japanese text of a chat stands in its place; before it the sign stays as today."""

SIGNS: Final = {
    "sign01": (sign01, "057:212", (0, 0, 1920, 1080)),
    "sign02": (sign02, "056:198", (0, 0, 1920, 1080)),
    "sign03": (sign03, "108:185", (220, 130, 1720, 974)),
    "sign04": (sign04, "108:284", (0, 240, 1200, 915)),
    "sign05": (sign05, "104:80", (160, 60, 1760, 960)),
    "sign06": (sign06, "107:17", (380, 110, 1740, 875)),
    "sign07": (sign07, "005:307", (300, 140, 1500, 815)),
    "sign08": (sign08, "005:72", (100, 420, 1060, 960)),
    "sign09": (sign09, "057:87", (100, 40, 1820, 1007)),
    "sign10": (sign10, "061:127", (330, 60, 1530, 735)),
    "sign11": (sign11, "056:99", (120, 450, 1920, 1080)),
    "sign12": (sign12, "055:125", (0, 0, 1600, 1080)),
    "sign13": (sign13, "006:79", (0, 0, 1500, 844)),
    "sign14": (sign14, "006:110", (300, 40, 1700, 827)),
    "sign15": (sign15, "101:49", (0, 0, 1920, 1080)),
    "sign16": (sign16, "099:289", (0, 0, 1920, 1080)),
    "sign17": (sign17, "078:165", (0, 0, 1920, 1080)),
    "sign18": (sign18, "078:147", (0, 0, 1920, 1080)),
    "sign19": (sign19, "061:332", (560, 60, 1560, 623)),
    "sign20": (sign20, "008:286:1244.99", (0, 380, 1000, 943)),
    "sign21": (sign21, "054:15:94", (0, 0, 1920, 1080)),
    "sign22": (sign22, "103:5", (0, 0, 1920, 1080)),
    "sign23": (sign23, "104:271", (960, 0, 1920, 740)),
}
"""Chosen signs: maker, film with event and crop of the picture."""


def one(key):
    make, item, crop = SIGNS[key]
    s = Shot(item, crop)
    made = make(s)
    out = {"dzis": s.today()}
    for letter, script in made.items():
        script.since(SINCE.get(key))
        script.save(baza.CACHE / f"{key}-{letter}.ass")
        out[letter] = s.draw(script.subs)
    return key, {k: v.crop(crop) for k, v in out.items()}


if __name__ == "__main__":
    out, keys = sys.argv[1], sys.argv[2:] or list(SIGNS)
    with ProcessPoolExecutor(4) as pool:
        done = list(pool.map(one, keys))
    if out == "-":
        for key, versions in done:
            for letter, picture in versions.items():
                picture.save(baza.CACHE / f"kadr-{key}-{letter}.png")
        sys.exit()
    pictures, labels = [], []
    for key, versions in done:
        for letter in ("dzis", "A", "B"):
            if letter in versions:
                pictures.append(versions[letter])
                labels.append(f"{key} {letter}")
    baza.sheet(pictures, labels, 3 if len(keys) > 1 else min(3, len(pictures)), baza.HERE / out, cell=900)
