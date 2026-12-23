from __future__ import annotations

import pytest
from pysubs2 import SSAEvent, SSAStyle

from anishift.services.subtitles.parts import SignPart, sign_parts
from anishift.services.subtitles.text import visible_text

_BIG: str = r"{\fs20}"
_SMALL: str = r"{\fs12}"
_GREY: str = r"{\c&HB8B7B9&}"
_GREEN: str = r"{\c&H82EB86&}"


def _parts(text: str, *, style: str = "Sign") -> list[str]:
    found: tuple[SignPart, ...] = sign_parts(SSAEvent(style=style, text=text), SSAStyle())
    return [visible_text(part.text) for part in found]


@pytest.mark.unit
@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (rf"{_SMALL}Head Gardener\N{_BIG}Mira", ["Head Gardener", "Mira"]),
        (rf"{_GREEN}Night Owl\N{_GREY}so quiet here", ["Night Owl", "so quiet here"]),
        (rf"{_GREEN}Night Owl\N {_GREY}So quiet.\N {_GREY}I like it.", ["Night Owl", "So quiet. I like it."]),
        (r"First notice\N\NSecond notice", ["First notice", "Second notice"]),
        (r"A shield that\N\N\Ncovers one hand.", ["A shield that", "covers one hand."]),
        (
            rf"{_BIG}Autumn Fair\N{_SMALL}Place: Old Harbour\NTime: noon",
            ["Autumn Fair", "Place: Old Harbour", "Time: noon"],
        ),
        (rf"{_BIG}Menu\N{_SMALL}Onion Soup\NRye Bread\NPlum Cake", ["Menu", "Onion Soup", "Rye Bread", "Plum Cake"]),
        (rf"{_BIG}Rules\N{_SMALL}• No running.\N• No shouting.", ["Rules", "• No running.", "• No shouting."]),
        (
            rf"{_BIG}Rules\N{_SMALL}1. Close the door.\N2. If it rains, close\Nthe window.",
            ["Rules", "1. Close the door.", "2. If it rains, close the window."],
        ),
        (
            rf"{_BIG}Notes\N{_SMALL}She worked long at the Old\NHarbour Inn as a cook, then as\Nthe keeper of light.",
            ["Notes", "She worked long at the Old Harbour Inn as a cook, then as the keeper of light."],
        ),
        (
            rf"{_GREEN}Name: {_GREY}Mira\N{_GREEN}Age: {_GREY}20\N{_GREEN}Town: {_GREY}Port",
            ["Name: Mira", "Age: 20", "Town: Port"],
        ),
        (rf"{_BIG}The Guide to\N{_SMALL}Small Ports\N{_BIG}New Edition", ["The Guide to Small Ports", "New Edition"]),
        (rf"{_BIG}Tales of a\NLamplighter:\N{_SMALL}Second Winter", ["Tales of a Lamplighter:", "Second Winter"]),
        (rf"{_BIG}Chat\N{_SMALL}are you coming\Nrunning late\Nok", ["Chat", "are you coming", "running late", "ok"]),
        (rf"{_GREEN}Night Owl\N{_GREY}too loud\Nso long everyone", ["Night Owl", "too loud", "so long everyone"]),
        (rf"{_BIG}Log In\N{_SMALL}Password", ["Log In", "Password"]),
        (rf"{_GREEN}I know that\N{_GREY}Mira", ["I know that", "Mira"]),
        (
            rf"{_BIG}Daily Tides!!\NTea by the Sea\N{_SMALL}a guide to small ports",
            ["Daily Tides!!", "Tea by the Sea", "a guide to small ports"],
        ),
        (
            rf"{_BIG}Morning News\N{_SMALL}We visit the tiny\NTeam Lantern",
            ["Morning News", "We visit the tiny Team Lantern"],
        ),
        (
            rf"{_BIG}NOTICE\N{_SMALL}THE LIBRARY WILL BE\NCLOSED UNTIL FURTHER\NNOTICE.",
            ["NOTICE", "THE LIBRARY WILL BE CLOSED UNTIL FURTHER NOTICE."],
        ),
        (rf"{_BIG}WARNING\N{_SMALL}DO NOT ENTER\NTHE OLD HARBOUR", ["WARNING", "DO NOT ENTER", "THE OLD HARBOUR"]),
        (
            rf"{_BIG}Song\N{_SMALL}Boats and lanterns drift side-by-side\NLet us sing\Nabout the rain!!",
            ["Song", "Boats and lanterns drift side-by-side", "Let us sing about the rain!!"],
        ),
        (
            rf"{_BIG}Orders\N{_SMALL}Open Total\NGain/Loss (crowns)\NRated Gain/Loss",
            ["Orders", "Open Total", "Gain/Loss (crowns)", "Rated Gain/Loss"],
        ),
        (
            rf"{_BIG}From Dad\N{_SMALL}I am sorry that\NI could not come home.\NTake care of the garden.",
            ["From Dad", "I am sorry that I could not come home. Take care of the garden."],
        ),
        (
            rf"{_BIG}Boats\N{_SMALL} Ferries carry people from town to town.\N Lifeboats ... Saving crews,"
            r"\N\h\hmostly at night\N Barges ... Moving coal along the river.\N\h\hThey rarely hurry.",
            [
                "Boats",
                "Ferries carry people from town to town.",
                "Lifeboats ... Saving crews, mostly at night",
                "Barges ... Moving coal along the river. They rarely hurry.",
            ],
        ),
        (r"{\fnGeorgia}Prom Night\N{\fnArial}Dance Party", ["Prom Night", "Dance Party"]),
    ],
)
def test_sign_parts_cuts_a_sign_where_its_source_draws_something_apart(source: str, expected: list[str]) -> None:
    assert _parts(source) == expected


