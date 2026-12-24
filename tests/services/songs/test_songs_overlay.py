from __future__ import annotations

from pathlib import Path

import pytest
from pysubs2 import SSAEvent, SSAFile, SSAStyle

from anishift.services.songs import overlay
from anishift.services.songs.errors import SongFileError, SongLookError
from anishift.services.songs.look import Frame
from anishift.services.songs.overlay import with_songs, without_songs, write_songs
from anishift.services.songs.types import ShownLine, SongColors
from anishift.services.subtitles import SONG_STYLE, sign_candidates, split_subtitles

pytestmark = pytest.mark.unit

_COLORS: SongColors = SongColors("#0A84D2", "#5C0A0B")
_EPISODE: str = (
    "[Script Info]\nScriptType: v4.00+\nPlayResX: 640\nPlayResY: 360\nScaledBorderAndShadow: yes\n\n[V4+ Styles]\n"
    "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
    "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, "
    "MarginV, Encoding\n"
    "Style: Default,Arial,24,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,1,2,10,10,20,1\n"
    "Style: Top,Arial,24,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,1,8,10,10,20,1\n"
    "Style: ED,Arial,24,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,1,2,10,10,20,1\n\n"
    "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    "Dialogue: 0,0:00:01.00,0:00:03.00,Default,,0,0,0,,Zażółć gęślą jaźń, proszę.\n"
    "Dialogue: 0,0:00:10.00,0:00:12.00,Top,,0,0,0,,Kto tam idzie?\n"
    r"Dialogue: 0,0:00:20.00,0:00:22.00,Default,,0,0,0,,{\an7\pos(5,5)}Sklep" + "\n"
    "Dialogue: 0,0:00:30.00,0:00:32.00,ED,,0,0,0,,Własny tekst piosenki\n"
)


def _line(start_s: float, text: str = "Niesie mnie wiatr") -> ShownLine:
    return ShownLine(round(1000 * start_s), round(1000 * start_s) + 1500, text, _COLORS)


def _songs(content: str) -> list[tuple[int, int, str, str]]:
    return [
        (event.start, event.layer, event.plaintext.strip(), event.text)
        for event in SSAFile.from_string(content).events
        if event.style == SONG_STYLE
    ]


@pytest.mark.parametrize(("header", "blur"), [("", r"\blur9\1a"), ("LayoutResY: 360\n", r"\blur3\1a")])
def test_with_songs_counts_the_blur_in_the_layout_or_picture_height(header: str, blur: str) -> None:
    episode: str = _EPISODE.replace("PlayResY: 360\n", f"PlayResY: 360\n{header}")

    changed, _ = with_songs(episode, [_line(5)], None)

    assert rf"\bord3{blur}" in changed


@pytest.mark.parametrize("ending", ["\n", "\r\n"])
def test_with_songs_adds_lines_without_changing_any_other_byte(ending: str) -> None:
    episode: str = _EPISODE.replace("\n", ending)

    changed, shown = with_songs(episode, [_line(1), _line(5)], None)

    assert shown == 2
    assert changed != episode
    assert changed.count("\n") - episode.count("\n") == 5
    assert changed.replace("\r\n", "").count("\r") == 0
    assert changed.count("\r\n") == (changed.count("\n") if ending == "\r\n" else 0)
    assert without_songs(changed) == episode


def test_with_songs_draws_a_coloured_glow_under_white_letters_at_the_top() -> None:
    changed, _ = with_songs(_EPISODE, [_line(5, "Zażółć gęślą jaźń")], None)

    glow, letters = _songs(changed)
    assert (glow[0], glow[1], letters[1]) == (5000, 0, 1)
    assert glow[2] == letters[2] == "Zażółć gęślą jaźń"
    assert r"\an8\pos(320,15.33)" in glow[3]
    assert r"\an8\pos(320,15.33)" in letters[3]
    assert r"\3c&HD2840A&" in glow[3]
    assert r"\3c&H0B0A5C&" in letters[3]


def test_with_songs_skips_a_line_over_another_top_line_or_during_the_own_song_of_the_file() -> None:
    lines: list[ShownLine] = [_line(1), _line(8.6), _line(9), _line(11), _line(20), _line(31), _line(40)]

    changed, shown = with_songs(_EPISODE, lines, None)

    assert shown == 4
    assert sorted({start for start, *_ in _songs(changed)}) == [1000, 8600, 20000, 40000]


def test_a_second_pass_changes_nothing_and_an_edited_translation_replaces_the_line() -> None:
    once, _ = with_songs(_EPISODE, [_line(5)], None)

    assert with_songs(once, [_line(5)], None) == (once, 1)
    edited, _ = with_songs(once, [_line(5, "Niesie mnie burza")], None)
    assert {text for _, _, text, _ in _songs(edited)} == {"Niesie mnie burza"}


