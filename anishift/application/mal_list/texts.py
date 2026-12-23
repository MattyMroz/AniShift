"""Polish sentences about the changes of the MyAnimeList list."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Final

from anishift.application.mal_list.types import Notice, NoticeCode

__all__ = ["NOTIFICATION_TITLE", "login_text", "notice_sentence", "notice_text", "other_account_text"]

# ── Constants ─────────────────────────────────────────────────────────────────

NOTIFICATION_TITLE: Final[str] = "Lista MyAnimeList"
"""Title of every desktop notification about the list."""

_NOTICES: Final[Mapping[NoticeCode, str]] = MappingProxyType(
    {
        NoticeCode.REFUSED: "MyAnimeList odrzucił zmianę · wróciła poprzednia wartość",
        NoticeCode.MAL_WON: "Nowsza zmiana na MyAnimeList zastąpiła zmianę z AniShift",
        NoticeCode.PARTLY_LOST: "Nowsza zmiana na MyAnimeList zastąpiła część zmian z AniShift",
        NoticeCode.YOURS_WON: "Nowsza zmiana z AniShift zastąpiła zmianę na MyAnimeList",
        NoticeCode.REMOVED_ON_MAL: "Tytuł usunięto na MyAnimeList · zmiana z AniShift przepadła",
        NoticeCode.AHEAD: "MAL ma już {progress} · nic nie zmieniono",
        NoticeCode.CHANGED_ON_MAL: "Tytuł zmieniono na MyAnimeList · zmiana z AniShift nie weszła",
        NoticeCode.ADJUSTED: "MyAnimeList zapisał inną wartość niż wysłana",
        NoticeCode.QUEUE_DAMAGED: "Plik czekających zmian był uszkodzony · sprawdź ostatnie na MyAnimeList",
    }
)
"""One sentence for every notice, filled with the progress on MAL."""


def notice_sentence(notice: Notice) -> str:
    """Return the sentence of *notice* without the title it concerns."""
    return _NOTICES[notice.code].format(progress=notice.progress)


def notice_text(notice: Notice) -> str:
    """Return the sentence of *notice*, starting with the title it concerns."""
    sentence: str = notice_sentence(notice)
    return sentence if notice.title is None else f"{notice.title.name} · {sentence}"


def login_text(waiting: int) -> str:
    """Return the sentence that asks for a new sign-in while *waiting* changes cannot be sent."""
    return f"Zaloguj się ponownie do MyAnimeList · czekające zmiany: {waiting}"


def other_account_text(waiting: int) -> str:
    """Return the sentence about *waiting* changes that belong to another account than the signed-in one."""
    return f"Czekają zmiany z innego konta MyAnimeList · nic nie jest wysyłane: {waiting}"
