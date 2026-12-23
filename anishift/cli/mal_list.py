"""The ``anishift list`` commands: results as JSON on stdout, one sentence about a problem on stderr."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from types import MappingProxyType
from typing import TYPE_CHECKING, Annotated, Final, Literal, NoReturn

import typer

from anishift.cli.exit_codes import EXIT_CANCELLED, EXIT_REFUSED
from anishift.errors import AniShiftError
from anishift.utils.logger import get_logger

if TYPE_CHECKING:
    from anishift.platform.local_control import ControlClient

__all__ = ["KindName", "StatusName", "list_app"]

list_app = typer.Typer(help="Read and change the MyAnimeList list; results are JSON.", no_args_is_help=True)

logger = get_logger(__name__)

# ── Constants ─────────────────────────────────────────────────────────────────

KindName = Literal["anime", "manga"]
"""The two MyAnimeList lists, as a plain alias, because Typer cannot read a ``type`` statement."""

StatusName = Literal["current", "completed", "on_hold", "dropped", "planned"]
"""Places of an entry on a list."""

_READ_WAIT_S: Final[float] = 600.0
"""Longest wait for one reading of the list; MAL gets one request per second."""

_LOGIN_WAIT_S: Final[float] = 330.0
"""Longest wait for a sign-in, a little above the 300 s the resident gives the browser."""

_PROGRESS: Final[re.Pattern[str]] = re.compile(r"[+-]?\d+")
"""A number of episodes or chapters, or a signed step from the current one."""

_OFFLINE_REASONS: Final[frozenset[str]] = frozenset({"paused", "unavailable", "login_required", "login_running"})
"""Refused readings after which the stored copy is still worth using."""

_REMOVE_REFUSED: Final[str] = "Removing an entry also loses its dates and notes on MyAnimeList; repeat with --yes"
"""Sentence stated for a removal without its confirmation."""

_WAITING: Final[str] = "The change is saved, but MyAnimeList gets it only after a new sign-in"
"""Sentence stated after a change that cannot be sent now."""

_NEEDS_LOGIN: Final[frozenset[str]] = frozenset({"signed_out", "login_required"})
"""Connections with which a saved change waits for the owner."""

_HINTS: Final[Mapping[str, str]] = MappingProxyType(
    {
        "signed_out": "Run `anishift list login`",
        "login_required": "Run `anishift list login`; waiting changes stay saved",
        "client_id_missing": "Set ANISHIFT_MAL_CLIENT_ID in .env and run `anishift watch stop` to restart the resident",
        "other_account": "`anishift list logout --yes` drops those changes; then sign in again",
        "changes_waiting": "`anishift list logout --yes` drops them",
    }
)
"""Next step for a refusal the owner can resolve."""

_KIND: Final = typer.Option("--kind", help="Which list.")
"""Option that every command about one list shares, because anime and manga numbers overlap."""

_ID: Final = typer.Argument(help="MyAnimeList number of the title.", min=1)
"""Argument of every command about one title."""


# ── Commands ──────────────────────────────────────────────────────────────────


@list_app.command("login")
def login() -> None:
    """Sign in to MyAnimeList in the browser."""
    try:
        with _resident() as client:
            _print(client.call("list_login", timeout_s=_LOGIN_WAIT_S))
    except KeyboardInterrupt:
        with _resident() as client:
            client.call("list_login_cancel")
        raise typer.Exit(EXIT_CANCELLED) from None


@list_app.command("logout")
def logout(
    yes: Annotated[bool, typer.Option("--yes", help="Drop the changes that still wait for MyAnimeList.")] = False,
) -> None:
    """Forget the sign-in and the copy of the list."""
    with _resident() as client:
        waiting: object = client.call("list_status").get("waiting")
        _print(client.call("list_logout", {"discard": waiting if yes else 0}, timeout_s=_READ_WAIT_S))


@list_app.command("status")
def status() -> None:
    """Show the connection, the age of both lists, waiting changes and notices."""
    with _resident() as client:
        _print(client.call("list_status"))


@list_app.command("show")
def show(
    kind: Annotated[KindName, _KIND] = "anime",
    status: Annotated[StatusName | None, typer.Option("--status", help="Only entries with this status.")] = None,
    search: Annotated[str, typer.Option("--search", help="Only titles with this text in any of their names.")] = "",
) -> None:
    """Show the list, read from MyAnimeList first when the copy is older than 5 minutes."""
    with _resident() as client:
        _freshen(client, kind)
        _print(client.call("list_show", {"kind": kind, "status": status, "search": search}))


@list_app.command("set")
def change(  # noqa: PLR0913, PLR0917 - one parameter for each field of an entry
    mal_id: Annotated[int, _ID],
    status: Annotated[StatusName | None, typer.Option("--status", help="New status.")] = None,
    score: Annotated[int | None, typer.Option("--score", min=0, max=10, help="Rating; 0 removes it.")] = None,
    progress: Annotated[
        str | None, typer.Option("--progress", metavar="N|+N|-N", help="Watched episodes or read chapters.")
    ] = None,
    volumes: Annotated[int | None, typer.Option("--volumes", min=0, help="Read volumes of a manga.")] = None,
    kind: Annotated[KindName, _KIND] = "anime",
) -> None:
    """Change one entry; the full number of episodes completes it, and +N on a title not watched now resumes it."""
    edit: dict[str, object] = {"status": status, "score": score, "volumes": volumes, **_progress(progress)}
    if all(value is None for value in edit.values()):
        message: str = "Name at least one of --status, --score, --progress and --volumes"
        raise typer.BadParameter(message)
    with _resident() as client:
        _freshen(client, kind)
        _print_change(client.call("list_change", {"kind": kind, "mal_id": mal_id, "edit": edit}))


@list_app.command("add")
def add(
    mal_id: Annotated[int, _ID],
    status: Annotated[StatusName, typer.Option("--status", help="Status of the new entry.")] = "planned",
    kind: Annotated[KindName, _KIND] = "anime",
) -> None:
    """Add one title to the list."""
    with _resident() as client:
        _freshen(client, kind)
        payload: dict[str, object] = {"kind": kind, "mal_id": mal_id, "edit": {"status": status}}
        _print_change(client.call("list_add", payload, timeout_s=_READ_WAIT_S))


@list_app.command("remove")
def remove(
    mal_id: Annotated[int, _ID],
    yes: Annotated[bool, typer.Option("--yes", help="Confirm the removal.")] = False,
    kind: Annotated[KindName, _KIND] = "anime",
) -> None:
    """Remove one title from the list."""
    if not yes:
        typer.echo(_REMOVE_REFUSED, err=True)
        raise typer.Exit(EXIT_REFUSED)
    with _resident() as client:
        _freshen(client, kind)
        _print_change(client.call("list_remove", {"kind": kind, "mal_id": mal_id}))


@list_app.command("find")
def find(
    text: Annotated[str, typer.Argument(help="Part of a title, at least 3 characters.")],
    kind: Annotated[KindName, _KIND] = "anime",
) -> None:
    """Search all titles of MyAnimeList."""
    with _resident() as client:
        _print(client.call("list_find", {"kind": kind, "text": text}, timeout_s=_READ_WAIT_S))


@list_app.command("refresh")
def refresh() -> None:
    """Read both lists from MyAnimeList now."""
    with _resident() as client:
        _print(client.call("list_refresh", timeout_s=_READ_WAIT_S))


# ── Resident ──────────────────────────────────────────────────────────────────


@contextmanager
def _resident() -> Iterator[ControlClient]:
    from anishift.cli.control import open_control  # noqa: PLC0415 - keep the transport lazy
    from anishift.cli.watch import watch_state_dir  # noqa: PLC0415 - keep the watch loop lazy

    client: ControlClient | None = None
    try:
        client = open_control(watch_state_dir())
        yield client
    except (AniShiftError, OSError) as problem:
        _refuse(problem)
    finally:
        if client is not None:
            client.close()


def _freshen(client: ControlClient, kind: str) -> None:
    from anishift.platform.local_control import ControlError  # noqa: PLC0415 - keep the transport lazy

    lists: object = client.call("list_status").get("lists")
    known: list[Mapping[str, object]] = (
        [item for item in lists if isinstance(item, Mapping)] if isinstance(lists, list) else []
    )
    state: Mapping[str, object] = next((item for item in known if item.get("kind") == kind), {})
    if not state.get("stale"):
        return
    try:
        client.call("list_refresh", {"kinds": [kind]}, timeout_s=_READ_WAIT_S)
    except ControlError as problem:
        if problem.reason not in _OFFLINE_REASONS or state.get("read_at") is None:
            raise
        typer.echo(f"{_sentence(problem)}; using the copy read at {state['read_at']}", err=True)


def _refuse(problem: AniShiftError | OSError) -> NoReturn:
    logger.warning("List command refused", error_class=type(problem).__name__)
    typer.echo(_sentence(problem), err=True)
    for key in _facts(problem):
        if key in _HINTS:
            typer.echo(f"  {_HINTS[key]}", err=True)
    raise typer.Exit(EXIT_REFUSED) from problem


def _sentence(problem: AniShiftError | OSError) -> str:
    from anishift.application.events import sanitize_event_message  # noqa: PLC0415 - pure application helper

    facts: str = ", ".join(f"{key}: {value}" for key, value in _details(problem).items())
    text: str = f"{problem} ({facts})" if facts else str(problem)
    return sanitize_event_message(text) or ""


def _facts(problem: AniShiftError | OSError) -> tuple[str, ...]:
    reason: object = getattr(problem, "reason", "")
    return tuple(value for value in (reason, _details(problem).get("cause")) if isinstance(value, str))


def _details(problem: AniShiftError | OSError) -> Mapping[str, object]:
    return problem.context.details if isinstance(problem, AniShiftError) else {}


# ── Values ────────────────────────────────────────────────────────────────────


def _progress(text: str | None) -> dict[str, object]:
    if text is None:
        return {}
    if _PROGRESS.fullmatch(text) is None:
        message: str = "--progress takes a number, or +N or -N to move the current one"
        raise typer.BadParameter(message)
    return {"step" if text[0] in "+-" else "progress": int(text)}


def _print_change(result: Mapping[str, object]) -> None:
    _print(result)
    connection: object = result.get("connection")
    if isinstance(connection, str) and connection in _NEEDS_LOGIN and result.get("waiting"):
        typer.echo(f"{_WAITING}\n  {_HINTS[connection]}", err=True)


def _print(result: Mapping[str, object]) -> None:
    typer.echo(json.dumps(result, ensure_ascii=False))
