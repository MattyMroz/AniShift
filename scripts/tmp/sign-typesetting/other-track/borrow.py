"""Build today's Polish subtitles and the ones with signs taken from the richer track, laid out by AniShift itself."""

from typing import Final
import json
import re
import sys
import time
import unicodedata
from pathlib import Path

from anishift.config.settings import Settings
from anishift.services.fonts import FontIndex, system_font_paths
from anishift.services.llm import LlmConfig, LlmMessage, LlmRequest, LlmRole, LlmService, TextPart
from anishift.services.subtitles import FontSources, layout_translated, sign_parts, visible_text
from anishift.services.subtitles.classifier import written_in_capitals
from anishift.services.subtitles.geometry import RenderProfile, letter_size, screen_rects
from anishift.services.subtitles.restyle import DialogueFont
from anishift.services.subtitles.service import _source_texts, _split_with
from pairing import capital_sentence, fits, folder_like, names_of, numbers, plan_of, together, tracks_of, typeset, words
from pysubs2 import SSAFile, SSAStyle
from signs import ROOT, WORK

MODEL: Final = "gemini-3.5-flash-lite"
"""Model that translates the signs."""
FONT: Final = DialogueFont.from_file(ROOT / "external/fonts/video/ITC Officina Sans Std PL - Bold.ttf")
"""Typeface of the dialogue, used to lay out text."""
CHUNK = 24
"""Most signs in one request."""
EASY_LETTERS_PER_S = 26
"""Letters a second a viewer reads beside the dialogue; a longer sign is asked to be shortened to this."""
MOST_LETTERS_PER_S = 38
"""Letters a second above which an answer is too long to stay on the screen."""
WHOLE = 0.75
"""Share of the words of a caption that one sign has to say to carry it alone."""
SAME_WORDS = 0.4
"""Share of the words of a caption that the signs replacing it must say, so a wrong pairing leaves the caption alone."""
SMALLEST = 27
"""Letter height on a 1080 line screen below which a sign is not worth adding."""
SMALLEST_MOVED = 32
"""Letter height on a 1080 line screen below which a readable caption is not moved into its sign."""
REPEATED = 0.6
"""Share of the words of a sign and of a Polish line on the screen from which the viewer reads the same thing twice."""
OUTSIDE = 0.03
"""Share of a sign that may leave the screen."""
NUMBER_WORD = re.compile(r"\b(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|\w+teen|\w+ty|hundred|thousand|million|first|second|third|\w+th)\b", re.IGNORECASE)
"""Number written in letters, which the Polish text may write in digits."""
RULES: Final = """You translate the signs of an anime episode from English to Polish. Each screen has "signs": English texts that a typesetter placed next to the Japanese writing, each a list of its parts; "captions": plain Polish captions of the same screen by a human translator, in capitals; "dialogue": the Polish lines spoken at that moment.
For every sign give:
"pl": the Polish text of each part, the same number of parts in the same order, never empty; "|" is a line break of the sign, keep the same lines. Translate this sign only; never copy text or numbers from another sign. Short, natural, correct Polish, as a sign: "Exit" above a door is "Wyjście", "Entrance" is "Wejście". When a caption of the same screen says the same thing, use the words of the caption. Sentence case, not capitals. Keep every number of the sign; write money like "71 052 jeny", decimals with a comma. Use names as listed and the words of "Terms", signs that the human translator already put into Polish. With "max", the whole text has to fit in that many letters: shorten it to the main point, but keep the numbers.
"kind": "series" for the name of the series, "credits" for staff names, "sound" for a sound effect or a cry, else "text".
"said": true only when a dialogue line of this screen already tells the viewer the same as the sign.
"captions": for every caption the list of ids of the signs that say together everything it says, or an empty list.
Answer with JSON only: {"signs": {"s12": {"pl": ["..."], "kind": "text", "said": false}}, "captions": {"c3": ["s12"]}} with every id."""
"""Prompt that translates the signs."""
PROOF: Final = """You are a Polish editor of signs in an anime. Each item has the English text and its Polish translation, "|" marks a line break.
Correct only real mistakes of the Polish: wrong meaning, words that do not exist, literal nonsense, missing Polish letters, cases, forms after numbers (1 jen, 2 jeny, 5 jenów, 71 052 jeny). Keep the numbers, the line breaks, the length and everything that is already right.
Answer with JSON only: {"<id>": "<Polish>"} with every id."""
"""Prompt that proofreads the translation."""


