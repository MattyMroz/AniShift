from __future__ import annotations

import random

import pytest

from anishift.services.songs.placement import find_place, heard_again, shown_lines
from anishift.services.songs.types import Place, Song, SongColors, SongLine, Syllable

pytestmark = pytest.mark.unit

_STEP_MS: float = 1000 * 1365 / 11025
_COLORS: SongColors = SongColors("#0A84D2", "#5C0A0A")


def _fingerprint(items: int, seed: int) -> bytes:
    return random.Random(seed).randbytes(4 * items)  # noqa: S311


def _song(*lines: SongLine) -> Song:
    return Song("id", "OP1", "Tytuł", _COLORS, lines, b"")


def _noisy(audio: bytes, seed: int) -> bytes:
    noise: random.Random = random.Random(seed)  # noqa: S311
    return bytes(byte ^ (1 << noise.randrange(8)) if noise.random() < 0.8 else byte for byte in audio)


def test_find_place_finds_a_noisy_song_anywhere_in_the_episode() -> None:
    song: bytes = _fingerprint(700, 1)
    episode: bytes = _fingerprint(900, 2) + _noisy(song, 3) + _fingerprint(500, 4)

    place: Place | None = find_place(song, episode)

    assert place is not None
    assert place.offset_ms == round(900 * _STEP_MS)
    ((start, end),) = place.spans
    assert start == 0
    assert end > 700 * _STEP_MS


def test_find_place_of_another_song_is_none() -> None:
    assert find_place(_fingerprint(700, 1), _fingerprint(3000, 2)) is None


def test_find_place_with_too_few_matching_pieces_is_none() -> None:
    song: bytes = _fingerprint(700, 1)
    heard: int = 4 * (97 + 2 * 48)

    assert find_place(song, _fingerprint(900, 2) + song[:heard] + _fingerprint(900, 3)) is None


def test_find_place_shorter_than_one_piece_is_none() -> None:
    assert find_place(_fingerprint(40, 1), _fingerprint(900, 2)) is None
    assert find_place(_fingerprint(700, 1), b"") is None


def test_a_cut_song_shows_only_the_lines_of_its_matched_part() -> None:
    song: bytes = _fingerprint(700, 1)
    kept_items: int = 400
    episode: bytes = _fingerprint(900, 2) + song[: 4 * kept_items] + _fingerprint(900, 3)
    lines: tuple[SongLine, ...] = (
        SongLine(5000, 8000, "a", "Pierwsza"),
        SongLine(44000, 47000, "b", "Druga"),
        SongLine(53000, 56000, "c", "Ucięta"),
        SongLine(70000, 73000, "d", "Też ucięta"),
    )

    place: Place | None = find_place(song, episode)

    assert place is not None
    assert [line.text for line in shown_lines(_song(*lines), place)] == ["Pierwsza", "Druga"]


def test_shown_lines_shift_pad_and_show_one_line_at_a_time() -> None:
    place: Place = Place(10_000, ((0, 90_000),), 0.1)
    song: Song = _song(
        SongLine(1000, 3000, "a", "Pierwsza"),
        SongLine(3100, 9000, "b", "Druga"),
        SongLine(8500, 11000, "c", "Trzecia"),
        SongLine(12000, 13000, "d", "  "),
    )

    assert [(line.start_ms, line.end_ms, line.text) for line in shown_lines(song, place)] == [
        (10_850, 12_950, "Pierwsza"),
        (12_950, 18_350, "Druga"),
        (18_350, 21_250, "Trzecia"),
    ]


@pytest.mark.parametrize(
    ("first", "second", "kept"),
    [
        ((1000, 5000), (1000, 4000), "Pierwsza"),
        ((1000, 5000), (1300, 9000), "Druga"),
        ((1000, 9000), (4000, 6000), "Pierwsza"),
        ((1000, 3000), (1000, 3000), "Pierwsza"),
    ],
)
def test_shown_lines_of_two_voices_keep_the_longer_one_whole(
    first: tuple[int, int], second: tuple[int, int], kept: str
) -> None:
    place: Place = Place(10_000, ((0, 90_000),), 0.1)
    start, end = first if kept == "Pierwsza" else second

    shown = shown_lines(_song(SongLine(*first, "a", "Pierwsza"), SongLine(*second, "b", "Druga")), place)

    assert [(line.start_ms, line.end_ms, line.text) for line in shown] == [
        (10_000 + start - 150, 10_000 + end + 250, kept)
    ]


def test_shown_lines_under_a_long_held_note_keep_the_verse() -> None:
    place: Place = Place(10_000, ((0, 90_000),), 0.1)
    held: SongLine = SongLine(1000, 31_000, "o", "Nuta")
    verse: list[SongLine] = [SongLine(at, at + 4000, "a", f"Wers {at}") for at in range(2000, 27_000, 6000)]

    shown = shown_lines(_song(held, *verse), place)

    assert [line.text for line in shown] == [line.polish for line in verse]


def test_heard_again_tells_a_second_play_from_a_single_one() -> None:
    song: bytes = _fingerprint(700, 1)
    once: bytes = _fingerprint(900, 2) + song + _fingerprint(900, 3)
    twice: bytes = once + song + _fingerprint(200, 4)

    for episode, again in ((once, False), (twice, True)):
        place: Place | None = find_place(song, episode)
        assert place is not None
        assert heard_again(song, episode, place) is again


def test_find_place_of_a_song_played_twice_covers_one_whole_play() -> None:
    song: bytes = _fingerprint(700, 1)
    episode: bytes = _fingerprint(300, 2) + _noisy(song, 3) + _fingerprint(900, 4) + _noisy(song, 5)

    place: Place | None = find_place(song, episode)

    assert place is not None
    assert place.offset_ms in {round(300 * _STEP_MS), round(1900 * _STEP_MS)}
    ((start, end),) = place.spans
    assert (start, end > 700 * _STEP_MS) == (0, True)


def test_shown_lines_move_the_syllables_and_keep_tags_out_of_the_translation() -> None:
    place: Place = Place(10_000, ((0, 90_000),), 0.1)
    sung: SongLine = SongLine(1000, 3000, "kawa", "Rzeka {\\b1}\n płynie", (Syllable(1000, 400, "ka"),))

    (line,) = shown_lines(_song(sung), place)

    assert line.text == "Rzeka (/b1) płynie"
    assert line.syllables == (Syllable(11_000, 400, "ka"),)


def test_shown_lines_of_a_song_cut_at_the_start_of_the_episode_begin_at_zero() -> None:
    place: Place = Place(-1000, ((0, 90_000),), 0.1)

    (line,) = shown_lines(_song(SongLine(1050, 3000, "a", "Pierwsza")), place)

    assert (line.start_ms, line.end_ms) == (0, 2250)
