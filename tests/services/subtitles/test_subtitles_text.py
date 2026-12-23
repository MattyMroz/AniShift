import json
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any, Final

import pysubs2
import pytest
from pysubs2 import SSAStyle

from anishift.paths import quality_dir
from anishift.services.subtitles.text import (
    is_drawing,
    marked_text,
    marker_fault,
    marks_a_break,
    reflow_visible_text,
    replace_visible_text,
    restore_markers,
    visible_text,
    visible_verses,
)
from anishift.text.markers import strip_span_markers

_BREAK_GUESSES: Final[dict[str, tuple[str, str, str]]] = {
    "verse_break": (
        r"{\fs34}Helpers wanted!!\N{\fs18}Do you like work?",
        "Pomocnicy potrzebni od zaraz!! <s1>Lubisz pracę?</s1>",
        r"{\fs34}Pomocnicy potrzebni {\fs18}od zaraz!! Lubisz pracę?",
    ),
    "verse_break_beside_a_stress": (
        r"{\c&H00FFFF&}Keep the big door\N{\c&HFFFFFF&}shut {\i1}always{\i0}!",
        "Drzwi <s1>mają być</s1> <s2>zawsze</s2> zamknięte!",
        r"{\c&H00FFFF&}Drzwi mają być {\c&HFFFFFF&}{\i1}zawsze{\i0} zamknięte!",
    ),
}

_STYLE_EXPERIMENT: Final[Path] = quality_dir() / "experiments" / "styles"


@dataclass(frozen=True, slots=True)
class _SavedRun:
    examples: tuple[tuple[str, str], ...]
    events: tuple[tuple[str, SSAStyle | None], ...]


@cache
def _load_saved_runs() -> tuple[_SavedRun, ...]:
    runs: list[_SavedRun] = []
    for path in sorted((_STYLE_EXPERIMENT / "runs").glob("*.json")):
        data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        source: Path = _STYLE_EXPERIMENT / "pairs" / data["episode"] / "source.en.ass"
        subs: pysubs2.SSAFile = pysubs2.load(str(source), encoding="utf-8")
        examples: list[list[str]] = data["marked_examples"]
        events: tuple[tuple[str, SSAStyle | None], ...] = tuple(
            (event.text, subs.styles.get(event.style)) for event in subs.events if event.type == "Dialogue"
        )
        runs.append(_SavedRun(tuple(dict.fromkeys((english, polish) for english, polish in examples)), events))
    return tuple(runs)


def _saved_runs() -> tuple[_SavedRun, ...]:
    runs: tuple[_SavedRun, ...] = _load_saved_runs()
    if not runs:
        pytest.skip("saved LLM style runs are not available")
    return runs


def _saved_sources(english: str) -> list[tuple[str, SSAStyle | None, str]]:
    return [
        (raw, style, polish)
        for run in _saved_runs()
        for marked, polish in run.examples
        if marked == english
        for raw, style in run.events
        if marked_text(raw, style) == english
    ]


@pytest.mark.unit
@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (r"{\i1}Pierwszy\Ndrugi{\i0} trzeci czwarty", r"{\i1}Pierwszy drugi{\i0}\Ntrzeci czwarty"),
        (r"Pierwszy {\b1}drugi{\b0} trzeci czwarty", r"Pierwszy {\b1}drugi{\b0}\Ntrzeci czwarty"),
        (r"Pierwszy\hdrugi trzeci czwarty", r"Pierwszy\hdrugi\Ntrzeci czwarty"),
        (r"Pierwszy drugi\h\Ntrzeci czwarty", r"Pierwszy drugi\h\Ntrzeci czwarty"),
        (r"Pierwszy drugi\h trzeci czwarty", r"Pierwszy drugi\h\Ntrzeci czwarty"),
    ],
)
def test_reflow_moves_only_breaks_and_keeps_exact_style_spans(source: str, expected: str) -> None:
    assert reflow_visible_text(source, ("Pierwszy drugi", "trzeci czwarty")) == expected


@pytest.mark.unit
def test_reflow_keeps_a_drawing_unchanged() -> None:
    source: str = r"{\p1}m 0 0 l 10 10"
    assert reflow_visible_text(source, ("m 0 0", "l 10 10")) == source


@pytest.mark.unit
def test_visible_text_can_preserve_nonbreaking_spaces_for_reflow() -> None:
    assert visible_text(r"{\i1}Jan\hKowalski\Nwrócił.", preserve_hard_spaces=True) == "Jan\u00a0Kowalski wrócił."


@pytest.mark.unit
@pytest.mark.parametrize("space", ["\u00a0", "\u202f"])
def test_reflow_preserves_literal_nonbreaking_space(space: str) -> None:
    text: str = f"Jan{space}Kowalski wrócił do domu."
    assert (
        reflow_visible_text(text, (f"Jan{space}Kowalski", "wrócił do domu.")) == f"Jan{space}Kowalski\\Nwrócił do domu."
    )


def test_visible_text_strips_override_blocks_and_html() -> None:
    assert visible_text(r"{\pos(1,2)}Hello <i>world</i>") == "Hello world"


def test_visible_text_normalises_breaks_and_whitespace() -> None:
    assert visible_text(r"a\Nb\hc") == "a b c"


def test_is_drawing_requires_p_tag() -> None:
    assert is_drawing(r"{\p1}m 0 0 l 1 1") is True
    assert is_drawing("m 0 0 l 1 1") is False
    assert is_drawing("I'm 5") is False


