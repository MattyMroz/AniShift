from __future__ import annotations

import shutil
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

import pytest
from fontTools.ttLib import TTFont  # type: ignore[import-untyped]
from pysubs2 import Alignment, Color, SSAEvent, SSAFile, SSAStyle

from anishift.errors import ErrorCode
from anishift.services.fonts import FontIndex
from anishift.services.subtitles.errors import SubtitleError
from anishift.services.subtitles.restyle import (
    DialogueFont,
    clone_source,
    drop_dialogue_colors,
    restyle_dialogue,
    restyle_signs,
    with_family,
)
from anishift.services.subtitles.service import (
    inherit_split,
    layout_translated,
    load_subtitles,
    split_subtitles,
    write_translated,
)
from anishift.services.subtitles.types import FontSources, LayoutReport

if TYPE_CHECKING:
    from anishift.services.subtitles.types import Decision

_SYSTEM_FONTS: Final[Path] = Path("C:/Windows/Fonts")
_NEEDED: Final[tuple[str, ...]] = ("arial.ttf", "arialbd.ttf", "marlett.ttf", "times.ttf", "timesbd.ttf")
_needs_fonts = pytest.mark.skipif(
    not all((_SYSTEM_FONTS / name).is_file() for name in _NEEDED), reason="Windows system fonts are not available"
)
_OWNER_FONT: Final[Path] = (
    Path.home() / "Videos" / "mpv" / "portable_config" / "fonts" / "ITC Officina Sans Std PL - Bold.ttf"
)
_FAMILY: Final[str] = "ITC Officina Sans Std PL Book"
_FONT: Final[DialogueFont] = DialogueFont(_FAMILY, ())
_DECISIONS: Final[tuple[Decision, ...]] = ("spoken", "displayed", "spoken", "displayed", "spoken")


def _folder(target: Path, *names: str) -> Path:
    for name in names:
        shutil.copyfile(_SYSTEM_FONTS / name, target / name)
    return target


def _subs() -> SSAFile:
    subs: SSAFile = SSAFile()
    subs.styles["Default"] = SSAStyle(fontname="Gandhi Sans", fontsize=75.0, bold=True, outline=3.0)
    subs.styles["Sign"] = SSAStyle(fontname="Grobold", fontsize=60.0)
    subs.events.extend(
        [
            SSAEvent(start=0, end=1000, style="Default", text="{\\i1}Hello{\\i0} there"),
            SSAEvent(start=1000, end=2000, style="Default", text="{\\pos(960,100)}ROOM 12"),
            SSAEvent(start=2000, end=3000, style="Default", text="Wait{\\rSign} sign {\\rDefault}back{\\r} done"),
            SSAEvent(start=3000, end=4000, style="Sign", text="Shop"),
            SSAEvent(start=4000, end=5000, style="Default", text="Note", type="Comment"),
            SSAEvent(start=5000, end=6000, style="Default", text="Bye"),
        ]
    )
    return subs


@_needs_fonts
@pytest.mark.integration
def test_dialogue_font_takes_the_windows_family_as_written_and_its_sibling_variants(tmp_path: Path) -> None:
    folder: Path = _folder(tmp_path, *_NEEDED)
    (folder / "notes.txt").write_text("not a font", encoding="utf-8")

    font: DialogueFont = DialogueFont.from_file(folder / "arial.ttf")

    assert font == DialogueFont("Arial", (folder / "arial.ttf", folder / "arialbd.ttf"))


@pytest.mark.skipif(not _OWNER_FONT.is_file(), reason="the owner's dialogue font is not available")
@pytest.mark.integration
def test_dialogue_font_of_the_owner_keeps_the_family_spelling_and_finds_the_bold_italic_variant() -> None:
    font: DialogueFont = DialogueFont.from_file(_OWNER_FONT)

    assert font.family == _FAMILY
    assert [path.name for path in font.files] == [
        "ITC Officina Sans Std PL - Bold.ttf",
        "ITC Officina Sans Std PL - Bold Italic.ttf",
    ]