def ask(series, polish, donor, plan, names):
    """Return the Polish parts of the undecided signs, which signs carry each caption, and the cost."""
    screens = [screen for screen in plan.asked if any(typeset(donor.signs[number], donor) for number in screen.signs) or not screen.captions]
    chunks, answers, carriers, cost = [[]], {}, {}, {"requests": 0, "in": 0, "out": 0, "seconds": 0.0}
    for screen in screens:
        if chunks[-1] and sum(len(item.signs) for item in chunks[-1]) + len(screen.signs) > CHUNK:
            chunks.append([])
        chunks[-1].append(screen)
    if not chunks[0]:
        return answers, carriers, cost
    terms = {donor.signs[number].text.replace("\n", " "): capital_sentence(polish.signs[other].text, "a", names).replace("\n", " ") for number, other in plan.moved.items()}
    config = LlmConfig(engine_id="gemini", provider_model_id=MODEL, api_keys=Settings().gemini_api_keys, api_key_mode="rotate", temperature=0.0)
    started = time.time()
    with LlmService(config) as service:
        for chunk in chunks:
            items = [_screen_item(screen, polish, donor) for screen in chunk]
            text = f"Series: {series}\nNames: {', '.join(sorted(set(names.values())))}\nTerms: {json.dumps(terms, ensure_ascii=False)}\nScreens: {json.dumps(items, ensure_ascii=False)}"
            for _ in range(3):
                response = service.complete(LlmRequest(messages=(LlmMessage(LlmRole.SYSTEM, (TextPart(RULES),)), LlmMessage(LlmRole.USER, (TextPart(text),)))))
                cost["requests"] += 1
                cost["in"] += response.usage.input_tokens or 0
                cost["out"] += response.usage.output_tokens or 0
                try:
                    found = json.JSONDecoder().raw_decode(response.text[response.text.index("{"):])[0]
                    signs = {int(key[1:]): {"pl": [str(part) for part in value["pl"]], "kind": value["kind"], "said": value["said"]} for key, value in found["signs"].items()}
                    captions = {int(key[1:]): [int(sign[1:]) for sign in value] for key, value in found["captions"].items()}
                    break
                except (ValueError, KeyError, TypeError, AttributeError) as error:
                    print("broken answer", type(error).__name__)
            else:
                raise SystemExit("three broken answers in a row")
            answers |= signs
            carriers |= captions
        keys = [key for key, value in answers.items() if value["kind"] == "text" and key < len(donor.signs)]
        for first in range(0, len(keys), 2 * CHUNK):
            items = {f"s{key}": {"en": donor.signs[key].text.replace("\n", "|"), "pl": " || ".join(answers[key]["pl"])} for key in keys[first:first + 2 * CHUNK]}
            response = service.complete(LlmRequest(messages=(LlmMessage(LlmRole.SYSTEM, (TextPart(PROOF),)), LlmMessage(LlmRole.USER, (TextPart(json.dumps(items, ensure_ascii=False)),)))))
            cost["requests"] += 1
            cost["in"] += response.usage.input_tokens or 0
            cost["out"] += response.usage.output_tokens or 0
            try:
                found = json.JSONDecoder().raw_decode(response.text[response.text.index("{"):])[0]
            except ValueError:
                print("broken proof, first answers stay")
                continue
            for name, text in found.items():
                key = int(name[1:]) if name[1:].isdigit() else -1
                parts = str(text.get("pl", "") if isinstance(text, dict) else text).split(" || ")
                if key in answers and all(parts) and len(parts) == len(answers[key]["pl"]) and parts != answers[key]["pl"]:
                    print("proof", donor.signs[key].text.replace("\n", "|")[:60], "|", answers[key]["pl"], "->", parts)
                    answers[key]["pl"] = parts
    cost["seconds"] = round(time.time() - started, 1)
    return answers, carriers, cost


