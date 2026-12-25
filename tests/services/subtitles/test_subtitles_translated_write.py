from __future__ import annotations

import re
from dataclasses import asdict, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from loguru import logger as loguru_logger
from pysubs2 import Color, SSAEvent, SSAFile, SSAStyle

from anishift.paths import quality_dir
from anishift.services.subtitles.classifier import Category, StyleVerdict
from anishift.services.subtitles.linebreak import NO_WRAP
from anishift.services.subtitles.restyle import DialogueFont
from anishift.services.subtitles.service import (
    layout_translated,
    load_subtitles,
    reflow_polish_dialogue,
    split_subtitles,
    write_displayed,
    write_full,
    write_spoken,
    write_translated,
)
from anishift.services.subtitles.text import visible_text, visible_verses
from anishift.services.subtitles.types import LayoutReport, SubtitleKind, SubtitleSplit, TranslatedLayout
from anishift.text.markers import strip_span_markers

if TYPE_CHECKING:
    from loguru import Record

_REAL_ASS_NAME = "006___shisha__Genjitsu_no_Yohane_-_Sunshine_in_the_Mirror_-_01__1080p_.mkv.ass"
_REAL_ASS = quality_dir() / "dataset_ass" / _REAL_ASS_NAME
_RE_TAGS = re.compile(r"\{[^}]*\}")
_RE_SCALE = re.compile(r"\\fsc[xy]?(?:-?[0-9]*\.?[0-9]+)?")
_LONG_TRANSLATION = "Pierwszy wers jest tutaj całkiem długi, a drugi wers też ma sporo słów."
_LONG_TRANSLATION_LINES = "Pierwszy wers jest tutaj całkiem długi,\na drugi wers też ma sporo słów."


def _tags_without_scale(text: str) -> list[str]:
    blocks: list[str] = [_RE_SCALE.sub("", block) for block in _RE_TAGS.findall(text)]
    return [block for block in blocks if block != "{}"]


def _ass_with_both_streams() -> SSAFile:
    subs = SSAFile()
    subs.info["Title"] = "Round trip"
    subs.styles["Dialog"] = SSAStyle(fontname="Arial", fontsize=48.0)
    subs.styles["Sign"] = SSAStyle(fontname="Verdana", fontsize=64.0, bold=True)
    subs.events.extend(
        [
            SSAEvent(start=1000, end=2500, style="Dialog", text="Hello there"),
            SSAEvent(start=2500, end=4000, style="Sign", text="{\\pos(960,120)\\fs64}Welcome to the city"),
            SSAEvent(
                start=4000,
                end=6000,
                style="Sign",
                text="{\\an8}This sign is quite long and should be wrapped onto two lines for reading",
            ),
        ]
    )
    return subs


def _fake_translation(split: SubtitleSplit, prefix: str = "PL:") -> dict[int, str]:
    dialogue = [event for event in split.subs.events if event.type == "Dialogue"]
    displayed: dict[int, str] = {
        index: f"{prefix}{visible_text(event.text)}"
        for index, (event, decision) in enumerate(zip(dialogue, split.decisions, strict=True))
        if decision == "displayed"
    }
    return displayed | {line.order: f"{prefix}{line.text}" for line in split.spoken}


def _write(split: SubtitleSplit, translations: dict[int, str], dest: Path) -> Path | None:
    return write_translated(split, translations, dest, fonts=None, dialogue_font=None)


def test_returns_none_when_no_dialogue_events(tmp_path: Path) -> None:
    split = split_subtitles(SSAFile(), kind="ass", spoken_styles=set())
    assert _write(split, {}, tmp_path / "out.ass") is None


@pytest.mark.integration
@pytest.mark.parametrize("stream", ["translated", "full", "spoken", "displayed"])
def test_writers_preserve_embedded_assets_and_editor_metadata(tmp_path: Path, stream: str) -> None:
    subs: SSAFile = _ass_with_both_streams()
    subs.fonts_opaque = {"sample.ttf": ["!!!!"]}
    subs.graphics_opaque = {"sample.bmp": ["!!!!"]}
    subs.aegisub_project = {"Last Style Storage": "Default", "Video Zoom Percent": "1.000000"}
    split: SubtitleSplit = split_subtitles(subs, kind="ass", spoken_styles={"Dialog"})
    dest: Path = tmp_path / "out.ass"
    if stream == "translated":
        _write(split, _fake_translation(split), dest)
    else:
        {"full": write_full, "spoken": write_spoken, "displayed": write_displayed}[stream](split, dest)
    after: SSAFile = load_subtitles(dest)
    assert after.fonts_opaque == subs.fonts_opaque
    assert after.graphics_opaque == subs.graphics_opaque
    assert after.aegisub_project == subs.aegisub_project


