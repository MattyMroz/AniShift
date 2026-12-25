"""Decide for every sign of the richer track whether the Polish track already has its words, without a model."""

from typing import Final
import re
import sys
from dataclasses import dataclass, field
from itertools import pairwise

from anishift.services.subtitles import sign_parts, visible_text
from anishift.services.subtitles.classifier import written_in_capitals
from anishift.services.subtitles.geometry import RenderProfile, screen_rects
from signs import POLISH, WORK, Sign, chosen_of, classifier, info_of, is_drawing, load_subtitles, read_track, role_of

START_MS = 600
"""Largest distance between the starts of a caption and of the sign it names."""
SAME_TIME = 0.6
"""Share of the longer of two windows that they must share to be one screen."""
COVERED = 0.5
"""Share of the shorter window that two signs must share to stand on the screen together."""
NEAR = 0.4
"""Largest distance of two sign centres, as a share of the screen, at which they can name the same thing."""
READ_LETTERS_PER_S = 60
"""Letters a second above which not even a shortened sign can be read."""
ALOUD = 0.7
"""Share of the words of a sign that the voices say, from which the subtitles already carry it."""
WORDS: Final = re.compile(r"[^\W_]+")
"""One word of a text."""

TYPESET: Final = re.compile(r"\\(?:pos|move|fn|fs\d|bord|3c|frz|fr[xy])")
"""Tags that give a line its own place or look."""


@dataclass
class Screen:
    """Signs of the other track and Polish captions that share the screen and still need a decision."""

    signs: list[int]
    captions: list[int]


@dataclass
class Plan:
    """What happens to each sign of the other track and to each Polish caption."""

    moved: dict[int, int] = field(default_factory=dict)

    skipped: dict[int, str] = field(default_factory=dict)
    asked: list[Screen] = field(default_factory=list)


def shared(first, second):
    return max(0, min(first.end, second.end) - max(first.start, second.start))


def together(first, second):
    return shared(first, second) >= COVERED * min(first.end - first.start, second.end - second.start)


def one_screen(first, second):
    longer = max(first.end - first.start, second.end - second.start)
    return abs(first.start - second.start) <= START_MS and shared(first, second) >= SAME_TIME * longer


def words(text):
    return [word.casefold() for word in WORDS.findall(text)]


def numbers(text):
    """Return the numbers of a text, with thousands written in one piece."""
    return sorted(re.findall(r"\d+", re.sub(r"(?<=\d)[ \u00a0.,](?=\d{3}(?!\d))", "", text)))


def tracks_of(folder):
    """Return the Polish track, the richest English sign track and the English dialogue lines."""
    info = info_of(folder)
    chosen = chosen_of(info)
    if chosen is None or chosen["language"] not in POLISH:
        return None
    polish = read_track(folder / chosen["file"])
    donors, spoken = [], []
    for track in info["tracks"]:
        if track["language"] != "eng" or re.search(r"\bCC\b|SDH", track["title"]):
            continue
        read = read_track(folder / track["file"])
        if role_of(track, info["duration"]) == "signs":
            known = {number for sign in read.signs for number in sign.events}
            for number, event in enumerate(read.dialogue):
                text = visible_text(event.text).strip()
                if number not in known and text and not is_drawing(event.text) and not classifier.sung(event) and not classifier._credit(event):
                    read.signs.append(Sign(text, event.start, event.end, [number]))
            read.signs.sort(key=lambda sign: sign.start)
        else:
            lines = [(event.start, event.end, visible_text(event.text)) for event, decision in zip(read.dialogue, read.decisions, strict=True) if decision == "spoken"]
            spoken = max(spoken, lines, key=len)
        donors.append(read)
    if not donors:
        return None
    donor = max(donors, key=lambda read: (sum(sign.placed for sign in read.signs), len(read.signs)))
    return info, polish, donor, spoken


def centre(sign, track, profile):
    event = track.dialogue[sign.events[0]]
    rects = screen_rects(event, event.text, profile)
    if not rects:
        return None
    return (rects[0].left + rects[0].right) / 2 / profile.play_res_x, (rects[0].top + rects[0].bottom) / 2 / profile.play_res_y


def typeset(sign, track):
    """Tell whether the sign has its own place or look, so a Polish text can take them."""
    event = track.dialogue[sign.events[0]]
    return sign.placed or event.style.casefold() not in {"default", "main"} or bool(TYPESET.search(event.text))


def said_aloud(sign, spoken):
    own = words(sign.text)
    around = {word for start, end, text in spoken if start < sign.end + 4000 and end > sign.start - 2000 for word in words(text)}
    return len(own) >= 3 and sum(word in around for word in own) >= ALOUD * len(own)


def capital_sentence(text, sample, names):
    """Write a caption in capitals like the sign it replaces, keeping the names the episode knows."""
    if not written_in_capitals(text) or written_in_capitals(sample):
        return text
    keep = {word.casefold(): word for word in re.findall(r"[^\W\d_]+", sample) if word[0].isupper() and len(word) > 1}
    lowered = re.sub(r"[^\W\d_]+", lambda found: keep.get(found[0].casefold()) or names.get(found[0].casefold()) or found[0].lower(), text)
    return re.sub(r"(^|[.!?…]\s+|\n)(\W*)([^\W\d_])", lambda found: found[1] + found[2] + found[3].upper(), lowered)


def names_of(track):
    """Return the names seen inside sentences of the dialogue, by their small-letter form."""
    found = {}
    for event, decision in zip(track.dialogue, track.decisions, strict=True):
        if decision == "spoken":
            for word in re.findall(r"(?<=[a-ząćęłńóśźż,] )[A-ZĄĆĘŁŃÓŚŹŻ][a-ząćęłńóśźż]{2,}", visible_text(event.text).replace("\n", " ")):
                found[word.casefold()] = word
    return found