def test_replace_visible_text_keeps_every_tag_block() -> None:
    source = r"{\i1}first{\c&HFFFFFF&}second{\i0}third"
    result = replace_visible_text(source, "replacement")
    assert result.count("{") == source.count("{")
    assert result.count("}") == source.count("}")
    assert result.index(r"{\i1}") < result.index(r"{\c&HFFFFFF&}") < result.index(r"{\i0}")
    assert visible_text(result) == "replacement"


def test_replace_visible_text_handles_no_tags_and_tag_only() -> None:
    assert replace_visible_text("plain", "new") == "new"
    assert replace_visible_text(r"{\b1}", "new") == r"{\b1}new"


def test_replace_visible_text_returns_exact_source_when_text_is_unchanged() -> None:
    source = r"{\c&H0000FF&}M{\c&H00FF00&}u{\c&HFF0000&}s"
    assert replace_visible_text(source, "Mus") == source


def test_replace_visible_text_keeps_inline_tag_anchors() -> None:
    source = r"{\c&H0000FF&}A{\c&H00FF00&}B"
    assert replace_visible_text(source, "XY") == r"{\c&H0000FF&}X{\c&H00FF00&}Y"


def test_replace_visible_text_keeps_tag_at_start_of_second_verse() -> None:
    source = r"{\an8}First\N{\fs20}Second"
    result = replace_visible_text(source, r"Pierwszy\NDrugi")
    assert result == r"{\an8}Pierwszy\N{\fs20}Drugi"


def test_replace_visible_text_preserves_hard_space_anchor() -> None:
    assert replace_visible_text(r"A\hB", "X Y") == r"X\hY"


def test_replace_visible_text_drops_impossible_hard_space_without_splitting_word() -> None:
    assert replace_visible_text(r"A\hB", "Z") == "Z"


def test_replace_visible_text_does_not_split_combining_grapheme() -> None:
    result = replace_visible_text(r"A{\c&HFFFFFF&}B", "e\u0301x")
    assert result == "e\u0301{\\c&HFFFFFF&}x"


def test_replace_visible_text_does_not_split_joined_emoji() -> None:
    result = replace_visible_text("A👩\u200d💻{\\c&HFFFFFF&}B", "X👩\u200d💻Y")
    assert result == "X👩\u200d💻{\\c&HFFFFFF&}Y"


def test_replace_visible_text_does_not_split_flag_emoji() -> None:
    result = replace_visible_text("A{\\c&HFFFFFF&}B", "X🇵🇱Y")
    assert result == "X🇵🇱{\\c&HFFFFFF&}Y"


def test_replace_visible_text_snaps_emphasis_to_word_boundaries() -> None:
    source = r"It isn't good to have {\i1}too{\i0} many spouses."
    result = replace_visible_text(source, "Niezdrowo jest mieć zbyt wielu małżonków.")
    before, emphasized, after = result.partition(r"{\i1}")
    emphasized, separator, after = after.partition(r"{\i0}")
    assert separator
    assert before.endswith((" ", r"\N", "\n")) or not before
    assert emphasized
    assert not emphasized[0].isspace()
    assert not emphasized[-1].isspace()
    assert not after or after[0].isspace() or not after[0].isalnum()


def test_replace_visible_text_does_not_snap_unpaired_emphasis() -> None:
    assert replace_visible_text(r"ABC{\i1}", "Dwa slowa") == r"Dwa slowa{\i1}"


def test_replace_visible_text_does_not_move_mixed_block_with_emphasis() -> None:
    result = replace_visible_text(r"A{\c&HFF&\i1}B{\i0}C", "abcdefghij klm")
    assert not result.startswith(r"{\c&HFF&\i1}")
    assert result.index(r"{\c&HFF&\i1}") < result.index(r"{\i0}")


def test_replace_visible_text_keeps_sequential_emphasis_order_on_one_word() -> None:
    result = replace_visible_text(r"{\i1}a{\i0} {\b1}b{\b0}", "word")
    assert result == r"{\i1}word{\i0}{\b1}{\b0}"


def test_visible_verses_keeps_ass_break_kinds_separate_from_hard_spaces() -> None:
    assert visible_verses(r"{\an8}First\NSecond\nThird\hpart") == (
        "First",
        "Second",
        "Third part",
    )


def test_marked_text_wraps_a_mid_line_colour_range() -> None:
    assert marked_text(r"The {\c&H0000FF&}Red{\c&HFFFFFF&} Sword") == "The <s1>Red</s1> Sword"


def test_marked_text_wraps_an_italic_word_without_its_punctuation() -> None:
    source: str = r"Wait a minute! Why are you after {\i1}me{\i0}?!"
    assert marked_text(source) == "Wait a minute! Why are you after <s1>me</s1>?!"


def test_marked_text_leaves_verse_prefixes_and_suffixes_unmarked() -> None:
    source: str = r"{\an8\c&HFFFFFF&}{\i1}but if I did,{\i0}\N{\c&HFFFFFF&}{\i1}it wouldn't be for her.{\i0}"
    assert marked_text(source) == "but if I did, it wouldn't be for her."