@pytest.mark.unit
@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (r"{\i1}-Idziesz?{\i0}\N-Tak.", r"{\i1}-Idziesz?{\i0}\N-Tak."),
        (r"{\i1}–Idziesz?{\i0} –Tak.", r"{\i1}–Idziesz?{\i0}\N–Tak."),
        ("- Myślę - powiedział cicho.", "- Myślę - powiedział cicho."),
    ],
)
def test_polish_reflow_preserves_speakers_and_inline_tags(source: str, expected: str) -> None:
    subs: SSAFile = SSAFile()
    subs.events.append(SSAEvent(start=1230, end=4560, text=source))
    result: SubtitleSplit = reflow_polish_dialogue(split_subtitles(subs, kind="srt"))
    assert result.subs.events[0].text == expected
    assert (result.subs.events[0].start, result.subs.events[0].end) == (1230, 4560)
    assert subs.events[0].text == source


def test_ass_keeps_every_event_and_translates_both_streams(tmp_path: Path) -> None:
    subs = _ass_with_both_streams()
    split = split_subtitles(subs, kind="ass", spoken_styles={"Dialog"})
    translated = _write(split, _fake_translation(split), tmp_path / "out.pl.ass")
    assert translated is not None

    after = load_subtitles(translated)
    after_events = [event for event in after.events if event.type == "Dialogue"]
    assert len(after_events) == split.stats.total_events == 3

    assert after.styles.keys() == subs.styles.keys()
    for name in subs.styles:
        assert after.styles[name].as_dict() == subs.styles[name].as_dict()

    for source, result in zip(subs.events, after_events, strict=True):
        assert result.start == source.start
        assert result.end == source.end
        assert result.style == source.style
        assert visible_text(result.text) == f"PL:{visible_text(source.text)}"


def test_ass_stamps_anishift_notice(tmp_path: Path) -> None:
    subs = _ass_with_both_streams()
    split = split_subtitles(subs, kind="ass", spoken_styles={"Dialog"})
    translated = _write(split, _fake_translation(split), tmp_path / "out.pl.ass")
    assert translated is not None
    header = translated.read_text(encoding="utf-8")
    assert "Script generated by AniShift" in header
    assert "https://github.com/MattyMroz/AniShift" in header
    assert "pysubs2" not in header


def test_ass_preserves_override_tags(tmp_path: Path) -> None:
    subs = _ass_with_both_streams()
    split = split_subtitles(subs, kind="ass", spoken_styles={"Dialog"})
    translated = _write(split, _fake_translation(split), tmp_path / "out.pl.ass")
    assert translated is not None
    after = load_subtitles(translated)
    signs = [event for event in after.events if event.style == "Sign"]
    assert any("\\pos(960,120)" in event.text for event in signs)
    assert any("\\an8" in event.text for event in signs)


def test_ass_uses_hard_backslash_n_between_verses(tmp_path: Path) -> None:
    subs = _ass_with_both_streams()
    subs.info.update({"PlayResX": "1920", "PlayResY": "1080"})
    split = split_subtitles(subs, kind="ass", spoken_styles={"Dialog"})
    texts: dict[int, str] = dict.fromkeys(_fake_translation(split), _LONG_TRANSLATION)
    translated = _write(split, texts, tmp_path / "out.pl.ass")
    assert translated is not None
    body = translated.read_text(encoding="utf-8")
    assert _LONG_TRANSLATION_LINES.replace("\n", "\\N") in body


def test_srt_round_trip_keeps_all_events_and_uses_newline(tmp_path: Path) -> None:
    source = SSAFile()
    source.events.extend(
        [
            SSAEvent(start=1000, end=2000, text="First subtitle"),
            SSAEvent(start=2000, end=3000, text="Second subtitle"),
        ]
    )
    source_path = tmp_path / "in.srt"
    source_path.write_text(source.to_string(format_="srt"), encoding="utf-8")

    split = split_subtitles(load_subtitles(source_path), kind="srt")
    texts: dict[int, str] = {line.order: _LONG_TRANSLATION for line in split.spoken}
    translated = _write(split, texts, tmp_path / "out.pl.srt")
    assert translated is not None

    after = load_subtitles(translated)
    after_events = [event for event in after.events if event.type == "Dialogue"]
    assert len(after_events) == split.stats.total_events == 2
    for source_event, result in zip(split.subs.events, after_events, strict=True):
        assert result.start == source_event.start
        assert result.end == source_event.end

    body = translated.read_text(encoding="utf-8")
    assert _LONG_TRANSLATION_LINES in body
    assert "\\N" not in body


def test_duplicate_spoken_occurrences_keep_distinct_translations(
    tmp_path: Path,
) -> None:
    source = SSAFile()
    source.events.extend(
        [
            SSAEvent(start=1000, end=2000, style="Dialog", text="Same"),
            SSAEvent(start=5000, end=6000, style="Dialog", text="Same"),
        ]
    )
    split = split_subtitles(source, kind="ass", spoken_styles={"Dialog"})
    assert len(split.spoken) == 2
    translated = _write(split, {0: "Pierwszy kontekst", 1: "Drugi kontekst"}, tmp_path / "out.pl.ass")
    assert translated is not None
    after = load_subtitles(translated)
    visible = [visible_text(event.text) for event in after.events if event.type == "Dialogue"]
    assert visible == ["Pierwszy kontekst", "Drugi kontekst"]


