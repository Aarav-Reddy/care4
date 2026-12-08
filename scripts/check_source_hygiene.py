"""Inspect intended source paths independently of Git's tracking state."""

from __future__ import annotations

import stat
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING or __package__:
    from scripts._check_common import REPO_ROOT, Findings, relative_name, run
else:
    from _check_common import REPO_ROOT, Findings, relative_name, run

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from care4.safe_files import SafeFileError, read_bounded_regular_file

SOURCE_DIRECTORIES = frozenset(
    {
        "apps",
        "care4",
        "docs",
        "ontology",
        "policies",
        "schemas",
        "scripts",
        "static",
        "templates",
        "tests",
    }
)
SOURCE_ROOT_FILES = frozenset(
    {
        ".editorconfig",
        ".gitignore",
        "AGENTS.md",
        "DEMO.md",
        "NOTICE.md",
        "README.md",
        "Start Care4 Customer Demo.command",
        "Start Care4 Demo.command",
        "Start Care4 Interview Demo NOW.command",
        "manage.py",
        "pyproject.toml",
        "requirements.in",
        "requirements-dev.in",
        "requirements.lock.txt",
    }
)
EXCLUDED_TOP_LEVEL = frozenset(
    {".git", ".venv", ".care4", ".ruff_cache", ".mypy_cache", ".pytest_cache"}
)
EXCLUDED_CACHE_NAMES = frozenset({"__pycache__", ".ruff_cache", ".mypy_cache", ".pytest_cache"})
FORBIDDEN_DIRECTORY_NAMES = frozenset({".care4", ".venv", "__MACOSX"})
FORBIDDEN_FILENAMES = frozenset({".DS_Store", "secrets.env", "bootstrap-credentials.txt"})
FORBIDDEN_SUFFIXES = frozenset(
    {
        ".pyc",
        ".pyo",
        ".sqlite",
        ".sqlite3",
        ".db",
        ".pem",
        ".key",
        ".zip",
        ".tar",
        ".gz",
        ".tgz",
        ".bz2",
        ".xz",
        ".7z",
        ".rar",
        ".bak",
        ".backup",
        ".orig",
        ".wav",
        ".mp3",
        ".m4a",
        ".aac",
        ".flac",
        ".ogg",
        ".opus",
        ".webm",
        ".mp4",
        ".mov",
        ".avi",
        ".mkv",
        ".blob",
    }
)
TEXT_SUFFIXES = frozenset(
    {".py", ".md", ".toml", ".in", ".txt", ".json", ".html", ".css", ".js", ".mjs", ".command"}
)
TEXT_NAMES = frozenset({".editorconfig", ".gitignore"})
EXPECTED_EXECUTABLES = frozenset(
    {
        "manage.py",
        "scripts/care4.py",
        "Start Care4 Customer Demo.command",
        "Start Care4 Demo.command",
        "Start Care4 Interview Demo NOW.command",
    }
)
MAX_SOURCE_FILE_BYTES = 2 * 1024 * 1024


def _check_symlink(path: Path, findings: Findings) -> None:
    # Every symlink below an intended source path is forbidden. Do not resolve
    # or open its target: it may be operator-owned or outside the repository.
    findings.error(f"{relative_name(path)} is an unexpected source symlink")


def _check_trailing_whitespace(path: Path, text: str, findings: Findings) -> None:
    markdown = path.suffix.casefold() == ".md"
    for line_number, line in enumerate(text.splitlines(), start=1):
        trailing_count = len(line) - len(line.rstrip(" \t"))
        if trailing_count == 0:
            continue
        trailing = line[-trailing_count:]
        deliberate_markdown_break = (
            markdown
            and trailing == "  "
            and bool(line[:-2])
            and not line[:-2].endswith((" ", "\t"))
        )
        if not deliberate_markdown_break:
            findings.error(
                f"{relative_name(path)}:{line_number} has disallowed trailing whitespace"
            )
            return


