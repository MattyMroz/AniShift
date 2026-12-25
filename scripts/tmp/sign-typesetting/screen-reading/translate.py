"""Ask the free Gemini model which blocks deserve a Polish sign and how they read, with the picture and the dialogue."""

from typing import Final
import io
import json
import re
import sys
import time
from collections import Counter

from anishift.config.settings import Settings
from anishift.services.llm import FilePart, LlmConfig, LlmMessage, LlmRequest, LlmRole, LlmService, TextPart
from common import EPISODES, LATE, WORK, clock, dialogue_of, used_subtitles
from PIL import Image, ImageDraw, ImageFont

BATCH: Final = 5
"""Number of screens in one request."""
MODEL: Final = "gemini-3.5-flash-lite"
"""Model that chooses and translates the signs."""
RULES: Final = """You add Polish signs to an anime episode for a Polish viewer who does not read Japanese.
You get several screens. Each screen has a picture with numbered red frames, the OCR reading of each frame (it may have mistakes, trust the picture), how long it stays on screen, and the Polish lines that the viewer already sees at that moment.
Judge and translate every numbered block.

"kind", one of: system (game or status window), message (chat, mail, notification), caption (text laid over the picture by the makers: time, place, name, balance), title (episode title), document (letter, card, book page, notes held up for the viewer), headline, screen (menus, labels and tables of a program), shop, product, logo, credits, background.
"use", one of: needed (a viewer who cannot read it loses part of the story, a joke or a fact), nice (readable and interesting but the story is clear without it), skip (scenery, products, shop signs, program menus, logos, credits, copyright, unreadable or cut-off text, and any text too long to read in the time it stays: about 20 letters a second). Blocks of one window, card or list get the same decision.
"already": true when one of the Polish lines shown at that moment already gives the content of this block, even shortened or in capital letters. The vocabulary from other scenes does not count: the viewer does not see it now.
"pl": natural, correct Polish translation of the whole block, short, as a sign, with the same line breaks when the block is a list or has separate lines, otherwise one line. Keep numbers. Write money like "71 052 jeny". Use the names and terms exactly as in the lists below. No notes, no quotation marks. Empty when use is skip.
"font": serif, sans or hand, whichever is closest to the Japanese lettering. "bold": true or false.

Answer with JSON only: {"blocks": [{"id": "3.1", "kind": "...", "use": "...", "already": false, "pl": "...", "font": "sans", "bold": false}]}"""
"""Prompt that chooses and translates the signs."""
PROOF: Final = """You are a Polish proofreader of signs in an anime. Each item has the Japanese text and its Polish translation.
Correct mistakes in Polish: spelling, missing Polish letters, cases, forms of numbers (1 jen, 2 jeny, 5 jenów, 76 573 jeny, 71 052 jeny, 100 jenów), and wrong meaning. The Japanese comes from OCR and may hold stray letters, never copy them. Keep line breaks, length and everything that is already right.
Answer with JSON only: {"signs": {"<id>": "<corrected Polish>"}} with every id."""
"""Prompt that proofreads the translation."""
PLACED: Final = re.compile(r"\\pos|\\move|\\an[4-9]")
"""Tags that place a line away from the bottom."""


def names_of(rows):
    found = Counter(word for row in rows for word in re.findall(r"(?<=[a-ząćęłńóśźż,] )[A-ZĆŁŚŹŻ][a-ząćęłńóśźż-]{2,}", row[4]))
    return [word for word, _ in found.most_common(40)]


def picture(folder, screen):
    image = Image.open(folder / f"{screen['id']:03d}.png").convert("RGB").resize((1280, 720))
    draw, font = ImageDraw.Draw(image), ImageFont.truetype("C:/Windows/Fonts/segoeuib.ttf", 20)
    for number, block in enumerate(screen["blocks"]):
        across = [x for row in block["rows"] for x in row["quad"][::2]]
        down = [y for row in block["rows"] for y in row["quad"][1::2]]
        left, top, right, bottom = min(across) - 5, min(down) - 5, max(across) + 5, max(down) + 5
        draw.rectangle((left, top, right, bottom), outline="#ff2020", width=2)
        label = str(number)
        wide = draw.textlength(label, font=font)
        x, y = max(0, left - wide - 8), max(0, top)
        draw.rectangle((x, y, x + wide + 6, y + 24), fill="#ff2020")
        draw.text((x + 3, y - 2), label, font=font, fill="white")
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=90)
    return buffer.getvalue()