@_needs_fonts
@pytest.mark.integration
def test_dialogue_font_without_polish_letters_is_rejected(tmp_path: Path) -> None:
    folder: Path = _folder(tmp_path, "marlett.ttf")

    with pytest.raises(SubtitleError) as error:
        DialogueFont.from_file(folder / "marlett.ttf")

    assert error.value.context.code is ErrorCode.CONFIG_INVALID


@pytest.mark.integration
def test_dialogue_font_file_that_is_missing_or_not_a_font_is_rejected(tmp_path: Path) -> None:
    (tmp_path / "notes.ttf").write_text("not a font", encoding="utf-8")

    with pytest.raises(SubtitleError) as missing:
        DialogueFont.from_file(tmp_path / "gone.ttf")
    with pytest.raises(SubtitleError) as broken:
        DialogueFont.from_file(tmp_path / "notes.ttf")

    assert missing.value.context.code is ErrorCode.FILE_NOT_FOUND
    assert broken.value.context.code is ErrorCode.CONFIG_INVALID


@pytest.mark.unit
def test_restyle_dialogue_clones_a_mostly_spoken_style_with_the_family_and_keeps_its_placement() -> None:
    report: LayoutReport = LayoutReport()

    restyled: SSAFile = restyle_dialogue(_subs(), _DECISIONS, _FONT, report)

    clone: SSAStyle = restyled.styles["Default (dialog)"]
    original: SSAStyle = restyled.styles["Default"]
    assert list(restyled.styles) == ["Default", "Default (dialog)", "Sign"]
    assert clone.fontname == _FAMILY
    assert original.fontname == "Gandhi Sans"
    assert (clone.bold, clone.italic, clone.alignment) == (original.bold, original.italic, original.alignment)
    assert report.restyled_styles == 1


@pytest.mark.unit
@pytest.mark.parametrize(
    ("scaled", "border", "shadow", "bottom"),
    [("yes", 1.0, 0.62, 22), ("no", 3.0, 1.88, 22)],
)
def test_restyle_dialogue_draws_the_clone_in_the_owner_mpv_look_at_the_script_size(
    scaled: str, border: float, shadow: float, bottom: int
) -> None:
    subs: SSAFile = _subs()
    subs.info.update({"PlayResX": "640", "PlayResY": "360", "ScaledBorderAndShadow": scaled})
    subs.styles["Default"] = SSAStyle(
        fontname="Trebuchet MS",
        fontsize=24.0,
        italic=True,
        outlinecolor=Color(0, 5, 83),
        backcolor=Color(0, 5, 83),
        outline=2.0,
        shadow=2.0,
        scalex=90.0,
        spacing=1.0,
        alignment=Alignment.TOP_CENTER,
        marginl=12,
        marginr=14,
    )

    clone: SSAStyle = restyle_dialogue(subs, _DECISIONS, _FONT, LayoutReport()).styles["Default (dialog)"]

    assert (clone.fontsize, clone.outline, clone.shadow) == (25.5, border, shadow)
    assert (clone.marginl, clone.marginr, clone.marginv) == (12, 14, bottom)
    assert (clone.primarycolor, clone.outlinecolor, clone.backcolor) == (
        Color(255, 255, 255, 0),
        Color(0, 0, 0, 0),
        Color(0, 0, 0, 128),
    )
    assert (clone.scalex, clone.scaley, clone.spacing, clone.borderstyle) == (100.0, 100.0, 0.0, 1)
    assert (clone.italic, clone.alignment) == (True, Alignment.TOP_CENTER)
    assert subs.styles["Default"].outline == 2.0


