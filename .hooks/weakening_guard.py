"""Print the signals of weakened tests and checks in a commit range, so each gets a reason; a signal never fails."""

import argparse
import ast
import difflib
import fnmatch
import io
import os
import re
import subprocess
import sys
import tokenize
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path, PurePath, PurePosixPath
from typing import Final, NamedTuple, TypeIs

# ── Constants ─────────────────────────────────────────────────────────────────

# jscpd:ignore-start
BASE_VARIABLE: Final[str] = "PRE_COMMIT_FROM_REF"
"""Environment variable in which prek run --from-ref passes the base of the range."""
# jscpd:ignore-end

HEAD_VARIABLE: Final[str] = "PRE_COMMIT_TO_REF"
"""Environment variable in which prek run --to-ref passes the end of the range."""

HEAD: Final[str] = "HEAD"
"""End of the range when HEAD_VARIABLE is unset."""

SUMMARY_VARIABLE: Final[str] = "GITHUB_STEP_SUMMARY"
"""Environment variable in which GitHub Actions passes the file of the job summary."""

HOOK_CONFIG: Final[str] = ".pre-commit-config.yaml"
"""Name of the hook configuration file, whose entries name the check scripts."""

HOOK_COPIES: Final[str] = ".hooks/"
"""Folder with the copies of the guards and of the modules that they import."""

CHECK_PATTERNS: Final[tuple[str, ...]] = (
    ".github/workflows/*",
    HOOK_CONFIG,
    f"{HOOK_COPIES}*",
    ".lint.toml",
    "ruff.toml",
    "mypy.ini",
    ".rumdl.toml",
    ".shellcheckrc",
)
"""Path patterns of the CI workflows, the hooks and the lint settings; every change to them is a signal."""

HOOK_ENTRY_LINE: Final[re.Pattern[str]] = re.compile(r"^\s*(?:-\s+)?entry:\s*(.+)$")
"""Pattern of an entry line in the hook configuration."""

TEST_DIRS: Final[frozenset[str]] = frozenset({"test", "tests", "__tests__", "spec", "specs"})
"""Directory names that make every file below them a test."""

TEST_INFIXES: Final[tuple[str, ...]] = (".test.", ".spec.")
"""File name infixes .test. and .spec. of the JavaScript and TypeScript test conventions."""

TEST_CONFIG_NAMES: Final[tuple[str, ...]] = (
    "pyproject.toml",
    "pytest.ini",
    "tox.ini",
    "setup.cfg",
    "package.json",
    "bunfig.toml",
    "nextest.toml",
    "vitest.config.*",
    "vitest.workspace.*",
    "jest.config.*",
    "playwright*.config.*",
)
"""File name patterns of test runner configuration files."""

PY_SUFFIXES: Final[frozenset[str]] = frozenset({".py"})
"""File extensions of Python tests."""

JS_SUFFIXES: Final[frozenset[str]] = frozenset({".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts"})
"""File extensions of JavaScript and TypeScript tests."""

LANGUAGE_BY_SUFFIX: Final[dict[str, str]] = {
    **dict.fromkeys(PY_SUFFIXES, "py"),
    **dict.fromkeys(JS_SUFFIXES, "ts"),
    ".rs": "rs",
}
"""Language code of a test file, keyed by its extension."""

SKIPPED_TEST: Final[re.Pattern[str]] = re.compile(
    r"@pytest\.mark\.(skip|skipif|xfail)\b|\bpytest\.(skip|xfail|importorskip)\s*\(|mark\.(skip|xfail)\b"
    r"|@unittest\.(skip|skipIf|skipUnless|expectedFailure)\b|\.skipTest\s*\(|\bSkipTest\b"
    r"|\b(it|test|describe|suite|bench)(\.\w+)*\.(only|skip|todo|fixme|fails|fail|skipIf|runIf)\b"
    r"|\b(x(?:it|test|describe)|f(?:it|describe))\s*\(|#\[\s*ignore\b|cfg_attr\([^)]*\bignore\b"
)
"""Pattern of a marker that skips a test, expects it to fail or focuses on it."""

RETRY_TEST: Final[re.Pattern[str]] = re.compile(
    r"@pytest\.mark\.flaky|@flaky\b|\bretryTimes\s*\(|\bretry\s*:\s*\d|\bretries\s*:\s*\d|\.retries\s*\("
    r"|--reruns|--retries"
)
"""Pattern of a retry or flaky marker in a test file."""

RETRY_CONFIG: Final[re.Pattern[str]] = re.compile(
    r"\breruns?\b|\bretries\b|\bretry\b|only_rerun|\bflaky\b", re.IGNORECASE
)
"""Pattern of a retry setting in a configuration file."""

IGNORE_FAILURE: Final[re.Pattern[str]] = re.compile(
    r"continue-on-error\s*:\s*true|\|\|\s*(true|exit 0|:)\s*$|allow_failure|passWithNoTests|--exit-zero|\bset \+e\b"
    r"|\bSKIP\s*[:=]"
)
"""Pattern of a setting that lets a failing step pass."""

NARROWING_OPTION: Final[re.Pattern[str]] = re.compile(
    r"(^|[\s\"'=\[])-m\s|(^|[\s\"'=\[])-k\s|--ignore|--deselect|--cov-fail-under|-p\s*no:|--last-failed|--lf\b"
)
"""Pattern of a runner option that selects fewer tests or lowers a threshold."""

RUNNER_NAME: Final[re.Pattern[str]] = re.compile(
    r"\b(pytest|unittest|vitest|jest|playwright|nextest|cargo test|bun test|npm test|pnpm test|prek|mypy|pyright|ruff"
    r"|test\.sh|check\.py)\b"
)
"""Pattern of a tool name; fewer mentions of it mean a removed check."""