def test_marked_text_closes_a_range_running_to_the_line_end() -> None:
    source: str = r"{\fnArial\pos(605,317)}EP 2{\3c&H93CC2E&\c&HFFFFFF&}\h\h\hDeath Games and Demons"
    assert marked_text(source) == "EP 2 <s1>Death Games and Demons</s1>"


def test_marked_text_leaves_in_word_effects_unmarked() -> None:
    assert marked_text(r"T{\3c&H1&}h{\3c&H2&}e {\3c&H3&}Ice") == "The Ice"


def test_marked_text_leaves_more_than_two_ranges_unmarked() -> None:
    source: str = r"{\i1}A{\i0} b {\i1}c{\i0} d {\i1}e{\i0} f"
    assert marked_text(source) == "A b c d e f"


def test_replace_visible_text_places_colour_on_the_marked_translated_word() -> None:
    result: str = replace_visible_text(r"The {\c&H0000FF&}Red{\c&HFFFFFF&} Sword", "Miecz <s1>Czerwieni</s1>")
    assert result == r"Miecz {\c&H0000FF&}Czerwieni{\c&HFFFFFF&}"


def test_replace_visible_text_places_italic_on_the_marked_word_before_punctuation() -> None:
    source: str = r"Wait a minute! Why are you after {\i1}me{\i0}?!"
    result: str = replace_visible_text(source, r"Chwila moment!\NCzemu uwziąłeś się akurat na <s1>mnie</s1>?!")
    assert result == r"Chwila moment!\NCzemu uwziąłeś się akurat na {\i1}mnie{\i0}?!"


def test_replace_visible_text_places_a_range_marked_to_the_line_end() -> None:
    source: str = r"{\pos(605,317)}EP 2{\3c&H93CC2E&}\h\hDeath Games"
    result: str = replace_visible_text(source, "Odcinek 2: <s1>Śmiertelne gry</s1>")
    assert result == r"{\pos(605,317)}Odcinek\h2:\h{\3c&H93CC2E&}Śmiertelne gry"


def test_replace_visible_text_falls_back_to_word_edges_when_a_marker_is_missing() -> None:
    result: str = replace_visible_text(r"The {\c&H0000FF&}Red{\c&HFFFFFF&} Sword", "<s1>Czerwony Miecz")
    assert result == r"{\c&H0000FF&}Czerwony{\c&HFFFFFF&} Miecz"


def test_replace_visible_text_falls_back_when_markers_wrap_nothing() -> None:
    result: str = replace_visible_text(r"The {\c&H0000FF&}Red{\c&HFFFFFF&} Sword", "<s1></s1>Czerwony Miecz")
    assert result == r"{\c&H0000FF&}Czerwony{\c&HFFFFFF&} Miecz"


def test_replace_visible_text_never_splits_a_word_with_a_colour_tag() -> None:
    source: str = r"{\pos(605,317)}EP 2{\3c&H93CC2E&\c&HFFFFFF&}\h\hDeath Games and Demons"
    result: str = replace_visible_text(source, "Odcinek drugi: Śmiertelne gry i demony")
    assert result == r"{\pos(605,317)}Odcinek{\3c&H93CC2E&\c&HFFFFFF&}\hdrugi:\hŚmiertelne gry i demony"


def test_replace_visible_text_keeps_italic_off_trailing_punctuation_without_markers() -> None:
    source: str = r"Wait a minute! Why are you after {\i1}me{\i0}?!"
    result: str = replace_visible_text(source, r"Chwila moment!\NCzemu uwziąłeś się akurat na mnie?!")
    assert result == r"Chwila moment!\NCzemu uwziąłeś się akurat na {\i1}mnie{\i0}?!"


def test_replace_visible_text_spreads_gradient_tags_over_distinct_graphemes() -> None:
    source: str = r"G{\3c&H1&}r{\3c&H2&}a{\3c&H3&}d{\3c&H4&}i{\3c&H5&}e{\3c&H6&}n{\3c&H7&}t{\3c&H8&}word"
    result: str = replace_visible_text(source, "Ostrzenia")
    assert result == r"O{\3c&H1&}s{\3c&H2&}t{\3c&H3&}r{\3c&H4&}z{\3c&H5&}e{\3c&H6&}n{\3c&H7&}i{\3c&H8&}a"


def test_replace_visible_text_keeps_split_verse_prefixes_together_at_a_word_start() -> None:
    source: str = r"{\c&HFFFFFF&}{\i1}I was scared of change,{\i0}\N{\c&HFFFFFF&}{\i1}so I kept thinking.{\i0}"
    result: str = replace_visible_text(source, "Bałam się zmiany, więc wciąż myślałam.")
    assert result == r"{\c&HFFFFFF&}{\i1}Bałam się zmiany, {\i0}{\c&HFFFFFF&}{\i1}więc wciąż myślałam.{\i0}"


def test_restore_markers_follows_new_line_breaks() -> None:
    marked: str = "Czemu uwziąłeś się akurat na <s1>mnie</s1>?!"
    verses: tuple[str, ...] = ("Czemu uwziąłeś się", "akurat na mnie?!")
    assert restore_markers(marked, verses) == ("Czemu uwziąłeś się", "akurat na <s1>mnie</s1>?!")


def test_restore_markers_keeps_a_closing_marker_on_the_word_it_closes() -> None:
    assert restore_markers("<s1>Ja</s1> pukałem", ("Ja", "pukałem")) == ("<s1>Ja</s1>", "pukałem")