@pytest.mark.unit
@pytest.mark.parametrize(
    "source",
    [
        r"{\pos(1,2)}Lost umbrellas\Nare kept here",
        rf"{_BIG}Lost Again,\N{_SMALL}Mr. Gardener?",
        rf"{_BIG}A Garden for People Who\N{_SMALL}Love Rain",
        r"This scene is inspired by\N{\i1}Two Boats{\i0} (1964).",
        rf"He called the\N{_GREEN}old{{\c}} keeper",
        rf"Miss Finch\Nis {_GREEN}(at sea){{\c}}\Nfor a while.",
        rf"I tie these words {_GREEN}and send\N{_GREY}them back to\Nthe harbour.",
        r"Onion Soup\NRye Bread\NPlum Cake",
        rf"{_BIG}R{_GREEN}a{_GREY}in\N{_SMALL}Festival",
        r"{\k20}Rain\N{\fs12\k20}Falls",
        r"{\p1}m 0 0 l 10 10\N{\fs12}l 0 0",
    ],
)
def test_sign_parts_leaves_a_sign_drawn_as_one_text_whole(source: str) -> None:
    event: SSAEvent = SSAEvent(style="Sign", text=source)
    style: SSAStyle = SSAStyle()
    assert sign_parts(event, style) == (SignPart(source, style),)


@pytest.mark.unit
def test_sign_parts_reads_a_sign_in_a_style_without_a_size() -> None:
    event: SSAEvent = SSAEvent(style="Sign", text=rf"Night Owl\N{_GREY}So quiet")
    assert len(sign_parts(event, SSAStyle(fontsize=0))) == 2


@pytest.mark.unit
def test_sign_parts_leaves_a_song_whole() -> None:
    assert _parts(rf"{_BIG}Rain Falls\N{_SMALL}Deszcz pada", style="OP_EN") == ["Rain Falls Deszcz pada"]


@pytest.mark.unit
def test_sign_parts_carries_the_look_a_part_inherits_and_the_break_after_it() -> None:
    first, second, third = sign_parts(
        SSAEvent(style="Sign", text=rf"{{\i1}}{_BIG}Notice\N{{\fs4}}\N\h\h{_GREEN}Stay out\N{_GREY}Mira"), SSAStyle()
    )
    assert (first.closing, second.indent, second.text) == (r"\N{\fs4}\N", r"\h\h", rf"{_GREEN}Stay out")
    assert second.style is not None
    assert (second.style.italic, second.style.fontsize) == (True, 4.0)
    assert (third.text, third.closing) == (rf"{_GREY}Mira", "")