PYTHON_SILENCERS: Final[dict[str, str]] = {
    "ruff in a file": r"#\s*(?:ruff|flake8)\s*:\s*(?:noqa|disable|ignore|file-ignore|isort)",
    "mypy in a file": r"#\s*mypy:\s*[\w-]+\s*(?:[=,]|$)",
    "noqa": r"#\s*noqa\b",
    "type": r"#\s*type:\s*ignore",
    "layout": r"#\s*(?:fmt|yapf|isort)\s*:\s*\w",
}
"""Patterns of the comments that silence a rule in Python; silencer_reasons.py gives each one its right form."""

SHELL_SILENCERS: Final[dict[str, str]] = {
    "shellcheck": r"#\s*shellcheck\s.*\bdisable=",
    "zizmor": r"#\s*zizmor:\s*ignore",
}
"""Patterns of the silencers of shell scripts and of workflows, which hold shell commands."""

MARKDOWN_SILENCERS: Final[dict[str, str]] = {
    "rumdl": r"<!--\s*(?:rumdl|markdownlint)-(?:disable|configure)",
}
"""Patterns of the silencers of Markdown."""

SILENCERS: Final[dict[str, dict[str, str]]] = {
    **dict.fromkeys((".py", ".pyi"), PYTHON_SILENCERS),
    **dict.fromkeys((".sh", ".bash", ".zsh", ".ksh", ".yml", ".yaml"), SHELL_SILENCERS),
    ".md": MARKDOWN_SILENCERS,
}
"""Silencers by file ending; a file without an ending that starts with #! is a shell script."""

MARKDOWN_CODE: Final[re.Pattern[str]] = re.compile(
    r"^[ \t>]*(`{3,}|~{3,}).*?(?:^[ \t>]*\1|\Z)|(?<!`)(`+)(?!`).+?(?<!`)\2(?!`)", re.DOTALL | re.MULTILINE
)
"""Code blocks and inline code, where a silencer is an example."""

HUNK: Final[re.Pattern[str]] = re.compile(r"@@ -\S+ \+(\d+)")
"""Pattern of the line that opens a part of a diff; the number of its first new line is a group."""

HOOK_ID: Final[re.Pattern[str]] = re.compile(r"^\s*-\s*id\s*:")
"""Pattern of the line that starts a hook in the hook configuration."""

TOML_SECTION: Final[re.Pattern[str]] = re.compile(r"pytest|coverage|nextest|profile|test", re.IGNORECASE)
"""Pattern of the name of a TOML, INI or CFG section that holds test configuration."""

TOML_KEYS: Final[frozenset[str]] = frozenset(
    {
        "addopts",
        "testpaths",
        "python_files",
        "python_classes",
        "python_functions",
        "norecursedirs",
        "fail_under",
        "omit",
        "exclude",
        "exclude_lines",
        "exclude_also",
        "include",
        "source",
        "xfail_strict",
        "strict_xfail",
        "strict",
        "strict_markers",
        "strict_config",
        "filterwarnings",
        "retries",
        "default-filter",
        "filter",
        "threshold",
    }
)
"""Keys that configure tests in TOML, INI and CFG files."""

JS_KEYS: Final[frozenset[str]] = frozenset(
    {
        "testMatch",
        "testRegex",
        "testPathIgnorePatterns",
        "coveragePathIgnorePatterns",
        "coverageThreshold",
        "thresholds",
        "lines",
        "branches",
        "functions",
        "statements",
        "retries",
        "retry",
        "include",
        "exclude",
        "testIgnore",
        "testDir",
        "grep",
        "grepInvert",
        "forbidOnly",
        "passWithNoTests",
        "projects",
        "test",
    }
)
"""Keys that configure tests in JavaScript, TypeScript and JSON files."""

YAML_KEYS: Final[frozenset[str]] = frozenset(
    {"continue-on-error", "paths-ignore", "exclude", "retries", "retry", "timeout-minutes"}
)
"""Keys that configure tests in YAML files."""

INI_SUFFIXES: Final[frozenset[str]] = frozenset({".toml", ".ini", ".cfg"})
"""File extensions of configuration formats that have sections."""

JS_CONFIG_SUFFIXES: Final[frozenset[str]] = frozenset({".ts", ".js", ".mjs", ".cjs", ".mts", ".json"})
"""File extensions of configuration written in JavaScript, TypeScript or JSON."""

PYTEST_FILES: Final[frozenset[str]] = frozenset({"pytest.ini", "tox.ini"})
"""File names in which every section configures pytest."""

EXPECTED_DATA: Final[re.Pattern[str]] = re.compile(r"snap|snapshot|expected|golden|baseline", re.IGNORECASE)
"""Pattern of a path that holds expected test data."""

TS_TEST: Final[re.Pattern[str]] = re.compile(
    r"(?<![\w.])(?:it|test)(?:\.(?:only|skip|todo|fails|concurrent|sequential))*\s*\(\s*(['\"`])((?:\\.|(?!\1).)*)\1"
)
"""Pattern of a JavaScript or TypeScript test call; the quoted name is a group."""

TS_VALUE_ASSERT: Final[re.Pattern[str]] = re.compile(r"\bexpect\s*\(|\bassert(?:\.\w+)?\s*\(")
"""Pattern of a JavaScript or TypeScript assertion on a value; only its literals count as expected values."""

TS_ASSERT: Final[re.Pattern[str]] = re.compile(
    rf"{TS_VALUE_ASSERT.pattern}|\bexpectTypeOf\s*\(|\.toMatch(?:Inline)?Snapshot\s*\("
)
"""Pattern of a JavaScript or TypeScript assertion on a value, on a type or against a snapshot."""

