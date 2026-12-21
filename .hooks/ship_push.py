"""Refuse a push to the default branch, a tag or a branch outside <type>/<slug>, because a change enters by a PR."""

import os
import re
import subprocess
import sys
from typing import Final

# ── Constants ─────────────────────────────────────────────────────────────────

TYPES: Final[tuple[str, ...]] = (
    "feat",
    "fix",
    "perf",
    "refactor",
    "test",
    "docs",
    "build",
    "ci",
    "revert",
)
"""The commit types, which also start a branch name."""

BRANCH_NAME: Final[re.Pattern[str]] = re.compile(rf"(?:{'|'.join(TYPES)})/[a-z0-9][a-z0-9-]*")
"""The pattern of a branch name: a commit type, a slash and a slug of lowercase letters, digits and hyphens."""

HEADS: Final[str] = "refs/heads/"
"""The prefix of the ref of a branch."""

TAGS: Final[str] = "refs/tags/"
"""The prefix of the ref of a tag."""

DEFAULT_BRANCH: Final[str] = "main"
"""The default branch when the remote names none."""

DEFAULT_REMOTE: Final[str] = "origin"
"""The remote whose default branch the check reads."""

# jscpd:ignore-start
SHIP_LINE: Final[str] = "Use the ship skill: load it and follow its path (branch, pull request, `ship.py merge`)."
"""Line of a refusal by the ship path, which points the agent to the change path."""
# jscpd:ignore-end

# ── Input ─────────────────────────────────────────────────────────────────────


# jscpd:ignore-start
def git_output(*args: str) -> str:
    """Return the stripped output of a git command, or an empty string when it fails."""
    run: subprocess.CompletedProcess[bytes] = subprocess.run(["git", *args], capture_output=True, check=False)
    return run.stdout.decode("utf-8", errors="replace").strip() if run.returncode == 0 else ""


def default_branch() -> str:
    """Return the default branch that the remote names, or DEFAULT_BRANCH when it names none."""
    ref: str = git_output("symbolic-ref", "--short", f"refs/remotes/{DEFAULT_REMOTE}/HEAD")
    return ref.split("/", 1)[1] if "/" in ref else DEFAULT_BRANCH


# jscpd:ignore-end


def pushed_refs(stdin: str) -> list[str]:
    """Return the remote refs that a push updates, from the git input or from the one ref that prek passes."""
    refs: list[str] = []
    for line in stdin.splitlines():
        parts: list[str] = line.split()
        if len(parts) == 4 and set(parts[1]) != {"0"}:
            refs.append(parts[2])
    if refs or stdin.strip():
        return refs
    ref: str = os.environ.get("PRE_COMMIT_REMOTE_BRANCH", "")
    if not ref:
        return []
    return [ref if ref.startswith("refs/") else HEADS + ref]


# ── Rules ─────────────────────────────────────────────────────────────────────


def check_branch_name(name: str) -> list[str]:
    """Return an error for a branch name that is not <type>/<slug>."""
    if BRANCH_NAME.fullmatch(name):
        return []
    return [
        (
            f"branch: {name!r} is not <type>/<slug>: start a new branch "
            f"named like 'fix/missing-file-error', with a type from {', '.join(TYPES)}"
        )
    ]


def check_ref(ref: str, default: str) -> list[str]:
    """Return the errors of one pushed ref: the default branch, a tag or a branch with a wrong name."""
    if ref == HEADS + default:
        return [
            (
                f"push: the push updates {default!r}, which changes only through a merged pull request: "
                "push your branch and open a pull request"
            )
        ]
    if ref.startswith(TAGS):
        return [
            (
                f"push: the push sends the tag {ref!r}, and a tag is a published release identifier that must never "
                "move, so a person or the release procedure of the repository creates it: push the branch only"
            )
        ]
    if ref.startswith(HEADS):
        return check_branch_name(ref.removeprefix(HEADS))
    return []


# ── Command line ──────────────────────────────────────────────────────────────


def main() -> int:
    """Check the pushed refs and return 1 on any error."""
    stdin: str = sys.stdin.read() if sys.stdin is not None and not sys.stdin.isatty() else ""
    refs: list[str] = pushed_refs(stdin)
    default: str = default_branch() if refs else DEFAULT_BRANCH
    errors: list[str] = [error for ref in refs for error in check_ref(ref, default)]
    if not errors:
        return 0
    for error in errors:
        print(error, file=sys.stderr)
    print(SHIP_LINE, file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