@pytest.mark.parametrize("second_start", [0, 600])
@pytest.mark.parametrize("output_kind", ["srt", "ass"])
def test_repeated_srt_occurrences_keep_individual_translations(
    tmp_path: Path,
    second_start: int,
    output_kind: SubtitleKind,
) -> None:
    source: SSAFile = SSAFile()
    source.events.extend(
        [
            SSAEvent(start=0, end=500, text="No!"),
            SSAEvent(start=second_start, end=second_start + 500, text="No!"),
        ]
    )
    split: SubtitleSplit = split_subtitles(source, kind="srt")
    split = replace(split, kind=output_kind)

    translated: Path | None = _write(split, {0: "Nie!", 1: "Nie, nie!"}, tmp_path / f"out.pl.{output_kind}")

    assert translated is not None
    after: SSAFile = load_subtitles(translated)
    assert [event.text for event in after.events] == ["Nie!", "Nie, nie!"]
    assert [(event.start, event.end) for event in after.events] == [(0, 500), (second_start, second_start + 500)]


@pytest.mark.unit
@pytest.mark.parametrize("output_kind", ["srt", "ass"])
def test_every_copy_of_an_ass_spoken_line_keeps_its_translation_whatever_format_is_written(
    tmp_path: Path, output_kind: SubtitleKind
) -> None:
    source: SSAFile = SSAFile()
    source.events.extend(
        [
            SSAEvent(start=1000, end=1500, style="Main", text="Hello."),
            SSAEvent(start=1500, end=2000, style="Main", text="Hello."),
            SSAEvent(start=1000, end=2000, style="Overlap", text="Hello."),
            SSAEvent(start=4000, end=5000, style="Main", text="Bye."),
        ]
    )
    split: SubtitleSplit = split_subtitles(source, kind="ass", spoken_styles={"Main", "Overlap"})
    assert [line.order for line in split.spoken] == [0, 3]

    translated: Path | None = _write(
        replace(split, kind=output_kind), {0: "Cześć.", 3: "Pa."}, tmp_path / f"out.pl.{output_kind}"
    )

    assert translated is not None
    assert [visible_text(event.text) for event in load_subtitles(translated).events] == [
        "Cześć.",
        "Cześć.",
        "Cześć.",
        "Pa.",
    ]


def test_source_products_split_polish_ass_without_changing_events(tmp_path: Path) -> None:
    source = _ass_with_both_streams()
    split = split_subtitles(source, kind="ass", spoken_styles={"Dialog"})

    full = write_full(split, tmp_path / "show.pl.ass")
    spoken = write_spoken(split, tmp_path / "show.spoken.pl.ass")
    displayed = write_displayed(split, tmp_path / "show.displayed.pl.ass")

    assert full is not None
    assert spoken is not None
    assert displayed is not None
    full_events = [event for event in load_subtitles(full).events if event.type == "Dialogue"]
    spoken_events = [event for event in load_subtitles(spoken).events if event.type == "Dialogue"]
    displayed_events = [event for event in load_subtitles(displayed).events if event.type == "Dialogue"]
    assert [event.text for event in full_events] == [event.text for event in source.events]
    assert [event.text for event in spoken_events] == [source.events[0].text]
    assert [event.text for event in displayed_events] == [event.text for event in source.events[1:]]


@pytest.mark.skipif(not _REAL_ASS.is_file(), reason="dataset_ass corpus not available")
def test_real_ass_bit_round_trip_keeps_every_event(tmp_path: Path) -> None:
    before = load_subtitles(_REAL_ASS)
    split = split_subtitles(before, kind="ass")
    translated = _write(split, _fake_translation(split), tmp_path / "out.pl.ass")
    assert translated is not None

    after = load_subtitles(translated)
    before_dialogue = [event for event in before.events if event.type == "Dialogue"]
    after_dialogue = [event for event in after.events if event.type == "Dialogue"]
    assert len(after_dialogue) == len(before_dialogue) == split.stats.total_events
    assert len(after.events) == len(before.events)

    assert after.styles.keys() == before.styles.keys()
    for name in before.styles:
        assert after.styles[name].as_dict() == before.styles[name].as_dict()

    translated_events = 0
    for source, result, decision in zip(before_dialogue, after_dialogue, split.decisions, strict=True):
        assert result.start == source.start
        assert result.end == source.end
        assert result.style == source.style
        if decision == "displayed":
            assert _tags_without_scale(result.text) == _tags_without_scale(source.text)
        else:
            assert _RE_TAGS.findall(result.text.replace(NO_WRAP, "")) == _RE_TAGS.findall(source.text)
        source_visible = visible_text(source.text)
        if source_visible:
            assert visible_text(result.text) == f"PL:{source_visible}"
            translated_events += 1
        else:
            assert result.text == source.text
    assert translated_events > 0
    assert split.stats.spoken_events > 0
    assert split.stats.displayed_events > 0


