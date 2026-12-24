from __future__ import annotations

import pytest

from anishift.services.songs.colors import song_colors

pytestmark = pytest.mark.unit

_BLUE: bytes = bytes((20, 60, 240))
_RED: bytes = bytes((230, 20, 20))
_GREY: bytes = bytes((130, 128, 131))


def _channels(color: str) -> tuple[int, int, int]:
    return int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)


def test_song_colors_take_the_strongest_hue_for_the_glow_and_the_next_one_for_the_outline() -> None:
    colors = song_colors(_GREY * 500 + _BLUE * 60 + _RED * 40)

    red, green, blue = _channels(colors.glow)
    assert blue > 200 > max(red, green)
    red, green, blue = _channels(colors.outline)
    assert red > 80 > max(green, blue)


def test_song_colors_of_one_hue_use_it_twice_and_greys_stay_grey() -> None:
    red, green, blue = _channels(song_colors(_BLUE * 50).outline)
    assert blue > max(red, green)

    for color in (song_colors(_GREY * 50).glow, song_colors(b"").outline):
        assert len(set(_channels(color))) == 1
