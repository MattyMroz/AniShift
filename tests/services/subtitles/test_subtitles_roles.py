from __future__ import annotations

from typing import TYPE_CHECKING, Final

import pytest
from pysubs2 import Alignment, SSAEvent, SSAFile, SSAStyle

from anishift.services.subtitles.service import split_subtitles

if TYPE_CHECKING:
    from anishift.services.subtitles.types import SubtitleSplit

pytestmark = pytest.mark.unit

_FEW_CAPTIONS: Final = ("STARY MŁYN",)
_MANY_CAPTIONS: Final = ("STARY MŁYN", "PORA OBIADU", "ZAMKNIĘTE", "TRZY LATA TEMU", "DWORZEC", "NOWY DZIEŃ")
_VERBS: Final = ("PUŚĆ", "ZOSTAW", "ŁAPCIE", "BIERZCIE", "WOŁAJCIE")


def _split(*lines: SSAEvent, captions: tuple[str, ...] = ()) -> SubtitleSplit:
    subs: SSAFile = SSAFile()
    subs.styles["Default"] = SSAStyle(fontname="Arial", fontsize=40, alignment=Alignment.BOTTOM_CENTER)
    subs.styles["Top"] = SSAStyle(fontname="Arial", fontsize=40, alignment=Alignment.TOP_CENTER)
    subs.styles["Small"] = SSAStyle(fontname="Arial", fontsize=25, alignment=Alignment.TOP_CENTER)
    subs.styles["Sign"] = SSAStyle(fontname="Arial", fontsize=40, alignment=Alignment.TOP_CENTER)
    subs.styles["Kartka"] = SSAStyle(fontname="Georgia", fontsize=70, alignment=Alignment.MIDDLE_CENTER)
    subs.styles["Magda"] = SSAStyle(fontname="Georgia", fontsize=30, alignment=Alignment.TOP_CENTER)
    subs.styles["Napisy"] = SSAStyle(fontname="Georgia", fontsize=70, alignment=Alignment.MIDDLE_CENTER)
    for number in range(100):
        name: str = "Anna" if number % 2 else "Piotr"
        subs.events.append(_line(f"Zwykłe zdanie numer {number}.", name=name, start=1_000_000 + number * 3000))
    subs.events.extend(_line(text, start=300_000 + number * 3000) for number, text in enumerate(captions))
    subs.events.extend(lines)
    return split_subtitles(subs, kind="ass")


def _srt(*texts: str) -> SSAFile:
    subs: SSAFile = SSAFile()
    subs.events = [_line(f"Zwykłe zdanie numer {n}.", start=n * 5000) for n in range(40)]
    subs.events.extend(_line(text, start=300_000 + n * 5000) for n, text in enumerate(texts))
    return subs


def _line(text: str, *, name: str = "", style: str = "Default", start: int = 0, length: int = 2000) -> SSAEvent:
    return SSAEvent(start=start, end=start + length, style=style, name=name, text=text)


def _song(*, style: str = "Kartka", name: str = "", texts: int = 15, step: int = 4000, end: str = "") -> list[SSAEvent]:
    return [
        _line(f"wers piosenki {n % texts}{end}", style=style, name=name, start=400_000 + n * step, length=3800)
        for n in range(15)
    ]


def _fates(split: SubtitleSplit, last: int) -> list[str]:
    decided = zip(split.decisions[-last:], split.sign_weights[-last:], strict=True)
    return [
        "spoken" if decision == "spoken" else "never" if weight is None else "pause" for decision, weight in decided
    ]


