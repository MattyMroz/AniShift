"""Pairs with lines in Latin letters for the texts that have no Japanese pair: pary_lacina.py robocza|kontrolna -> pary-l/NNN.json (a copy of pary/ with these pairs added)

The Japanese pairs are not asked about again, so they cannot change. Only the working series. In the trial the screens of all films go together to spare requests;
in the product an episode asks only when it has such a text and such a line on one screen.
"""
import json
import re
import sys

import baza
import pary
import stol
import tekst


def title_of(name):
    return re.sub(r"[_.]+", " ", re.split(r"_?-?_?S\d\dE\d\d", baza.Path(baza.film(name)).stem)[0]).strip(" -")


def worth(lines):
    return sum(r["conf"] * len(r["text"]) for r in lines.values())


def is_title(name, text):
    """Whether the text of a sign is the title of the show: its logo stays as it is."""
    title, text = pary.plain(re.sub(r"^\[[^\]]*\]", "", title_of(name))), pary.plain(text)
    return len(text) > 4 and (text in title or pary.SequenceMatcher(None, title, text, autojunk=False).ratio() > 0.8)


def screens_of(name, rows, read):
    """Moments with a text without a pair and a Latin line; twins of the same lines and texts only once, the surer reading of the two."""
    out = []
    for key in sorted(read, key=float):
        lines = {n: dict(text=r["text"], box=pary.box_of(r["points"]), conf=r["conf"]) for n, r in enumerate(read[key]) if stol.latin(r["text"]) or stol.JAPANESE.search(r["text"])}
        here = [k for k, r in enumerate(rows) if not r["lines"] and r["start"] <= float(key) * 1000 < r["end"]]
        if not here or not any(stol.latin(r["text"]) for r in lines.values()):
            continue
        s = dict(t=float(key), key=key, film=name, title=title_of(name), lines=lines, texts=here, signs={tekst.mark_of(m): dict(en=rows[k]["src"], pl=rows[k]["pl"], box=rows[k]["today"] if rows[k]["where"] in ("przy", "srodek") else None) for m, k in enumerate(here)})
        if out and out[-1]["texts"] == here and len(out[-1]["lines"]) == len(lines):
            if worth(lines) > worth(out[-1]["lines"]):
                out[-1] = s
            continue
        out.append(s)
    return out


def told(number, s):
    line = lambda r: json.dumps(re.sub(r"(?<=[a-z]{2})(?=[A-Z][a-z])", " ", r["text"]), ensure_ascii=False)
    out = [f"SCREEN {number} ({s['title']})", "lines:", *(f"{n}: {line(r)}" for n, r in s["lines"].items() if stol.latin(r["text"]))]
    japanese = [line(r) for r in s["lines"].values() if not stol.latin(r["text"])]
    return "\n".join([*out, "japanese: " + (", ".join(japanese) or "none"), "subtitles:", *(f"{m}: {json.dumps(' '.join(g['pl'].split()), ensure_ascii=False)}" for m, g in s["signs"].items())])


def asked(screens):
    """Answers in the shape of the Japanese pairing: what every line means and which lines a text has."""
    if tekst.spent() >= tekst.LIMIT:
        raise SystemExit("limit of requests reached")
    tekst.spent(1)
    config = tekst.LlmConfig(engine_id="gemini", provider_model_id=tekst.MODEL, api_keys=tekst.Settings().gemini_api_keys, api_key_mode="rotate", temperature=0.0)
    parts = lambda role, text: tekst.LlmMessage(role, (tekst.TextPart(text),))
    with tekst.LlmService(config) as service:
        response = service.complete(tekst.LlmRequest(messages=(parts(tekst.LlmRole.SYSTEM, tekst.RULES["G"]), parts(tekst.LlmRole.USER, "\n\n".join(told(n, s) for n, s in enumerate(screens))))))
    found = {}
    for m in re.finditer(r'\{\s*"screen"', response.text):
        try:
            v = json.JSONDecoder().raw_decode(response.text[m.start():])[0]
            found[int(v["screen"])] = v
        except (ValueError, KeyError, TypeError) as error:
            print("broken screen", type(error).__name__, response.text[m.start():m.start() + 200])
    print("answered", len(found), "of", len(screens))
    out = []
    for n in range(len(screens)):
        lines, whole = (found.get(n) or {}).get("lines") or {}, (found.get(n) or {}).get("all") or {}
        signs = {}
        for k, v in lines.items():
            if v.get("sign") and int(v.get("close") or 0) >= 2:
                signs.setdefault(v["sign"], dict(lines=[], same="same" if whole.get(v["sign"], True) else "more"))["lines"].append(k)
        out.append(dict(raw=lines, mean={k: ("name: " if v.get("name") else "") + str(v.get("mean")) for k, v in lines.items()}, signs=signs))
    return out


if __name__ == "__main__":
    part = sys.argv[1]
    series = json.loads((baza.HERE / "podzial.json").read_text(encoding="utf-8"))[part]
    films, screens = {}, []
    for name, f in baza.films().items():
        path = baza.HERE / "pary" / f"{name}.json"
        if f["series"] in series and path.exists():
            films[name] = json.loads(path.read_text(encoding="utf-8"))
            screens += screens_of(name, films[name]["rows"], json.loads((baza.HERE / "odczyt" / f"{name}.json").read_text(encoding="utf-8"))["read"])
    print("screens", len(screens), "films", len({s["film"] for s in screens}), "texts", len({(s["film"], k) for s in screens for k in s["texts"]}))
    answers, usage = [], []
    for a in range(0, len(screens), 24):
        answers += asked(screens[a:a + 24])
        usage.append(len(screens[a:a + 24]))
    (baza.HERE / f"lacina-odpowiedz-{part}.json").write_text(json.dumps(dict(screens=screens, answers=answers), ensure_ascii=False, indent=0), encoding="utf-8")
    for s, a in zip(screens, answers):
        for (mark, _), k in zip(s["signs"].items(), s["texts"]):
            r = films[s["film"]]["rows"][k]
            got, same = tekst.picked(a, mark, s["lines"])
            if not got:
                continue
            mean = (a or {}).get("mean") or {}
            if not any(stol.latin(s["lines"][n]["text"]) for n in got):
                continue
            why = ("tytuł serii" if is_title(s["film"], r["pl"]) else None) or pary.doubt(r["pl"], r["src"], got, s["lines"], mean) or (None if same == "same" else "para niepełna")
            r.setdefault("doubts", []).append([s["key"], why, same, [s["lines"][n]["text"] for n in got], [mean.get(str(n)) for n in got]])
            if why is None and (not r["lines"] or worth({n: s["lines"][n] for n in got}) > r["conf"]):
                r.update(at=s["key"], lines=got, same=same, conf=worth({n: s["lines"][n] for n in got}), ja=" ".join(s["lines"][n]["text"] for n in got), mean=" ".join(re.sub(r"^\w+: ?", "", str(mean.get(str(n), ""))) for n in got))
    (baza.HERE / "pary-l").mkdir(exist_ok=True)
    for name, data in films.items():
        (baza.HERE / "pary-l" / f"{name}.json").write_text(json.dumps(data, ensure_ascii=False, indent=0), encoding="utf-8")
        for k, r in enumerate(data["rows"]):
            for d in r.get("doubts", []):
                print(name, k, repr(r["pl"][:44]), "TAKEN" if d[1] is None else d[1], d[2:], d[0])
    print("requests", len(usage), "all", tekst.spent(), usage)
