#!/usr/bin/env python3
"""Run a test command on changed test files without the git variables of a hook, so their git calls use their repo."""

import functools
import os
import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import PurePath
from typing import Final

# ── Constants ─────────────────────────────────────────────────────────────────

NAME: Final[str] = "changed-tests"
"""Name of the hook, which opens each line it writes to stderr."""

NO_SEPARATOR: Final[str] = f"{NAME}: end the command with -- before the files"
"""Line on stderr when the hook entry has no -- between the test command and the files."""

NO_COMMAND: Final[str] = f"{NAME}: no test command before --: write the test command before -- in the hook entry"
"""Line on stderr when the hook entry has no test command before --."""

PLACEHOLDERS: Final[dict[str, Callable[[str], str]]] = {
    "{file}": lambda file: file,
    "{dir}": lambda file: str(PurePath(file).parent),
    "{name}": lambda file: PurePath(file).name,
    "{stem}": lambda file: PurePath(file).stem,
}
"""Fields that make the command run once per file, each mapped to the part of the file path it inserts."""

# ── Environment ───────────────────────────────────────────────────────────────


# jscpd:ignore-start
@functools.cache
def _local_git_variables() -> frozenset[str]:
    listed: subprocess.CompletedProcess[str] = subprocess.run(
        ["git", "rev-parse", "--local-env-vars"], capture_output=True, text=True, check=False
    )
    return frozenset(listed.stdout.split())


def hook_free_env() -> dict[str, str]:
    """Return the environment without the git variables of the running hook, so a test's git calls use its own repo."""
    local: frozenset[str] = _local_git_variables()
    return {
        name: value for name, value in os.environ.items() if name not in local and not name.startswith("PRE_COMMIT_")
    }


# jscpd:ignore-end

# ── Placeholders ──────────────────────────────────────────────────────────────


def _fill(command: Sequence[str], file: str) -> list[str]:
    filled: list[str] = []
    for part in command:
        for field, value in PLACEHOLDERS.items():
            part = part.replace(field, value(file))
        filled.append(part)
    return filled


# ── Command line ──────────────────────────────────────────────────────────────


def main(argv: Sequence[str]) -> int:
    """Run the command before the last -- on the files after it; return 1 on a failed run, 2 on a missing part."""
    if "--" not in argv:
        print(NO_SEPARATOR, file=sys.stderr)
        return 2
    split: int = len(argv) - 1 - list(reversed(argv)).index("--")
    command: list[str] = list(argv[:split])
    files: list[str] = list(argv[split + 1 :])
    if not command:
        print(NO_COMMAND, file=sys.stderr)
        return 2
    if not files:
        return 0
    env: dict[str, str] = hook_free_env()
    command[0] = shutil.which(command[0]) or command[0]
    if any(field in part for part in command for field in PLACEHOLDERS):
        runs: list[list[str]] = [_fill(command, file) for file in files]
    else:
        runs = [[*command, *(file if PurePath(file).is_absolute() else f"./{file}" for file in files)]]
    codes: list[int] = [subprocess.run(run, check=False, env=env).returncode for run in runs]
    return 1 if any(codes) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