RS_TEST: Final[re.Pattern[str]] = re.compile(
    r"#\[(?:tokio::)?(?:test|rstest)[^\]]*\]\s*(?:#\[[^\]]*\]\s*)*(?:pub\s+)?(?:async\s+)?fn\s+(\w+)"
)
"""Pattern of a Rust test function; its name is a group."""

RS_ASSERT: Final[re.Pattern[str]] = re.compile(r"\b(?:debug_)?assert(?:_eq|_ne|_matches)?!")
"""Pattern of a Rust assertion macro."""

ASSERT_LINE: Final[dict[str, re.Pattern[str]]] = {
    "ts": TS_VALUE_ASSERT,
    "rs": RS_ASSERT,
}
"""Assertion pattern of each language whose tests are compared line by line."""

PY_ASSERT_CALL: Final[re.Pattern[str]] = re.compile(r"assert|fail$|raises$|warns$")
"""Pattern of the name of a Python call that asserts."""

LITERAL: Final[re.Pattern[str]] = re.compile(
    r"\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`|\b\d\w*(?:\.\d\w*)?"
    r"|\b(?:true|false|True|False|None|null)\b"
)
"""Pattern of a literal in an assertion; a number may have digit separators and a type suffix, such as 1_000 or 3u32."""

LITERAL_PLACEHOLDER: Final[str] = "C"
"""Name that replaces each literal when assertions are compared by shape."""

INI_KEY: Final[re.Pattern[str]] = re.compile(r"^\s*([\w.\"-]+)\s*=")
"""Pattern of a TOML, INI or CFG line that sets a key; the key is a group."""

MAPPING_KEY: Final[re.Pattern[str]] = re.compile(r"^\s*-?\s*[\"']?([\w-]+)[\"']?\s*:")
"""Pattern of a YAML, JavaScript or JSON line that opens a key, quoted or not, before a colon."""

SIMILARITY_THRESHOLD: Final[float] = 0.8
"""Lowest body similarity at which a new test counts as an old test that moved."""

BRACE_WINDOW: Final[int] = 600
"""Largest distance in characters from a test name to its opening brace."""

QUOTE_LIMIT: Final[int] = 100
"""Number of characters of a line that a signal quotes."""

ASSERT_LIMIT: Final[int] = 80
"""Number of characters of an assertion that a signal quotes."""

SHORT_SHA: Final[int] = 7
"""Number of characters of a commit id that a signal shows."""

TITLE: Final[str] = "test weakening"
"""Prefix of each output line."""

ADVICE: Final[str] = "give each a reason line in the pull request description"
"""Instruction to the author for the signals."""

OWNER_ADVICE: Final[str] = "merge only on the owner's word, with a reason line in the pull request description"
"""Instruction to the author for a changed path that the owner guards."""

# ── Types ─────────────────────────────────────────────────────────────────────


@dataclass
class TestBody:
    """A test function with its file path, name, body text and assertions."""

    path: str
    name: str
    body: str
    asserts: list[str] = field(default_factory=list[str])


@dataclass
class Signal:
    """A signal with its file path, kind and a text that says what changed."""

    path: str
    kind: str
    reason: str


class Comment(NamedTuple):
    """Line of a file that may silence a rule: a comment of Python, or any line of another file."""

    line: int
    text: str


@dataclass
class ChangedFile:
    """Any file of the range, with the numbers of its added lines."""

    status: str
    old: str
    new: str
    added_lines: set[int] = field(default_factory=set[int])


@dataclass
class Change:
    """A file of the range that is a test, test configuration, check or owner path, with its diff lines."""

    status: str
    old: str
    new: str
    kind: str
    owned: bool = field(kw_only=True)
    removed: list[str] = field(default_factory=list[str])
    added: list[str] = field(default_factory=list[str])


class Diff(NamedTuple):
    """All files of the range, its test, configuration, check and owner files, and the lines added to the others."""

    files: list[ChangedFile]
    changes: list[Change]
    code_added: list[str]


class TestKey(NamedTuple):
    """File path and name that tell one test from the others."""

    path: str
    name: str


class TestPair(NamedTuple):
    """One test before and after the range, also under another name or path."""

    before: TestBody
    after: TestBody


class AssertionPair(NamedTuple):
    """Old and new assertion that differ only in a literal."""

    before: str
    after: str


class ConfigKey(NamedTuple):
    """Section and key that a configuration line falls under."""

    section: str
    key: str


class Report(NamedTuple):
    """Lines of the report as text and as Markdown."""

    text: list[str]
    markdown: list[str]


# ── Git ───────────────────────────────────────────────────────────────────────


def git(*args: str) -> str:
    """Return the standard output of a git command and raise when it fails."""
    completed: subprocess.CompletedProcess[str] = subprocess.run(
        ["git", *args], capture_output=True, check=True, text=True, errors="replace"
    )
    return completed.stdout


def read_blobs(specs: list[str]) -> dict[str, str]:
    """Return the content of each rev:path spec, an empty string for a missing one, using one git cat-file call."""
    if not specs:
        return {}
    completed: subprocess.CompletedProcess[bytes] = subprocess.run(
        ["git", "cat-file", "--batch"], input="\n".join(specs).encode() + b"\n", capture_output=True, check=True
    )
    output: bytes = completed.stdout
    position: int = 0
    result: dict[str, str] = {}
    for spec in specs:
        end: int = output.index(b"\n", position)
        header: list[bytes] = output[position:end].split()
        position = end + 1
        if header[-1] == b"missing":
            result[spec] = ""
            continue
        size: int = int(header[2])
        result[spec] = output[position : position + size].decode("utf-8", "replace")
        position += size + 1
    return result


