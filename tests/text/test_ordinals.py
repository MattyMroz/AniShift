from __future__ import annotations

import pytest

from anishift.text.ordinals import numbers_as_figures, numbers_as_words

_ORDINALS: list[tuple[str, str]] = [
    ("Odcinek 1", "Odcinek pierwszy"),
    ("Odcinek 12", "Odcinek dwunasty"),
    ("Odcinek 20", "Odcinek dwudziesty"),
    ("Odcinek 21", "Odcinek dwudziesty pierwszy"),
    ("Rozdział 100", "Rozdział setny"),
    ("Odcinek 112", "Odcinek sto dwunasty"),
    ("Odcinek 300", "Odcinek trzechsetny"),
    ("Odcinek 1000", "Odcinek tysięczny"),
    ("Odcinek 1123", "Odcinek tysiąc sto dwudziesty trzeci"),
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
    ["Odcinek 12.5", "Odcinek 3951", "12 odcinek", "Sala 3", "Tomek 2", "Odcinek specjalny", "Odcinek 0"],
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
    ],
)
def test_numbers_as_figures_leaves_a_number_the_source_does_not_show_after_a_title(text: str, source: str) -> None:
    assert numbers_as_figures(text, source) == text


def test_numbers_as_figures_keeps_capitals_and_line_breaks() -> None:
    assert (
        numbers_as_figures("ODCINEK DWUNASTY:\nPIERWSZY DZIEŃ", "EPISODE 12:\nDAY 1") == "ODCINEK 12:\nPIERWSZY DZIEŃ"
    )


def test_numbers_as_figures_tells_a_round_number_from_a_longer_one() -> None:
    text = "Odcinek dwudziesty i odcinek dwudziesty pierwszy"

    assert numbers_as_figures(text, "Episode 20 and episode 21") == "Odcinek 20 i odcinek 21"