def answer_of(service, rules, parts, usage):
    for _ in range(3):
        response = service.complete(LlmRequest(messages=(LlmMessage(LlmRole.SYSTEM, (TextPart(rules),)), LlmMessage(LlmRole.USER, tuple(parts)))))
        usage.append({"ms": response.latency_ms, "in": response.usage.input_tokens, "out": response.usage.output_tokens})
        try:
            return json.JSONDecoder().raw_decode(response.text[response.text.index("{"):])[0]
        except ValueError as error:
            print("model broke JSON", error)
    raise SystemExit("three broken answers in a row")


for name in sys.argv[1:]:
    folder = WORK / "auto" / name
    screens = json.loads((folder / "plan.json").read_text(encoding="utf-8"))["screens"]
    today = dialogue_of(used_subtitles(name))
    signs = list(dict.fromkeys(row[4] for row in today if PLACED.search(row[3])))[:60]
    names, answers, usage, started = names_of(today), {}, [], time.time()
    config = LlmConfig(engine_id="gemini", provider_model_id=MODEL, api_keys=Settings().gemini_api_keys, api_key_mode="rotate", temperature=0.0)
    with LlmService(config) as service:
        for first in range(0, len(screens), BATCH):
            parts = [TextPart(f"Series: {EPISODES[name]}\nNames used in the Polish subtitles: {', '.join(names)}\n"
                              f"Vocabulary: signs of other scenes, not visible now, use the same words for the same things: {json.dumps(signs, ensure_ascii=False)}")]
            for screen in screens[first:first + BATCH]:
                start, end = screen["first"] + LATE - 0.7, screen["last"] + LATE + 0.7
                shown = [row[4] for row in today if row[0] < end and row[1] > start]
                around = [row[4] for row in today if start - 12 < row[0] < end + 8 and row[4] not in shown]
                text = [f"\nSCREEN {screen['id']} at {clock(screen['first'])}, on screen for about {screen['last'] - screen['first'] + 1} s",
                        f"Polish lines on screen now: {json.dumps(shown, ensure_ascii=False)}",
                        f"Polish dialogue around: {json.dumps(around, ensure_ascii=False)}", "Blocks:"]
                text += [f"{screen['id']}.{number}: {json.dumps(block['text'], ensure_ascii=False)}" for number, block in enumerate(screen["blocks"])]
                parts += [TextPart("\n".join(text)), FilePart("image/jpeg", picture(folder, screen))]
            for block in answer_of(service, RULES, parts, usage)["blocks"]:
                answers[str(block["id"])] = block
        source = {f"{screen['id']}.{number}": block["text"] for screen in screens for number, block in enumerate(screen["blocks"])}
        wanted = {key: {"ja": source.get(key, ""), "pl": block["pl"]} for key, block in answers.items() if block["use"] in {"needed", "nice"} and not block["already"] and block["pl"]}
        if wanted:
            text = f"Names: {', '.join(names)}\nTerms: {json.dumps(signs, ensure_ascii=False)}\n{json.dumps(wanted, ensure_ascii=False)}"
            for key, value in answer_of(service, PROOF, [TextPart(text)], usage)["signs"].items():
                if isinstance(value, dict):
                    print("model broke the shape of the proof answer", key)
                    value = value.get("pl", "")
                if key in wanted and value.strip():
                    if value != answers[key]["pl"]:
                        print("proof", key, repr(answers[key]["pl"]), "->", repr(value))
                    answers[key]["pl"] = value
    print(name, "requests", len(usage), "seconds", round(time.time() - started, 1), "tokens", sum(row["in"] or 0 for row in usage), sum(row["out"] or 0 for row in usage),
          "missing", sorted(set(source) - set(answers)), "extra", sorted(set(answers) - set(source)))
    (folder / "answers.json").write_text(json.dumps({"usage": usage, "seconds": time.time() - started, "blocks": answers}, ensure_ascii=False, indent=1), encoding="utf-8")
    for screen in screens:
        for number, block in enumerate(screen["blocks"]):
            answer = answers.get(f"{screen['id']}.{number}")
            if answer and answer["use"] in {"needed", "nice"}:
                print(f"{screen['id']}.{number} {clock(screen['first'])} {answer['use']}{' JUZ' if answer['already'] else ''} {answer['kind']} {answer['font']} | {block['text']!r} -> {answer['pl']!r}")