@pytest.mark.parametrize(
    ("line", "captions", "fate"),
    [
        pytest.param(_line("Piekarnia", name="SIGN {left}"), (), "pause", id="sign-actor-with-place"),
        pytest.param(_line("Świeży chleb!", name="SIGN FX RED"), (), "pause", id="sign-actor-with-colour"),
        pytest.param(_line("Zaraz wracam.", name="text left"), (), "pause", id="text-actor-with-plain-place"),
        pytest.param(_line(r"{\an8\fad(9,9)}Uwaga, schody!", name="text; top"), (), "pause", id="text-actor-tagged"),
        pytest.param(_line("Drogi pamiętniku...", name="text/Anna"), (), "spoken", id="text-read-by-character"),
        pytest.param(_line("Drogi pamiętniku...", name="text (Anna)"), (), "spoken", id="text-read-in-brackets"),
        pytest.param(_line("Drogi pamiętniku...", name="Text - Anna"), (), "spoken", id="text-read-after-hyphen"),
        pytest.param(_line("Stolik numer dwa", name="text; left of Anna"), (), "pause", id="text-beside-character"),
        pytest.param(_line("Nie słyszę cię.", name="Sign Overlap"), (), "spoken", id="speech-moved-by-sign"),
        pytest.param(_line("Zaraz wracam.", name="SIGN"), (), "spoken", id="sign-actor-by-mistake"),
        pytest.param(_line("Rozkaz króla!", name="messenger"), (), "spoken", id="character-messenger"),
        pytest.param(_line("Zaraz wracam", name="Subtitle"), (), "spoken", id="subtitle-actor"),
        pytest.param(_line(r"{\shad0\c&H00FFFF&}Gratulacje!", name="SIGN"), (), "pause", id="sign-actor-other-look"),
        pytest.param(_line(r"{\fnCourier New\fs30}Halo, to ja?", name="Anna"), (), "spoken", id="voice-from-phone"),
        pytest.param(_line(r"{\fs30\pos(400,60)\c&H00FFFF&}Zaraz wracam."), (), "spoken", id="second-speaker"),
        pytest.param(_line("KTO TO BYŁ?"), _MANY_CAPTIONS, "pause", id="long-caption"),
        pytest.param(_line("DZIEŃ SZÓSTY"), _MANY_CAPTIONS, "pause", id="caption-of-two-words"),
        pytest.param(_line("HE, HE"), _MANY_CAPTIONS, "pause", id="caption-of-short-words"),
        pytest.param(_line("PUŚĆ MNIE!", name="Anna"), _MANY_CAPTIONS, "spoken", id="shout-of-known-character"),
        pytest.param(_line("PUŚĆ MNIE", name="Anna"), _MANY_CAPTIONS, "spoken", id="shout-of-character-without-mark"),
        pytest.param(_line("我在NASA工作"), _MANY_CAPTIONS, "spoken", id="abbreviation-in-script-without-case"),
        pytest.param(_line("PUŚĆ MNIE!"), _FEW_CAPTIONS, "spoken", id="shout-in-file-without-captions"),
        pytest.param(_line("DZIEŃ SZÓSTY"), _FEW_CAPTIONS, "spoken", id="caption-in-file-without-captions"),
        pytest.param(_line("J-J-J..."), _MANY_CAPTIONS, "spoken", id="stutter"),
        pytest.param(_line("OK, OK."), _MANY_CAPTIONS, "spoken", id="abbreviation"),
        pytest.param(_line("To MAREK."), _MANY_CAPTIONS, "spoken", id="one-word-in-capitals"),
        pytest.param(_line("BUM"), _MANY_CAPTIONS, "spoken", id="short-single-word"),
        pytest.param(_line("WYJŚCIE\\NTędy, szybko!"), _MANY_CAPTIONS, "spoken", id="caption-and-speech-in-one-line"),
        pytest.param(_line("Czekaj!", style="Top"), (), "spoken", id="sentence-in-rare-dialogue-style"),
        pytest.param(_line("no i co", style="Top", name="Anna"), (), "spoken", id="character-in-rare-dialogue-style"),
        pytest.param(_line("Rozdział szósty", style="Top"), (), "pause", id="title-in-rare-dialogue-style"),
        pytest.param(_line(r"{\fnGeorgia}Czekaj!", style="Top"), (), "pause", id="rare-dialogue-style-other-look"),
        pytest.param(_line("Czekaj!", style="Small"), (), "pause", id="sentence-in-style-of-other-size"),
        pytest.param(_line("Wstęp wzbroniony!", style="Sign"), (), "pause", id="sentence-in-style-named-sign"),
        pytest.param(_line("Czekaj!", style="Kartka", name="Anna"), (), "pause", id="message-in-other-style"),
        pytest.param(_line("Tłumacz: co on mówi?"), (), "spoken", id="sentence-starting-like-credit"),
        pytest.param(_line("Tłumacz: Nie wiem"), (), "spoken", id="answer-starting-like-credit"),
        pytest.param(_line("Tłumacz: Nie, on się nie zgadza"), (), "spoken", id="answer-with-comma-like-credit"),
        pytest.param(_line("Karaoke-Bar w Shibuyi", name="Anna"), (), "spoken", id="compound-starting-like-task"),
        pytest.param(_line("Editor-Team Berlin ruft an"), (), "spoken", id="compound-starting-like-person"),
        pytest.param(_line("Tłumacz: Jan Nowak", name="Anna"), (), "spoken", id="credit-said-by-known-character"),
        pytest.param(_line("Wejdź na www.example.com"), (), "spoken", id="address-said-in-sentence"),
        pytest.param(_line("Wejdź na https://example.com i zobacz."), (), "spoken", id="address-inside-sentence"),
        pytest.param(_line("Napisz na discord.gg/example!"), (), "spoken", id="address-ending-sentence"),
        pytest.param(_line("QC Anna Kowalska", style="Credits"), (), "never", id="credit-in-its-own-style"),
        pytest.param(_line("Edycja: A. Nowak", style="Kartka"), (), "never", id="credit-in-sign-style"),
        pytest.param(_line("Piekarnia", style="Napisy"), (), "pause", id="sign-in-style-named-after-subtitles"),
        pytest.param(_line("Kwiaty śpią", name="Anna; Singing"), (), "never", id="sung-by-character"),
        pytest.param(_line("Kwiaty śpią.", name="Anna-Song"), (), "never", id="song-of-known-character"),
        pytest.param(_line("Zaraz wracam.", name="Ji-Song"), (), "spoken", id="character-with-song-in-name"),
    ],
)
def test_split_edge_case_gives_specified_fate(line: SSAEvent, captions: tuple[str, ...], fate: str) -> None:
    assert _fates(_split(line, captions=captions), 1) == [fate]