@pytest.mark.unit
def test_restyle_dialogue_draws_flashbacks_and_overlaps_in_the_color_of_the_main_dialogue() -> None:
    subs: SSAFile = _subs()
    subs.styles["Flashback"] = SSAStyle(
        fontname="Trebuchet MS",
        primarycolor=Color(255, 255, 255),
        outlinecolor=Color(0, 4, 67),
        backcolor=Color(0, 4, 67),
    )
    subs.styles["Overlap"] = SSAStyle(fontname="Trebuchet MS", primarycolor=Color(246, 209, 123))
    subs.styles["Default"].primarycolor = Color(255, 255, 255)
    subs.events.extend(
        [
            SSAEvent(start=6000, end=7000, style="Flashback", text="Back then"),
            SSAEvent(start=7000, end=8000, style="Overlap", text="Me too"),
        ]
    )

    styles = restyle_dialogue(subs, (*_DECISIONS, "spoken", "spoken"), _FONT, LayoutReport()).styles

    assert [
        (styles[name].primarycolor, styles[name].outlinecolor, styles[name].backcolor)
        for name in ("Default (dialog)", "Flashback (dialog)", "Overlap (dialog)")
    ] == [(Color(255, 255, 255, 0), Color(0, 0, 0, 0), Color(0, 0, 0, 128))] * 3


@pytest.mark.unit
def test_restyle_dialogue_gives_a_line_of_an_undefined_style_the_look_of_the_other_dialogue() -> None:
    subs: SSAFile = _subs()
    subs.styles["Default"].italic = True
    subs.events.append(SSAEvent(start=6000, end=7000, style="default top", text="Up here"))

    restyled: SSAFile = restyle_dialogue(subs, (*_DECISIONS, "spoken"), _FONT, LayoutReport())

    assert list(restyled.styles) == ["Default", "Default (dialog)", "Sign", "default top (dialog)"]
    assert restyled.styles["default top (dialog)"] == restyled.styles["Default (dialog)"]
    assert restyled.events[-1].style == "default top (dialog)"
    assert clone_source(restyled.events[-1].style) == "default top"


@pytest.mark.unit
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (r"{\c&H0000FF&}Hello", "Hello"),
        (r"{\i1\3c&H00FF00&}Hello{\i0\c}", r"{\i1}Hello{\i0}"),
        (r"{\1c&HFF&\2c&HFF&\4c&HFF&\fad(10,10)}Hello", r"{\fad(10,10)}Hello"),
        (r"{\t(0,500,\1c&H0000FF&)}Hello", r"{\t(0,500,)}Hello"),
        (r"{\clip(0,0,10,10)}Hello{}", r"{\clip(0,0,10,10)}Hello{}"),
    ],
)
def test_drop_dialogue_colors_leaves_every_other_tag_of_a_spoken_line(text: str, expected: str) -> None:
    line: SSAEvent = SSAEvent(text=text)
    note: SSAEvent = SSAEvent(text=text, type="Comment")
    sign: SSAEvent = SSAEvent(text=text)

    events: list[SSAEvent] = drop_dialogue_colors([note, line, sign], ("spoken", "displayed"))

    assert [event.text for event in events] == [text, expected, text]
    assert line.text == text


@pytest.mark.unit
def test_restyle_signs_keeps_the_look_of_a_sign_style() -> None:
    restyled, _clones = restyle_signs(_subs(), _DECISIONS, _FONT)

    clone: SSAStyle = restyled.styles["Sign (dialog)"]
    assert {**clone.as_dict(), "fontname": "Grobold"} == restyled.styles["Sign"].as_dict()


@pytest.mark.unit
def test_restyle_dialogue_moves_spoken_lines_and_points_named_resets_of_cloned_styles_at_the_clone() -> None:
    restyled: SSAFile = restyle_dialogue(_subs(), _DECISIONS, _FONT, LayoutReport())

    assert [(event.style, event.text) for event in restyled.events] == [
        ("Default (dialog)", "{\\i1}Hello{\\i0} there"),
        ("Default", "{\\pos(960,100)}ROOM 12"),
        ("Default (dialog)", "Wait{\\rSign} sign {\\rDefault (dialog)}back{\\r} done"),
        ("Sign", "Shop"),
        ("Default", "Note"),
        ("Default (dialog)", "Bye"),
    ]


@pytest.mark.unit
def test_restyle_dialogue_keeps_displayed_lines_byte_identical_and_leaves_the_source_untouched() -> None:
    subs: SSAFile = _subs()
    before: str = subs.to_string("ass")

    restyled: SSAFile = restyle_dialogue(subs, _DECISIONS, _FONT, LayoutReport())

    original_lines: list[str] = before.splitlines()
    restyled_lines: list[str] = restyled.to_string("ass").splitlines()
    for text in ("ROOM 12", "Shop", "Note"):
        assert [line for line in restyled_lines if text in line] == [line for line in original_lines if text in line]
    assert restyled.events[1] is subs.events[1]
    assert subs.to_string("ass") == before


