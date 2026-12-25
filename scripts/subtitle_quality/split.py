"""Measure which subtitle lines the narrator reads against labelled lines, or list the role of every line."""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import TYPE_CHECKING, Final

from anishift.services.subtitles.roles import Role, line_roles
from anishift.services.subtitles.service import collapse_fbf, load_subtitles, split_subtitles
from anishift.services.subtitles.text import visible_text
from anishift.utils.logger import LoggerMode, setup_mode
from anishift.utils.logger.config import FileConfig

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from pysubs2 import SSAEvent

    from anishift.services.subtitles.types import SubtitleSplit

# ── Constants ─────────────────────────────────────────────────────────────────

DATASET_NAME: Final[str] = "dataset_ass"
"""Folder of the labelled ASS files inside the quality folder; each name starts with the number of the file."""

STYLE_LABELS_NAME: Final[str] = "ground_truth"
"""Folder of the style labels inside the quality folder."""

LINE_LABELS: Final[Path] = Path(__file__).with_name("split_labels.json")
"""Lines labelled one by one: positions among the Dialogue events by file number and label."""

CONTROL: Final[tuple[range, ...]] = (
    range(6),
    range(8, 9),
    range(29, 30),
    range(38, 39),
    range(41, 53),
    range(80, 82),
    range(88, 125),
    range(129, 137),
    range(152, 154),
    range(159, 161),
    range(164, 177),
    range(197, 199),
    range(202, 203),
    range(204, 205),
)
"""Numbers of the files kept away from the design of the rules, whole series each."""

_RE_NUMBER: Final[re.Pattern[str]] = re.compile(r"\d+")
"""Number of a labelled file at the start of its name."""


# ── Types ─────────────────────────────────────────────────────────────────────

type StyleLabels = Mapping[str, str]
"""Label of each surely labelled style of one file, ``speech`` or ``shown``."""

type LineLabels = Mapping[int, str]
"""Label of each line of one file labelled on its own, ``speech``, ``shown`` or ``song``, by position."""

type Score = Counter[str]
"""Lines and styles of labelled files by outcome."""


# ── Labels ────────────────────────────────────────────────────────────────────


def read_style_labels(folder: Path) -> dict[str, StyleLabels]:
    """Return the surely labelled styles by file name."""
    labels: dict[str, StyleLabels] = {}
    for path in sorted(folder.glob("pack_*.json")):
        for name, styles in json.loads(path.read_text(encoding="utf-8")).items():
            labels[name] = {
                style: "speech" if label["cat"] == "DIALOG" else "shown"
                for style, label in styles.items()
                if label["uncertain"] is not True
            }
    return labels


def read_line_labels(path: Path) -> dict[int, LineLabels]:
    """Return the lines labelled one by one by file number."""
    files: dict[str, dict[str, list[int]]] = json.loads(path.read_text(encoding="utf-8"))
    return {
        int(number): {position: label for label, positions in labels.items() for position in positions}
        for number, labels in files.items()
    }


# ── Scores ────────────────────────────────────────────────────────────────────


def score(split: SubtitleSplit, styles: StyleLabels, lines: LineLabels) -> Score:
    """Count the outcomes of one file: its own label decides a line, else the label of its style."""
    result: Score = Counter()
    read: Counter[str] = Counter()
    seen: Counter[str] = Counter()
    for style, position in _lines(split):
        spoken: bool = split.decisions[position] == "spoken"
        read[style] += spoken
        seen[style] += 1
        label: str | None = lines.get(position, styles.get(style))
        if label is None:
            continue
        result[label] += 1
        result[f"{label} read"] += spoken
    for style in seen.keys() & styles.keys():
        result["styles"] += 1
        result["styles right"] += (read[style] * 2 > seen[style]) == (styles[style] == "speech")
    return result


def _lines(split: SubtitleSplit) -> list[tuple[str, int]]:
    lines, _ = collapse_fbf([event for event in split.subs.events if event.type == "Dialogue"])
    return [(line.style, line.order) for line in lines]


def measure(quality: Path) -> dict[str, Score]:
    """Return the outcomes of the labelled files of ``quality``: the control part, the work part and ``all``."""
    style_labels: dict[str, StyleLabels] = read_style_labels(quality / STYLE_LABELS_NAME)
    line_labels: dict[int, LineLabels] = read_line_labels(LINE_LABELS)
    scores: defaultdict[str, Score] = defaultdict(Counter)
    for path in sorted((quality / DATASET_NAME).glob("*.ass")):
        found: re.Match[str] | None = _RE_NUMBER.prefixmatch(path.name)
        if found is None:
            continue
        number: int = int(found[0])
        part: str = "control" if any(number in numbers for numbers in CONTROL) else "work"
        split: SubtitleSplit = split_subtitles(load_subtitles(path), kind="ass")
        counted: Score = score(split, style_labels.get(path.name, {}), line_labels.get(number, {}))
        scores[part].update(counted)
        scores["all"].update(counted)
    return dict(scores)


def _row(part: str, total: Score) -> str:
    lines: int = total["speech"] + total["shown"] + total["song"]
    lost: int = total["speech"] - total["speech read"]
    wrong: int = lost + total["shown read"] + total["song read"]
    return (
        f"{part:8} {1 - wrong / lines:.4%} of {lines:5} lines right: "
        f"speech lost {lost} of {total['speech']}, signs read {total['shown read']} of {total['shown']}, "
        f"songs read {total['song read']} of {total['song']}; styles right {total['styles right']} of {total['styles']}"
    )


# ── Roles ─────────────────────────────────────────────────────────────────────


def _list_roles(folder: Path) -> None:
    for path in sorted(folder.glob("*.ass")):
        split: SubtitleSplit = split_subtitles(load_subtitles(path), kind="ass")
        roles: tuple[Role, ...] = line_roles(split.subs, split.verdicts)
        dialogue: list[SSAEvent] = [event for event in split.subs.events if event.type == "Dialogue"]
        print(path.name)
        for _, position in _lines(split):
            event: SSAEvent = dialogue[position]
            place: str = f"{event.start / 1000:7.1f}s {roles[position].value:6} {event.style} | {event.name}"
            print(f"  {place} | {visible_text(event.text)!r}")


# ── Command line ──────────────────────────────────────────────────────────────


def main(argv: Sequence[str], root: Path) -> int:
    """Print the scores of the labelled files, or the role of every line in given folders."""
    parser: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="python -m scripts.subtitle_quality split",
        description="Measure which lines the narrator reads; the rules: docs/work/29-spoken-sign-split.",
    )
    parser.add_argument("folders", nargs="*", type=Path, help="folders of ASS files whose line roles are listed")
    parser.add_argument("--quality", type=Path, default=root, help="folder with the labelled files")
    args: argparse.Namespace = parser.parse_args(argv)
    setup_mode(LoggerMode.SILENT, file=FileConfig(enable=False))
    for folder in args.folders:
        _list_roles(folder)
    if args.folders:
        return 0
    if not (args.quality / DATASET_NAME).is_dir():
        print(f"no labelled files in {args.quality}", file=sys.stderr)
        return 1
    for part, total in measure(args.quality).items():
        print(_row(part, total))
    return 0
