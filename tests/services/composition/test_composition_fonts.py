from __future__ import annotations

import shutil
from pathlib import Path
from typing import Final

import pytest

from anishift.services.composition import fonts as composition_fonts
from anishift.services.composition.fonts import (
    attachment_font_names,
    embedded_fonts,
    font_attachments,
    font_embedding_warnings,
    font_names,
    replace_lost_fonts,
    used_font_files,
)

_ASS = """[Script Info]
ScriptType: v4.00+

[V4+ Styles]
Format: Name, Fontname, Fontsize
Style: Default,Open Sans Semibold,45
Style: Signs,Trebuchet MS,40

[Events]
Format: Layer, Start, End, Style, Text
Dialogue: 0,0:00:01.00,0:00:02.00,Default,{\\fnComic Sans MS}Hello
"""

_FAMILY_ASS = _ASS.replace("Open Sans Semibold", "Arial").replace("Trebuchet MS", "Times New Roman")
_SYSTEM_FONTS: Final[Path] = Path("C:/Windows/Fonts")
_needs_fonts = pytest.mark.skipif(
    not all((_SYSTEM_FONTS / name).is_file() for name in ("arial.ttf", "times.ttf", "verdana.ttf")),
    reason="Windows system fonts are not available",
)


def _subtitle(tmp_path: Path, text: str) -> Path:
    subtitle: Path = tmp_path / "episode.ass"
    subtitle.write_text(text, encoding="utf-8")
    return subtitle


