from __future__ import annotations

from typing import TYPE_CHECKING, Final

import pytest
from pysubs2 import Alignment, SSAEvent, SSAFile, SSAStyle

from anishift.services.subtitles.service import split_subtitles
from scripts.subtitle_quality.split_proposal import never_read, propose

if TYPE_CHECKING:
    from anishift.services.subtitles.types import Decision, SubtitleSplit

_FEW_CAPTIONS: Final = ("STARY MŁYN",)
_MANY_CAPTIONS: Final = ("STARY MŁYN", "PORA OBIADU", "ZAMKNIĘTE", "TRZY LATA TEMU", "DWORZEC", "NOWY DZIEŃ")


def _split(*lines: SSAEvent, captions: tuple[str, ...] = ()) -> SubtitleSplit:
    subs: SSAFile = SSAFile()
    subs.styles["Default"] = SSAStyle(fontname="Arial", fontsize=40, alignment=Alignment.BOTTOM_CENTER)
    subs.styles["Top"] = SSAStyle(fontname="Arial", fontsize=40, alignment=Alignment.TOP_CENTER)
    subs.styles["Kartka"] = SSAStyle(fontname="Georgia", fontsize=70, alignment=Alignment.MIDDLE_CENTER)
    subs.styles["Magda"] = SSAStyle(fontname="Georgia", fontsize=30, alignment=Alignment.TOP_CENTER)
    subs.styles["Napisy"] = SSAStyle(fontname="Georgia", fontsize=70, alignment=Alignment.MIDDLE_CENTER)
    for number in range(100):
        name: str = "Anna" if number % 2 else "Piotr"
        subs.events.append(_line(f"Zwykłe zdanie numer {number}.", name=name, start=1_000_000 + number * 3000))
    subs.events.extend(_line(text, start=300_000 + number * 3000) for number, text in enumerate(captions))
    subs.events.extend(lines)
    return split_subtitles(subs, kind="ass")


def _line(text: str, *, name: str = "", style: str = "Default", start: int = 0, length: int = 2000) -> SSAEvent:
    return SSAEvent(start=start, end=start + length, style=style, name=name, text=text)