@pytest.mark.parametrize(("style", "actor"), [("Black", "SIGN"), ("Default", "YUNO"), ("Black", "")])
def test_uncertain_style_line_is_translated_in_whole_file(tmp_path: Path, style: str, actor: str) -> None:
    source: SSAFile = SSAFile()
    source.events.extend(
        [
            SSAEvent(start=0, end=1000, style="Speech", text="Hello there."),
            SSAEvent(start=1000, end=2000, style=style, name=actor, text="Club Activities"),
        ]
    )
    verdicts: tuple[StyleVerdict, ...] = (
        StyleVerdict("Speech", Category.DIALOG, 0.9, 1, 1),
        StyleVerdict(style, Category.UNCERTAIN, 0.5, 1, 1),
    )
    split: SubtitleSplit = split_subtitles(source, kind="ass", verdicts=verdicts)
    translated: Path | None = _write(split, _fake_translation(split), tmp_path / "out.pl.ass")

    assert translated is not None
    after: SSAFile = load_subtitles(translated)
    assert [visible_text(event.text) for event in after.events] == ["PL:Hello there.", "PL:Club Activities"]


def test_layout_translated_gives_every_copy_of_a_spoken_line_its_translation_unless_keyed() -> None:
    source: SSAFile = SSAFile()
    source.events.extend(
        [
            SSAEvent(start=1000, end=1500, style="Dialog", text="Hold on!"),
            SSAEvent(start=1500, end=2000, style="Dialog", text="{\\fad(0,200)}Hold on!"),
            SSAEvent(start=4000, end=4500, style="Dialog", text="Run!"),
            SSAEvent(start=4500, end=5000, style="Dialog", text="Run!"),
        ]
    )
    split: SubtitleSplit = split_subtitles(source, kind="ass", spoken_styles={"Dialog"})
    assert [line.order for line in split.spoken] == [0, 2]
    laid_out: TranslatedLayout = layout_translated(
        split, {0: "Czekaj!", 2: "Uciekaj!", 3: "Biegnij!"}, fonts=None, dialogue_font=None
    )
    assert [event.text for event in laid_out.subs.events] == [
        "Czekaj!",
        "{\\fad(0,200)}Czekaj!",
        "Uciekaj!",
        "Biegnij!",
    ]
    assert source.events[0].text == "Hold on!"
    assert laid_out.report == LayoutReport(dialogue_unmeasured=4)


@pytest.mark.unit
def test_layout_translated_gives_a_copy_in_another_style_the_translation_of_the_line_read_once() -> None:
    source: SSAFile = SSAFile()
    source.events.extend(
        [
            SSAEvent(start=1000, end=2000, style="Main", text="Right away!"),
            SSAEvent(start=1000, end=2000, style="Overlap", text="{\\an8}Right away!"),
            SSAEvent(start=1000, end=2000, style="Echo", text="RIGHT AWAY"),
        ]
    )
    split: SubtitleSplit = split_subtitles(source, kind="ass", spoken_styles={"Main", "Overlap", "Echo"})
    assert [line.order for line in split.spoken] == [0]

    laid_out: TranslatedLayout = layout_translated(split, {0: "Już!", 2: "JUŻ"}, fonts=None, dialogue_font=None)

    assert [event.text for event in laid_out.subs.events] == ["Już!", "{\\an8}Już!", "JUŻ"]


def test_layout_translated_wraps_a_long_srt_caption_like_dialogue() -> None:
    split: SubtitleSplit = _srt_captions("SUITS ON SALE TODAY", "OLD MILL", "CLOSED", "THREE YEARS AGO")
    translation: str = "GARNITURY NA ROZMOWĘ O PRACĘ DZIŚ O POŁOWĘ TANIEJ W KAŻDYM NASZYM SKLEPIE"

    laid_out: TranslatedLayout = layout_translated(split, {0: translation}, fonts=None, dialogue_font=None)

    assert visible_text(laid_out.subs.events[0].text) == translation
    assert len(visible_verses(laid_out.subs.events[0].text)) == 2


def test_polish_reflow_keeps_the_verses_of_an_srt_caption() -> None:
    split: SubtitleSplit = _srt_captions("STARY MŁYN\\NOTWARTE", "PORA OBIADU", "ZAMKNIĘTE", "TRZY LATA TEMU")

    assert reflow_polish_dialogue(split).subs.events[0].text == "STARY MŁYN\\NOTWARTE"