def test_restore_markers_returns_verses_of_unmarked_text_unchanged() -> None:
    assert restore_markers("Ja pukałem", ("Ja", "pukałem")) == ("Ja", "pukałem")


def test_replace_visible_text_moves_a_merged_verse_prefix_to_the_nearest_word_start() -> None:
    result: str = replace_visible_text(
        r"{\an8}{\c&HFFFFFF&}CONFUSED\N{\c&HFFFFFF&}GOOD LUCK, AKINE!", "ZDEZORIENTOWANA POWODZENIA, AKINE!"
    )
    assert result == r"{\an8}{\c&HFFFFFF&}ZDEZORIENTOWANA {\c&HFFFFFF&}POWODZENIA, AKINE!"


def test_replace_visible_text_spreads_gradient_tags_evenly_when_graphemes_run_short() -> None:
    source: str = r"{\c&H0&}Abc {\c&H1&}S{\c&H2&}o{\c&H3&}r{\c&H4&}c{\c&H5&}e"
    result: str = replace_visible_text(source, "Abc Ost")
    assert result == r"{\c&H0&}Abc {\c&H1&}O{\c&H2&}{\c&H3&}s{\c&H4&}{\c&H5&}t"


def test_replace_visible_text_ignores_markers_that_leave_no_unstyled_words() -> None:
    source: str = r"{\c&H0600A9&\pos(1,2)}A {\c&HFEFDFE&}Flying, Handsome Man Appeared!"
    result: str = replace_visible_text(source, "<s1>Pojawił się latający przystojniak!</s1>")
    assert result == r"{\c&H0600A9&\pos(1,2)}Pojawił {\c&HFEFDFE&}się latający przystojniak!"


def test_marked_text_wraps_a_range_opened_at_the_line_start() -> None:
    assert marked_text(r"{\i1}Why{\i0} are you here?") == "<s1>Why</s1> are you here?"


def test_marked_text_leaves_a_word_closed_before_punctuation_unmarked() -> None:
    assert marked_text(r"{\i1}Water{\i0}?") == "Water?"


def test_marked_text_wraps_a_range_opened_at_a_later_verse_start() -> None:
    source: str = r"This scene is inspired by\N{\i1}Idiots Are Coming in Tanks{\i0} (1964)."
    assert marked_text(source) == "This scene is inspired by <s1>Idiots Are Coming in Tanks</s1> (1964)."


def test_replace_visible_text_keeps_a_verse_start_range_on_whole_words_without_markers() -> None:
    result: str = replace_visible_text(r"{\i1}Why{\i0} are you here?", "Czemu tu jesteś?")
    assert result == r"{\i1}Czemu{\i0} tu jesteś?"


@pytest.mark.unit
@pytest.mark.parametrize(
    ("source", "style", "expected"),
    [
        (r"For {\i0}you{\i1} to call them,", SSAStyle(italic=True), "For <s1>you</s1> to call them,"),
        (r"How {\i0}weak{\i1}.", SSAStyle(italic=True), "How <s1>weak</s1>."),
        (r"Not {\b0}this{\b1} one", SSAStyle(bold=True), "Not <s1>this</s1> one"),
    ],
)
def test_marked_text_wraps_a_word_negating_the_style_emphasis(source: str, style: SSAStyle, expected: str) -> None:
    assert marked_text(source, style) == expected


@pytest.mark.unit
@pytest.mark.parametrize("style", [None, SSAStyle()])
def test_marked_text_leaves_a_switch_off_unmarked_when_the_style_lacks_the_emphasis(style: SSAStyle | None) -> None:
    assert marked_text(r"How {\i0}weak{\i1}.", style) == "How weak."


@pytest.mark.unit
@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            r"{\i1}I {\i0}may{\i1} consider molding him\N into a man worthy of me.",
            "I <s1>may</s1> consider molding him into a man worthy of me.",
        ),
        (
            r"{\i1}Have I really no choice but to use {\i0}that{\i1}?",
            "Have I really no choice but to use <s1>that</s1>?",
        ),
    ],
)
def test_marked_text_wraps_a_word_negating_emphasis_held_from_the_first_to_the_last_grapheme(
    source: str, expected: str
) -> None:
    assert marked_text(source, SSAStyle(bold=True)) == expected


@pytest.mark.unit
def test_marked_text_wraps_emphasis_opened_at_the_line_start_and_closed_mid_line() -> None:
    source: str = r"{\i1}You're{\i0} society's darker side!"
    assert marked_text(source, SSAStyle(bold=True)) == "<s1>You're</s1> society's darker side!"


@pytest.mark.unit
def test_marked_text_wraps_a_negation_reopened_at_a_verse_end() -> None:
    source: str = r"{\i1\q2}Isn't it just oh so {\i0}convenient{\i1}\N that the door would get stuck?"
    assert (
        marked_text(source, SSAStyle(bold=True))
        == "Isn't it just oh so <s1>convenient</s1> that the door would get stuck?"
    )


@pytest.mark.unit
@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (r"{\i0}Why {\i0}are you here?{\i1}", "Why are you here?"),
        (r"{\i0}Why\N{\i1}are {\i0}you here?", "Why <s1>are</s1> you here?"),
    ],
)
def test_marked_text_marks_a_style_emphasis_switched_off_at_the_start_only_where_it_changes(
    source: str, expected: str
) -> None:
    assert marked_text(source, SSAStyle(italic=True)) == expected


