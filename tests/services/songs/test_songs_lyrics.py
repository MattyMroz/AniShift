from __future__ import annotations

import pytest

from anishift.services.songs.errors import SongSourceError
from anishift.services.songs.lyrics import sung_lines
from anishift.services.songs.types import Syllable

pytestmark = pytest.mark.unit

_HEADER: str = (
    "[Script Info]\nScriptType: v4.00+\n\n[V4+ Styles]\nFormat: Name, Fontname, Fontsize\nStyle: Main,Arial,24\n\n"
    "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
)


def _row(  # noqa: PLR0913
    kind: str, start: float, end: float, text: str, *, style: str = "Main", effect: str = "karaoke"
) -> str:
    return f"{kind}: 0,0:00:{start:05.2f},0:00:{end:05.2f},{style},,0,0,0,{effect},{text}\n"


def _texts(*rows: str) -> list[str]:
    return [line.source for line in sung_lines(_HEADER + "".join(rows))]


def test_sung_lines_take_the_karaoke_time_instead_of_the_early_generated_line() -> None:
    comment: str = _row("Comment", 5, 8, r"{\k50}{\k20}ka{\k30}wa mo")
    generated: str = _row("Dialogue", 4.1, 8.2, r"{\k90\fad(300,200)}{\k20}ka{\k30}wa mo", effect="fx")
    template: str = _row("Comment", 0, 0, "!retime()!", effect="template pre-line")

    (line,) = sung_lines(_HEADER + template + comment + generated)

    assert (line.start_ms, line.end_ms, line.source) == (5500, 8000, "kawa mo")
    assert line.syllables == (Syllable(5500, 200, "ka"), Syllable(5700, 300, "wa mo"))


def test_sung_lines_keep_the_time_of_every_syllable_across_pauses_and_other_tags() -> None:
    (line,) = sung_lines(_HEADER + _row("Comment", 1, 4, r"{\k20}ka{\kf30}{\K40\2cFF}wa{\r} mo {\ko50}ya"))

    assert line.syllables == (Syllable(1000, 200, "ka"), Syllable(1500, 400, "wa mo "), Syllable(1900, 500, "ya"))


def test_sung_lines_without_karaoke_comments_read_the_shown_lines() -> None:
    (line,) = sung_lines(_HEADER + _row("Dialogue", 1, 3, "kawa mo", effect=""))

    assert line.syllables == (Syllable(1000, 2000, "kawa mo"),)


@pytest.mark.parametrize(
    "legend",
    [
        _row("Comment", 0, 10, r"{\k1000} ONE {\2cFFFFFF}| {\rTwo}TWO"),
        _row("Comment", 0, 10, "Colours of the voices", style="Legend"),
    ],
)
def test_sung_lines_drop_the_legend_and_empty_lines(legend: str) -> None:
    assert _texts(legend, _row("Comment", 1, 3, "kawa mo"), _row("Comment", 4, 5, r"{\k100}")) == ["kawa mo"]


def test_sung_lines_drop_repeated_backing_vocals_and_echoes_but_keep_the_refrain() -> None:
    rows: list[str] = [
        _row("Comment", 1, 3, "la li la"),
        _row("Comment", 4, 7, "kawa mo yama mo"),
        _row("Comment", 5, 6.5, "la li la"),
        _row("Comment", 6, 7, "yama mo"),
        _row("Comment", 8, 10, "fune ni noru"),
        _row("Comment", 11, 12, "la li la"),
        _row("Comment", 13, 15, "fune ni noru"),
        _row("Comment", 16, 20, "nagai michi"),
        _row("Comment", 18, 19, "massugu"),
    ]

    assert _texts(*rows) == [
        "la li la",
        "kawa mo yama mo",
        "fune ni noru",
        "la li la",
        "fune ni noru",
        "nagai michi",
        "massugu",
    ]


def test_sung_lines_keep_a_refrain_sung_alone_after_it_was_a_backing_vocal() -> None:
    rows: list[str] = [
        _row("Comment", 1, 6, "kawa mo yama mo"),
        _row("Comment", 1, 4, "fune ni noru"),
        _row("Comment", 20, 23, "fune ni noru"),
        _row("Comment", 30, 35, "nagai michi"),
        _row("Comment", 31, 34, "fune ni noru"),
        _row("Comment", 40, 43, "fune ni noru"),
    ]

    lines: list[tuple[int, str]] = [(line.start_ms, line.source) for line in sung_lines(_HEADER + "".join(rows))]

    assert [start for start, source in lines if source == "fune ni noru"] == [1000, 20_000, 40_000]


def test_sung_lines_of_an_unreadable_file_is_a_source_error() -> None:
    with pytest.raises(SongSourceError):
        sung_lines("not a subtitle file")