def _file(path: Path, content: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def test_font_names_reads_styles_and_inline_overrides(tmp_path: Path) -> None:
    names = font_names(_subtitle(tmp_path, _ASS))

    assert "Open Sans Semibold" in names
    assert "Trebuchet MS" in names
    assert "Comic Sans MS" in names


@_needs_fonts
def test_replace_lost_fonts_names_the_dialogue_font_only_for_fonts_found_nowhere(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    subtitle = _subtitle(
        tmp_path,
        "Style: Lost Serif,Lost Serif,40\nStyle: Plain,Arial,40\nStyle: Signs,Times New Roman,40\n"
        "Dialogue: 0,0:00:01.00,0:00:02.00,Lost Serif,{\\pos(1,2)\\fn@Lost Hand}Żółw {\\fnArial}Lost Serif\n",
    )
    monkeypatch.setattr(composition_fonts, "system_font_paths", lambda: (_SYSTEM_FONTS / "times.ttf",))

    replace_lost_fonts(subtitle, (_SYSTEM_FONTS / "arial.ttf",), _SYSTEM_FONTS / "verdana.ttf")

    assert subtitle.read_text(encoding="utf-8") == (
        "Style: Lost Serif,Verdana,40\nStyle: Plain,Arial,40\nStyle: Signs,Times New Roman,40\n"
        "Dialogue: 0,0:00:01.00,0:00:02.00,Lost Serif,{\\pos(1,2)\\fnVerdana}Żółw {\\fnArial}Lost Serif\n"
    )


def test_font_names_take_no_name_from_a_return_to_the_style_font(tmp_path: Path) -> None:
    text: str = (
        "Dialogue: 0,0:00:01.00,0:00:02.00,Default,{\\fnComic Sans MS}a{\\fn0}b{\\fn0 }c{\\fn}d{\\fn0\\b1}e{\\fn 0}f"
    )

    assert font_names(_subtitle(tmp_path, text)) == {"Comic Sans MS", "0"}


@_needs_fonts
def test_replace_lost_fonts_keeps_a_return_to_the_style_font(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    head: str = "Style: Signs,Arial,40\nDialogue: 0,0:00:01.00,0:00:02.00,Signs,"
    subtitle = _subtitle(tmp_path, head + "{\\fnLost}a{\\fn0}b\n")
    monkeypatch.setattr(composition_fonts, "system_font_paths", lambda: ())

    replace_lost_fonts(subtitle, (_SYSTEM_FONTS / "arial.ttf",), _SYSTEM_FONTS / "verdana.ttf")

    assert subtitle.read_text(encoding="utf-8") == head + "{\\fnVerdana}a{\\fn0}b\n"


@_needs_fonts
def test_embedded_fonts_are_written_as_the_files_the_subtitles_carry(tmp_path: Path) -> None:
    fonts: list[bytes] = [(_SYSTEM_FONTS / name).read_bytes() for name in ("arial.ttf", "times.ttf")]
    cut: list[bytes] = [fonts[0], fonts[1][:-1]]
    sections: str = "\n".join(f"fontname: Font{n}_0.ttf\n{_uuencoded(data)}\n" for n, data in enumerate(cut))
    subtitle = _subtitle(tmp_path, _ASS.replace("[Events]", f"[Fonts]\n{sections}\n[Events]"))

    assert [path.read_bytes() for path in embedded_fonts(subtitle, tmp_path / "fonts")] == cut


@pytest.mark.parametrize("data", ["!!!!!", "zażółć", "\ufffd\ufffd"])
def test_embedded_fonts_of_subtitles_without_whole_font_data_are_none(tmp_path: Path, data: str) -> None:
    assert embedded_fonts(_subtitle(tmp_path, _ASS), tmp_path / "fonts") == ()
    torn: str = _ASS.replace("[Events]", f"[Fonts]\nfontname: torn_0.ttf\n{data}\n\n[Events]")
    assert embedded_fonts(_subtitle(tmp_path, torn), tmp_path / "fonts") == ()


def test_embedded_fonts_of_subtitles_that_cannot_be_parsed_are_none(tmp_path: Path) -> None:
    broken: str = (
        _ASS.replace("[Events]", "[Fonts]\nfontname: a_0.ttf\n!!!!\n\n[Events]") + "Dialogue: 0,x,y,A,,0,0,0,,a\n"
    )

    assert embedded_fonts(_subtitle(tmp_path, broken), tmp_path / "fonts") == ()


def _uuencoded(data: bytes) -> str:
    letters: str = ""
    for start in range(0, len(data), 3):
        part: bytes = data[start : start + 3]
        number: int = int.from_bytes(part.ljust(3, b"\0"), "big")
        letters += "".join(chr(33 + (number >> shift & 63)) for shift in (18, 12, 6, 0))[: len(part) + 1]
    return "\n".join(letters[start : start + 80] for start in range(0, len(letters), 80))


def test_font_names_survives_unreadable_file(tmp_path: Path) -> None:
    assert font_names(tmp_path / "absent.ass") == frozenset()


def test_attachment_font_names_keeps_only_fonts() -> None:
    names = attachment_font_names(("OpenSans-Semibold.ttf", "cover.jpg", "Trebuchet.otf", "Noto.otc"))

    assert names == frozenset({"opensans-semibold", "trebuchet", "noto"})


@_needs_fonts
@pytest.mark.parametrize(
    ("files", "missing"),
    [
        ((), ("Arial", "Comic Sans MS", "Times New Roman")),
        ((("arial.ttf", "arial.ttf"),), ("Comic Sans MS", "Times New Roman")),
        ((("arial.ttf", "Times New Roman.ttf"),), ("Comic Sans MS", "Times New Roman")),
        ((("arial.ttf", "a.ttf"), ("times.ttf", "b.ttf")), ("Comic Sans MS",)),
    ],
)
def test_font_embedding_warnings_check_families_inside_the_font_files_not_their_names(
    tmp_path: Path,
    files: tuple[tuple[str, str], ...],
    missing: tuple[str, ...],
) -> None:
    fonts: list[Path] = []
    for system, name in files:
        fonts.append(Path(shutil.copyfile(_SYSTEM_FONTS / system, tmp_path / name)))

    warnings: tuple[str, ...] = font_embedding_warnings((_subtitle(tmp_path, _FAMILY_ASS),), fonts)

    assert warnings == tuple(f"font not embedded: {name}" for name in missing)


@_needs_fonts
def test_used_font_files_keep_only_files_whose_family_the_subtitles_name(tmp_path: Path) -> None:
    arial: Path = Path(shutil.copyfile(_SYSTEM_FONTS / "arial.ttf", tmp_path / "Officina - Bold.ttf"))
    times: Path = Path(shutil.copyfile(_SYSTEM_FONTS / "times.ttf", tmp_path / "Times.ttf"))
    plain: Path = tmp_path / "plain.srt"
    plain.write_text("1\n00:00:01,000 --> 00:00:02,000\nArial\n", encoding="utf-8")

    assert used_font_files((arial, times), (_subtitle(tmp_path, _FAMILY_ASS),)) == (arial, times)
    assert used_font_files((arial, times), (_subtitle(tmp_path, _ASS),)) == ()
    assert used_font_files((arial, times), (plain,)) == ()


def test_font_attachments_skip_content_the_container_has_and_rename_a_taken_name(tmp_path: Path) -> None:
    present: tuple[Path, ...] = (
        _file(tmp_path / "source" / "Officina - Bold.ttf", b"source bold"),
        _file(tmp_path / "source" / "Gandhi.otf", b"gandhi"),
    )
    same: Path = _file(tmp_path / "owner" / "Officina Copy.ttf", b"gandhi")
    renamed: Path = _file(tmp_path / "owner" / "officina - bold.TTF", b"owner bold")
    kept: Path = _file(tmp_path / "owner" / "Officina - Bold Italic.ttf", b"owner italic")
    repeated: Path = _file(tmp_path / "other" / "Repeat.ttf", b"owner italic")

    chosen = font_attachments((same, renamed, kept, repeated), present)

    assert chosen == ((renamed, "officina - bold (2).TTF"), (kept, "Officina - Bold Italic.ttf"))


def test_font_attachments_keep_every_new_file_under_its_own_name(tmp_path: Path) -> None:
    bold: Path = _file(tmp_path / "Officina - Bold.ttf", b"bold")
    italic: Path = _file(tmp_path / "Officina - Bold Italic.ttf", b"italic")

    assert font_attachments((bold, italic), ()) == ((bold, bold.name), (italic, italic.name))