@pytest.mark.unit
def test_restyle_dialogue_moves_spoken_lines_of_a_mostly_displayed_style_to_its_clone() -> None:
    decisions: tuple[Decision, ...] = ("displayed", "displayed", "spoken", "spoken", "displayed")
    report: LayoutReport = LayoutReport()

    restyled: SSAFile = restyle_dialogue(_subs(), decisions, _FONT, report)

    assert list(restyled.styles) == ["Default", "Default (dialog)", "Sign", "Sign (dialog)"]
    assert [event.style for event in restyled.events] == [
        "Default",
        "Default",
        "Default (dialog)",
        "Sign (dialog)",
        "Default",
        "Default",
    ]
    assert restyled.events[2].text == "Wait{\\rSign (dialog)} sign {\\rDefault (dialog)}back{\\r} done"
    assert report.restyled_styles == 2


@pytest.mark.unit
def test_restyle_signs_keeps_the_look_of_signs_in_a_mostly_displayed_style_with_spoken_lines() -> None:
    decisions: tuple[Decision, ...] = ("displayed", "displayed", "spoken", "spoken", "displayed")
    subs: SSAFile = restyle_dialogue(_subs(), decisions, _FONT, LayoutReport())

    restyled, clones = restyle_signs(subs, decisions, _FONT)

    assert clones == {0: "Default (dialog 2)", 1: "Default (dialog 2)", 4: "Default (dialog 2)"}
    assert {**restyled.styles["Default (dialog 2)"].as_dict(), "fontname": "Gandhi Sans"} == (
        restyled.styles["Default"].as_dict()
    )


@pytest.mark.unit
def test_restyle_dialogue_numbers_the_clone_when_its_name_is_taken() -> None:
    subs: SSAFile = _subs()
    subs.styles["Default (dialog)"] = SSAStyle(fontname="Other")
    subs.styles["Default (dialog 2)"] = SSAStyle(fontname="Other")

    restyled: SSAFile = restyle_dialogue(subs, _DECISIONS, _FONT, LayoutReport())

    assert restyled.events[0].style == "Default (dialog 3)"
    assert restyled.styles["Default (dialog)"].fontname == "Other"
    assert restyled.styles["Default (dialog 3)"].fontname == _FAMILY
    assert clone_source("Default (dialog 3)") == "Default"


@pytest.mark.unit
@pytest.mark.parametrize(
    ("name", "source"),
    [
        ("Default (dialog)", "Default"),
        ("Default (dialog 2)", "Default"),
        ("Main - Top (dialog 12)", "Main - Top"),
        ("Default (dialog) (dialog)", "Default (dialog)"),
        ("Default", "Default"),
        ("Default (dialog 1)", "Default (dialog 1)"),
        ("Default (dialogue)", "Default (dialogue)"),
        ("(dialog)", "(dialog)"),
    ],
)
def test_clone_source_names_the_style_a_clone_was_made_from(name: str, source: str) -> None:
    assert clone_source(name) == source


@pytest.mark.integration
def test_a_translation_with_a_numbered_clone_inherits_the_source_decisions(tmp_path: Path) -> None:
    subs: SSAFile = _subs()
    subs.styles["Default (dialog)"] = SSAStyle(fontname="Typesetter")
    subs.events.append(SSAEvent(start=6000, end=7000, style="Default (dialog)", text="{\\an8}Sign"))
    source: Path = tmp_path / "source.ass"
    source.write_text(subs.to_string("ass"), encoding="utf-8")
    split = split_subtitles(load_subtitles(source), kind="ass", spoken_styles={"Default"})
    destination: Path = tmp_path / "out.pl.ass"

    write_translated(split, {0: "Cześć"}, destination, fonts=None, dialogue_font=_FONT)

    written: SSAFile = load_subtitles(destination)
    inherited = inherit_split(split, written)
    assert [event.style for event in written.events if event.type == "Dialogue"][-2:] == [
        "Default (dialog 2)",
        "Default (dialog)",
    ]
    assert inherited is not None
    assert inherited.decisions == split.decisions