def _screen_item(screen, polish, donor):
    signs = []
    for number in screen.signs:
        sign = donor.signs[number]
        event = donor.dialogue[sign.events[0]]
        item = {"id": f"s{number}", "en": [visible_text(part.text).strip().replace("\n", "|") for part in sign_parts(event, donor.split.subs.styles.get(event.style))]}
        budget = int(EASY_LETTERS_PER_S * (sign.end - sign.start) / 1000)
        if len(sign.text) > budget:
            item["max"] = budget
        signs.append(item)
    start, end = min(donor.signs[number].start for number in screen.signs), max(donor.signs[number].end for number in screen.signs)
    captions = {event for number in screen.captions for event in polish.signs[number].events}
    dialogue = [visible_text(event.text).replace("\n", " ") for number, event in enumerate(polish.dialogue) if event.start < end + 1000 and event.end > start - 1000 and number not in captions]
    return {"signs": signs, "captions": [{"id": f"c{number}", "pl": polish.signs[number].text.replace("\n", " ")} for number in screen.captions], "dialogue": dialogue}


def worded(sign, answer, donor, names):
    """Return the parts of an answer written like the sign: its lines, its first letter and its capitals."""
    event = donor.dialogue[sign.events[0]]
    wanted = len(sign_parts(event, donor.split.subs.styles.get(event.style)))
    parts = [part.strip(" |") for part in answer["pl"]]
    if wanted == 1:
        parts = ["|".join(parts)]
    parts = [re.sub(r"\s*\|\s*", "\n" if wanted == 1 else " ", part) for part in parts]
    if not typeset(sign, donor):
        return [part.upper() if written_in_capitals(sign.text) else part for part in parts]
    parts = [capital_sentence(part, sign.text, names) for part in parts]
    parts = [re.sub(r"(?<=\d) (?=\d{3}(?!\d))", "\u00a0", part) for part in parts]
    first = next((char for char in sign.text if char.isalpha()), "a")
    if first.isupper() and parts and parts[0][:1].islower():
        parts[0] = parts[0][:1].upper() + parts[0][1:]
    return parts


def decide(polish, donor, plan, answers, carriers, names, barred, matches):
    """Return the Polish parts of every sign to add, how each was found, and the captions they replace."""
    texts, how, dropped, moved = {}, {}, set(), set()
    for number, other in plan.moved.items():
        if typeset(donor.signs[number], donor) and number not in barred:
            texts[number] = [capital_sentence(polish.signs[other].text, donor.signs[number].text, names)]
            how[number] = "moved"
            dropped.add(other)
    refused, human = {number: "covers a Polish line" for number in barred}, set()
    known = {"senpai", "chan", "kun", "san"} | {word for event in polish.dialogue for word in words(visible_text(event.text))}
    for screen in plan.asked:
        good = {}
        named_any = {number for other in screen.captions for number in carriers.get(other, [])}
        for number in screen.signs:
            if number in barred:
                continue
            sign = donor.signs[number]
            answer = answers.get(number, {"pl": [], "kind": "text", "said": False})
            parts = worded(sign, answer, donor, names)
            reason = _fault(sign, parts, answer, donor.dialogue[sign.events[0]], donor.split.subs.styles, in_caption=number in named_any)
            if not reason and words(" ".join(parts)) == words(sign.text) and any(word not in known for word in words(sign.text) if not word.isdigit()):
                reason = "left in English"
            if reason:
                refused[number] = reason
            else:
                good[number] = parts
        for other in screen.captions:
            caption = polish.signs[other].text
            named = [number for number in good if together(donor.signs[number], polish.signs[other]) and alike(" ".join(good[number]), caption) > 0 and alike(caption, " ".join(good[number])) > 0]
            best = max(named, key=lambda number: alike(caption, " ".join(good[number])), default=None)
            if best is not None and alike(caption, " ".join(good[best])) >= WHOLE:
                named = [best]
            said = " ".join(" ".join(good[number]) for number in named)
            left_out = " ".join(" ".join(answers[number]["pl"]) for number in screen.signs if number not in good and number in answers and together(donor.signs[number], polish.signs[other]))
            whole = alike(caption, f"{said} {left_out}") <= alike(caption, said)
            matches[polish.signs[other].text] = (sorted(carriers.get(other, [])), sorted(named))
            if named and whole and set(numbers(caption)) <= set(numbers(said)) and alike(caption, said) >= SAME_WORDS:
                dropped.add(other)
                moved.update(named)
                if len(named) == 1 and len(good[named[0]]) == 1 and fits(caption, donor.signs[named[0]].text):
                    good[named[0]] = [capital_sentence(caption, donor.signs[named[0]].text, names)]
                    human.add(named[0])
                continue
            for number in screen.signs:
                if together(donor.signs[number], polish.signs[other]) and good.pop(number, None):
                    refused[number] = "caption stays"
        lines = [event for number, event in enumerate(polish.dialogue) if not any(number in polish.signs[other].events for other in dropped)]
        for number, parts in good.items():
            text = " ".join(parts)
            twice = next((visible_text(line.text) for line in lines if together(donor.signs[number], line) and len(words(text)) > 1
                          and min(alike(text, visible_text(line.text)), 1) >= REPEATED), None)
            if twice and number not in moved:
                refused[number] = f"repeats: {twice}"
                continue
            texts[number] = parts
            how[number] = "paired" if number in human else "model"
    return texts, how, dropped, refused, moved | set(plan.moved)


