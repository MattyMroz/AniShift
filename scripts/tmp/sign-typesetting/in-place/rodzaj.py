"""Kind of lettering of every paired text of a film: rodzaj.py <film> ... -> pismo/NNN.json {row: kind, measured, model}

The measure and the model with one sheet of crops must say the same; otherwise the kind stays unknown. One request for a film, which in the product
is the same request that pairs the texts.
"""
from typing import Final
import io
import json
import sys
from concurrent.futures import ProcessPoolExecutor

import baza
import pismo
import pismo_reguly
import tekst
from anishift.config.settings import Settings
from anishift.services.llm import FilePart, LlmConfig, LlmMessage, LlmRequest, LlmRole, LlmService, TextPart
from PIL import Image, ImageDraw, ImageFont
from pismo_model import KINDS
from probki import crop

RULES: Final = """You name the kind of lettering of Japanese texts from an anime screen. The pictures show numbered crops, one text each. For every number give one word from this list, judged only by the look of the letters:
"serif" (mincho, a printed font with thin and thick strokes), "sans" (gothic, a printed font with even strokes), "rounded" (a printed font with even strokes and round ends), "handwritten" (pen, pencil, marker), "brush" (calligraphy), "comic" (playful pop or manga lettering, often thick and outlined), "technical" (pixels, a digital display, a monospaced screen).
Answer with JSON only: {"letters": {"0": "sans", "1": "handwritten"}} with every number."""
"""Prompt that names the kind of lettering."""


def rows_of(name):
    data = json.loads((baza.HERE / "pary" / f"{name}.json").read_text(encoding="utf-8"))["rows"]
    read = json.loads((baza.HERE / "odczyt" / f"{name}.json").read_text(encoding="utf-8"))["read"]
    out = []
    for k, r in enumerate(data):
        if r["lines"] and r["same"] == "same":
            n = max(r["lines"], key=lambda j: len(read[r["at"]][j]["text"]))
            line = read[r["at"]][n]
            out.append(dict(film=name, row=k, at=r["at"], points=line["points"], text=line["text"], hand=line["hand"]))
    return out


def sheets(rows):
    crops, font, out = [crop(r["film"], r["at"], r["points"]) for r in rows], ImageFont.truetype(baza.LABEL, 22), []
    for page in range(0, len(rows), 40):
        part = crops[page:page + 40]
        lines, y = [part[k:k + 4] for k in range(0, len(part), 4)], 0
        sheet = Image.new("RGB", (2560, sum(max(c.height for c in line) + 34 for line in lines)), (60, 60, 66))
        pen = ImageDraw.Draw(sheet)
        for k, line in enumerate(lines):
            for j, c in enumerate(line):
                pen.text((j * 640 + 4, y), f"{page + k * 4 + j}", font=font, fill=(255, 220, 120))
                sheet.paste(c, (j * 640 + 4, y + 28))
            y += max(c.height for c in line) + 34
        buffer = io.BytesIO()
        sheet.save(buffer, "JPEG", quality=90)
        out.append(FilePart("image/jpeg", buffer.getvalue()))
    return out


def asked(rows):
    if tekst.spent() >= tekst.LIMIT:
        raise SystemExit("limit of requests reached")
    tekst.spent(1)
    config = LlmConfig(engine_id="gemini", provider_model_id=tekst.MODEL, api_keys=Settings().gemini_api_keys, api_key_mode="rotate", temperature=0.0)
    with LlmService(config) as service:
        response = service.complete(LlmRequest(messages=(LlmMessage(LlmRole.SYSTEM, (TextPart(RULES),)), LlmMessage(LlmRole.USER, (TextPart(f"{len(rows)} crops, numbers 0 to {len(rows) - 1}."), *sheets(rows))))))
    try:
        found = json.JSONDecoder().raw_decode(response.text[response.text.index("{"):])[0]["letters"]
    except (ValueError, KeyError) as error:
        print("broken answer", type(error).__name__)
        return {}
    return {int(k): KINDS.get(v) for k, v in found.items()}


def agree(one, two):
    pair = {one, two}
    if one and one == two:
        return one
    return "pędzlowe" if pair == {"pędzlowe", "szeryfowe"} and two == "pędzlowe" else "komiksowe" if pair == {"komiksowe", "odręczne"} and one == "komiksowe" else "odręczne" if pair == {"komiksowe", "odręczne"} else None


if __name__ == "__main__":
    (baza.HERE / "pismo").mkdir(exist_ok=True)
    with ProcessPoolExecutor(4) as pool:
        for name in sys.argv[1:]:
            target = baza.HERE / "pismo" / f"{name}.json"
            rows = rows_of(name)
            if target.exists() or not rows:
                continue
            f, model = list(pool.map(pismo_reguly.one, rows)), asked(rows)
            out = {}
            for n, r in enumerate(rows):
                own = pismo_reguly.tell(f[n], r["hand"])[0] if f[n] else None
                out[r["row"]] = dict(kind=agree(own, model.get(n)), measured=own, model=model.get(n), text=r["text"])
            target.write_text(json.dumps(out, ensure_ascii=False, indent=0), encoding="utf-8")
            print(name, len(rows), "sure", sum(bool(v["kind"]) for v in out.values()), "requests", tekst.spent(), flush=True)