def test_an_effect_of_many_events_layers_styles_and_drawings_comes_out_whole(monkeypatch: pytest.MonkeyPatch) -> None:
    sparks: str = f"{SONG_STYLE} Sparks"

    def fireworks(line: ShownLine, palette: SongColors, frame: Frame) -> list[SSAEvent]:
        assert (palette, frame) == (_COLORS, Frame(640, 360))
        return [
            SSAEvent(line.start_ms + 10 * step, line.end_ms, text, layer=step % 7, style=style)
            for step in range(150)
            for style, text in ((SONG_STYLE, line.text), (sparks, r"{\p1\pos(9,9)}m 0 0 l 4 0 4 4{\p0}"))
        ]

    monkeypatch.setattr(overlay, "render", fireworks)
    monkeypatch.setattr(overlay, "song_styles", lambda _: {SONG_STYLE: SSAStyle(), sparks: SSAStyle(fontsize=9)})
    lines: list[ShownLine] = [_line(1), _line(5)]

    changed, shown = with_songs(_EPISODE, lines, None)
    plain = split_subtitles(SSAFile.from_string(_EPISODE), kind="ass")
    split = split_subtitles(SSAFile.from_string(changed), kind="ass")

    assert shown == 2
    assert len(SSAFile.from_string(changed).events) == 4 + 600
    assert {SONG_STYLE, sparks} <= set(SSAFile.from_string(changed).styles)
    assert with_songs(changed, lines, None) == (changed, 2)
    assert without_songs(changed) == _EPISODE
    assert (split.spoken, split.decisions, split.stats) == (plain.spoken, plain.decisions, plain.stats)
    assert split.subs.to_string("ass") == plain.subs.to_string("ass")


def test_an_effect_without_events_shows_and_counts_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    def only_late_lines(line: ShownLine, palette: SongColors, frame: Frame) -> list[SSAEvent]:
        assert (palette, frame) == (_COLORS, Frame(640, 360))
        return [SSAEvent(line.start_ms, line.end_ms, line.text, style=SONG_STYLE)] if line.start_ms > 4000 else []

    monkeypatch.setattr(overlay, "render", only_late_lines)

    assert with_songs(_EPISODE, [_line(1)], None) == (_EPISODE, 0)
    changed, shown = with_songs(_EPISODE, [_line(1), _line(5)], None)
    assert shown == 1
    assert [start for start, *_ in _songs(changed)] == [5000]


@pytest.mark.parametrize("wrong", ["event", "style"])
def test_an_effect_outside_the_song_styles_is_refused_and_the_file_stays(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, wrong: str
) -> None:
    path: Path = tmp_path / "episode.pl.ass"
    path.write_bytes(_EPISODE.encode())
    if wrong == "event":
        monkeypatch.setattr(overlay, "render", lambda *_: [SSAEvent(5000, 6000, "Niesie mnie wiatr", style="Default")])
    else:
        monkeypatch.setattr(overlay, "song_styles", lambda _: {SONG_STYLE: SSAStyle(), "Sparks": SSAStyle()})

    with pytest.raises(SongLookError):
        write_songs(path, [_line(5)], None)
    assert path.read_bytes() == _EPISODE.encode()
    assert list(tmp_path.iterdir()) == [path]


def test_song_lines_never_reach_the_narrator_or_change_the_dialogue_and_signs() -> None:
    changed, _ = with_songs(_EPISODE, [_line(1), _line(5), _line(24)], None)
    plain = split_subtitles(SSAFile.from_string(_EPISODE), kind="ass")

    split = split_subtitles(SSAFile.from_string(changed), kind="ass")

    assert len(plain.spoken) == 3
    assert (split.spoken, split.decisions) == (plain.spoken, plain.decisions)
    assert sign_candidates(split) == sign_candidates(plain)


def test_write_songs_writes_once_and_without_lines_restores_the_file(tmp_path: Path) -> None:
    path: Path = tmp_path / "episode.pl.ass"
    path.write_bytes(_EPISODE.encode())

    assert write_songs(path, [_line(5)], None) == 1
    first: int = path.stat().st_mtime_ns
    assert write_songs(path, [_line(5)], None) == 1
    assert path.stat().st_mtime_ns == first
    assert write_songs(path, [], None) == 0
    assert path.read_bytes() == _EPISODE.encode()


def test_write_songs_to_an_open_file_keeps_it_and_leaves_no_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path: Path = tmp_path / "episode.pl.ass"
    path.write_bytes(_EPISODE.encode())

    def locked(source: Path, destination: Path) -> Path:
        raise PermissionError(source, destination)

    monkeypatch.setattr(overlay, "safe_replace", locked)

    with pytest.raises(SongFileError):
        write_songs(path, [_line(5)], None)
    assert path.read_bytes() == _EPISODE.encode()
    assert list(tmp_path.iterdir()) == [path]


def test_with_songs_refuses_a_file_with_another_field_order() -> None:
    with pytest.raises(SongFileError):
        with_songs(_EPISODE.replace("Format: Layer, Start, End", "Format: Layer, End, Start"), [_line(5)], None)
