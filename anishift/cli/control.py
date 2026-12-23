"""Thin client of the resident, shared by the technical commands and the future panel."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from anishift.platform.local_control import (
    TOO_MANY_CONNECTIONS,
    ControlClient,
    ControlError,
    InstanceRecord,
    connect,
    connect_or_start,
    read_instance,
)
from anishift.utils.logger import get_logger

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

__all__ = ["ResidentStatus", "open_control", "resident_status"]

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class ResidentStatus:
    """Whether a resident answered, and the identifier it reported."""

    running: bool
    pid: int | None


def open_control(state_dir: Path) -> ControlClient:
    """Reach the resident of *state_dir*, starting one without a window when none runs."""
    from anishift.cli.watch import spawn_resident  # noqa: PLC0415 - keep the process launch lazy

    def start() -> None:
        """Start the resident and drop the handle; its life is not tied to this process."""
        spawn_resident()

    return connect_or_start(state_dir, spawn=start)


def resident_status(state_dir: Path) -> ResidentStatus:
    """Report whether a resident answers, without ever starting one."""
    client: ControlClient | None = connect(state_dir)
    if client is None:
        return ResidentStatus(running=False, pid=None)
    try:
        answer: Mapping[str, object] = client.call("status")
    except ControlError as problem:
        if problem.reason != TOO_MANY_CONNECTIONS:
            return ResidentStatus(running=False, pid=None)
        recorded: InstanceRecord | None = read_instance(state_dir)
        return ResidentStatus(running=True, pid=None if recorded is None else recorded.pid)
    finally:
        client.close()
    reported: object = answer.get("pid")
    return ResidentStatus(running=True, pid=reported if isinstance(reported, int) else None)