@pytest.mark.parametrize(
    ("others", "text", "fate"),
    [
        pytest.param(2, "KTO TO BYŁ", "spoken", id="three-captions"),
        pytest.param(3, "KTO TO BYŁ", "pause", id="four-captions"),
        pytest.param(4, "KTO TO BYŁ?", "spoken", id="sentence-beside-four-captions"),
        pytest.param(5, "KTO TO BYŁ?", "pause", id="sentence-beside-five-captions"),
    ],
)
def test_split_caption_habit_starts_at_four_captions_and_covers_sentences_at_five(
    others: int, text: str, fate: str
) -> None:
    assert _fates(_split(_line(text), captions=_MANY_CAPTIONS[:others]), 1) == [fate]


@pytest.mark.parametrize(
    ("texts", "fates"),
    [
        pytest.param(_MANY_CAPTIONS, ["pause"] * 6, id="captions"),
        pytest.param((*_MANY_CAPTIONS, "*BUM BUM*"), [*["pause"] * 6, "never"], id="sound-effect"),
        pytest.param((*_MANY_CAPTIONS, "Puść mnie!"), [*["pause"] * 6, "spoken"], id="speech-beside-captions"),
        pytest.param(("PUŚĆ MNIE!", "UCIEKAJ!", "NIE!!!"), ["spoken"] * 3, id="shouts-without-captions"),
        pytest.param(("PUŚĆ MNIE STĄD NATYCHMIAST",), ["spoken"], id="long-shout-without-captions"),
        pytest.param(("Korekta: Jan Nowak",), ["spoken"], id="credit"),
    ],
)
def test_split_srt_reads_captions_in_capitals_only_in_pauses(texts: tuple[str, ...], fates: list[str]) -> None:
    split: SubtitleSplit = split_subtitles(_srt(*texts), kind="srt")

    assert _fates(split, len(texts)) == fates
    assert len(split.spoken) == 40 + fates.count("spoken")


