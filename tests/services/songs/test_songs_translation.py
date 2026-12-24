from __future__ import annotations

import pytest

from anishift.services.llm.errors import LlmRateLimitError
from anishift.services.llm.types import LlmRequest, LlmResponse, LlmRole, LlmUsage, TextPart
from anishift.services.songs.errors import SongTranslationError
from anishift.services.songs.prompts import LINE_CHARS, SongPrompts, load_prompts
from anishift.services.songs.translation import SongModels, TranslatedSong, translate_song
from anishift.services.songs.types import CatalogSong, Mood, SongLine

pytestmark = pytest.mark.unit

_SONG: CatalogSong = CatalogSong("id", "OP1", "Kawa", "Nikt", "a.ass", "a.mp4", 1)
_LINES: tuple[SongLine, ...] = (SongLine(0, 1000, "kawa mo"), SongLine(1000, 2000, "yama mo"))
_SENSE: str = "# Sens\nŚpiewa: nikt, do nikogo\nObraz: rzeka\nNastrój: {mood}\n[1] rzeka też\n[2] góra też\n\n"
_SONG_PART: str = "# Piosenka\n[1] rwie rzeka\n[2] i góra"
_ANSWER: str = _SENSE.format(mood="tęskny") + _SONG_PART


class _Model:
    def __init__(self, *answers: str, finish: str = "stop") -> None:
        self._answers: list[str] = list(answers)
        self._finish: str = finish
        self.requests: list[LlmRequest] = []

    def complete(self, request: LlmRequest) -> LlmResponse:
        self.requests.append(request)
        return LlmResponse(self._answers.pop(0), "fake", "fake", self._finish, 0.0, LlmUsage())


class _BusyModel(_Model):
    def complete(self, request: LlmRequest) -> LlmResponse:
        self.requests.append(request)
        message: str = "busy"
        raise LlmRateLimitError(message)


def _translate(writer: _Model, editor: _Model) -> TranslatedSong:
    return translate_song(SongModels(writer, editor), _SONG, _LINES, about="Bajka o rzece.")


def _text(request: LlmRequest, position: int) -> str:
    return "\n".join(part.text for part in request.messages[position].parts if isinstance(part, TextPart))


def test_translate_song_writes_once_and_returns_the_edited_records() -> None:
    writer: _Model = _Model(_ANSWER)
    editor: _Model = _Model("[1] rwie rzeka\n[2] i pędzi góra")

    assert _translate(writer, editor) == TranslatedSong(("rwie rzeka", "i pędzi góra"), Mood.LONGING)

    (first,) = writer.requests
    prompts: SongPrompts = load_prompts()
    assert _text(first, 0) == prompts.system
    assert prompts.rules in _text(first, 1)
    assert "[1] kawa mo\n[2] yama mo" in _text(first, 1)
    assert "Bajka o rzece." in _text(first, 1)
    (second,) = editor.requests
    assert second.messages[:2] == first.messages
    assert [message.role for message in second.messages[2:]] == [LlmRole.ASSISTANT, LlmRole.USER]
    assert (_text(second, 2), _text(second, 3)) == (_ANSWER, prompts.edit)


@pytest.mark.parametrize(
    "broken",
    [
        "[1] rwie rzeka",
        "[1] rwie rzeka\n[2] i góra\n[3] i las",
        "[1] rwie rzeka\n[3] i góra",
        "[1] rwie rzeka\n[2]",
    ],
)
def test_translate_song_with_wrong_numbers_asks_for_one_correction(broken: str) -> None:
    writer: _Model = _Model(_SENSE.format(mood="tęskny") + "# Piosenka\n" + broken, _ANSWER)

    song: TranslatedSong = _translate(writer, _Model("[1] rwie rzeka\n[2] i góra"))

    assert song.texts == ("rwie rzeka", "i góra")
    assert [message.role for message in writer.requests[1].messages[2:]] == [LlmRole.ASSISTANT, LlmRole.USER]


def test_translate_song_without_the_song_part_does_not_take_the_literal_meaning() -> None:
    writer: _Model = _Model("[1] rzeka też\n[2] góra też", _ANSWER)

    assert _translate(writer, _Model("[1] rwie rzeka\n[2] i góra")).texts == ("rwie rzeka", "i góra")
    assert len(writer.requests) == 2


def test_translate_song_with_wrong_numbers_twice_stops_without_the_editor() -> None:
    broken: str = "# Piosenka\n[1] rwie rzeka"
    writer: _Model = _Model(broken, broken, _ANSWER)
    editor: _Model = _Model()

    with pytest.raises(SongTranslationError):
        _translate(writer, editor)
    assert (len(writer.requests), len(editor.requests)) == (2, 0)


@pytest.mark.parametrize("broken", ["", "[1] rwie rzeka", "[1] rwie rzeka\n[2] i góra\n[2] i las", "Bez zmian."])
def test_translate_song_with_a_broken_edit_keeps_the_first_version(broken: str) -> None:
    editor: _Model = _Model(broken)

    assert _translate(_Model(_ANSWER), editor).texts == ("rwie rzeka", "i góra")
    assert len(editor.requests) == 1


def test_translate_song_cut_at_the_output_limit_twice_stops() -> None:
    writer: _Model = _Model(_ANSWER, _ANSWER, finish="MAX_TOKENS")

    with pytest.raises(SongTranslationError):
        _translate(writer, _Model())
    assert "urwała się" in _text(writer.requests[1], 3)


@pytest.mark.parametrize("editor", [_Model("[1] rwie rzeka\n[2] i pę", finish="length"), _BusyModel()])
def test_translate_song_with_a_cut_or_failed_edit_keeps_the_first_version(editor: _Model) -> None:
    assert _translate(_Model(_ANSWER), editor).texts == ("rwie rzeka", "i góra")
    assert len(editor.requests) == 1


def test_translate_song_with_windows_line_ends_is_read_at_once() -> None:
    writer: _Model = _Model(_ANSWER.replace("\n", "\r\n"))

    assert _translate(writer, _Model("[1] rwie rzeka\r\n[2] i góra")).texts == ("rwie rzeka", "i góra")


@pytest.mark.parametrize(
    ("written", "mood"),
    [
        ("mroczny", Mood.DARK),
        ("**Bojowy**", Mood.FIERCE),
        ("zadziorny.", Mood.CHEEKY),
        ("senny", None),
        ("", None),
    ],
)
def test_translate_song_reads_one_of_the_known_moods(written: str, mood: Mood | None) -> None:
    answer: str = _SENSE.format(mood=written) + _SONG_PART

    assert _translate(_Model(answer), _Model("[1] rwie rzeka\n[2] i góra")).mood is mood


def test_prompts_name_every_mood_and_the_line_limit() -> None:
    prompts: SongPrompts = load_prompts()

    (listed,) = [line for line in prompts.rules.splitlines() if line.startswith("Nastrój:")]
    assert {mood.value for mood in Mood} == {
        word.strip(" ,>") for word in listed.split(":")[-1].split() if word != "albo"
    }
    assert f"Najwyżej {LINE_CHARS} znaków" in prompts.rules
    assert f"ponad {LINE_CHARS} znaków" in prompts.edit
    assert "brak numeru" in prompts.correct("brak numeru")
    assert not any("{" in text for text in (prompts.system, prompts.rules, prompts.edit, prompts.correct("")))