def test_layout_translated_breaks_dialogue_and_keeps_drawings_and_events_without_translation() -> None:
    source: SSAFile = SSAFile()
    source.events.extend(
        [
            SSAEvent(start=0, end=1000, style="Dialog", text="{\\i1}Hello{\\i0} there, my friend"),
            SSAEvent(start=0, end=1000, style="Sign", text="{\\p1}m 0 0 l 10 10"),
            SSAEvent(start=0, end=1000, style="Sign", text="{\\pos(5,5)}Exit"),
        ]
    )
    split: SubtitleSplit = split_subtitles(source, kind="ass", spoken_styles={"Dialog"})
    laid_out: TranslatedLayout = layout_translated(
        split,
        {0: _LONG_TRANSLATION, 1: "rysunek"},
        fonts=None,
        dialogue_font=None,
    )
    assert laid_out.subs.events[0].text.count("\\N") == 1
    assert visible_text(laid_out.subs.events[0].text) == _LONG_TRANSLATION
    assert laid_out.subs.events[1].text == source.events[1].text
    assert laid_out.subs.events[2].text == source.events[2].text


def _srt_captions(*captions: str) -> SubtitleSplit:
    source: SSAFile = SSAFile()
    texts: tuple[str, ...] = (*captions, *("Hello there.",) * 20)
    source.events = [SSAEvent(start=n * 3000, end=n * 3000 + 2000, text=text) for n, text in enumerate(texts)]
    split: SubtitleSplit = split_subtitles(source, kind="srt")
    assert split.decisions == (*("displayed",) * len(captions), *("spoken",) * 20)
    return split


def _one_line_split(source: str, style: SSAStyle, spoken_styles: set[str]) -> SubtitleSplit:
    subs: SSAFile = SSAFile()
    subs.info.update({"PlayResX": "640", "PlayResY": "360"})
    subs.styles["Main"] = style
    subs.events = [SSAEvent(start=0, end=4000, style="Main", text=source)]
    return split_subtitles(subs, kind="ass", spoken_styles=spoken_styles)


def _laid_out_line(source: str, translation: str, *, spoken: bool = True) -> tuple[SSAEvent, LayoutReport]:
    split: SubtitleSplit = _one_line_split(
        source, SSAStyle(fontname="Arial", fontsize=24), {"Main"} if spoken else set()
    )
    laid_out: TranslatedLayout = layout_translated(split, {0: translation}, fonts=None, dialogue_font=None)
    return laid_out.subs.events[0], laid_out.report


@pytest.mark.unit
@pytest.mark.parametrize(
    ("source", "translation", "expected"),
    [
        (
            r"{\c&H00FFFF&}-Did you find the key?\N{\c&HFFFFFF&}-Not yet.",
            "– Udało ci się wreszcie znaleźć ten klucz? <s1>– Nie.</s1>",
            r"{\c&H00FFFF&}– Udało ci się wreszcie znaleźć ten klucz?\N{\c&HFFFFFF&}– Nie.",
        ),
        (
            r"{\i1}-Hi.{\i0}\N-Hello.",
            "<s1>– Cześć.</s1> – Witaj.",
            r"{\i1}– Cześć.{\i0}\N– Witaj.",
        ),
        (
            r"{\c&H00FFFF&}-Go!\N{\c&HFFFF00&}-Now?\N{\c&HFFFFFF&}-Yes!",
            "– Ruszaj! <s1>– Teraz?</s1> – Tak!",
            r"{\c&H00FFFF&}– Ruszaj!\N{\c&HFFFF00&}– Teraz?{\c&HFFFFFF&}\N– Tak!",
        ),
        (
            r"{\c&H00FFFF&}-Who did it?\N{\c&HFFFFFF&}-It was {\i1}you{\i0}!",
            "– Kto to właściwie zrobił? <s1>– To byłeś</s1> <s2>ty</s2>!",
            r"{\c&H00FFFF&}– Kto to właściwie zrobił?\N{\c&HFFFFFF&}– To byłeś {\i1}ty{\i0}!",
        ),
    ],
)
def test_layout_translated_keeps_each_speaker_style_on_the_line_of_that_speaker(
    source: str, translation: str, expected: str
) -> None:
    event, _ = _laid_out_line(source, translation)
    assert event.text == expected