@pytest.mark.unit
def test_restyle_dialogue_without_spoken_lines_returns_the_file_itself() -> None:
    subs: SSAFile = _subs()
    report: LayoutReport = LayoutReport()

    assert restyle_dialogue(subs, ("displayed",) * 5, _FONT, report) is subs
    assert report.restyled_styles == 0


@pytest.mark.integration
def test_write_translated_with_the_dialogue_font_writes_the_clone_and_keeps_untranslated_signs_identical(
    tmp_path: Path,
) -> None:
    source: Path = tmp_path / "source.ass"
    source.write_text(_subs().to_string("ass"), encoding="utf-8")
    split = split_subtitles(load_subtitles(source), kind="ass", spoken_styles={"Default"})
    destination: Path = tmp_path / "out.pl.ass"

    write_translated(split, {0: "Cześć"}, destination, fonts=None, dialogue_font=_FONT)

    written: SSAFile = load_subtitles(destination)
    assert written.styles["Default (dialog)"].fontname == _FAMILY
    assert [event.style for event in written.events] == [
        "Default (dialog)",
        "Default (dialog)",
        "Default (dialog)",
        "Sign",
        "Default",
        "Default (dialog)",
    ]
    sign: str = next(line for line in source.read_text(encoding="utf-8").splitlines() if "Shop" in line)
    assert sign in destination.read_text(encoding="utf-8").splitlines()


def _signs() -> SSAFile:
    subs: SSAFile = SSAFile()
    subs.info.update({"PlayResX": "1920", "PlayResY": "1080"})
    subs.styles["Default"] = SSAStyle(fontname="Gandhi Sans", fontsize=75.0)
    subs.styles["Sign"] = SSAStyle(fontname="Arial", fontsize=60.0)
    subs.styles["Typeset"] = SSAStyle(fontname="Grobold", fontsize=60.0)
    subs.events.extend(
        [
            SSAEvent(start=0, end=1000, style="Default", text="Hello there"),
            SSAEvent(start=0, end=1000, style="Sign", text=r"{\pos(960,100)\c&H0000FF&\frz5}ROOM 12"),
            SSAEvent(start=0, end=1000, style="Typeset", text=r"{\pos(960,300)}Shop"),
            SSAEvent(start=0, end=1000, style="Sign", text=r"{\pos(960,500)\clip(0,0,1920,600)}Exit"),
            SSAEvent(start=0, end=1000, style="Sign", text=r"{\pos(960,700)\fnTimes New Roman\blur2}Soft"),
            SSAEvent(start=0, end=1000, style="Sign", text=r"{\pos(960,900)}Bar"),
            SSAEvent(start=0, end=1000, style="Sign", layer=1, text=r"{\pos(960,900)\bord0}Bar"),
            SSAEvent(start=0, end=1000, style="Sign", text=r"{\pos(200,900)\fnTimes New Roman}Note"),
        ]
    )
    return subs


_SIGN_DECISIONS: Final[tuple[Decision, ...]] = ("spoken", *("displayed",) * 7)


@pytest.mark.unit
@pytest.mark.parametrize(
    ("source", "translation", "expected"),
    [
        (r"{\3c&H00FF00&}Hello {\i1}there{\i0}", "Cześć <s1>wam</s1>", r"Cześć {\i1}wam{\i0}"),
        (r"{\3c&H00FF00&}Hello {\i1}there{\i0}", "Hello <s1>there</s1>", r"Hello {\i1}there{\i0}"),
        (
            r"Hello {\c&H0000FF&}my{\c} dear {\i1}friend{\i0} now.",
            "Teraz <s1>mój</s1> <s2>druhu</s2> kochany, dzień dobry.",
            r"Teraz mój {\i1}druhu{\i0} kochany, dzień dobry.",
        ),
    ],
)
def test_translated_dialogue_keeps_italics_without_colors_while_a_sign_keeps_its_color(
    source: str, translation: str, expected: str
) -> None:
    subs: SSAFile = _signs()
    subs.events[0].text = source
    split = split_subtitles(subs, kind="ass", spoken_styles={"Default"})

    laid_out = layout_translated(split, {0: translation, 1: "POKÓJ 12"}, fonts=None, dialogue_font=_FONT)

    assert laid_out.subs.events[0].text == expected
    assert r"\c&H0000FF&" in laid_out.subs.events[1].text