# ── Changes ───────────────────────────────────────────────────────────────────


# jscpd:ignore-start
def is_test_file(path: PurePath) -> bool:
    """Tell whether the name of a file or of a folder above it marks a test."""
    if {part.lower() for part in path.parts} & TEST_DIRS:
        return True
    name: str = path.name.lower()
    stem: str = name.split(".")[0]
    return (
        name == "conftest.py"
        or stem.startswith("test_")
        or stem.endswith("_test")
        or any(infix in name for infix in TEST_INFIXES)
    )


# jscpd:ignore-end


def is_test_path(path: str, tests: tuple[str, ...]) -> bool:
    """Return whether a path is a test file by name convention or by one of the declared patterns."""
    return is_test_file(PurePosixPath(path)) or any(fnmatch.fnmatchcase(path, glob) for glob in tests)


def path_kind(path: str, tests: tuple[str, ...], scripts: set[str]) -> str:
    """Return the kind of a path: check, config, test, or an empty string for none."""
    if path in scripts or any(fnmatch.fnmatchcase(path, glob) for glob in CHECK_PATTERNS):
        return "check"
    if any(fnmatch.fnmatchcase(PurePosixPath(path).name, glob) for glob in TEST_CONFIG_NAMES):
        return "config"
    return "test" if is_test_path(path, tests) else ""


def entry_scripts(config: str) -> set[str]:
    """Return every word of the hook entries; a changed path among them is a script that a hook runs."""
    words: set[str] = set()
    for line in config.splitlines():
        if match := HOOK_ENTRY_LINE.prefixmatch(line):
            words |= {word.strip("\"'").removeprefix("./") for word in match[1].split()}
    return words


def changed_files(base: str, head: str) -> list[ChangedFile]:
    """Return the files of the range with their status and both paths."""
    raw: list[str] = git("diff", "--name-status", "-M", "-z", base, head).split("\0")
    files: list[ChangedFile] = []
    index: int = 0
    while index < len(raw) - 1:
        status: str = raw[index]
        has_two_paths: bool = status.startswith(("R", "C"))
        old: str = raw[index + 1]
        new: str = raw[index + 2] if has_two_paths else old
        index += 3 if has_two_paths else 2
        files.append(ChangedFile(status[0], old, new))
    return files


def changes(base: str, head: str, tests: tuple[str, ...], owner: tuple[str, ...]) -> Diff:
    """Return the files of the range, and the test, configuration, check and owner files with their diff lines."""
    files: list[ChangedFile] = changed_files(base, head)
    configs: dict[str, str] = read_blobs([f"{base}:{HOOK_CONFIG}", f"{head}:{HOOK_CONFIG}"])
    scripts: set[str] = {word for text in configs.values() for word in entry_scripts(text)}
    found: list[Change] = []
    for file in files:
        kind: str = path_kind(file.new, tests, scripts) or path_kind(file.old, tests, scripts)
        owned: bool = any(fnmatch.fnmatchcase(path, glob) for path in (file.old, file.new) for glob in owner)
        if kind or owned:
            found.append(Change(file.status, file.old, file.new, kind, owned=owned))
    code_added: list[str] = []
    text: str = git(
        "-c",
        "core.quotePath=false",
        "diff",
        "-U0",
        "-M",
        "--no-color",
        "--no-ext-diff",
        "--no-textconv",
        "--src-prefix=a/",
        "--dst-prefix=b/",
        base,
        head,
    )
    by_new: dict[str, Change] = {change.new: change for change in found}
    by_old: dict[str, Change] = {change.old: change for change in found}
    added_lines: dict[str, set[int]] = {file.new: file.added_lines for file in files}
    current: Change | None = None
    numbers: set[int] = set()
    number: int = 0
    header: bool = False
    # Not splitlines, which also splits at a form feed and loses count of the lines.
    for line in text.split("\n"):
        if hunk := HUNK.prefixmatch(line):
            header = False
            number = int(hunk[1])
        elif line.startswith("diff --git "):
            header = True
            current = None
            numbers = set()
        elif header:
            if line.startswith("--- a/"):
                current = by_old.get(line[6:].rstrip("\t"))
            elif line.startswith("+++ b/"):
                current = by_new.get(line[6:].rstrip("\t")) or current
                numbers = added_lines.get(line[6:].rstrip("\t"), numbers)
        elif line.startswith("+"):
            (current.added if current else code_added).append(line[1:])
            numbers.add(number)
            number += 1
        elif current and line.startswith("-"):
            current.removed.append(line[1:])
    return Diff(files, found, code_added)


# ── Tests ─────────────────────────────────────────────────────────────────────


def _is_assert(node: ast.AST) -> bool:
    if isinstance(node, ast.Assert):
        return True
    if isinstance(node, ast.Call):
        func: ast.expr = node.func
        name: str = func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else ""
        return bool(PY_ASSERT_CALL.prefixmatch(name))
    return False


def py_tests(path: str, source: str) -> list[TestBody]:
    """Return the tests of a Python file, or none when the file does not parse."""
    try:
        tree: ast.Module = ast.parse(source)
    except SyntaxError, ValueError:
        return []
    found: list[TestBody] = []

    def walk(nodes: list[ast.stmt], prefix: str) -> None:
        """Add the test functions of the nodes, and of the classes among them, to found."""
        for node in nodes:
            if isinstance(node, ast.ClassDef):
                walk(node.body, f"{prefix}{node.name}.")
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test"):
                asserts: list[str] = [ast.unparse(item) for item in ast.walk(node) if _is_assert(item)]
                body: str = "\n".join(ast.unparse(item) for item in node.body)
                found.append(TestBody(path, prefix + node.name, body, asserts))

    walk(tree.body, "")
    return found