@pytest.mark.parametrize(
    ("line", "captions", "decision"),
    [
        pytest.param(_line("Piekarnia", name="SIGN {left}"), (), "displayed", id="sign-actor-with-place"),
        pytest.param(_line("Chlebek!", name="SIGN FX RED"), (), "displayed", id="sign-actor-with-colour"),
        pytest.param(
            _line(r"{\an8\fad(9,9)}Uwaga, schody!", name="text; top"), (), "displayed", id="text-actor-tagged"
        ),
        pytest.param(_line("Drogi pamiętniku...", name="text/Anna"), (), "spoken", id="text-read-by-character"),
        pytest.param(_line("Drogi pamiętniku...", name="text (Anna)"), (), "spoken", id="text-read-in-brackets"),
        pytest.param(_line("Drogi pamiętniku...", name="Text - Anna"), (), "spoken", id="text-read-after-hyphen"),
        pytest.param(_line("Stolik numer dwa", name="text; left of Anna"), (), "displayed", id="text-beside-character"),
        pytest.param(_line("Nie słyszę cię.", name="Sign Overlap"), (), "spoken", id="speech-moved-by-sign"),
        pytest.param(_line("Zaraz wracam.", name="SIGN"), (), "spoken", id="sign-actor-by-mistake"),
        pytest.param(_line("Rozkaz króla!", name="messenger"), (), "spoken", id="character-messenger"),
        pytest.param(
            _line(r"{\shad0\c&H00FFFF&}Gratulacje!", name="SIGN"), (), "displayed", id="sign-actor-in-other-look"
        ),
        pytest.param(
            _line(r"{\fnCourier New\fs30}Halo, słyszysz mnie?", name="Anna"), (), "spoken", id="voice-from-phone"
        ),
        pytest.param(
            _line(r"{\fs30\pos(400,60)\c&H00FFFF&}Zaraz wracam."), (), "spoken", id="second-speaker-in-other-look"
        ),
        pytest.param(_line("DZIEŃ SZÓSTY"), _MANY_CAPTIONS, "displayed", id="caption-in-file-of-captions"),
        pytest.param(_line("KTO TO BYŁ?"), _MANY_CAPTIONS, "displayed", id="caption-with-mark"),
        pytest.param(_line("HE, HE"), _MANY_CAPTIONS, "displayed", id="caption-of-short-words"),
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
        pytest.param(_line("Rozdział szósty", style="Top"), (), "displayed", id="title-in-rare-dialogue-style"),
        pytest.param(_line(r"{\fnGeorgia}Czekaj!", style="Top"), (), "displayed", id="rare-dialogue-style-other-look"),
        pytest.param(_line("Czekaj!", style="Kartka", name="Anna"), (), "displayed", id="message-in-other-style"),
        pytest.param(_line("Tłumacz: co on mówi?"), (), "spoken", id="sentence-starting-like-credit"),
        pytest.param(_line("Tłumacz: Nie wiem"), (), "spoken", id="answer-starting-like-credit"),
        pytest.param(_line("Tłumacz: Jan Nowak", name="Anna"), (), "spoken", id="credit-said-by-known-character"),
        pytest.param(_line("Wejdź na www.example.com"), (), "spoken", id="address-said-in-sentence"),
    ],
)
def test_propose_edge_case_gives_specified_decision(line: SSAEvent, captions: tuple[str, ...], decision: str) -> None:
    split: SubtitleSplit = _split(line, captions=captions)

    assert propose(split).decisions[-1] == decision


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
def test_propose_credit_in_dialogue_style_is_never_read(text: str) -> None:
    split: SubtitleSplit = _split(_line(text))
    decisions: tuple[Decision, ...] = propose(split).decisions

    assert decisions[-1] == "displayed"
    assert never_read(split, decisions) == {len(decisions) - 1: "credit"}


def test_never_read_song_in_unnamed_style_is_found_and_short_preview_is_not() -> None:
    song: list[SSAEvent] = _song(style="Magda")
    preview: list[SSAEvent] = [
        _line(f"zapowiedź {number}", style="Kartka", start=600_000 + number * 4000, length=3800) for number in range(5)
    ]
    split: SubtitleSplit = _split(*song, *preview)
    first: int = len(split.decisions) - len(song) - len(preview)

    assert never_read(split, split.decisions) == dict.fromkeys(range(first, first + len(song)), "song")


@pytest.mark.parametrize(
    "line", [_line("QC Anna Kowalska", style="Credits"), _line("Edycja: A. Nowak", style="Kartka")]
)
def test_never_read_credit_by_style_or_role_is_found(line: SSAEvent) -> None:
    split: SubtitleSplit = _split(line)

    assert never_read(split, split.decisions) == {len(split.decisions) - 1: "credit"}


def test_never_read_sign_in_style_named_after_subtitles_may_be_read() -> None:
    split: SubtitleSplit = _split(_line("Piekarnia", style="Napisy"))

    assert split.decisions[-1] == "displayed"
    assert never_read(split, split.decisions) == {}


def test_propose_song_named_by_actor_in_dialogue_style_is_silent() -> None:
    split: SubtitleSplit = _split(*_song(name="OP"))

    assert set(split.decisions[-15:]) == {"spoken"}
    assert set(propose(split).decisions[-15:]) == {"displayed"}


def test_propose_character_named_like_song_mark_stays_speech() -> None:
    talk: list[SSAEvent] = [
        _line(f"i poszliśmy dalej {number}", name="Ed", start=400_000 + number * 4000, length=4000)
        for number in range(10)
    ]

    assert set(propose(_split(*talk)).decisions) == {"spoken"}


def _song(*, style: str = "Default", name: str = "") -> list[SSAEvent]:
    return [
        _line(f"wers piosenki {number}", style=style, name=name, start=400_000 + number * 4000, length=3800)
        for number in range(15)
    ]