@pytest.mark.unit
@pytest.mark.parametrize(
    ("source", "translation", "lines"),
    [
        (
            r"{\pos(320,60)\fs34}Helpers wanted!!\N{\fs18}Do you like work?",
            "Pomocnicy potrzebni od zaraz!!\nLubisz pracę?",
            ("Pomocnicy potrzebni od zaraz!!", "Lubisz pracę?"),
        ),
        (
            r"{\pos(320,60)\fs34}Magic Beast\N{\fs20}Zork",
            "Niebezpieczna bestia\nZork",
            ("Niebezpieczna bestia", "Zork"),
        ),
        (
            r"{\pos(320,60)\fs34}Wizard's Pupil\N{\fs20}Anna",
            "Uczennica maga\nAnna",
            ("Uczennica maga", "Anna"),
        ),
        (
            r"{\pos(320,60)\fs34}Guild Notice\N{\fs20}Rewards: five gold coins",
            "Ogłoszenie gildii\nNagrody: pięć złotych monet",
            ("Ogłoszenie gildii", "Nagrody: pięć złotych monet"),
        ),
        (
            r"{\pos(320,60)\fs34}Helpers wanted!!\N{\fs18}Do you like work?\N- Bakers Guild",
            "Pomocnicy potrzebni!!\nLubisz pracę?\n– Gildia Piekarzy",
            ("Pomocnicy potrzebni!!", "Lubisz pracę? – Gildia Piekarzy"),
        ),
        (
            r"{\pos(320,60)\fs34}Autumn Fair\N- Cakes and tea\N{\fs20}Bring your friends",
            "Jesienny kiermasz\n– ciasta i herbata\nZabierz przyjaciół",
            ("Jesienny kiermasz – ciasta i herbata", "Zabierz przyjaciół"),
        ),
    ],
)
def test_layout_translated_breaks_a_sign_where_its_parts_start(
    source: str, translation: str, lines: tuple[str, str]
) -> None:
    event, _ = _laid_out_line(source, translation, spoken=False)
    title, body = event.text.split(r"\N{\fs18}" if r"\fs18" in source else r"\N{\fs20}")
    assert (visible_text(title), visible_text(body)) == lines


@pytest.mark.unit
@pytest.mark.parametrize(
    ("source", "translation", "title"),
    [
        (
            r"{\pos(320,60)\fs34}Notice,\N{\fs18}do {\i1}not{\i0} ever {\i1}run{\i0} here",
            "Ogłoszenie dla uczniów: <s1>nie</s1> wolno tu nigdy <s2>biegać</s2>",
            "Ogłoszenie dla uczniów:",
        ),
        (
            r"{\pos(320,60)\fs34}Big warning:\N{\fs34\fscx70}Keep {\i1}out{\i0} of this room",
            "Ostrzeżenie dla uczniów: nie <s1>wchodzić</s1> do tego pokoju",
            "Ostrzeżenie dla uczniów:",
        ),
    ],
)
def test_layout_translated_breaks_a_one_sentence_sign_after_the_colon_of_its_translation(
    source: str, translation: str, title: str
) -> None:
    event, _ = _laid_out_line(source, translation, spoken=False)
    assert visible_verses(event.text)[0] == title
    assert event.text.split(r"\N")[1].startswith("{")


@pytest.mark.unit
@pytest.mark.parametrize(
    ("source", "translation"),
    [
        (r"{\pos(320,200)\fs28}The Pupil of\N{\fs18}Anna", "<s1>Anna</s1>, najzdolniejsza uczennica wielkiego maga"),
        (
            r"{\pos(320,200)\fs34}Oh,\N{\fs18}do not run",
            "Uwaga <s1>Pod żadnym pozorem nie wolno biegać po korytarzach szkoły ani po schodach w czasie przerwy</s1>",
        ),
        (
            r"{\pos(520,200)\fs28}Head of the Guild,\N{\fs18}Anna",
            "Przewodnicząca Gildii Poszukiwaczy Przygód <s1>Anna</s1>",
        ),
    ],
)
def test_layout_translated_drops_a_break_marker_that_crowds_the_sign(source: str, translation: str) -> None:
    marked, marked_report = _laid_out_line(source, translation, spoken=False)
    unmarked, unmarked_report = _laid_out_line(source, strip_span_markers(translation), spoken=False)
    assert marked.text == unmarked.text
    assert marked_report.markers_crowding == 1
    assert replace(marked_report, markers_crowding=0, markers_missing=1) == unmarked_report


@pytest.mark.unit
def test_layout_translated_keeps_a_dash_line_of_a_marked_sign_title() -> None:
    event, _ = _laid_out_line(
        r"{\pos(320,60)\fs34}Autumn Fair with\N- Cakes,\N{\fs20}Tea",
        "Jesienny kiermasz – ciasta, <s1>herbata</s1>",
        spoken=False,
    )
    assert visible_verses(event.text) == ("Jesienny kiermasz", "– ciasta,", "herbata")


_THREAD: str = (
    r"{\an7\pos(27,20)\fs10\c&HF2C598&}Lantern festival thread\N {\c&HB8B7B9&\fs9}Replies (418)\N\N"
    r" {\c&HB8B7B9&}The lanterns, the river, the quiet music...\N {\c&HB8B7B9&}I could stay there all night.\N"
    r" {\c&H82EB86&}Night Owl\N {\c&HB8B7B9&}Calling it quiet is generous, because my cousin\Nsang all the way home.\N"
    r" {\c&H82EB86&}Paper Boat"
)