def _block(source: str, start: int) -> str:
    open_at: int = source.find("{", start, start + BRACE_WINDOW)
    if open_at < 0:
        return ""
    depth: int = 0
    for position in range(open_at, len(source)):
        if source[position] == "{":
            depth += 1
        elif source[position] == "}":
            depth -= 1
            if depth == 0:
                return source[open_at : position + 1]
    return source[open_at:]


def text_tests(path: str, source: str, language: str) -> list[TestBody]:
    """Return the tests of a TypeScript, JavaScript or Rust file, found by pattern and by counting braces."""
    pattern, asserts = (TS_TEST, TS_ASSERT) if language == "ts" else (RS_TEST, RS_ASSERT)
    found: list[TestBody] = []
    seen: Counter[str] = Counter()
    for match in pattern.finditer(source):
        name: str = match[2] if language == "ts" else match[1]
        seen[name] += 1
        key: str = name if seen[name] == 1 else f"{name}#{seen[name]}"
        body: str = _block(source, match.end())
        lines: list[str] = [line.strip() for line in body.splitlines() if asserts.search(line)]
        found.append(TestBody(path, key, re.sub(r"\s+", " ", body), lines))
    return found


def tests_of(path: str, source: str) -> list[TestBody]:
    """Return the tests of a file whose language is known and whose source is not empty."""
    language: str | None = LANGUAGE_BY_SUFFIX.get(PurePosixPath(path).suffix)
    if not source or not language:
        return []
    return py_tests(path, source) if language == "py" else text_tests(path, source, language)


def body_similarity(first: str, second: str) -> float:
    """Return the similarity of two test bodies from 0 to 1, or 0 when a quick estimate is below the threshold."""
    matcher: difflib.SequenceMatcher[str] = difflib.SequenceMatcher(None, first, second, autojunk=False)
    if matcher.real_quick_ratio() >= SIMILARITY_THRESHOLD and matcher.quick_ratio() >= SIMILARITY_THRESHOLD:
        return matcher.ratio()
    return 0.0


# ── Expectations ──────────────────────────────────────────────────────────────


class _BlankLiterals(ast.NodeTransformer):
    """Node transformer that swaps each literal for one name, so assertions that differ only in values compare equal."""

    def visit_Constant(self, node: ast.Constant) -> ast.AST:
        """Return the placeholder name in place of a constant."""
        return ast.Name(id=LITERAL_PLACEHOLDER, ctx=ast.Load())

    def visit_JoinedStr(self, node: ast.JoinedStr) -> ast.AST:
        """Return the placeholder name in place of an f-string."""
        return ast.Name(id=LITERAL_PLACEHOLDER, ctx=ast.Load())


def assertion_shape(text: str) -> str:
    """Return an assertion text with each literal replaced by the placeholder name."""
    try:
        return ast.unparse(_BlankLiterals().visit(ast.parse(text)))
    except SyntaxError, ValueError:
        return re.sub(r"\s+", "", LITERAL.sub(LITERAL_PLACEHOLDER, text))


def changed_expectations(old: list[str], new: list[str]) -> list[AssertionPair]:
    """Return the old and new assertion of each pair that has the same shape and a different literal."""
    gone: list[str] = list((Counter(old) - Counter(new)).elements())
    came: list[str] = list((Counter(new) - Counter(old)).elements())
    pairs: list[AssertionPair] = []
    for before in gone:
        shape: str = assertion_shape(before)
        match: str | None = next((after for after in came if assertion_shape(after) == shape), None)
        if match is not None:
            came.remove(match)
            pairs.append(AssertionPair(before, match))
    return pairs


def value_follows_code(before: str, after: str, code_text: str) -> str:
    """Return a phrase that says whether each new literal of an assertion also appears in lines added to other files."""
    new: set[str] = set(LITERAL.findall(after)) - set(LITERAL.findall(before))
    texts: set[str] = {value.strip("\"'`") for value in new} - {""}
    if not code_text:
        return "product code unchanged"
    if texts and all(text in code_text for text in texts):
        return "new value appears in the code diff"
    return "new value not in the code diff"


# ── Silencers ─────────────────────────────────────────────────────────────────


def comments(suffix: str, text: str) -> list[Comment]:
    """Return the comments of Python, or every line of another file, without the examples in code of Markdown."""
    text = text.removeprefix("\N{ZERO WIDTH NO-BREAK SPACE}")
    if suffix in {".py", ".pyi"}:
        try:
            return [
                Comment(token.start[0], token.string)
                for token in tokenize.generate_tokens(io.StringIO(text).readline)
                if token.type == tokenize.COMMENT
            ]
        except tokenize.TokenError, SyntaxError:
            # In code that Python cannot read every line counts, so a silencer does not hide behind the error.
            pass
    if suffix == ".md":
        text = MARKDOWN_CODE.sub(lambda code: "\n" * code[0].count("\n"), text)
    return [Comment(number, line) for number, line in enumerate(text.split("\n"), start=1)]


def may_silence(path: str) -> bool:
    """Return whether the name of a file allows a silencer; a copy of a guard is a check on its own."""
    suffix: str = PurePosixPath(path).suffix
    return (suffix in SILENCERS or not suffix) and not path.startswith(HOOK_COPIES)


