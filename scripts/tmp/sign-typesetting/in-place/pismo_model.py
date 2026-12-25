"""The kind of lettering as one more word in the pairing request: pismo_model.py tekst | obraz -> pismo-model-<kind>.json

The 78 samples stand as 78 screens of one episode, each with its line and its sign; "obraz" adds two sheets with the numbered crops to the same request.
"""
from typing import Final
import json
import sys
import time

import baza
import tekst
from anishift.config.settings import Settings
from anishift.services.llm import FilePart, LlmConfig, LlmMessage, LlmRequest, LlmRole, LlmService, TextPart

KINDS: Final = {"serif": "szeryfowe", "sans": "bezszeryfowe", "rounded": "zaokrąglone", "handwritten": "odręczne", "brush": "pędzlowe", "comic": "komiksowe", "technical": "techniczne"}
"""Words of the model mapped to the kinds of lettering."""
RULES: Final = tekst.RULES["C"].replace("\n\nAnswer with JSON only: ", """
"letters": the kind of lettering of the Japanese text of this sign, one word from this list: "serif" (mincho, a printed font with thin and thick strokes), "sans" (gothic, a printed font with even strokes), "rounded" (a printed font with even strokes and round ends), "handwritten" (pen, pencil, marker), "brush" (calligraphy), "comic" (playful pop or manga lettering, often thick and outlined), "technical" (pixels, a digital display, a monospaced screen). %s

Answer with JSON only: """).replace('"same": "same"}, "b"', '"same": "same", "letters": "sans"}, "b"')
"""Pairing prompt with the question about lettering added."""
HOW: Final = {"tekst": "You do not see the picture, so tell it from what the text says and where such a text usually stands.", "obraz": "The pictures show the line of every screen under the number of the screen; judge the lettering only by its look there."}
"""How the model is told to judge lettering in each variant."""


def main(kind, tail=""):
    rows = json.loads((baza.HERE / f"pismo-probki{tail}.json").read_text(encoding="utf-8"))
    parts = [TextPart(tekst.told(n, dict(t=float(r["at"]), lines={0: dict(text=r["text"], box=[min(x for x, _ in r["points"]), min(y for _, y in r["points"]), max(x for x, _ in r["points"]), max(y for _, y in r["points"])])}, signs={"a": dict(en=r["pl"], pl=r["pl"], box=None)}))) for n, r in enumerate(rows)]
    if kind == "obraz":
        parts += [FilePart("image/jpeg", (baza.HERE / f"probki{tail}-{n}.jpg").read_bytes()) for n in (1, 2)]
    config = LlmConfig(engine_id="gemini", provider_model_id=tekst.MODEL, api_keys=Settings().gemini_api_keys, api_key_mode="rotate", temperature=0.0)
    tekst.spent(1)
    began = time.time()
    with LlmService(config) as service:
        response = service.complete(LlmRequest(messages=(LlmMessage(LlmRole.SYSTEM, (TextPart(RULES % HOW[kind]),)), LlmMessage(LlmRole.USER, tuple(parts)))))
    found = json.JSONDecoder().raw_decode(response.text[response.text.index("{"):])[0]["screens"]
    out = {int(s["screen"]): dict(letters=KINDS.get(str(s["signs"]["a"].get("letters")), "?"), same=s["signs"]["a"].get("same")) for s in found if "a" in (s.get("signs") or {})}
    (baza.HERE / f"pismo-model-{kind}{tail}.json").write_text(json.dumps(out, ensure_ascii=False, indent=0), encoding="utf-8")
    truth = json.loads((baza.HERE / f"pismo-prawda{tail}.json").read_text(encoding="utf-8"))["prawda"]
    known = [n for n in range(len(rows)) if truth[str(n)]]
    first, any_ = sum(out.get(n, {}).get("letters") == truth[str(n)][0] for n in known), sum(out.get(n, {}).get("letters") in truth[str(n)] for n in known)
    print(kind, "main kind right", first, "accepted kind", any_, "of", len(known), "paired same", sum(v["same"] == "same" for v in out.values()), "seconds", round(time.time() - began, 1), "tokens", response.usage.input_tokens, response.usage.output_tokens, "all requests", tekst.spent())
    print([(n, truth[str(n)][0], out.get(n, {}).get("letters")) for n in known if out.get(n, {}).get("letters") not in truth[str(n)]])


if __name__ == "__main__":
    tail = "B" if "B" in sys.argv else ""
    for kind in [a for a in sys.argv[1:] if a != "B"]:
        main(kind, tail)