def _check_regular_file(path: Path, root: Path, findings: Findings) -> None:
    try:
        metadata = path.lstat()
    except OSError:
        findings.error(f"{relative_name(path)} could not be inspected")
        return
    relative = path.relative_to(root).as_posix()
    if (
        path.name in FORBIDDEN_FILENAMES
        or path.name.startswith("._")
        or path.suffix.casefold() in FORBIDDEN_SUFFIXES
    ):
        findings.error(f"{relative} is a forbidden runtime, cache, binary, or media artifact")
        return
    if metadata.st_size > MAX_SOURCE_FILE_BYTES:
        findings.error(f"{relative} exceeds the bounded source-asset size")
        return
    if stat.S_IMODE(metadata.st_mode) & 0o111 and relative not in EXPECTED_EXECUTABLES:
        findings.error(f"{relative} has an unexpected executable bit")
    if path.suffix.casefold() not in TEXT_SUFFIXES and path.name not in TEXT_NAMES:
        findings.error(f"{relative} has an unexpected source artifact type")
        return
    try:
        content = read_bounded_regular_file(
            trusted_root=root,
            relative_path=path.relative_to(root),
            maximum_bytes=MAX_SOURCE_FILE_BYTES,
            purpose="Intended source hygiene input",
            allow_empty=True,
        )
        final_metadata = path.lstat()
    except (OSError, SafeFileError, ValueError):
        findings.error(f"{relative} could not be read")
        return
    if not stat.S_ISREG(final_metadata.st_mode) or (
        metadata.st_dev,
        metadata.st_ino,
        metadata.st_mode,
        metadata.st_size,
    ) != (
        final_metadata.st_dev,
        final_metadata.st_ino,
        final_metadata.st_mode,
        final_metadata.st_size,
    ):
        findings.error(f"{relative} changed identity or size while being checked")
        return
    if b"\x00" in content:
        findings.error(f"{relative} contains a NUL byte")
        return
    try:
        text = content.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        findings.error(f"{relative} is an unexpected binary or malformed UTF-8 artifact")
        return
    if text and not text.endswith("\n"):
        findings.error(f"{relative} is missing a final newline")
    if any(ord(character) < 0x20 and character not in "\n\r\t" for character in text):
        findings.error(f"{relative} contains an unexpected control character")
    _check_trailing_whitespace(path, text, findings)


def check_source_tree(root: Path, findings: Findings) -> tuple[int, int]:
    """Check only intended source entries without trusting Git's index."""

    try:
        root_metadata = root.lstat()
    except OSError:
        findings.error("repository root is unavailable")
        return 0, 0
    if stat.S_ISLNK(root_metadata.st_mode) or not stat.S_ISDIR(root_metadata.st_mode):
        findings.error("repository root must be a regular directory, not a symlink")
        return 0, 0
    checked = 0
    unrelated_top_level = 0
    try:
        top_entries = sorted(root.iterdir(), key=lambda item: item.name)
    except OSError:
        findings.error("repository root could not be enumerated")
        return 0, 0
    for entry in top_entries:
        name = entry.name
        if name in EXCLUDED_TOP_LEVEL:
            continue
        if name not in SOURCE_DIRECTORIES and name not in SOURCE_ROOT_FILES:
            # The checker deliberately does not stat, open, hash, move, rename,
            # or otherwise inspect unrelated operator-owned root entries.
            unrelated_top_level += 1
            continue
        stack = [entry]
        while stack:
            current = stack.pop()
            try:
                metadata = current.lstat()
            except OSError:
                findings.error(f"{relative_name(current)} could not be inspected")
                continue
            if stat.S_ISLNK(metadata.st_mode):
                _check_symlink(current, findings)
                continue
            if stat.S_ISDIR(metadata.st_mode):
                if current.name in EXCLUDED_CACHE_NAMES:
                    findings.error(
                        f"{relative_name(current)} is a forbidden cache directory "
                        "under an intended source path"
                    )
                    continue
                if current.name in FORBIDDEN_DIRECTORY_NAMES:
                    findings.error(f"{relative_name(current)} is a forbidden runtime artifact")
                    continue
                try:
                    children = sorted(current.iterdir(), key=lambda item: item.name, reverse=True)
                except OSError:
                    findings.error(f"{relative_name(current)} could not be enumerated")
                    continue
                stack.extend(children)
                continue
            if not stat.S_ISREG(metadata.st_mode):
                findings.error(f"{relative_name(current)} is not a regular source file")
                continue
            checked += 1
            _check_regular_file(current, root, findings)
    if unrelated_top_level:
        findings.warning(
            f"{unrelated_top_level} unrelated top-level entr"
            f"{'y was' if unrelated_top_level == 1 else 'ies were'} "
            "ignored without inspection"
        )
    return checked, unrelated_top_level


def main() -> int:
    findings = Findings()
    checked, unrelated_top_level = check_source_tree(REPO_ROOT, findings)
    return findings.report(
        "source hygiene",
        passed_detail=(
            f"{checked} intended source file(s) inspected independently of Git; "
            f"{unrelated_top_level} unrelated root warning(s)"
        ),
    )


if __name__ == "__main__":
    run(main)