def silencers(path: str, text: str) -> list[Comment]:
    """Return each line of a file that silences a rule, with its text from the silencer on."""
    suffix: str = PurePosixPath(path).suffix
    patterns: dict[str, str] = SILENCERS.get(suffix, SHELL_SILENCERS if text.startswith("#!") else {})
    if not patterns or not may_silence(path):
        return []
    silencer: re.Pattern[str] = re.compile("|".join(patterns.values()), re.IGNORECASE | re.MULTILINE)
    if not silencer.search(text):
        return []
    return [
        Comment(line, " ".join(comment[found.start() :].split()))
        for line, comment in comments(suffix, text)
        if (found := silencer.search(comment))
    ]


# ── Configuration ─────────────────────────────────────────────────────────────


def config_key(lines: list[str], index: int, suffix: str) -> ConfigKey:
    """Return the section and the key that the configuration line at the index falls under."""
    section: str = ""
    key: str = ""
    for line in lines[: index + 1]:
        stripped: str = line.strip()
        if suffix in INI_SUFFIXES:
            if stripped.startswith("[") and stripped.endswith("]"):
                section = stripped.strip("[]")
                key = ""
            elif match := INI_KEY.prefixmatch(line):
                key = match[1].strip('"')
        elif match := MAPPING_KEY.prefixmatch(line):
            key = match[1]
    return ConfigKey(section, key)


def is_watched_key(suffix: str, config: ConfigKey, path: str) -> bool:
    """Return whether a configuration key is one of the watched test settings."""
    if suffix in INI_SUFFIXES:
        in_section: bool = bool(TOML_SECTION.search(config.section)) or PurePosixPath(path).name in PYTEST_FILES
        return in_section and config.key in TOML_KEYS
    if suffix in (".yml", ".yaml"):
        return config.key in YAML_KEYS
    if suffix in JS_CONFIG_SUFFIXES:
        return config.key in JS_KEYS or config.key.startswith("test:")
    return False


def line_indexes(lines: list[str], wanted: list[str]) -> list[int]:
    """Return the index of each wanted line, matching repeated lines to successive occurrences."""
    pool: dict[str, list[int]] = {}
    for number, line in enumerate(lines):
        pool.setdefault(line, []).append(number)
    return [pool[line].pop(0) for line in wanted if pool.get(line)]


def _is_bare_string(node: object) -> TypeIs[ast.Expr]:
    return isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)


def code_only(source: str) -> str:
    """Return Python source without docstrings and bare strings, so prose that names a tool is not a check."""
    try:
        tree: ast.Module = ast.parse(source)
    except SyntaxError, ValueError:
        return source
    for node in ast.walk(tree):
        body: object = getattr(node, "body", None)
        if isinstance(body, list) and body and _is_bare_string(body[0]):
            body.pop(0)
        if isinstance(node, (ast.Module, ast.ClassDef)):
            node.body = [stmt for stmt in node.body if not _is_bare_string(stmt)]
    return ast.unparse(tree)


def _count_lines(text: str, pattern: re.Pattern[str]) -> int:
    return sum(1 for line in text.splitlines() if pattern.search(line))


# ── Signals ───────────────────────────────────────────────────────────────────


def lines_not_moved(lines: list[str], moved: Counter[str]) -> list[str]:
    """Return the lines that did not just move between files; each moved text cancels one line."""
    left: Counter[str] = Counter(line.strip() for line in lines) - moved
    kept: list[str] = []
    for line in lines:
        if left[line.strip()] > 0:
            left[line.strip()] -= 1
            kept.append(line)
    return kept


def silencer_signals(files: list[ChangedFile], base: str, head: str, content: dict[str, str]) -> list[Signal]:
    """Return a signal for each new silencer; one that moved or kept its text on a changed line is not new."""
    gone: Counter[str] = Counter()
    signals: list[Signal] = []
    came: list[tuple[str, Comment]] = []
    for file in files:
        before: list[Comment] = silencers(file.old, content.get(f"{base}:{file.old}", ""))
        after: list[Comment] = silencers(file.new, content.get(f"{head}:{file.new}", ""))
        old: Counter[str] = Counter(comment.text for comment in before)
        new: Counter[str] = Counter(comment.text for comment in after)
        gone += old - new
        left: Counter[str] = new - old
        # Of two silencers with one text the new one stands on an added line.
        for comment in sorted(after, key=lambda comment: (comment.line not in file.added_lines, comment.line)):
            if left[comment.text] > 0:
                left[comment.text] -= 1
                came.append((file.new, comment))
    for path, comment in came:
        if gone[comment.text] > 0:
            gone[comment.text] -= 1
        else:
            signals.append(Signal(path, "silenced_rule", f"line {comment.line}: `{comment.text[:QUOTE_LIMIT]}`"))
    return signals


def check_signal(change: Change) -> Signal:
    """Return the signal for a changed workflow, hook configuration, lint setting, hook script or owner path."""
    if change.status == "A":
        what: str = "added"
    elif change.status == "D":
        what = "deleted"
    elif change.old != change.new:
        what = f"renamed from {change.old}"
    else:
        what = f"{_count(len(change.added), 'line')} added, {len(change.removed)} removed"
    if change.owned:
        return Signal(change.new, "check_change", f"a path that the owner guards: {what}; {OWNER_ADVICE}")
    return Signal(
        change.new, "check_change", f"a workflow, the hook or lint settings or a script that a hook runs: {what}"
    )