@pytest.mark.unit
def test_marked_text_opens_a_range_for_the_base_emphasis_of_a_block_also_switching_off_inactive_ones() -> None:
    assert marked_text(r"For {\i0\b0}you{\i1} to call them,", SSAStyle(italic=True)) == "For <s1>you</s1> to call them,"


@pytest.mark.unit
@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (r"Kaguya{**-san}, let's go home together!", "Kaguya, let's go home together!"),
        (r"{*}Mistress Kaguya{*Kaguya-sama}, please!", "Mistress Kaguya, please!"),
    ],
)
def test_marked_text_ignores_comment_blocks(source: str, expected: str) -> None:
    assert marked_text(source) == expected


@pytest.mark.unit
@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            r"It means that you actually {\i1}do{\i0} like him, Kashiwagi{**-san}.",
            "It means that you actually <s1>do</s1> like him, Kashiwagi.",
        ),
        (r"Kashi{*}wagi is {\i1}here{\i0} now", "Kashiwagi is <s1>here</s1> now"),
    ],
)
def test_marked_text_marks_a_range_next_to_a_comment_block(source: str, expected: str) -> None:
    assert marked_text(source) == expected


@pytest.mark.unit
@pytest.mark.parametrize("source", [r"The {*note}{\c&H0000FF&}Red{\c&HFFFFFF&} Sword", "The <i>Red</i> Sword"])
def test_marked_text_keeps_command_blocks_and_srt_tags_as_range_boundaries(source: str) -> None:
    assert marked_text(source) == "The <s1>Red</s1> Sword"


@pytest.mark.unit
@pytest.mark.parametrize(
    ("source", "translation", "style", "expected"),
    [
        (
            r"{\i1}I {\i0}may{\i1} consider it.",
            "Rozważę to, <s1>być może</s1>.",
            SSAStyle(bold=True),
            r"{\i1}Rozważę to, {\i0}być może{\i1}.",
        ),
        (
            r"For {\i0}you{\i1} to call them excellent,",
            "Że nazywasz je wspaniałymi właśnie <s1>ty</s1>,",
            SSAStyle(italic=True),
            r"Że nazywasz je wspaniałymi właśnie {\i0}ty{\i1},",
        ),
        (
            r"It means that you actually {\i1}do{\i0} like him, Kashiwagi{**-san}.",
            "To znaczy, że naprawdę go <s1>lubisz</s1>, Kashiwagi.",
            None,
            r"To znaczy, że naprawdę go {\i1}lubisz{\i0}, Kashiwagi{**-san}.",
        ),
    ],
)
def test_replace_visible_text_places_the_range_on_the_marked_word_after_reordering(
    source: str, translation: str, style: SSAStyle | None, expected: str
) -> None:
    assert replace_visible_text(source, translation, style) == expected


@dataclass(frozen=True, slots=True)
class _Boundary:
    source: str
    marked: str
    translation: str
    expected: str
    style: SSAStyle | None = None


