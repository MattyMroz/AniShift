"""Pair the signs of a whole episode with the readings of the screen in one request, from the text alone.

A screen is {"t": seconds, "lines": {id: {"text", "box"}}, "signs": {mark: {"en", "pl", "box"}}}; boxes are left, top, right, bottom in 1920x1080 pixels.
"""
from typing import Final
import json
import sys
import threading
import time
from pathlib import Path

import baza

sys.path.insert(0, str(baza.ROOT))
from anishift.config.settings import Settings
from anishift.services.llm import LlmConfig, LlmMessage, LlmRequest, LlmRole, LlmService, TextPart

HERE: Final = Path(__file__).resolve().parent
"""Folder of this script."""
MODEL, LIMIT = "gemini-3.5-flash-lite", 245
COUNT: Final = HERE / "zapytania.json"
"""File that counts the requests sent to the model."""
RULES: Final = {}
"""Prompts by their short name."""
RULES["C"] = """You check which Japanese text on the screen of an anime each translated sign belongs to.
You get the screens of one episode. Each screen has "lines": the Japanese lines that OCR read on the picture (it makes mistakes, misses letters and may read a drawing as letters), and "signs": texts of the subtitle file for that moment. "at" is a place as left, top, right, bottom in a 0-1000 grid; a sign without "at" has no place of its own.
The list is not clean: some signs belong to a different screen or to nothing in the picture, even when the screen has only one sign and one Japanese line. Finding those is the most important part of the task, a wrong pair does more harm than a missed one.

Work in two steps, screen by screen.
Step 1, "mean": for every line write what its Japanese text literally means in English, from the Japanese alone, before you look at the signs. Write "?" when the letters give no sense.
Step 2, "signs": for every sign compare its text with these meanings. The place only helps to choose between two lines with the same meaning.

For one sign give:
"lines": numbers of all lines that hold the Japanese text of this sign, in reading order; empty when no line says the same thing.
"same": how the meaning of these lines together compares with the sign: "same" (the same content; a free translation, a sound word, a name written in Latin letters or a few letters misread by OCR are fine), "less" (the sign says only a part of what stands in these lines), "more" (the sign also says something that these lines do not hold), "other" (a different content or nothing).

Answer with JSON only: {"screens": [{"screen": 1, "mean": {"0": "literal meaning", "3": "literal meaning"}, "signs": {"a": {"lines": [3, 4], "same": "same"}, "b": {"lines": [], "same": "other"}}}]} with every screen, every line and every sign."""


RULES["D"] = """You check which text on the screen of an anime each translated sign belongs to.
You get the screens of one episode. Each screen has "lines": the lines that OCR read on the picture, most of them Japanese, some in Latin letters (it makes mistakes, misses letters and may read a drawing as letters), and "signs": texts of the subtitle file for that moment. "at" is a place as left, top, right, bottom in a 0-1000 grid; a sign without "at" has no place of its own.
The list is not clean: some signs belong to a different screen or to nothing in the picture, even when the screen has only one sign and one line. Finding those is the most important part of the task, a wrong pair does more harm than a missed one.

Work in two steps, screen by screen.
Step 1, "mean": for every line write what its text literally means in English, from the line alone, before you look at the signs. Write "?" when the letters give no sense. For a line in Latin letters that is a name and not a message (a brand, a logo, the title of the show, the name of a shop, place, product or team, a nickname or account, a person or company of the credits) write "name: " and then the name.
Step 2, "signs": for every sign compare its text with these meanings. The place only helps to choose between two lines with the same meaning.

For one sign give:
"lines": numbers of all lines that hold the text of this sign, in reading order; empty when no line says the same thing. When a Japanese line and a line in Latin letters say the same, give only the Japanese line.
"same": how the meaning of these lines together compares with the sign: "same" (the same content; a free translation, a sound word, a name written in Latin letters or a few letters misread by OCR are fine), "less" (the sign says only a part of what stands in these lines), "more" (the sign also says something that these lines do not hold), "other" (a different content or nothing).

Answer with JSON only: {"screens": [{"screen": 1, "mean": {"0": "literal meaning", "3": "literal meaning"}, "signs": {"a": {"lines": [3, 4], "same": "same"}, "b": {"lines": [], "same": "other"}}}]} with every screen, every line and every sign."""