def alike(caption, text):
    """Return the share of the words of a caption that a text also has, compared by their first letters."""
    def stems(value):
        plain = unicodedata.normalize("NFD", value.casefold().replace("ł", "l"))
        return [word[:4] for word in words("".join(char for char in plain if not unicodedata.combining(char)))]

    own, others = stems(caption), set(stems(text))
    return sum(stem in others for stem in own) / max(1, len(own))


def _fault(sign, parts, answer, event, styles, *, in_caption):
    """Return why an answer cannot go on the screen, or an empty string."""
    if len(parts) != len(sign_parts(event, styles.get(event.style))) or not all(parts):
        return "wrong parts"
    if answer["kind"] != "text":
        return str(answer["kind"])
    if answer["said"] and not in_caption:
        return "said in the dialogue"
    text = " ".join(parts)
    ours, theirs = set(numbers(text)), set(numbers(sign.text))
    if theirs - ours or (ours - theirs and not NUMBER_WORD.search(sign.text)):
        return f"other numbers: {text}"
    if sum(char.isalpha() for char in text) > MOST_LETTERS_PER_S * (sign.end - sign.start) / 1000:
        return "too long to read"
    return ""


def scaled(text, by):
    """Write the tags of one event for a script canvas ``by`` times as large."""
    text = re.sub(r"(\\(?:fs|fsp|[xy]?bord|[xy]?shad|pbo))(-?\d+(?:\.\d+)?)", lambda found: f"{found[1]}{float(found[2]) * by:g}", text)

    def points(found):
        numbers_in = found[2].split(",")
        kept = 4 if found[1] == "move" else len(numbers_in)
        return f"\\{found[1]}({','.join(f'{float(value) * by:g}' if place < kept else value.strip() for place, value in enumerate(numbers_in))})"

    return re.sub(r"\\(pos|move|org|i?clip)\(([-\d., ]+)\)", points, text)