_BOUNDARIES: Final[dict[str, _Boundary]] = {
    "two_speakers_in_two_colours": _Boundary(
        r"{\c&H00FFFF&}-Did you find the key?\N{\c&HFFFFFF&}-Not yet.",
        "-Did you find the key? <s1>-Not yet.</s1>",
        "– Udało ci się wreszcie znaleźć ten klucz? <s1>– Nie.</s1>",
        r"{\c&H00FFFF&}– Udało ci się wreszcie znaleźć ten klucz? {\c&HFFFFFF&}– Nie.",
    ),
    "first_speaker_in_italics": _Boundary(
        r"{\i1}-Hi.{\i0}\N-Hello.",
        "<s1>-Hi.</s1> -Hello.",
        "<s1>– Cześć.</s1> – Witaj.",
        r"{\i1}– Cześć.{\i0} – Witaj.",
    ),
    "second_speaker_in_italics_with_two_sentences": _Boundary(
        r"{\c&HFFFFFF&}-Ready?\N{\c&HFFFFFF&}{\i1}-Not yet.{\i0}",
        "-Ready? <s1>-Not yet.</s1>",
        "– Wszystko gotowe? <s1>– Nie. Jeszcze nie.</s1>",
        r"{\c&HFFFFFF&}– Wszystko gotowe? {\c&HFFFFFF&}{\i1}– Nie. Jeszcze nie.{\i0}",
    ),
    "three_speakers_in_three_colours": _Boundary(
        r"{\c&H00FFFF&}-Go!\N{\c&HFFFF00&}-Now?\N{\c&HFFFFFF&}-Yes!",
        "-Go! <s1>-Now?</s1> -Yes!",
        "– Ruszaj! <s1>– Teraz?</s1> – Tak!",
        r"{\c&H00FFFF&}– Ruszaj! {\c&HFFFF00&}– Teraz?{\c&HFFFFFF&} – Tak!",
    ),
    "second_speaker_stressing_a_word": _Boundary(
        r"{\c&H00FFFF&}-Who did it?\N{\c&HFFFFFF&}-It was {\i1}you{\i0}!",
        "-Who did it? <s1>-It was</s1> <s2>you</s2>!",
        "– Kto to zrobił? <s1>– To byłeś</s1> <s2>ty</s2>!",
        r"{\c&H00FFFF&}– Kto to zrobił? {\c&HFFFFFF&}– To byłeś {\i1}ty{\i0}!",
    ),
    "stress_from_the_line_start_after_reordering": _Boundary(
        r"{\i1}Why{\i0} are you here?",
        "<s1>Why</s1> are you here?",
        "Co ty tu robisz, <s1>czemu</s1>?",
        r"Co ty tu robisz, {\i1}czemu{\i0}?",
    ),
    "stress_leaving_the_line_position_behind": _Boundary(
        r"{\pos(960,1024)\i1\bord3}There{\i0} you are!",
        "<s1>There</s1> you are!",
        "O, <s1>tu</s1> jesteś!",
        r"{\pos(960,1024)\bord3}O, {\i1}tu{\i0} jesteś!",
    ),
    "stress_leaving_an_animated_command_behind": _Boundary(
        r"{\t(0,200,\i1)\i1}There{\i0} you are!",
        "<s1>There</s1> you are!",
        "O, <s1>tu</s1> jesteś!",
        r"{\t(0,200,\i1)}O, {\i1}tu{\i0} jesteś!",
    ),
    "two_stresses_the_first_from_the_line_start": _Boundary(
        r"{\i1}I{\i0} will feed {\i1}you{\i0}, kitten!",
        "<s1>I</s1> will feed <s2>you</s2>, kitten!",
        "To <s1>ja</s1> nakarmię <s2>ciebie</s2>, kotku!",
        r"To {\i1}ja{\i0} nakarmię {\i1}ciebie{\i0}, kotku!",
    ),
    "stress_closed_at_a_verse_end": _Boundary(
        r"I'm {\i1}upset{\i0}\N by the news!",
        "I'm <s1>upset</s1> by the news!",
        "Te wieści mnie <s1>martwią</s1>!",
        r"Te wieści mnie {\i1}martwią{\i0}!",
    ),
    "title_and_body_of_a_sign": _Boundary(
        r"{\an8\fs34\c&H00D7FF&}No experience needed!\NHelpers wanted!!\N{\fs18\c&HFFFFFF&}Do you like\Nwork?",
        "No experience needed! Helpers wanted!! <s1>Do you like work?</s1>",
        "Doświadczenie zbędne! Pomocnicy potrzebni od zaraz!! <s1>Lubisz pracę?</s1>",
        r"{\an8\fs34\c&H00D7FF&}Doświadczenie zbędne! Pomocnicy potrzebni od zaraz!! {\fs18\c&HFFFFFF&}Lubisz pracę?",
    ),
    "role_and_name_differing_only_in_size": _Boundary(
        r"{\fs34}Magic Beast\N{\fs20}Zork",
        "Magic Beast <s1>Zork</s1>",
        "Niebezpieczna bestia <s1>Zork</s1>",
        r"{\fs34}Niebezpieczna bestia {\fs20}Zork",
    ),
    "body_enlarged_by_a_relative_size": _Boundary(
        r"Rules\N{\fs+5}No running",
        "Rules <s1>No running</s1>",
        "Regulamin naszej szkoły <s1>Nie biegaj</s1>",
        r"Regulamin naszej szkoły {\fs+5}Nie biegaj",
    ),
    "role_and_name_swapped_by_the_translator": _Boundary(
        r"{\fs34}Wizard's Pupil\N{\fs20}Anna",
        "Wizard's Pupil <s1>Anna</s1>",
        "<s1>Anna</s1>, uczennica maga",
        r"{\fs34}Anna, {\fs20}uczennica maga",
    ),
    "speakers_swapped_by_the_translator": _Boundary(
        r"{\c&H00FFFF&}-Do you have the key?\N{\c&HFFFFFF&}-No.",
        "-Do you have the key? <s1>-No.</s1>",
        "<s1>– Nie.</s1> – Masz klucz?",
        r"{\c&H00FFFF&}– Nie. {\c&HFFFFFF&}– Masz klucz?",
    ),
    "part_in_quotes_after_a_swap": _Boundary(
        r"{\fs34}Motto\N{\fs20}Anna",
        "Motto <s1>Anna</s1>",
        "<s1>Anna</s1>, „Zawsze naprzód”",
        r"{\fs34}Anna, {\fs20}„Zawsze naprzód”",
    ),
    "stress_moved_to_the_line_start": _Boundary(
        r"You are\N{\i1}the worst{\i0}!",
        "You are <s1>the worst</s1>!",
        "<s1>Najgorszy</s1> z ciebie typ!",
        r"{\i1}Najgorszy{\i0} z ciebie typ!",
    ),
    "style_reset_between_speakers": _Boundary(
        r"{\i1}-Stop.\N{\r}-Why?",
        "<s1>-Stop.</s1> -Why?",
        "<s1>– Stój.</s1> – Dlaczego?",
        r"{\i1}– Stój.{\r} – Dlaczego?",
    ),
    "nested_stress": _Boundary(
        r"Hi {\i1}my {\b1}dear{\b0} friend{\i0}",
        "Hi <s1>my</s1> dear <s2>friend</s2>",
        "Hej, <s1>mój</s1> drogi <s2>druhu</s2>",
        r"Hej, {\i1}mój{\b1} drogi {\b0}druhu{\i0}",
    ),
    "combining_grapheme_at_the_range_end": _Boundary(
        "{\\i1}Cafe\u0301{\\i0} opens",
        "<s1>Cafe\u0301</s1> opens",
        "Kawiarnia <s1>Cafe\u0301</s1> otwarta",
        "Kawiarnia {\\i1}Cafe\u0301{\\i0} otwarta",
    ),
    "effect_pushed_past_the_range_by_its_length": _Boundary(
        r"I {\be1}{\i1}love{\i0} long winter evenings with a book",
        "I <s1>love</s1> long winter evenings with a book",
        "<s1>Uwielbiam</s1> z książką długie zimowe wieczory",
        r"{\be1}{\i1}Uwielbiam{\i0} z książką długie zimowe wieczory",
    ),
    "clip_that_is_no_colour_reset": _Boundary(
        r"{\c&H00FFFF&}Cat Cafe\N{\clip(0,0,9,9)}Open today",
        "Cat Cafe Open today",
        "Kawiarnia Pod Kotem Dziś otwarte",
        r"{\c&H00FFFF&}Kawiarnia Pod {\clip(0,0,9,9)}Kotem Dziś otwarte",
    ),
    "srt_stress_from_the_line_start": _Boundary(
        "<i>Why</i> are you here?",
        "<s1>Why</s1> are you here?",
        "Co ty tu robisz, <s1>czemu</s1>?",
        "Co ty tu robisz, <i>czemu</i>?",
    ),
    "srt_first_speaker_in_italics": _Boundary(
        "<i>-Hi.</i>\n-Hello.",
        "<s1>-Hi.</s1> -Hello.",
        "<s1>– Cześć.</s1> – Witaj.",
        "<i>– Cześć.</i> – Witaj.",
    ),
    "second_speaker_without_the_italics_of_the_style": _Boundary(
        r"-Hi.\N{\i0}-Hello.",
        "-Hi. <s1>-Hello.</s1>",
        "– Cześć wam wszystkim. <s1>– Witaj.</s1>",
        r"– Cześć wam wszystkim. {\i0}– Witaj.",
        SSAStyle(italic=True),
    ),
    "word_taken_out_of_italics": _Boundary(
        r"For {\i0}you{\i1} only,",
        "For <s1>you</s1> only,",
        "Tylko dla <s1>ciebie</s1>,",
        r"Tylko dla {\i0}ciebie{\i1},",
        SSAStyle(italic=True),
    ),
}