RULES["E"] = """You check whether a translated sign of an anime episode belongs to a text in Latin letters on the screen.
Each screen has "lines": the lines in Latin letters that OCR read on the picture (it makes mistakes, misses letters and may read a drawing or Japanese letters as Latin ones), and "signs": texts of the subtitle file for that moment for which no Japanese text was found. "at" is a place as left, top, right, bottom in a 0-1000 grid.
Most of these signs have nothing to do with these lines: they translate a Japanese text or a sound that OCR did not read. Finding those is the most important part of the task, a wrong pair does more harm than a missed one.

Work in two steps, screen by screen.
Step 1, "read", for every line, before you look at the signs: "text: " and what it says in English when it is a word or a sentence with a meaning, large and decorated or not (a caption, a label, a call, a result, an answer, a Japanese word written in Latin letters); "name: " and the name when it is the name of a brand, a shop, a place, a product, a company, a show or its logo, a nickname, an account or a person of the credits; "?" when the letters give no sense.
Step 2, "signs": for every sign compare its text with these lines.

For one sign give:
"lines": numbers of all lines that hold the text of this sign, in reading order; empty when no line says the same thing.
"same": "same" (the same content, a free translation is fine), "less" (the sign says only a part of what stands in these lines), "more" (the sign also says something that these lines do not hold), "other" (a different content or nothing).

Answer with JSON only: {"screens": [{"screen": 1, "mean": {"0": "text: what it says", "3": "name: Name"}, "signs": {"a": {"lines": [0], "same": "same"}, "b": {"lines": [], "same": "other"}}}]} with every screen, every line ("mean" holds step 1) and every sign."""


RULES["F"] = """You check which text on the screen of an anime each Polish sign belongs to.
Each screen has "lines": the lines that OCR read on the picture, some in Latin letters, some Japanese (it makes mistakes, misses letters and may read a drawing as letters), and "signs": Polish texts of the subtitle file for that moment. "at" is a place as left, top, right, bottom in a 0-1000 grid.
These signs are the rest that could not be placed before. For most of them no line on the screen says the same, because they translate a sound or a text that OCR missed; then "lines" is empty. Finding those is the most important part of the task, a wrong pair does more harm than a missed one.

Work in two steps, screen by screen.
Step 1, "mean": for every line write what it literally means in Polish, from the line alone, before you look at the signs, for example "EXIT" is "wyjście", "SALE" is "wyprzedaż", "RIVER" is "rzeka". Never copy the line. OCR may join words ("NOENTRY" is "NO ENTRY") or cut one sentence into several lines; then write the meaning of the whole sentence at its first line and "+" at the next ones. Write "?" when the letters give no sense. When a line in Latin letters only names something (a brand, a shop, a place, a product, a company, a show or its logo, a nickname, an account, a person) write "name: " and the name; a common word is not a name, however large or decorated it is, and neither is a phrase that has a name in it ("Tom's room" is "pokój Toma").
Step 2, "signs": for every sign compare its text with these meanings. The subtitles are translated freely: a call may stand for another call to the same thing, a word for the people it speaks of. The place on the screen, the same number of words or a common mood are no reason for a pair.

For one sign give:
"lines": numbers of the lines that hold the text of this sign and no other lines, in reading order; empty when no line says the same thing. When a Japanese line and a line in Latin letters say the same, give only the Japanese line.
"same": how the meaning of these lines together compares with the sign: "same" (the same content; a free translation or a few letters misread by OCR are fine), "less" (the sign says only a part of what stands in these lines), "more" (the sign also says something that these lines do not hold), "other" (a different content or nothing).

Answer with JSON only: {"screens": [{"screen": 1, "mean": {"0": "znaczenie", "3": "znaczenie"}, "signs": {"a": {"lines": [0], "same": "same"}, "b": {"lines": [], "same": "other"}}}]} with every screen, every line and every sign."""


RULES["G"] = """You get moments of anime episodes. Each has "lines": texts in Latin letters that stand on the picture, read by OCR (it makes mistakes, joins words, cuts a sentence into lines and may read a drawing as letters), "japanese": the Japanese lines of the same picture, and "subtitles": Polish texts shown at that moment.
Some subtitles translate one of the lines. Many translate something else: a Japanese text, a sound or a text that OCR missed.

For every line in Latin letters answer in this order:
"mean": what it literally means in Polish, from the line alone, for example "EXIT" is "wyjście", "RIVER" is "rzeka", "NOENTRY" is "zakaz wstępu"; when a sentence runs over several lines, the meaning of the whole sentence at each of them; "?" when the letters give no sense.
"name": true when the line only names something (a brand, a shop, a place, a product, a company, a show or its logo, a nickname, an account, a person), false for a common word and for a phrase that has a name in it.
"sign": the letter of the subtitle whose text is the nearest to "mean", or null when the picture has no subtitle or "mean" is "?".
"close": how near they are. 3: the subtitle says the same. 2: the subtitle is a free translation of this line (another call to the same thing, the people instead of their result, another word order). 1: the same topic only, or a guess because both stand on the picture. 0: something else, or one of the Japanese lines says it.
Then "all": for every subtitle with 2 or 3, true when its lines hold everything the subtitle says, false when the subtitle says more.

Answer with JSON only: {"screens": [{"screen": 0, "lines": {"0": {"mean": "wyjście", "name": false, "sign": "a", "close": 3}, "2": {"mean": "?", "name": false, "sign": null, "close": 0}}, "all": {"a": true}}]} with every screen and every line in Latin letters. Inside a text use no quotation marks."""


