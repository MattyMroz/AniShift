"""Ask the free Gemini model which numbered Japanese readings each Polish sign translates: model.py <sample> [prompt]

Reads scena-<sample>.json, writes para-<sample>-<prompt>.json. Every request is counted in zapytania.json.
"""
from typing import Final
import io
import json
import sys
import time

import stol
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(stol.HERE.parents[2]))
from anishift.config.settings import Settings
from anishift.services.llm import FilePart, LlmConfig, LlmMessage, LlmRequest, LlmRole, LlmService, TextPart

MODEL, BATCH, LIMIT = "gemini-3.5-flash-lite", 4, 290
COUNT: Final = stol.HERE / "zapytania.json"
"""File that counts the requests sent to the model."""
RULES: Final = {}
"""Prompts by their short name."""
RULES["A"] = """You match translated signs of an anime with the Japanese text they translate.
You get several screens. Each screen has a clean picture (without the translation) with numbered red frames around the Japanese lines found by OCR, the OCR text of every frame (it may have mistakes or miss letters, trust the picture), and a list of signs: the text that the subtitles add on this screen, in English and in Polish. "at" is the place of the sign and of the frames as left, top, right, bottom in a 0-1000 grid; the translator usually puts a sign close to the Japanese text it translates, but not always.
For every sign decide which numbered frames hold the Japanese text that this sign translates. Decide by meaning: read the Japanese, translate it and compare.

Fields of the answer for one sign:
"ja": the whole Japanese text in the picture that this sign translates, copied from the picture letter by letter, also the letters that the frame or the OCR misses. Empty when there is none.
"frames": numbers of all frames that this Japanese text fills, in reading order. Empty when the text is not in the picture, has no frame, or you cannot tell.
"match": "exact" when these frames together hold this Japanese text and nothing more, and the sign translates all of it; "part" when the sign translates only a part of what stands in these frames, or when a part of the Japanese text is outside of the frames; "none" when frames is empty.
"sure": "high", "medium" or "low".

A sign that is a note of the translator, a sound, or a sentence that no Japanese text on this screen says has no frames. Never pick a frame only because it is close. Two signs share a frame only when both translate parts of it.
Answer with JSON only: {"signs": [{"id": "1.a", "ja": "...", "frames": [3, 4], "match": "exact", "sure": "high"}]} with every sign of every screen."""

RULES["B"] = """You check which Japanese text on an anime screen each translated sign belongs to.
You get several screens. Each screen has a clean picture (without the translation) with numbered red frames around the Japanese lines found by OCR, the OCR text of every frame (it may have mistakes or miss letters, trust the picture), and a list of signs: texts of the subtitle file, in English and in Polish. "at" is the place of the sign and of the frames as left, top, right, bottom in a 0-1000 grid.
The list is not clean: some signs belong to a different screen and translate nothing here, even when the screen has only one sign and one Japanese text. Finding those is the most important part of the task, a wrong pair does more harm than a missed one.

Work in two steps.
Step 1, "frames": for every numbered frame write what its Japanese text literally means in English, from the Japanese alone, before you look at the signs.
Step 2, "signs": for every sign compare its English text with these meanings. The place only helps to choose between two frames with the same meaning.

Fields for one sign:
"frames": numbers of all frames that hold the Japanese text of this sign, in reading order; empty when no frame says the same thing.
"ja": the whole Japanese text in the picture that this sign translates, copied from the picture letter by letter, also the letters that the frame or the OCR misses. Empty when there is none.
"same": how the meaning of these frames together compares with the sign: "same" (the same content, a free translation, a sound word or a name written in Latin letters is fine), "less" (the sign says only a part of what stands in these frames), "more" (the sign also says something that these frames do not hold), "other" (a different content).
"whole": true when these frames hold the whole Japanese text of this sign, false when some of its letters stand outside of the frames.

Answer with JSON only: {"screens": [{"screen": 1, "frames": {"0": "literal meaning", "3": "literal meaning"}, "signs": [{"id": "1.a", "frames": [3, 4], "ja": "...", "same": "same", "whole": true}]}]} with every screen, every frame and every sign."""


def spent(add=0):
    n = json.loads(COUNT.read_text(encoding="utf-8")) if COUNT.exists() else 0
    if add:
        COUNT.write_text(json.dumps(n + add), encoding="utf-8")
    return n + add


def numbered(scene, lines, wide=1920):
    """The clean frame with a red frame and a number for every Japanese line."""
    image = stol.baza.frame(scene["film"], scene["t"])
    pen, font = ImageDraw.Draw(image), ImageFont.truetype(stol.baza.LABEL, 26)
    for n in stol.japanese(lines):
        p = lines[n]["points"]
        pen.polygon([tuple(q) for q in p], outline="#ff2020", width=2)
        left, top = min(q[0] for q in p), min(q[1] for q in p)
        w = pen.textlength(str(n), font=font)
        x, y = left - w - 8, top
        if x < 0:
            x, y = max(0, left), max(0, top - 30)
        pen.rectangle((x, y, x + w + 6, y + 28), fill="#ff2020")
        pen.text((x + 3, y - 4), str(n), font=font, fill="white")
    return image