def fits(caption, sign):
    """Tell whether a caption can be the words of the sign: the same numbers and a like length."""
    ratio = len(caption) / max(1, len(sign))
    return numbers(caption) == numbers(sign) and 0.35 <= ratio <= 2.6


def plan_of(polish, donor, spoken):
    plan = Plan()
    ours, theirs = RenderProfile.from_subs(polish.split.subs, None), RenderProfile.from_subs(donor.split.subs, None)
    places = {number: centre(sign, polish, ours) for number, sign in enumerate(polish.signs) if sign.placed}
    standing = _already_set(polish, donor, theirs, places)
    left = []
    for number, sign in enumerate(donor.signs):
        letters, seconds = sum(char.isalpha() for char in sign.text), max(0.1, (sign.end - sign.start) / 1000)
        near = [other for other, own in enumerate(polish.signs) if together(sign, own)]
        if letters < 2:
            plan.skipped[number] = "same digits"
        elif any(words(polish.signs[other].text) == words(sign.text) for other in near):
            plan.skipped[number] = "same words"
        elif number in standing:
            plan.skipped[number] = "Polish sign stands there"
        else:
            if letters / seconds > READ_LETTERS_PER_S:
                plan.skipped[number] = "too long to read"
                continue
            left.append(number)
    captions = [number for number, sign in enumerate(polish.signs) if not sign.placed]
    free = set(captions)
    for number in captions:
        caption = polish.signs[number]
        close = [other for other in left if one_screen(donor.signs[other], caption)]
        whole = [other for other, sign in enumerate(donor.signs) if together(sign, caption)]
        rivals = [other for other in captions if other != number and any(together(polish.signs[other], donor.signs[sign]) for sign in close)]
        if not rivals and close == whole and len(close) == 1 and fits(caption.text, donor.signs[close[0]].text) and _one_part(donor, close[0]):
            plan.moved[close[0]] = number
            free.discard(number)
    left = [number for number in left if number not in plan.moved]
    for number in list(left):
        if not any(together(donor.signs[number], polish.signs[other]) for other in free) and said_aloud(donor.signs[number], spoken):
            plan.skipped[number] = "said aloud"
            left.remove(number)
    plan.asked = _screens(left, free, polish, donor)
    return plan


def _one_part(donor, number):
    event = donor.dialogue[donor.signs[number].events[0]]
    return len(sign_parts(event, donor.split.subs.styles.get(event.style))) == 1


def _already_set(polish, donor, profile, places):
    """Return the signs that have a Polish sign of their own: each Polish sign takes the nearest one of its moment."""
    spots = {number: centre(sign, donor, profile) for number, sign in enumerate(donor.signs)}
    options = []
    for other, place in places.items():
        for number, spot in spots.items():
            if place and spot and together(donor.signs[number], polish.signs[other]):
                distance = max(abs(place[0] - spot[0]), abs(place[1] - spot[1]))
                late = abs(donor.signs[number].start - polish.signs[other].start) / 5000
                if distance < NEAR:
                    options.append((distance + late, number, other))
    taken, used = set(), set()
    for _, number, other in sorted(options):
        if number not in taken and other not in used:
            taken.add(number)
            used.add(other)
    return taken


def _screens(left, captions, polish, donor):
    """Join the undecided signs and captions that stand on the screen together."""
    items = sorted([(donor.signs[number].start, donor.signs[number].end, "sign", number) for number in left]
                   + [(polish.signs[number].start, polish.signs[number].end, "caption", number) for number in captions])
    groups = []
    for item in items:
        if groups and any(min(item[1], old[1]) - max(item[0], old[0]) >= COVERED * min(item[1] - item[0], old[1] - old[0]) for old in groups[-1]):
            groups[-1].append(item)
        else:
            groups.append([item])
    screens = [Screen([item[3] for item in group if item[2] == "sign"], [item[3] for item in group if item[2] == "caption"]) for group in groups]
    return [screen for screen in screens if screen.signs]


def folder_like(prefix):
    return next(folder for folder in sorted((WORK / "tracks").iterdir()) if info_of(folder)["video"].startswith(prefix))


def main():
    for prefix in sys.argv[1:]:
        folder = folder_like(prefix)
        info, polish, donor, spoken = tracks_of(folder)
        plan = plan_of(polish, donor, spoken)
        names = names_of(polish)
        print(f"\n=== {info['video'][:60]} | {donor.path.name} {len(donor.signs)} signs, Polish {len(polish.signs)} ({sum(not sign.placed for sign in polish.signs)} captions)")
        print("moved", len(plan.moved), "asked", sum(len(screen.signs) for screen in plan.asked), "in", len(plan.asked), "screens, skipped",
              {reason: list(plan.skipped.values()).count(reason) for reason in set(plan.skipped.values())})
        for number, other in plan.moved.items():
            print(f"  MOVE {donor.signs[number].start / 1000:7.1f} {donor.signs[number].text!r} <- {capital_sentence(polish.signs[other].text, donor.signs[number].text, names)!r}")

        for number, reason in plan.skipped.items():
            if reason != "Polish sign stands there":
                print(f"  SKIP {donor.signs[number].start / 1000:7.1f} {reason}: {donor.signs[number].text[:90]!r}")
        for screen in plan.asked:
            print(f"  ASK  {donor.signs[screen.signs[0]].start / 1000:7.1f} {[donor.signs[number].text[:60] for number in screen.signs]} captions {[polish.signs[number].text for number in screen.captions]}")


if __name__ == "__main__":
    main()