@pytest.mark.parametrize(
    "sound", ["[{}]", "({})", "*{}*", "♪ {} ♪", "♫ {} ♫", "# {} #", "{} ♪", "[{}", "TŁUM: ({})", "TŁUM ({})"]
)
def test_split_srt_for_the_deaf_reads_shouts_beside_described_sounds(sound: str) -> None:
    sounds: list[str] = [sound.format(text) for text in _MANY_CAPTIONS]
    shouts: tuple[str, ...] = ("UCIEKAJ!", "PUŚĆ MNIE", "ANNA: CHODŹ TU!", "ANNA: OK")

    split: SubtitleSplit = split_subtitles(_srt(*sounds, *shouts), kind="srt")

    assert _fates(split, 10) == ["spoken"] * 10


@pytest.mark.parametrize(("sounds", "fate"), [(2, "pause"), (6, "spoken")])
def test_split_srt_counts_described_sounds_against_the_caption_habit(sounds: int, fate: str) -> None:
    captions: tuple[str, ...] = _MANY_CAPTIONS[:4]
    described: tuple[str, ...] = tuple(f"[{text}]" for text in _MANY_CAPTIONS[:sounds])

    split: SubtitleSplit = split_subtitles(_srt(*described, *captions), kind="srt")

    assert _fates(split, 4) == [fate] * 4


def test_split_srt_takes_a_caption_with_a_number_sign_for_a_caption() -> None:
    split: SubtitleSplit = split_subtitles(_srt(*(f"SALA #{number}" for number in range(6))), kind="srt")

    assert _fates(split, 6) == ["pause"] * 6


def test_split_srt_reads_a_shout_beside_capitals_said_by_a_named_speaker() -> None:
    said: tuple[str, ...] = tuple(f"ANNA: {text}" for text in _MANY_CAPTIONS)

    split: SubtitleSplit = split_subtitles(_srt("ANNA: Chodź tu.", *said, "UCIEKAJ!"), kind="srt")

    assert _fates(split, 8) == ["spoken"] * 8


@pytest.mark.parametrize("mark", [".", ""])
def test_split_srt_written_wholly_in_capitals_is_read_whole(mark: str) -> None:
    subs: SSAFile = SSAFile()
    subs.events = [_line(f"{verb} MNIE{mark}", start=n * 5000) for n, verb in enumerate(_VERBS * 8)]

    assert split_subtitles(subs, kind="srt").stats.spoken_events == 40


@pytest.mark.parametrize(("capitals", "fate"), [(10, "pause"), (20, "spoken"), (28, "spoken")])
def test_split_srt_loses_the_caption_habit_when_many_lines_are_in_capitals(capitals: int, fate: str) -> None:
    subs: SSAFile = SSAFile()
    subs.events = [_line(f"Zwykłe zdanie numer {n}.", start=n * 5000) for n in range(40 - capitals)]
    subs.events.extend(_line(f"{_VERBS[n % 5]} MNIE", start=300_000 + n * 5000) for n in range(capitals))

    assert _fates(split_subtitles(subs, kind="srt"), capitals) == [fate] * capitals


@pytest.mark.parametrize(
    ("others", "text", "fate"),
    [
        pytest.param(("ANNA: Chodź tu.",), "ANNA: OK", "spoken", id="name-of-a-speaker"),
        pytest.param(("ANNA:\\NChodź tu.",), "ANNA: PUŚĆ MNIE!", "spoken", id="shout-after-the-name"),
        pytest.param(("- ANNA: I co teraz?",), "- ANNA: OK\\N- JAN: OK", "spoken", id="two-speakers"),
        pytest.param((), "ANNA: OK", "pause", id="name-seen-only-in-capitals"),
        pytest.param(("DZIEŃ 2: PRZYJAZD\\NChodź tu.",), "DZIEŃ 2: PRZYJAZD", "pause", id="caption-with-a-colon"),
        pytest.param(("SALDO: 100 JENÓW\\NTak mało?",), "SALDO: 100 JENÓW", "pause", id="caption-with-a-number"),
        pytest.param(("WYNIK: 3-2",), "WYNIK: 4-2", "pause", id="caption-with-numbers-only"),
    ],
)
def test_split_srt_reads_capitals_after_the_name_of_a_speaker(others: tuple[str, ...], text: str, fate: str) -> None:
    split: SubtitleSplit = split_subtitles(_srt(*_MANY_CAPTIONS, *others, text), kind="srt")

    assert _fates(split, 1) == [fate]