@pytest.mark.unit
@pytest.mark.parametrize("name", _BOUNDARIES)
def test_marked_text_wraps_every_part_whose_style_differs(name: str) -> None:
    case: _Boundary = _BOUNDARIES[name]
    assert marked_text(case.source, case.style) == case.marked


@pytest.mark.unit
@pytest.mark.parametrize("name", _BOUNDARIES)
def test_replace_visible_text_keeps_every_style_on_the_marked_words(name: str) -> None:
    case: _Boundary = _BOUNDARIES[name]
    assert replace_visible_text(case.source, case.translation, case.style) == case.expected


@pytest.mark.unit
@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (r"{\i1}I was afraid,{\i0}\N{\i1}so I hid.{\i0}", "I was afraid, so I hid."),
        (r"{\c&HFFFFFF&}You always\N{\c&Hffffff&}help others.", "You always help others."),
        (r"-Hi.\N{\rOther}-Hello.", "-Hi. -Hello."),
        (r"Kate{*note}\N{*note}waits", "Kate waits"),
        (r"{\fs20\i1\i}Up{\fscx90}\N{\fs}down", "Up down"),
        (
            r"{\c&H1&}One\N{\c&H2&}Two\N{\c&H3&}Three\N{\c&H4&}Four\N{\c&H5&}Five\N{\c&H6&}Six",
            "One Two Three Four Five Six",
        ),
        (r"{\i1}Water{\i0}?\N{\i1}Wine{\i0}!", "Water? Wine!"),
    ],
)
def test_marked_text_leaves_a_verse_break_without_a_markable_style_change_unmarked(source: str, expected: str) -> None:
    assert marked_text(source) == expected


@pytest.mark.unit
@pytest.mark.parametrize("name", _BREAK_GUESSES)
def test_replace_visible_text_can_guess_only_the_verse_breaks(name: str) -> None:
    source, translation, expected = _BREAK_GUESSES[name]
    assert replace_visible_text(source, translation, guess_breaks=True) == expected


@pytest.mark.unit
@pytest.mark.parametrize(
    ("source", "translation", "expected"),
    [
        (r"{\fs34}Rules\N{\fs18}No running", "Regulamin <s1>Nie biegaj</s1>", True),
        (r"{\fs34}Rules\N{\fs18}No running", "Regulamin Nie biegaj", False),
        (r"I {\i1}really{\i0} hate this.", "Nie cierpię tego <s1>naprawdę</s1>.", False),
        (r"{\fs34}Rules\N{\fs18}Rules", "Rules <s1>Rules</s1>", False),
        (r"{\fs70\b1}Magic Beast\N{\fs44\b0}Anna", "<s1>Groźna bestia</s1> Anna", True),
    ],
)
def test_marks_a_break_only_where_an_intact_marker_holds_a_verse_break(
    source: str, translation: str, *, expected: bool
) -> None:
    assert marks_a_break(source, translation) is expected


@pytest.mark.unit
def test_marked_text_keeps_the_mid_verse_ranges_when_a_speaker_boundary_does_not_fit() -> None:
    source: str = r"{\c&H00FFFF&}-A {\i1}b{\i0} c {\i1}d{\i0} e\N{\c&HFFFFFF&}-F"
    assert marked_text(source) == "-A <s1>b</s1> c <s2>d</s2> e -F"