@pytest.mark.unit
def test_layout_translated_keeps_every_part_of_a_thread_in_its_own_colour() -> None:
    translation: tuple[str, ...] = (
        "Wątek o święcie lampionów",
        "Odpowiedzi (418)",
        "Lampiony, rzeka, cicha muzyka... Mogłabym tam zostać na całą noc.",
        "Nocna Sowa",
        "Cicha to za dużo powiedziane, bo moja kuzynka śpiewała przez całą drogę do domu.",
        "Papierowa Łódka",
    )
    event, report = _laid_out_line(_THREAD, "\n".join(translation), spoken=False)

    colours: dict[str, str] = {}
    colour: str = ""
    for tags, words in re.findall(r"((?:\{[^}]*\})*)([^{]+)", event.text.replace(r"\N", " ")):
        colour = (re.findall(r"\\c&H([0-9A-F]+)&", tags) or [colour])[-1]
        colours[colour] = colours.get(colour, "") + words
    assert {colour: " ".join(words.split()) for colour, words in colours.items()} == {
        "F2C598": translation[0],
        "B8B7B9": f"{translation[1]} {translation[2]} {translation[4]}",
        "82EB86": f"{translation[3]} {translation[5]}",
    }
    assert visible_verses(event.text)[:4] == (translation[0], translation[1], "", "Lampiony, rzeka, cicha muzyka...")
    assert {translation[3], translation[5]} <= set(visible_verses(event.text))
    assert (report.signs_in_parts, report.sign_parts_lost) == (1, 0)


@pytest.mark.unit
def test_layout_translated_draws_a_sign_that_lost_a_part_in_its_first_look_and_counts_it() -> None:
    event, report = _laid_out_line(_THREAD, "Wątek o święcie\nOdpowiedzi", spoken=False)

    assert visible_text(event.text) == "Wątek o święcie Odpowiedzi"
    assert re.findall(r"\\c&H([0-9A-F]+)&", event.text) == ["F2C598"]
    assert (report.signs_in_parts, report.sign_parts_lost) == (0, 6)


@pytest.mark.unit
@pytest.mark.parametrize("empty", ["{}", r"{\i1}", "<s1></s1>", "\u200b"])
def test_layout_translated_keeps_the_source_text_of_a_part_that_came_back_empty(empty: str) -> None:
    event, report = _laid_out_line(
        r"{\pos(320,60)\fs20}Harbour News\N{\fs12}The ferry is late\N{\fs20}Mira",
        f"Wieści z portu\n{empty}\nMira",
        spoken=False,
    )
    assert visible_verses(event.text) == ("Wieści z portu", "The ferry is late", "Mira")
    assert report.sign_parts_lost == 1


@pytest.mark.unit
def test_layout_translated_marks_a_stressed_word_inside_one_part_of_a_sign() -> None:
    event, _ = _laid_out_line(
        r"{\pos(320,60)\c&H82EB86&}Night Owl\N{\c&HB8B7B9&}I {\i1}really{\i0} like it",
        "Nocna Sowa\nBardzo mi się to <s1>naprawdę</s1> podoba",
        spoken=False,
    )
    assert event.text == (
        r"{\pos(320,60)\c&H82EB86&}Nocna Sowa\N{\c&HB8B7B9&}Bardzo mi się to {\i1}naprawdę{\i0} podoba"
    )


@pytest.mark.unit
def test_layout_translated_keeps_a_bold_label_beside_its_words_inside_one_part() -> None:
    event, _ = _laid_out_line(
        r"{\an7\pos(20,20)\fs20}Popular\N{\b1}1) {\b0}Paper boats\N{\b1}2) {\b0}Night owls",
        "Popularne\n<s1>1)</s1> Papierowe łódki\n<s1>2)</s1> Nocne sowy",
        spoken=False,
    )
    assert visible_verses(event.text) == ("Popularne", "1) Papierowe łódki", "2) Nocne sowy")


@pytest.mark.unit
def test_layout_translated_measures_an_indented_part_in_its_own_size() -> None:
    event, _ = _laid_out_line(
        r"{\an4\pos(20,180)\fs8}Help us once a month\N{\c&H82EB86&}Tea and cakes\N\h\h\h\h (Fairy tales, chess)",
        "Pomóż nam raz w miesiącu\nHerbata i ciastka\n(bajki, szachy)",
        spoken=False,
    )
    assert event.text == (
        r"{\an4\pos(20,180)\fs8}Pomóż nam raz w miesiącu\N{\c&H82EB86&}Herbata i ciastka\N\h\h\h\h(bajki, szachy)"
    )