def test_split_srt_with_chosen_styles_is_read_whole() -> None:
    split: SubtitleSplit = split_subtitles(_srt(*_MANY_CAPTIONS), kind="srt", spoken_styles={"Default"}, verdicts=())

    assert _fates(split, 6) == ["spoken"] * 6


@pytest.mark.parametrize(
    "text",
    [
        "Korekta: Jan Nowak",
        "Tłumaczy: Ala z ekipy",
        "Translators: ola, jan-san",
        "Timer: marek",
        "Encoder: marek",
        "TLC: Marek",
        "QC: Marek_, Ola",
        "Karaoke: Ola, Marek",
        "Typesetter: Ola",
        "TS: Jan Nowak",
        "Strona: www.example.com",
        "https://example.com/napisy",
        "Zapraszamy na discord.gg/example",
        "Enjoy our free fansub.",
    ],
)
def test_split_credit_in_dialogue_style_is_never_read(text: str) -> None:
    assert _fates(_split(_line(text)), 1) == ["never"]


@pytest.mark.parametrize(
    ("name", "fate"),
    [
        ("Caption", "spoken"),
        ("Title", "spoken"),
        ("Message", "spoken"),
        ("SFX", "spoken"),
        ("text", "spoken"),
        ("SIGN FX", "pause"),
    ],
)
def test_split_actor_shared_by_most_lines_marks_signs_only_when_it_says_sign(name: str, fate: str) -> None:
    subs: SSAFile = SSAFile()
    subs.events.append(_line("Zaraz wracam.", name="Anna", start=200_000))
    subs.events.extend(_line(f"zwykła kwestia numer {n}", name=name, start=n * 9000) for n in range(20))

    assert _fates(split_subtitles(subs, kind="ass"), 21) == ["spoken"] + [fate] * 20


def test_split_many_shouts_beside_a_few_captions_stay_spoken() -> None:
    shouts: list[SSAEvent] = [_line(f"{verb} {whom}!") for verb in _VERBS for whom in ("MNIE", "ICH", "NAS", "WAS")]

    assert _fates(_split(*shouts, captions=_MANY_CAPTIONS), len(shouts)) == ["spoken"] * len(shouts)


def test_split_titles_in_capitals_in_a_sign_style_leave_shouts_spoken() -> None:
    titles: list[SSAEvent] = [_line(text, style="Kartka", start=300_000) for text in _MANY_CAPTIONS]
    shouts: list[SSAEvent] = [_line(f"{verb} MNIE!") for verb in _VERBS]

    assert _fates(_split(*titles, *shouts), len(shouts)) == ["spoken"] * len(shouts)


def test_split_song_in_unnamed_style_is_never_read_and_silences_its_signs() -> None:
    sign: SSAEvent = _line(r"{\pos(100,100)}Kwiaciarnia", style="Kartka", start=420_000)

    assert _fates(_split(*_song(), sign), 16) == ["never"] * 16


@pytest.mark.parametrize(
    ("speech", "block"),
    [
        pytest.param([], _song()[:5], id="preview-of-five-cards"),
        pytest.param([], _song(texts=4), id="few-different-lines"),
        pytest.param([], _song(step=1300), id="short-block"),
        pytest.param([], _song(end="."), id="sentences"),
        pytest.param([], _song(step=8000), id="long-gaps"),
        pytest.param([_line("Mówię dalej.", start=400_000, length=30_000)], _song(), id="speech-under-block"),
    ],
)
def test_split_block_without_one_feature_of_a_song_may_be_read_in_pauses(
    speech: list[SSAEvent], block: list[SSAEvent]
) -> None:
    assert _fates(_split(*speech, *block), len(block)) == ["pause"] * len(block)


def test_split_song_named_by_actor_in_dialogue_style_is_never_read() -> None:
    assert _fates(_split(*_song(style="Default", name="OP")), 15) == ["never"] * 15


def test_split_character_named_like_song_mark_stays_spoken() -> None:
    talk: list[SSAEvent] = [
        _line(f"i poszliśmy dalej {number}", name="Ed", start=400_000 + number * 4000, length=4000)
        for number in range(10)
    ]

    assert _fates(_split(*talk), 10) == ["spoken"] * 10