def config_signals(change: Change, before: str, after: str, added: list[str], removed: list[str]) -> list[Signal]:
    """Return the signals for a changed test configuration or check file."""
    signals: list[Signal] = [check_signal(change)] if change.kind == "check" else []
    suffix: str = PurePosixPath(change.new).suffix
    keys: set[ConfigKey] = set()
    for lines, changed in ((before.splitlines(), removed), (after.splitlines(), added)):
        for index in line_indexes(lines, changed):
            config: ConfigKey = config_key(lines, index, suffix)
            if is_watched_key(suffix, config, change.new):
                keys.add(config)
    for section, key in sorted(keys):
        signals.append(Signal(change.new, "test_config", f"changed `{key}`" + (f" in [{section}]" if section else "")))
    code_before, code_after = (code_only(text) if suffix == ".py" else text for text in (before, after))
    for word in sorted(set(RUNNER_NAME.findall(code_before))):
        named: re.Pattern[str] = re.compile(rf"\b{re.escape(word)}\b")
        was: int = _count_lines(code_before, named)
        now: int = _count_lines(code_after, named)
        if now < was:
            signals.append(Signal(change.new, "removed_check", f"lines naming `{word}`: {was} -> {now}"))
    was_hooks: int = _count_lines(before, HOOK_ID)
    now_hooks: int = _count_lines(after, HOOK_ID)
    if now_hooks < was_hooks:
        signals.append(Signal(change.new, "removed_check", f"hook entries: {was_hooks} -> {now_hooks}"))
    return signals


def line_signals(change: Change, added: list[str]) -> list[Signal]:
    """Return a signal for each added line that skips a test, retries, ignores a failure or narrows the run."""
    signals: list[Signal] = []
    retry: re.Pattern[str] = RETRY_TEST if change.kind == "test" else RETRY_CONFIG
    for line in added:
        quoted: str = f"added `{line.strip()[:QUOTE_LIMIT]}`"
        if SKIPPED_TEST.search(line):
            signals.append(Signal(change.new, "skip", quoted))
        if retry.search(line):
            signals.append(Signal(change.new, "retry", quoted))
        if change.kind != "test" and IGNORE_FAILURE.search(line):
            signals.append(Signal(change.new, "ignore_failure", quoted))
        if change.kind != "test" and NARROWING_OPTION.search(line):
            signals.append(Signal(change.new, "test_config", f"narrowing option in `{line.strip()[:QUOTE_LIMIT]}`"))
    return signals


def expectation_signals(change: Change, added: list[str], removed: list[str], code_text: str) -> list[Signal]:
    """Return the signals for changed expected values in assertions and in expected data files."""
    signals: list[Signal] = []
    language: str | None = LANGUAGE_BY_SUFFIX.get(PurePosixPath(change.new).suffix)
    if language in ASSERT_LINE:
        pattern: re.Pattern[str] = ASSERT_LINE[language]
        pairs: list[AssertionPair] = changed_expectations(
            [line.strip() for line in removed if pattern.search(line)],
            [line.strip() for line in added if pattern.search(line)],
        )
        for before, after in pairs:
            reason: str = (
                f"`{before[:ASSERT_LIMIT]}` -> `{after[:ASSERT_LIMIT]}`, {value_follows_code(before, after, code_text)}"
            )
            signals.append(Signal(change.new, "changed_expectation", reason))
    if not language and change.status == "M" and removed and EXPECTED_DATA.search(change.new):
        signals.append(
            Signal(change.new, "changed_expectation", f"expected data: {_count(len(removed), 'line')} replaced")
        )
    if not language and change.status == "D" and EXPECTED_DATA.search(change.old):
        signals.append(Signal(change.old, "deleted_test", "expected data file deleted"))
    return signals


def pair_signals(
    old_tests: dict[TestKey, TestBody], new_tests: dict[TestKey, TestBody], code_text: str
) -> list[Signal]:
    """Return the signals for deleted tests, lost assertions and changed Python expectations."""
    signals: list[Signal] = []
    gone: list[TestBody] = [test for key, test in old_tests.items() if key not in new_tests]
    came: list[TestBody] = [test for key, test in new_tests.items() if key not in old_tests]
    moved: list[TestPair] = []
    unpaired: list[TestBody] = []
    for test in gone:
        short: str = test.name.split(".")[-1]
        twin: TestBody | None = next(
            (other for other in came if other.name.split(".")[-1] == short or (other.body and other.body == test.body)),
            None,
        )
        if twin is None:
            unpaired.append(test)
        else:
            came.remove(twin)
            moved.append(TestPair(test, twin))
    for test in unpaired:
        ratio, closest = max(
            ((body_similarity(test.body, other.body), other) for other in came),
            default=(0.0, None),
            key=lambda pair: pair[0],
        )
        if closest is None or ratio < SIMILARITY_THRESHOLD:
            gone_reason: str = f"`{test.name}` removed, closest new test body {ratio:.2f}"
            signals.append(Signal(test.path, "deleted_test", gone_reason))
        else:
            came.remove(closest)
            moved.append(TestPair(test, closest))
    kept: list[TestPair] = [
        TestPair(test, new_tests[key]) for key, test in old_tests.items() if key in new_tests
    ] + moved
    for before, after in kept:
        if len(after.asserts) < len(before.asserts):
            reason: str = f"`{after.name}`: {len(before.asserts)} -> {len(after.asserts)} assertions"
            signals.append(Signal(after.path, "fewer_assertions", reason))
        if LANGUAGE_BY_SUFFIX.get(PurePosixPath(after.path).suffix) == "py":
            for old_line, new_line in changed_expectations(before.asserts, after.asserts):
                reason = (
                    f"`{after.name}`: `{old_line[:ASSERT_LIMIT]}` -> `{new_line[:ASSERT_LIMIT]}`, "
                    f"{value_follows_code(old_line, new_line, code_text)}"
                )
                signals.append(Signal(after.path, "changed_expectation", reason))
    return signals


