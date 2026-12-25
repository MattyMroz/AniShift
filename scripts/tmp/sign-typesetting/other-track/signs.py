"""Read one subtitle track as signs and dialogue, with the AniShift classifier and the caption rules of the parallel branch."""

from typing import Final
import importlib.util
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from anishift.services.subtitles import classifier, is_drawing, load_subtitles, split_subtitles, visible_text
from anishift.services.subtitles.service import _text_key
from extract import ROOT, WORK, folder_of  # noqa: F401 - shared with the other scripts
from loguru import logger

logger.remove()
_PROPOSAL: Final = ROOT / ".worktrees/fix-spoken-sign-split/scripts/subtitle_quality/split_proposal.py"
"""Script with the proposed rules of the parallel branch."""
_spec = importlib.util.spec_from_file_location("split_proposal", _PROPOSAL)
proposal = importlib.util.module_from_spec(_spec)
sys.modules["split_proposal"] = proposal
_spec.loader.exec_module(proposal)

SAME_SIGN_GAP_MS: Final = 500
"""Largest pause between events of one sign."""
POLISH: Final = {"pol", "pl", "pl-pl"}
"""Language codes of a Polish track."""


@dataclass
class Sign:
    """One text on the screen: every event that draws it, so layers and frames count once."""

    text: str
    start: int
    end: int
    events: list[int] = field(default_factory=list)
    placed: bool = False


@dataclass
class Track:
    """One subtitle track split into signs and spoken lines; event numbers count Dialogue events."""

    path: Path
    split: object
    decisions: tuple
    dialogue: list
    signs: list[Sign]


def placed(event, style):
    """Tell whether the typesetter put the line somewhere else than the bottom or top centre."""
    return classifier._placed(event, classifier._alignment(event, style), classifier._style_alignment(style))


def read_track(path):
    subs = load_subtitles(path)
    split = split_subtitles(subs, kind="ass")
    proposed = proposal.propose(split)
    silent = proposal.never_read(split, proposed.decisions)
    dialogue = [event for event in subs.events if event.type == "Dialogue"]
    open_signs, signs = {}, []
    for number in sorted(range(len(dialogue)), key=lambda number: dialogue[number].start):
        event = dialogue[number]
        text = visible_text(event.text).strip()
        if proposed.decisions[number] != "displayed" or is_drawing(event.text) or classifier.sung(event) or number in silent or not text:
            continue
        if not any(char.isalnum() for char in text):
            continue
        key = _text_key(text)
        near = open_signs.get(key)
        if near is None or event.start - near.end > SAME_SIGN_GAP_MS:
            near = Sign(text, event.start, event.end)
            open_signs[key] = near
            signs.append(near)
        near.end = max(near.end, event.end)
        near.events.append(number)
        near.placed |= placed(event, subs.styles.get(event.style))
    return Track(path, split, proposed.decisions, dialogue, signs)


def info_of(folder):
    return json.loads((folder / "info.json").read_text(encoding="utf-8"))


def role_of(track, duration):
    """Mirror anishift.application.selection.subtitle_role."""
    if track["entries"] and duration:
        rate = track["entries"] * 60 / duration
        if rate < 2.5:
            return "signs"
        if rate >= 5:
            return "dialogue"
    return "signs" if track["forced"] or re.search(r"sign|song|forced", track["title"], re.IGNORECASE) else "dialogue"


def chosen_of(info):
    """Mirror the planner: dialogue first, then Polish, then English, then the default flag and the order."""
    order = ["pol", "eng"]
    return min(info["tracks"], default=None, key=lambda track: (
        role_of(track, info["duration"]) == "signs", track["language"] not in order,
        order.index(track["language"]) if track["language"] in order else 9, not track["default"], track["id"]))