@pytest.mark.unit
def test_layout_translated_keeps_the_parts_of_a_sign_shown_first_in_one_look() -> None:
    subs: SSAFile = SSAFile()
    subs.info.update({"PlayResX": "640", "PlayResY": "360"})
    subs.styles["Main"] = SSAStyle(fontname="Arial", fontsize=24)
    subs.events = [
        SSAEvent(start=0, end=1000, style="Main", text=r"{\pos(320,60)}Leave the harbour?\NYes / No"),
        SSAEvent(start=1000, end=2000, style="Main", text=r"{\pos(320,60)}Leave the harbour?\N{\c&H82EB86&}Yes / No"),
    ]
    split: SubtitleSplit = split_subtitles(subs, kind="ass", spoken_styles=set())
    laid_out: TranslatedLayout = layout_translated(
        split,
        {0: "Opuścić przystań? Tak / Nie", 1: "Opuścić przystań?\nTak / Nie"},
        fonts=None,
        dialogue_font=None,
    )
    assert [event.text for event in laid_out.subs.events] == [
        r"{\pos(320,60)}Opuścić przystań?\NTak / Nie",
        r"{\pos(320,60)}Opuścić przystań?\N{\c&H82EB86&}Tak / Nie",
    ]


@pytest.mark.unit
def test_layout_translated_shrinks_every_part_of_a_sign_by_the_same_scale() -> None:
    event, _ = _laid_out_line(
        r"{\an5\pos(320,180)\clip(200,150,440,210)\fs24}Guild Notice\N{\fs16}Rewards: five gold coins",
        "Obwieszczenie gildii poszukiwaczy\nNagrody: pięćdziesiąt złotych monet",
        spoken=False,
    )
    scales: list[tuple[str, str]] = re.findall(r"\\fsc([xy])([0-9.]+)", event.text)
    assert [axis for axis, _ in scales] == ["x", "y"]
    assert scales[0][1] == scales[1][1]
    assert float(scales[0][1]) < 100


@pytest.mark.unit
@pytest.mark.parametrize("kind", ["ass", "srt"])
def test_layout_translated_reads_markers_over_the_style_the_translator_saw(kind: SubtitleKind) -> None:
    style: SSAStyle = SSAStyle(fontname="Arial", fontsize=24, primarycolor=Color(255, 255, 0))
    split: SubtitleSplit = _one_line_split(r"-Did you find the key?\N{\b1}-Not yet.", style, {"Main"})
    laid_out: TranslatedLayout = layout_translated(
        replace(split, kind=kind),
        {0: "– Udało ci się wreszcie znaleźć ten klucz? <s1>– Nie.</s1>"},
        fonts=None,
        dialogue_font=DialogueFont("Arial", (), bold=True),
    )
    assert laid_out.subs.events[0].style == "Main (dialog)"
    assert laid_out.subs.styles["Main (dialog)"].primarycolor == Color(255, 255, 255)
    assert laid_out.subs.styles["Main (dialog)"].bold
    assert laid_out.subs.events[0].text == r"– Udało ci się wreszcie znaleźć ten klucz?\N{\b1}– Nie."


@pytest.mark.unit
@pytest.mark.parametrize(
    ("translation", "counted"),
    [
        ("– Cześć, witaj.", LayoutReport(markers_missing=1)),
        ("– Cześć. </s1>– Witaj.<s1>", LayoutReport(markers_misplaced=1)),
        ("– Cześć. <s1></s1>– Witaj.", LayoutReport(markers_empty=1)),
        ("<s1>– Cześć. – Witaj.</s1>", LayoutReport(markers_whole_line=1)),
        ("– Cześć. <s1>– Witaj.</s1>", LayoutReport()),
    ],
)
def test_layout_translated_counts_refused_markers_by_reason(translation: str, counted: LayoutReport) -> None:
    _, report = _laid_out_line(r"-Hi.\N{\i1}-Hello.{\i0}", translation)
    assert {name: count for name, count in asdict(report).items() if name.startswith("markers_")} == {
        name: count for name, count in asdict(counted).items() if name.startswith("markers_")
    }


def test_translated_writer_logs_one_layout_summary_without_texts_or_absolute_paths(tmp_path: Path) -> None:
    subs: SSAFile = _ass_with_both_streams()
    subs.info.update({"PlayResX": "1920", "PlayResY": "1080"})
    split: SubtitleSplit = split_subtitles(subs, kind="ass", spoken_styles={"Dialog"})
    records: list[Record] = []
    handler: int = loguru_logger.add(lambda message: records.append(message.record), level="DEBUG")
    try:
        _write(split, _fake_translation(split), tmp_path / "out.pl.ass")
    finally:
        loguru_logger.remove(handler)

    summaries: list[Record] = [record for record in records if record["message"] == "Subtitle layout summarized"]
    assert len(summaries) == 1
    extra: dict[str, Any] = summaries[0]["extra"]
    assert extra["destination"] == "out.pl.ass"
    assert extra["product"] == "Translated"
    assert {key: extra[key] for key in asdict(LayoutReport())} == asdict(
        LayoutReport(dialogue_unmeasured=1, signs_fitted=1, signs_approximate=2)
    )
    assert str(tmp_path) not in repr(summaries[0]["extra"])
    assert "PL:" not in repr(summaries[0]["extra"])