def merged(polish, donor, texts, dropped):
    """Return the Polish file with the chosen signs still in English, its decisions and the texts to lay out."""
    subs = SSAFile()
    source = polish.split.subs
    subs.info, subs.styles = dict(source.info), {name: style.copy() for name, style in source.styles.items()}
    srt = polish.path.suffix == ".srt"
    if srt:
        subs.info |= {"PlayResX": donor.split.subs.info.get("PlayResX", "640"), "PlayResY": donor.split.subs.info.get("PlayResY", "360"), "WrapStyle": "0", "ScaledBorderAndShadow": "yes"}
    by = RenderProfile.from_subs(subs, None).play_res_y / RenderProfile.from_subs(donor.split.subs, None).play_res_y if donor.path.suffix == ".ass" else 1.0
    gone = {event for number in dropped for event in polish.signs[number].events}
    decisions = []
    for number, event in enumerate(polish.dialogue):
        if number not in gone:
            subs.events.append(event.copy())
            decisions.append(polish.split.decisions[number])
    base = len(subs.events)
    plain = next((polish.dialogue[sign.events[0]].style for sign in polish.signs if not sign.placed), None) or next(event.style for event, decision in zip(polish.dialogue, polish.decisions, strict=True) if decision == "spoken")
    wanted, owners = {}, {}
    for number, parts in texts.items():
        sign = donor.signs[number]
        for index in sign.events:
            event = donor.dialogue[index].copy()
            if typeset(sign, donor):
                name = f"sign {event.style}" if event.style in subs.styles or re.search("default|main", event.style, re.IGNORECASE) else event.style
                if name not in subs.styles:
                    style = donor.split.subs.styles[event.style].copy()
                    for key in ("fontsize", "outline", "shadow", "spacing"):
                        setattr(style, key, getattr(style, key) * by)
                    for key in ("marginl", "marginr", "marginv"):
                        setattr(style, key, round(getattr(style, key) * by))
                    subs.styles[name] = style
                event.style, event.text = name, scaled(event.text, by) if by != 1 else event.text
                if "\\q" not in event.text and subs.info.get("WrapStyle", "0") != donor.split.subs.info.get("WrapStyle", "0"):
                    event.text = f"{{\\q{donor.split.subs.info.get('WrapStyle', '0')}}}" + event.text
            else:
                top = "\\an8" in event.text
                event.style, event.layer = plain, polish.dialogue[0].layer
                event.text = ("{\\an8}" if top else "") + " ".join(parts).replace("\n", "\\N")
            owners[len(subs.events)] = number
            wanted[len(subs.events)] = "\n".join(parts) if typeset(sign, donor) else visible_text(event.text)
            subs.events.append(event)
            decisions.append("displayed")
    subs.styles.setdefault("Default", SSAStyle())
    split = _split_with("ass", subs, list(subs.events), tuple(decisions), polish.split.verdicts)
    own = {index: text for index, text in _source_texts(split).items() if index < base}
    return split, own | wanted, owners


def overlaps(first, second):
    """Return the shared area of two boxes as a share of the smaller one."""
    wide, tall = min(first.right, second.right) - max(first.left, second.left), min(first.bottom, second.bottom) - max(first.top, second.top)
    if wide <= 0 or tall <= 0:
        return 0.0
    return wide * tall / max(1.0, min((box.right - box.left) * (box.bottom - box.top) for box in (first, second)))


def measured(subs, owners, fonts):
    """Return for each added sign its letter height on a 1080 line screen and the Polish lines it covers."""
    index = FontIndex.build((*fonts.episode, *FONT.files), fonts.system)
    profile = RenderProfile.from_subs(subs, index)
    boxes = {}

    def rects(place):
        if place not in boxes:
            boxes[place] = screen_rects(subs.events[place], subs.events[place].text, profile)
        return boxes[place]

    facts = {}
    for place, number in owners.items():
        event = subs.events[place]
        height = letter_size(event, profile)[1] * 1080 / profile.play_res_y
        covers = []
        for other, line in enumerate(subs.events):
            if other in owners or line.type != "Dialogue" or min(event.end, line.end) - max(event.start, line.start) < 200:
                continue
            worst = max((overlaps(mine, its) for mine in rects(place) for its in rects(other)), default=0.0)
            if worst > 0.12:
                covers.append((round(worst, 2), visible_text(line.text).replace("\n", " ")))
        away = max(((1 - (max(0, min(box.right, profile.play_res_x) - max(box.left, 0)) * max(0, min(box.bottom, profile.play_res_y) - max(box.top, 0))) / max(1.0, (box.right - box.left) * (box.bottom - box.top))) for box in rects(place)), default=0.0)
        fact = facts.setdefault(number, {"height": round(height, 1), "covers": [], "outside": round(away, 2)})
        fact["covers"] += [cover for cover in covers if cover not in fact["covers"]]
    return facts


