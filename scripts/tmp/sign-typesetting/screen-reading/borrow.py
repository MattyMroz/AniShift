"""Compare a cheaper way: take the signs a human placed in another track of the same file and translate only their text."""

from typing import Final
import json
import re
import sys
import time

from anishift.config.settings import Settings
from anishift.services.llm import LlmConfig, LlmMessage, LlmRequest, LlmRole, LlmService, TextPart
from common import EPISODES, WORK, used_subtitles

name, track = sys.argv[1:3]
RULES: Final = """You translate the signs of an anime episode from English to Polish. Each item is one sign shown on screen; several items may belong to one screen.
"seen" holds the Polish lines the viewer already reads at that moment. Return an empty string when they already give the content of the sign.
Keep line breaks (written as |), numbers and names. Short, natural, correct Polish, as a sign. Write money like "71 052 jeny".
Answer with JSON only: {"signs": {"<number>": "<Polish>"}} with every number."""
"""Prompt that translates the signs."""
SIGN: Final = re.compile(r"sign|cart|caption|title|label|placeholder", re.IGNORECASE)
"""Style names that mark a sign."""
text = (WORK / "tracks" / name / track).read_text(encoding="utf-8-sig")
script = used_subtitles(name).read_text(encoding="utf-8-sig")


def at(value):
    return sum(float(part) * 60**power for power, part in enumerate(reversed(value.strip().split(":"))))


def fields_of(content):
    return [line[9:].split(",", 9) for line in content.splitlines() if line.startswith("Dialogue:")]


today = [(at(row[1]), at(row[2]), re.sub(r"\{[^}]*\}", "", row[9]).replace("\\N", " ")) for row in fields_of(script)]
signs = [row for row in fields_of(text) if SIGN.search(row[3])]
plain = [re.sub(r"\{[^}]*\}", "", row[9]).replace("\\N", "|").strip() for row in signs]
items = {str(number): {"en": words, "seen": [line for start, end, line in today if start < at(row[2]) and end > at(row[1]) and line]}
         for number, (row, words) in enumerate(zip(signs, plain, strict=True))}
started, answers = time.time(), {}
config = LlmConfig(engine_id="gemini", provider_model_id="gemini-3.5-flash-lite", api_keys=Settings().gemini_api_keys, api_key_mode="rotate", temperature=0.2)
with LlmService(config) as service:
    keys = list(items)
    for first in range(0, len(keys), 60):
        part = {key: items[key] for key in keys[first:first + 60]}
        response = service.complete(LlmRequest(messages=(LlmMessage(LlmRole.SYSTEM, (TextPart(RULES),)), LlmMessage(
            LlmRole.USER, (TextPart(f"Series: {EPISODES[name]}\n{json.dumps(part, ensure_ascii=False)}"),)))))
        answers |= json.loads(re.search(r"\{.*\}", response.text, re.DOTALL).group(0))["signs"]
styles = [line for line in text.splitlines() if line.startswith("Style:") and SIGN.search(line.split(",")[0])]
events = []
for number, row in enumerate(signs):
    polish = answers.get(str(number), "").strip()
    if not polish:
        continue
    pieces = re.split(r"(\{[^}]*\}|\\N)", row[9])
    words = polish.split("|")
    slots = [index for index, piece in enumerate(pieces) if piece.strip() and not piece.startswith("{") and piece != "\\N"]
    if len(words) == len(slots):
        for index, word in zip(slots, words, strict=True):
            pieces[index] = word.strip()
        body = "".join(pieces)
    else:
        body = "".join(re.findall(r"^(?:\{[^}]*\})*", row[9])) + "\\N".join(words)
    events.append("Dialogue: " + ",".join([*(part.strip() for part in row[:9]), body]))
script = re.sub(r"(\[Events\])", lambda found: "\n".join(styles) + "\n\n" + found.group(1), script, count=1)
spot = re.search(r"^Dialogue:", script, re.MULTILINE).start()
(WORK / "render").mkdir(exist_ok=True)
(WORK / "render" / f"borrowed-{name}.ass").write_text(script[:spot] + "\n".join(events) + "\n" + script[spot:], encoding="utf-8-sig", newline="\n")
print(name, "signs", len(signs), "written", len(events), "requests", -(-len(items) // 60), "seconds", round(time.time() - started, 1))
