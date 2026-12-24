from __future__ import annotations

import pytest

from anishift.services.llm.types import LlmRequest, LlmResponse, LlmRole, LlmUsage, TextPart
from anishift.services.songs.errors import SongTranslationError
from anishift.services.songs.translation import translate_lines
from anishift.services.songs.types import CatalogSong, SongLine

pytestmark = pytest.mark.unit

_SONG: CatalogSong = CatalogSong("id", "OP1", "Kawa", "Nikt", "a.ass", "a.mp4", 1)
_LINES: tuple[SongLine, ...] = (SongLine(0, 1000, "kawa mo"), SongLine(1000, 2000, "yama mo"))


class _Model:
    def __init__(self, *answers: str) -> None:
        self._answers: list[str] = list(answers)
        self.requests: list[LlmRequest] = []

    def complete(self, request: LlmRequest) -> LlmResponse:
        self.requests.append(request)
        return LlmResponse(self._answers.pop(0), "fake", "fake", "stop", 0.0, LlmUsage())


def _text(request: LlmRequest, position: int) -> str:
    return "\n".join(part.text for part in request.messages[position].parts if isinstance(part, TextPart))


def test_translate_lines_sends_the_song_once_and_keeps_the_numbers() -> None:
    model: _Model = _Model("[1] i rzeka\n[2] i góra")

    assert translate_lines(model, _SONG, _LINES, about="Bajka o rzece.") == ("i rzeka", "i góra")
    (request,) = model.requests
    assert "[1] kawa mo\n[2] yama mo" in _text(request, 1)
    assert "Bajka o rzece." in _text(request, 1)


@pytest.mark.parametrize(
    "broken",
    ["[1] i rzeka", "[1] i rzeka\n[2] i góra\n[3] i las", "[1] i rzeka\n[3] i góra", "[1] i rzeka\n[2]"],
)
def test_translate_lines_with_wrong_numbers_asks_for_one_correction(broken: str) -> None:
    model: _Model = _Model(broken, "[1] i rzeka\n[2] i góra")

    assert translate_lines(model, _SONG, _LINES, about="Bajka.") == ("i rzeka", "i góra")
    assert [message.role for message in model.requests[1].messages[2:]] == [LlmRole.ASSISTANT, LlmRole.USER]


def test_translate_lines_with_wrong_numbers_twice_stops() -> None:
    model: _Model = _Model("[1] i rzeka", "[2] i góra", "[1] i rzeka\n[2] i góra")

    with pytest.raises(SongTranslationError):
        translate_lines(model, _SONG, _LINES, about="Bajka.")
    assert len(model.requests) == 2