def grid(box):
    return [round(box[0] / 1.92), round(box[1] / 1.08), round(box[2] / 1.92), round(box[3] / 1.08)]


def letter(n):
    return chr(97 + n) if n < 26 else "z" + chr(97 + n - 26)


def parts_of(number, scene, lines):
    rows = []
    for n in stol.japanese(lines):
        p = lines[n]["points"]
        at = grid((min(q[0] for q in p), min(q[1] for q in p), max(q[0] for q in p), max(q[1] for q in p)))
        rows.append(f"{n}: {json.dumps(lines[n]['text'], ensure_ascii=False)} at {at}")
    signs = [f"{number}.{letter(n)}: English {json.dumps(' '.join(g['src'].split()), ensure_ascii=False)}, Polish {json.dumps(' '.join(g['pl'].split()), ensure_ascii=False)}" + (f" at {grid(g['box'])}" if g["box"] else "")
             for n, g in enumerate(scene["signs"])]
    text = f"\nSCREEN {number}\nFrames:\n" + "\n".join(rows) + "\nSigns:\n" + "\n".join(signs)
    buffer = io.BytesIO()
    numbered(scene, lines).save(buffer, "JPEG", quality=90)
    return [TextPart(text), FilePart("image/jpeg", buffer.getvalue())]


def ask(service, rules, parts, usage):
    for _ in range(1):
        if spent() >= LIMIT:
            raise SystemExit("limit of requests reached")
        spent(1)
        response = service.complete(LlmRequest(messages=(LlmMessage(LlmRole.SYSTEM, (TextPart(rules),)), LlmMessage(LlmRole.USER, tuple(parts)))))
        usage.append({"ms": response.latency_ms, "in": response.usage.input_tokens, "out": response.usage.output_tokens})
        try:
            return json.JSONDecoder().raw_decode(response.text[response.text.index("{"):])[0]
        except ValueError as error:
            print("model broke JSON", error)
    return None


def main(sample, prompt="A", batch=BATCH):
    scenes = json.loads((stol.HERE / f"scena-{sample.replace(':', '-')}.json").read_text(encoding="utf-8"))
    known, usage, started = stol.readings(), [], time.time()
    asked = [n for n, c in enumerate(scenes) if stol.japanese(known[stol.key(c["film"], c["t"])])]
    config = LlmConfig(engine_id="gemini", provider_model_id=MODEL, api_keys=Settings().gemini_api_keys, api_key_mode="rotate", temperature=0.0)
    with LlmService(config) as service:
        jobs = [asked[first:first + batch] for first in range(0, len(asked), batch)]
        while jobs:
            job, parts = jobs.pop(0), []
            for n in job:
                parts += parts_of(n, scenes[n], known[stol.key(scenes[n]["film"], scenes[n]["t"])])
            told = ask(service, RULES[prompt], parts, usage)
            if told is None:
                print("asked again one by one" if len(job) > 1 else "no answer", job)
                jobs = ([[n] for n in job] if len(job) > 1 else []) + jobs
                continue
            for screen in told.get("screens", []):
                scenes[int(screen["screen"])]["meanings"] = screen.get("frames")
            for row in told.get("signs") or [r for s in told["screens"] for r in s["signs"]]:
                n, _, mark = str(row["id"]).partition(".")
                for m, g in enumerate(scenes[int(n)]["signs"]):
                    if letter(m) == mark:
                        if prompt == "A":
                            g["answer"] = {k: row.get(k) for k in ("ja", "frames", "match", "sure")}
                        else:
                            sure = row.get("same") == "same" and row.get("whole")
                            taken = [] if row.get("same") == "other" else [int(v) for v in row.get("frames") or []]
                            g["answer"] = dict(ja=row.get("ja"), frames=taken, match="exact" if sure and taken else "part", sure="high", same=row.get("same"), whole=row.get("whole"))
    lost = sum("answer" not in g for n in asked for g in scenes[n]["signs"])
    out = {"usage": usage, "seconds": round(time.time() - started, 1), "scenes": scenes}
    (stol.HERE / f"para-{sample.replace(':', '-')}-{prompt}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(sample, prompt, "scenes", len(asked), "requests", len(usage), "of all", spent(), "seconds", out["seconds"], "tokens", sum(u["in"] or 0 for u in usage), sum(u["out"] or 0 for u in usage), "signs without answer", lost)


if __name__ == "__main__":
    main(*sys.argv[1:3])