@pytest.mark.unit
@pytest.mark.parametrize(
    ("source", "translation", "expected", "fault"),
    [
        (r"-Hi.\N{\i1}-Hello.{\i0}", "– Cześć, witaj.", r"– Cześć{\i1}, witaj.{\i0}", "missing"),
        (
            r"{\i1}Thanks{\i0} to {\i1}you{\i0}!",
            "<s2>Tobie</s2> wielkie <s1>dzięki</s1>!",
            r"{\i1}Tobie wielkie{\i0} {\i1}dzięki{\i0}!",
            "misplaced",
        ),
        (r"Up\N{\i1}down{\i0}", "Góra <s1></s1>dół", r"{\i1}Góra dół{\i0}", "empty"),
        (
            r"{\c&H1&}A {\c&H2&}Hero Appeared!",
            "<s1>Pojawił się bohater!</s1>",
            r"{\c&H1&}Pojawił {\c&H2&}się bohater!",
            "whole_line",
        ),
        (r"-Ready?\N{\i1}-No.{\i0}", "– Gotowy? – Ni<s1>e, jeszcze nie.</s1>", None, "misplaced"),
        (r"I saw {\i1}Zork{\i0} there", "Widziałem <s1>Zork</s1>a wczoraj", None, "misplaced"),
        (r"{\fs70\b1}Magic Beast\N{\fs44\b0}Anna", "Anna, <s1>groźna magiczna bestia</s1>", None, "misplaced"),
        (
            r"{\i1\c&H00FFFF&}-Go!\N{\i0\c&HFFFFFF&}-Why?",
            "– Dlaczego? <s1>– Ruszaj!</s1>",
            None,
            "misplaced",
        ),
        (r"-Hi.\N{\i1}-Hello.{\i0}", "– Cześć.<s1> </s1>– Witaj.", None, "empty"),
        (
            r"{\c&H00FFFF&}-Go!\N{\c&HFFFF00&}-Now?\N{\c&HFFFFFF&}-Yes!",
            "<s1>– Teraz?</s1> – Ruszaj! – Tak!",
            None,
            "misplaced",
        ),
        (
            r"{\c&H00FFFF&}-Go!\N{\c&HFFFF00&}-Now?\N{\c&HFFFFFF&}-Yes!",
            "– Ruszaj! – Tak! <s1>– Teraz?</s1>",
            None,
            "misplaced",
        ),
    ],
)
def test_replace_visible_text_falls_back_to_word_edges_when_markers_are_refused(
    source: str, translation: str, expected: str | None, fault: str
) -> None:
    unmarked: str = replace_visible_text(source, strip_span_markers(translation))
    assert replace_visible_text(source, translation) == (expected or unmarked)
    assert marker_fault(source, translation) == fault


@pytest.mark.unit
@pytest.mark.parametrize(
    ("source", "translation"),
    [
        (r"I {\i1}really{\i0} hate this.", "Nie cierpię tego <s1>naprawdę</s1>."),
        (r"{\i1}All of it.{\i0}", "Wszystko."),
        (r"I {\i1}really{\i0} hate this.", "I really hate this."),
        (r"{\fs34}Wizard's Pupil\N{\fs20}Anna", "<s1>Anna</s1>, uczennica maga"),
    ],
)
def test_marker_fault_is_silent_when_the_boundaries_need_no_guess(source: str, translation: str) -> None:
    assert marker_fault(source, translation) is None


@pytest.mark.integration
def test_marked_text_reproduces_every_marked_line_of_the_saved_llm_runs() -> None:
    runs: tuple[_SavedRun, ...] = _saved_runs()
    missing: list[str] = [
        english
        for run in runs
        for english, _ in run.examples
        if all(marked_text(raw, style) != english for raw, style in run.events)
    ]
    assert sum(len(run.examples) for run in runs) >= 12
    assert missing == []


@pytest.mark.integration
@pytest.mark.parametrize(
    "english",
    [
        "Look at all these people in <s1>yukata</s1>.",
        "Do you ever wear <s1>yukata</s1>, Minato?",
        "Why, why, why, <s1>why</s1>?!",
        "How <s1>weak</s1>.",
        "No, you <s1>didn't</s1>!",
        "Episode <s1>15</s1>",
        "EP 2 <s1>Death Games and Demons</s1>",
        "Fresh Bread <s1>Angel</s1>",
        "Wait a minute! Why are you after <s1>me</s1>?!",
        "So... Why are we here, wearing these, and doing whatever <s1>this</s1> is?",
    ],
)
def test_replace_visible_text_puts_the_range_on_the_words_marked_in_a_saved_llm_run(english: str) -> None:
    sources: list[tuple[str, SSAStyle | None, str]] = _saved_sources(english)
    assert sources
    for raw, style, polish in sources:
        assert marked_text(replace_visible_text(raw, polish, style), style) == polish


@pytest.mark.integration
def test_replace_visible_text_opens_a_saved_llm_range_at_the_translated_line_start() -> None:
    [(raw, style, polish)] = _saved_sources("I <s1>do</s1> want her to regain them!")
    assert replace_visible_text(raw, polish, style) == r"{\i1}Chcę{\i0}, żeby je odzyskała!"