@pytest.mark.unit
def test_restyle_signs_moves_every_displayed_text_to_a_clone_drawn_with_the_dialogue_font() -> None:
    restyled, clones = restyle_signs(_signs(), _SIGN_DECISIONS, _FONT)

    assert clones == dict.fromkeys((1, 3, 4, 5, 6, 7), "Sign (dialog)") | {2: "Typeset (dialog)"}
    assert restyled.styles["Sign (dialog)"].fontname == _FAMILY
    assert restyled.styles["Typeset (dialog)"].fontname == _FAMILY
    assert restyled.styles["Sign"].fontname == "Arial"


@pytest.mark.unit
def test_clone_of_a_regular_style_is_bold_when_the_font_has_only_bold_faces() -> None:
    restyled, _ = restyle_signs(_signs(), _SIGN_DECISIONS, DialogueFont(_FAMILY, (), bold=True))

    assert restyled.styles["Sign (dialog)"].bold
    assert not restyled.styles["Sign"].bold


@pytest.mark.unit
def test_restyle_signs_keeps_drawings_and_karaoke_in_their_style() -> None:
    subs: SSAFile = _signs()
    subs.events[1].text = r"{\p1}m 0 0 l 10 0 10 10"
    subs.events[2].text = r"{\k20}Shop"

    _, clones = restyle_signs(subs, _SIGN_DECISIONS, _FONT)

    assert not {1, 2} & clones.keys()


@pytest.mark.unit
@_needs_fonts
@pytest.mark.parametrize(
    ("style", "text", "kept"),
    [
        ("Serif", "Shop", True),
        ("Serif", r"Sh{\b1}op{\r}", True),
        ("Vertical", "Shop", True),
        ("Plain", "Shop", False),
        ("Plain", r"{\fnTimes New Roman}Shop", True),
        ("Plain", r"Our {\fnTimes New Roman}shop", False),
        ("Serif", r"Our {\fnArial}shop", False),
        ("Serif", r"Our {\rPlain}shop", False),
        ("Missing", "Shop", False),
        ("Song", "Shop", False),
    ],
)
def test_restyle_signs_keeps_a_sign_drawn_whole_in_attached_fonts_of_another_kind(
    style: str, text: str, kept: bool
) -> None:
    clones: dict[int, str] = _sign_clones(style, text, tuple(_SYSTEM_FONTS / name for name in _NEEDED))

    assert (0 not in clones) == kept


@pytest.mark.unit
@_needs_fonts
def test_restyle_signs_redraws_a_sign_whose_font_is_only_installed_in_the_system() -> None:
    assert 0 in _sign_clones("Serif", "Shop", (_SYSTEM_FONTS / "arial.ttf",), (_SYSTEM_FONTS / "times.ttf",))
    assert 0 in _sign_clones("Serif", "Shop", (), (_SYSTEM_FONTS / "times.ttf",))


@pytest.mark.unit
@_needs_fonts
def test_restyle_signs_redraws_a_sign_whose_drawn_variant_lacks_a_polish_letter(tmp_path: Path) -> None:
    bold: Any = TTFont(_SYSTEM_FONTS / "timesbd.ttf")
    for table in bold["cmap"].tables:
        table.cmap.pop(ord("ż"), None)
    bold.save(tmp_path / "bold.ttf")
    files: tuple[Path, ...] = (_SYSTEM_FONTS / "times.ttf", tmp_path / "bold.ttf")

    assert 0 not in _sign_clones("Serif", "Shop", files)
    assert 0 in _sign_clones("Serif", r"{\b1}Shop", files)