LOCK: Final = threading.Lock()
"""Lock that keeps threads from filling one cache folder twice."""


def spent(add=0):
    with LOCK:
        n = json.loads(COUNT.read_text(encoding="utf-8")) if COUNT.exists() else 0
        if add:
            COUNT.write_text(json.dumps(n + add), encoding="utf-8")
        return n + add


def grid(box):
    return [round(box[0] / 1.92), round(box[1] / 1.08), round(box[2] / 1.92), round(box[3] / 1.08)]


def mark_of(n):
    return chr(97 + n) if n < 26 else chr(97 + n // 26 - 1) + chr(97 + n % 26)


def told(number, screen):
    rows = [f"SCREEN {number} ({screen['title'] + ', ' if screen.get('title') else ''}{int(screen['t'] // 60)}:{int(screen['t'] % 60):02d})", "lines:"]
    rows += [f"{n}: {json.dumps(r['text'], ensure_ascii=False)} at {grid(r['box'])}" for n, r in screen["lines"].items()]
    rows.append("signs:")
    for mark, g in screen["signs"].items():
        en, pl = " ".join(g["en"].split()), " ".join(g["pl"].split())
        text = f"English {json.dumps(en, ensure_ascii=False)}, Polish {json.dumps(pl, ensure_ascii=False)}" if en != pl else f"Polish {json.dumps(pl, ensure_ascii=False)}"
        rows.append(f"{mark}: {text}" + (f" at {grid(g['box'])}" if g.get("box") else ""))
    return "\n".join(rows)


def pair(screens, prompt="C", batch=1000, title=""):
    """Answers of the model, one dict a screen, and the usage; a broken answer is asked again in halves."""
    out, usage = [None] * len(screens), []
    jobs = [list(range(a, min(a + batch, len(screens)))) for a in range(0, len(screens), batch)]
    config = LlmConfig(engine_id="gemini", provider_model_id=MODEL, api_keys=Settings().gemini_api_keys, api_key_mode="rotate", temperature=0.0)
    with LlmService(config) as service:
        while jobs:
            job = jobs.pop(0)
            if spent() >= LIMIT:
                raise SystemExit("limit of requests reached")
            spent(1)
            began = time.time()
            text = (f"Anime: {title}\n\n" if title else "") + "\n\n".join(told(n, screens[n]) for n in job)
            response = service.complete(LlmRequest(messages=(LlmMessage(LlmRole.SYSTEM, (TextPart(RULES[prompt]),)), LlmMessage(LlmRole.USER, (TextPart(text),)))))
            usage.append(dict(s=round(time.time() - began, 1), into=response.usage.input_tokens, out=response.usage.output_tokens, screens=len(job)))
            try:
                found = json.JSONDecoder().raw_decode(response.text[response.text.index("{"):])[0]["screens"]
                for s in found:
                    out[int(s["screen"])] = dict(mean=s.get("mean") or {}, signs=s.get("signs") or {})
            except (ValueError, KeyError, TypeError) as error:
                print("broken answer", type(error).__name__, error, "screens", len(job))
            lost = [n for n in job if out[n] is None]
            if lost and len(job) > 1:
                half = len(lost) // 2 + 1
                jobs = [part for part in (lost[:half], lost[half:]) if part] + jobs
    return out, usage


def picked(answer, mark, lines):
    """Numbers of the lines the model gave to a sign and how they compare; a pair of another content is no pair."""
    row = (answer or {"signs": {}})["signs"].get(mark) or {}
    numbers = [int(n) for n in row.get("lines") or [] if str(n).lstrip("-").isdigit() and int(n) in lines]
    return ([] if row.get("same") == "other" else numbers), row.get("same")