def main():
    for prefix in sys.argv[1:]:
        started = time.time()
        folder = folder_like(prefix)
        info, polish, donor, spoken = tracks_of(folder)
        out = WORK / "out" / folder.name
        out.mkdir(parents=True, exist_ok=True)
        plan, names = plan_of(polish, donor, spoken), names_of(polish)
        saved = out / "answers.json"
        if saved.exists():
            stored = json.loads(saved.read_text(encoding="utf-8"))
            answers, carriers, cost = {int(key): value for key, value in stored["signs"].items()}, {int(key): value for key, value in stored["captions"].items()}, stored["cost"]
        else:
            answers, carriers, cost = ask(re.split(r" - S\d+E|\.S\d+E| - \d+ \[", info["video"])[0], polish, donor, plan, names)
            saved.write_text(json.dumps({"signs": answers, "captions": carriers, "cost": cost}, ensure_ascii=False, indent=1), encoding="utf-8")
        fonts = FontSources(tuple(sorted((folder / "fonts").glob("*"))) if (folder / "fonts").exists() else (), system_font_paths())
        crowded = {}
        for _ in range(4):
            matches = {}
            texts, how, dropped, refused, moved = decide(polish, donor, plan, answers, carriers, names, crowded, matches)
            split, wanted, owners = merged(polish, donor, texts, dropped)
            laid = layout_translated(split, wanted, fonts=fonts, dialogue_font=FONT, own_text=True)
            facts = measured(laid.subs, owners, fonts)
            new = {number: fact["covers"] for number, fact in facts.items() if typeset(donor.signs[number], donor) and (fact["covers"] or fact["outside"] > OUTSIDE or fact["height"] < (SMALLEST_MOVED if number in moved else SMALLEST))}
            if not new:
                break
            crowded |= new
        laid.subs.save(str(out / "after.ass"))
        split, wanted, _ = merged(polish, donor, {}, set())
        today = layout_translated(split, wanted, fonts=fonts, dialogue_font=FONT, own_text=True)
        today.subs.save(str(out / "today.ass"))
        spoken_before = [(event.start, event.end, visible_text(event.text)) for event, decision in zip(polish.dialogue, polish.decisions, strict=True) if decision == "spoken"]
        spoken_after = {(event.start, event.end, " ".join(visible_text(event.text).split())) for event in laid.subs.events}
        lost = [line for line in spoken_before if (line[0], line[1], " ".join(line[2].split())) not in spoken_after]
        rows = [{"number": number, "start": donor.signs[number].start, "end": donor.signs[number].end, "en": donor.signs[number].text, "pl": " | ".join(texts[number]), "how": how[number], "typeset": typeset(donor.signs[number], donor)} | facts[number] for number in texts]
        rows.sort(key=lambda row: row["start"])
        report = {"video": info["video"], "donor": donor.path.name, "rows": rows, "dropped": [polish.signs[number].text for number in sorted(dropped)],
                  "kept_captions": [sign.text for number, sign in enumerate(polish.signs) if not sign.placed and number not in dropped],
                  "refused": {donor.signs[number].text: reason for number, reason in refused.items()}, "skipped": {donor.signs[number].text: reason for number, reason in plan.skipped.items()},
                  "matches": matches, "cost": cost, "seconds": round(time.time() - started, 1), "lost_lines": lost}
        (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
        captions = sum(not sign.placed for sign in polish.signs)
        print(f"{info['video'][:50]:50} donor {len(donor.signs)} | added {len(rows)} (moved {list(how.values()).count('moved')}, paired by model {list(how.values()).count('paired')}, translated {list(how.values()).count('model')}) | captions {captions} replaced {len(dropped)} | "
              f"refused {len(refused)} skipped {len(plan.skipped)} | on dialogue {len(crowded)} | small {sum(row['height'] < 24 for row in rows)} | lost lines {len(lost)} | {cost} | {report['seconds']} s", flush=True)


if __name__ == "__main__":
    main()