def _sign_clones(style: str, text: str, attached: tuple[Path, ...], system: tuple[Path, ...] = ()) -> dict[int, str]:
    families: dict[str, str] = {
        "Serif": "Times New Roman",
        "Song": "Times New Roman",
        "Vertical": "@Times New Roman",
        "Plain": "Arial",
        "Missing": "Zmyślony Szeryf",
    }
    subs: SSAFile = SSAFile()
    subs.styles.update({name: SSAStyle(fontname=family) for name, family in families.items()})
    subs.events.append(SSAEvent(end=1000, style=style, text=text))
    dialogue: DialogueFont = DialogueFont("Arial", (_SYSTEM_FONTS / "arialbd.ttf",))
    index: FontIndex = FontIndex.build((*attached, *dialogue.files), system)
    return restyle_signs(subs, ("displayed",), dialogue, index=index, attached=frozenset(attached))[1]


@pytest.mark.unit
def test_restyle_signs_reuses_the_dialogue_clone_of_the_sign_style() -> None:
    subs: SSAFile = _signs()
    subs.styles["Sign (dialog)"] = SSAStyle(fontname=_FAMILY)

    restyled, clones = restyle_signs(subs, _SIGN_DECISIONS, _FONT)

    assert clones[1] == "Sign (dialog)"
    assert "Sign (dialog 2)" not in restyled.styles


@pytest.mark.unit
def test_with_family_replaces_named_font_overrides_and_keeps_resets() -> None:
    assert with_family(r"{\fnArial\pos(1,2)}A{\fn}B", "Officina") == r"{\fnOfficina\pos(1,2)}A{\fn}B"


@pytest.mark.integration
def test_layout_with_episode_fonts_draws_plain_signs_with_the_dialogue_font_and_keeps_their_look() -> None:
    split = split_subtitles(_signs(), kind="ass", spoken_styles={"Default"})

    laid_out = layout_translated(
        split,
        {1: "POKÓJ 12", 7: "Notatka"},
        fonts=FontSources(episode=(), system=()),
        dialogue_font=_FONT,
    )

    events: list[SSAEvent] = [event for event in laid_out.subs.events if event.type == "Dialogue"]
    assert [event.style for event in events[1:3]] == ["Sign (dialog)", "Typeset"]
    assert r"\pos(960,100)\c&H0000FF&\frz5" in events[1].text
    assert rf"\fn{_FAMILY}" in events[7].text
    assert laid_out.report.signs_restyled == 2


@pytest.mark.integration
@_needs_fonts
def test_layout_keeps_the_attached_serif_font_of_a_sign_and_moves_dialogue_in_it_to_the_dialogue_font() -> None:
    subs: SSAFile = SSAFile()
    subs.styles["Serif"] = SSAStyle(fontname="Times New Roman")
    subs.events.append(SSAEvent(end=1000, style="Serif", text="Where are we going now?"))
    subs.events.append(SSAEvent(end=1000, style="Serif", text=r"{\pos(100,100)}Night Harbor"))
    split = replace(split_subtitles(subs, kind="ass"), decisions=("spoken", "displayed"))

    laid_out = layout_translated(
        split,
        {0: "Dokąd teraz idziemy?", 1: "Nocna przystań"},
        fonts=FontSources(episode=(_SYSTEM_FONTS / "times.ttf",), system=()),
        dialogue_font=DialogueFont("Arial", (_SYSTEM_FONTS / "arialbd.ttf",)),
    )

    assert [laid_out.subs.styles[event.style].fontname for event in laid_out.subs.events] == [
        "Arial",
        "Times New Roman",
    ]
    assert laid_out.report.signs_restyled == 0


@pytest.mark.integration
def test_layout_without_a_dialogue_font_keeps_sign_fonts() -> None:
    split = split_subtitles(_signs(), kind="ass", spoken_styles={"Default"})

    laid_out = layout_translated(split, {1: "POKÓJ 12"}, fonts=FontSources(episode=(), system=()), dialogue_font=None)

    assert [event.style for event in laid_out.subs.events if event.type == "Dialogue"][1] == "Sign"
    assert laid_out.report.signs_restyled == 0
