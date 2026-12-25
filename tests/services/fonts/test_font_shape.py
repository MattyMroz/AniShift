from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

import pytest
from font_test_helpers import build_font

from anishift.services.fonts import LetterShape, letter_shape
from anishift.services.fonts.index import read_faces

if TYPE_CHECKING:
    from pathlib import Path

    from font_test_helpers import Contour

pytestmark = pytest.mark.integration

_CAP: Final[int] = 700


def _box(left: int, bottom: int, right: int, top: int) -> Contour:
    return ((left, bottom), (left, top), (right, top), (right, bottom))


def _stems(*, lean: int = 0, waist: int = 0, width: int = 100) -> tuple[Contour, ...]:
    middle: int = _CAP // 2
    left: Contour = (
        (0, 0),
        (lean // 2 + waist, middle),
        (lean, _CAP),
        (lean + width, _CAP),
        (lean // 2 + waist + width, middle),
        (width, 0),
    )
    return left, tuple((x + 300, y) for x, y in left), _box(lean // 2 + 50, 330, lean // 2 + 350, 370)


def _ring(thin: int) -> tuple[Contour, ...]:
    return _box(0, 0, 400, 500), tuple(reversed(_box(100, thin, 300, 500 - thin)))


_PLAIN: Final[tuple[Contour, ...]] = _stems()
_FEET: Final[tuple[Contour, ...]] = (_box(-60, 0, 160, 40), _box(-60, _CAP - 40, 160, _CAP))


def _shape(path: Path, stems: tuple[Contour, ...], ring: tuple[Contour, ...]) -> LetterShape:
    font: Any = build_font("Drawn", chars="Ho", outlines={"H": stems, "o": ring})
    font.save(path)
    shape: LetterShape | None = letter_shape(read_faces(path)[0])
    assert shape is not None
    return shape


def test_letter_shape_tells_serifs_from_plain_ends(tmp_path: Path) -> None:
    assert _shape(tmp_path / "plain.ttf", _PLAIN, _ring(100)).serif == pytest.approx(0, abs=0.05)
    assert _shape(tmp_path / "serif.ttf", (*_PLAIN, *_FEET), _ring(100)).serif == pytest.approx(1.2, abs=0.1)


def test_letter_shape_tells_thin_arches_from_even_ones(tmp_path: Path) -> None:
    assert _shape(tmp_path / "even.ttf", _PLAIN, _ring(100)).contrast == pytest.approx(1, abs=0.05)
    assert _shape(tmp_path / "thin.ttf", _PLAIN, _ring(25)).contrast == pytest.approx(4, abs=0.2)


@pytest.mark.parametrize("width", [10, 20, 40, 100])
@pytest.mark.parametrize("lean", [0, 113, 120, 147, 150])
def test_letter_shape_finds_no_bend_in_a_straight_stem_however_thin_and_slanted(
    tmp_path: Path, width: int, lean: int
) -> None:
    stems: tuple[Contour, ...] = _stems(lean=lean, width=width)

    assert _shape(tmp_path / "straight.ttf", stems, _ring(100)).bend == 0


def test_letter_shape_finds_the_bend_of_a_hand_drawn_stem(tmp_path: Path) -> None:
    assert _shape(tmp_path / "bent.ttf", _stems(waist=20), _ring(100)).bend > 0.02


@pytest.mark.parametrize("options", [{"chars": "H"}, {"chars": "Ho", "outlines": {"o": ()}}])
def test_letter_shape_of_a_face_without_the_letters_is_unknown(tmp_path: Path, options: dict[str, Any]) -> None:
    path: Path = tmp_path / "short.ttf"
    build_font("Short", **options).save(path)

    assert letter_shape(read_faces(path)[0]) is None


def test_letter_shape_of_a_font_file_that_cannot_be_drawn_is_unknown(tmp_path: Path) -> None:
    path: Path = tmp_path / "torn.ttf"
    build_font("Torn", chars="Ho").save(path)
    face = read_faces(path)[0]
    path.write_bytes(path.read_bytes()[:200])

    assert letter_shape(face) is None
