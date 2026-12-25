from __future__ import annotations

import pytest

from anishift.text.ordinals import numbers_as_figures, numbers_as_words

_ORDINALS: list[tuple[str, str]] = [
    ("Odcinek 1", "Odcinek pierwszy"),
    ("Odcinek 12", "Odcinek dwunasty"),
    ("Odcinek 17", "Odcinek siedemnasty"),
    ("Odcinek 20", "Odcinek dwudziesty"),
    ("Odcinek 21", "Odcinek dwudziesty pierwszy"),
    ("Rozdział 100", "Rozdział setny"),
    ("Odcinek 112", "Odcinek sto dwunasty"),
    ("Odcinek 300", "Odcinek trzechsetny"),
    ("Odcinek 1000", "Odcinek tysięczny"),
    ("Odcinek 1123", "Odcinek tysiąc sto dwudziesty trzeci"),
    ("Odcinek 1999", "Odcinek tysiąc dziewięćset dziewięćdziesiąty dziewiąty"),
    ("Epizod 80", "Epizod osiemdziesiąty"),
    ("Tom 200", "Tom dwusetny"),
    ("Tom 900", "Tom dziewięćsetny"),
    ("Tom 204", "Tom dwieście czwarty"),
    ("Akt 2", "Akt drugi"),
    ("Sezon 4", "Sezon czwarty"),
    ("Test 8", "Test ósmy"),
    ("Księga 40", "Księga czterdziesta"),
    ("Część 2", "Część druga"),
    ("Część 3", "Część trzecia"),
    ("Część 21", "Część dwudziesta pierwsza"),
]


@pytest.mark.parametrize(("figures", "words"), _ORDINALS)
def test_numbers_as_words_declines_the_number_after_a_title_word(figures: str, words: str) -> None:
    assert numbers_as_words(f"{figures}: Druga próba") == f"{words}: Druga próba"


@pytest.mark.parametrize(("figures", "words"), _ORDINALS)
def test_numbers_as_figures_restores_the_number_of_the_source(figures: str, words: str) -> None:
    number = figures.rsplit(" ", 1)[1]

    assert numbers_as_figures(f"{words}: Druga próba", f"Episode {number}: Second Trial") == f"{figures}: Druga próba"


@pytest.mark.parametrize(
    "text",
    [
        "Odcinek 12.5",
        "Odcinek 12:30",
        "Odcinek 1-2",
        "Odcinek 1–2",
        "Odcinek 1 – 2",
        "Odcinek 1—2",
        "Odcinek 1~2",
        "Część 1 / 2",
        "Odcinek 12A",
        "Test 3D",
        "Test 5%",
        "Odcinek 3951",
        "Odcinek 20261225",
        "12 odcinek",
        "Sala 3",
        "Tomek 2",
        "Podtom 2",
        "Odcinek specjalny",
        "Odcinek 0",
    ],
)
def test_numbers_as_words_leaves_other_text(text: str) -> None:
    assert numbers_as_words(text) == text


@pytest.mark.parametrize(
    ("text", "source"),
    [
        ("Odcinek dwunasty", "Episode Twelve"),
        ("Odcinek dwunasty", "Episode 11"),
        ("Dwunasty odcinek", "The 12th episode"),
        ("Pierwszy pocałunek", "1st kiss"),
        ("Podtom pierwszy", "Volume 1"),
        ("Odcinek drugiego dnia", "Episode 2"),
        ("Część pierwsza: 1 raz", "Part One: 1 time"),
        ("Odcinek pierwszy", "Episode <s1>One</s1>"),
        ("Odcinek pierwszy", "Episode 0"),
        ("Odcinek pierwszy", f"Episode {'1' * 5000}"),
    ],
)
def test_numbers_as_figures_leaves_a_number_the_source_does_not_show_after_a_title(text: str, source: str) -> None:
    assert numbers_as_figures(text, source) == text


def test_numbers_as_figures_keeps_capitals_and_line_breaks() -> None:
    assert (
        numbers_as_figures("ODCINEK DWUNASTY:\nPIERWSZY DZIEŃ", "EPISODE 12:\nDAY 1") == "ODCINEK 12:\nPIERWSZY DZIEŃ"
    )


@pytest.mark.parametrize(
    ("text", "source", "expected"),
    [
        ("Odcinek <s1>drugi</s1>", "Episode <s1>2</s1>", "Odcinek <s1>2</s1>"),
        ("Odcinek\ndwudziesty\npierwszy", "Episode\n21", "Odcinek\n21"),
        ("Odcinek dwudziesty Pierwszy dzień z 21", "Episode 20\nDay 1 of 21", "Odcinek 20 Pierwszy dzień z 21"),
        ("Odcinek pierwszy, część druga", "Episode 1, Part 2", "Odcinek 1, część 2"),
        ("Odcinek pierwszy", "Episode 01", "Odcinek 1"),
        ("Dzień dwudziesty, odcinek dwudziesty pierwszy", "Day 20, Episode 21", "Dzień dwudziesty, odcinek 21"),
        ("Sezon dwudziesty, odcinek dwudziesty drugi", "Season 20 Episode 22", "Sezon 20, odcinek 22"),
        ("Odcinek 2, część druga", "Episode 2, Part 2", "Odcinek 2, część 2"),
    ],
)
def test_numbers_as_figures_takes_the_number_that_belongs_to_the_title(text: str, source: str, expected: str) -> None:
    assert numbers_as_figures(text, source) == expected


def test_numbers_as_figures_tells_a_round_number_from_a_longer_one() -> None:
    text = "Odcinek dwudziesty i odcinek dwudziesty pierwszy"

    assert numbers_as_figures(text, "Episode 20 and episode 21") == "Odcinek 20 i odcinek 21"