def analyse(base: str, head: str, tests: tuple[str, ...], owner: tuple[str, ...]) -> list[Signal]:
    """Return all signals of the range from base to head."""
    files, found, code_added = changes(base, head, tests, owner)
    code_text: str = "\n".join(code_added)
    read: list[ChangedFile | Change] = [file for file in files if may_silence(file.old) or may_silence(file.new)]
    read += found
    specs: list[str] = [f"{base}:{file.old}" for file in read if file.status != "A"]
    specs += [f"{head}:{file.new}" for file in read if file.status != "D"]
    content: dict[str, str] = read_blobs(list(dict.fromkeys(specs)))
    gone_all: Counter[str] = Counter(line.strip() for change in found for line in change.removed if line.strip())
    came_all: Counter[str] = Counter(line.strip() for change in found for line in change.added if line.strip())
    moved: Counter[str] = gone_all & came_all
    signals: list[Signal] = silencer_signals(files, base, head, content)
    old_tests: dict[TestKey, TestBody] = {}
    new_tests: dict[TestKey, TestBody] = {}
    for change in found:
        if change.owned and change.kind != "check":
            signals.append(check_signal(change))
        if not change.kind:
            continue
        before: str = content.get(f"{base}:{change.old}", "")
        after: str = content.get(f"{head}:{change.new}", "")
        added: list[str] = lines_not_moved(change.added, moved)
        removed: list[str] = lines_not_moved(change.removed, moved)
        signals += line_signals(change, added)
        if change.kind != "test":
            signals += config_signals(change, before, after, added, removed)
            continue
        old_list: list[TestBody] = tests_of(change.old, before) if change.status != "A" else []
        new_list: list[TestBody] = tests_of(change.new, after) if change.status != "D" else []
        old_tests.update({TestKey(test.path, test.name): test for test in old_list})
        new_tests.update({TestKey(test.path, test.name): test for test in new_list})
        signals += expectation_signals(change, added, removed, code_text)
    return signals + pair_signals(old_tests, new_tests, code_text)


# ── Report ────────────────────────────────────────────────────────────────────


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}" if number == 1 else f"{number} {noun}s"


def report(signals: list[Signal], base: str, head_ref: str) -> Report:
    """Return the signals as text lines and as Markdown lines, grouped by file and kind."""
    short: str = base[:SHORT_SHA]
    if not signals:
        line: str = f"{TITLE}: no signal from {short} to {head_ref}"
        return Report([line], [line])
    files: list[str] = sorted({signal.path for signal in signals})
    counts: str = f"{_count(len(signals), 'signal')} in {_count(len(files), 'file')}"
    head: str = f"{TITLE}: {counts} from {short} to {head_ref}; {ADVICE}"
    text: list[str] = [head]
    markdown: list[str] = [f"### {TITLE.capitalize()}", "", f"{head}.", ""]
    for path in files:
        text.append(path)
        markdown += [f"#### `{path}`", ""]
        for signal in sorted((signal for signal in signals if signal.path == path), key=lambda signal: signal.kind):
            text.append(f"  {signal.kind}: {signal.reason}")
            markdown.append(f"- **{signal.kind}**: {signal.reason}")
        markdown.append("")
    return Report(text, markdown)


def emit(lines: Report) -> None:
    """Print the text lines and append the Markdown lines to the job summary file when it is set."""
    print("\n".join(lines.text))
    summary: str = os.environ.get(SUMMARY_VARIABLE, "")
    if summary:
        with Path(summary).open("a") as handle:
            handle.write("\n".join(lines.markdown) + "\n")


# ── Command line ──────────────────────────────────────────────────────────────


def main(argv: list[str] | None = None) -> int:
    """Print the signals from BASE_VARIABLE to HEAD_VARIABLE or HEAD and return 0; a wrong argument exits with 2."""
    parser: argparse.ArgumentParser = argparse.ArgumentParser(
        description="Print the signals of weakened tests and checks; never fail on a signal.",
        epilog="manual hook: prek run --hook-stage manual --from-ref <base> --to-ref HEAD",
    )
    parser.add_argument("--tests", default="", help="comma-separated globs of test files beyond the conventions")
    parser.add_argument(
        "--owner-paths", default="", help="comma-separated globs of files that change only on the owner's word"
    )
    args: argparse.Namespace = parser.parse_args(argv)
    tests: tuple[str, ...] = tuple(glob for glob in str(args.tests).split(",") if glob)
    owner: tuple[str, ...] = tuple(glob for glob in str(args.owner_paths).split(",") if glob)
    base_ref: str = os.environ.get(BASE_VARIABLE, "")
    if not base_ref:
        line: str = f"{TITLE}: no base, {BASE_VARIABLE} is unset; run prek with --from-ref <base> --to-ref HEAD"
        emit(Report([line], [line]))
        return 0
    head_ref: str = os.environ.get(HEAD_VARIABLE, "") or HEAD
    try:
        head: str = git("rev-parse", "--verify", f"{head_ref}^{{commit}}").strip()
        base: str = git("merge-base", base_ref, head).strip()
        signals: list[Signal] = analyse(base, head, tests, owner)
    except subprocess.CalledProcessError as error:
        detail: object = error.stderr
        reason: str = detail.decode("utf-8", "replace") if isinstance(detail, bytes) else str(detail)
        line = (
            f"{TITLE}: cannot read the range from {base_ref} to {head_ref}: {reason.strip()}; "
            "fetch the base branch with its full history (git fetch --unshallow in a shallow clone) and run again"
        )
        emit(Report([line], [line]))
        return 0
    emit(report(signals, base, head_ref))
    return 0


if __name__ == "__main__":
    sys.exit(main())
