"""Shared, offline-safe helpers for Care4 repository policy checks."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import TypeAlias, cast

JsonValue: TypeAlias = None | bool | int | float | str | list["JsonValue"] | dict[str, "JsonValue"]

REPO_ROOT = Path(__file__).absolute().parent.parent
MAX_REPORTED_ISSUES = 80
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


class CheckInputError(ValueError):
    """Raised when a repository check cannot safely consume an input."""


class DuplicateKeyError(CheckInputError):
    """Raised when a JSON object contains a duplicate key."""


def selected_data_root() -> Path:
    """Resolve the same repository-local runtime root as Django and the operator CLI."""

    from care4.config import ConfigurationError, safe_data_root

    try:
        return safe_data_root(REPO_ROOT, os.environ.get("CARE4_DATA_ROOT"))
    except ConfigurationError as exc:
        raise CheckInputError("selected Care4 data root is unavailable or unsafe") from exc


@dataclass
class Findings:
    """Bounded findings collection with stable output ordering."""

    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    _suppressed_errors: int = 0
    _suppressed_warnings: int = 0

    def error(self, message: str) -> None:
        if len(self.errors) < MAX_REPORTED_ISSUES:
            self.errors.append(message)
        else:
            self._suppressed_errors += 1

    def warning(self, message: str) -> None:
        if len(self.warnings) < MAX_REPORTED_ISSUES:
            self.warnings.append(message)
        else:
            self._suppressed_warnings += 1

    def report(self, check_name: str, *, passed_detail: str = "") -> int:
        for message in sorted(self.errors):
            print(f"FAIL {message}")
        if self._suppressed_errors:
            print(f"FAIL {self._suppressed_errors} additional error(s) suppressed")
        for message in sorted(self.warnings):
            print(f"WARNING {message}")
        if self._suppressed_warnings:
            print(f"WARNING {self._suppressed_warnings} additional warning(s) suppressed")
        if self.errors or self._suppressed_errors:
            print(f"FAIL {check_name}")
            return 1
        suffix = f": {passed_detail}" if passed_detail else ""
        print(f"PASS {check_name}{suffix}")
        return 0


def relative_name(path: Path) -> str:
    """Return a stable repository-relative display name without resolving symlinks."""

    absolute = path if path.is_absolute() else REPO_ROOT / path
    try:
        return absolute.relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return "<outside-repository>"


def _lexical_repo_path(path: Path) -> Path:
    absolute = path if path.is_absolute() else REPO_ROOT / path
    try:
        relative = absolute.relative_to(REPO_ROOT)
    except ValueError as exc:
        raise CheckInputError("path is outside the repository") from exc
    if any(part in {"", ".", ".."} for part in relative.parts):
        raise CheckInputError("path is not a normalized repository path")
    return absolute


def assert_no_symlink(path: Path, *, allow_missing: bool = False) -> Path:
    """Reject a path if it or any existing component beneath the root is a symlink."""

    absolute = _lexical_repo_path(path)
    relative = absolute.relative_to(REPO_ROOT)
    cursor = REPO_ROOT
    for index, part in enumerate(relative.parts):
        cursor /= part
        try:
            mode = cursor.lstat().st_mode
        except FileNotFoundError:
            if allow_missing and index == len(relative.parts) - 1:
                return absolute
            raise CheckInputError(f"{relative_name(cursor)} does not exist") from None
        if stat.S_ISLNK(mode):
            raise CheckInputError(f"{relative_name(cursor)} is a symlink")
    return absolute


def read_bytes(path: Path, *, maximum_bytes: int) -> bytes:
    """Read a bounded regular file without following its final symlink."""

    absolute = assert_no_symlink(path)
    metadata = absolute.lstat()
    if not stat.S_ISREG(metadata.st_mode):
        raise CheckInputError(f"{relative_name(absolute)} is not a regular file")
    if metadata.st_size > maximum_bytes:
        raise CheckInputError(
            f"{relative_name(absolute)} exceeds the {maximum_bytes}-byte check limit"
        )
    flags = os.O_RDONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    descriptor = os.open(absolute, flags)
    try:
        chunks: list[bytes] = []
        remaining = maximum_bytes + 1
        while remaining:
            chunk = os.read(descriptor, min(remaining, 64 * 1024))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        content = b"".join(chunks)
    finally:
        os.close(descriptor)
    if len(content) > maximum_bytes:
        raise CheckInputError(
            f"{relative_name(absolute)} exceeds the {maximum_bytes}-byte check limit"
        )
    return content


def read_text(path: Path, *, maximum_bytes: int) -> str:
    """Read strict UTF-8 text from a bounded repository file."""

    raw = read_bytes(path, maximum_bytes=maximum_bytes)
    try:
        return raw.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        raise CheckInputError(f"{relative_name(path)} is not valid UTF-8") from exc


def _pairs_without_duplicates(pairs: list[tuple[str, JsonValue]]) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {}
    for key, value in pairs:
        if key in result:
            raise DuplicateKeyError(f"duplicate JSON object key {key!r}")
        result[key] = value
    return result


def _reject_non_finite(value: str) -> JsonValue:
    raise CheckInputError(f"non-finite JSON number {value!r} is not permitted")


def _validate_json_tree(
    value: JsonValue,
    *,
    depth: int,
    maximum_depth: int,
    maximum_nodes: int,
    node_count: list[int],
) -> None:
    if depth > maximum_depth:
        raise CheckInputError(f"JSON nesting exceeds the limit of {maximum_depth}")
    node_count[0] += 1
    if node_count[0] > maximum_nodes:
        raise CheckInputError(f"JSON node count exceeds the limit of {maximum_nodes}")
    if isinstance(value, str):
        if any(0xD800 <= ord(character) <= 0xDFFF for character in value):
            raise CheckInputError("JSON contains a lone Unicode surrogate")
        if any(ord(character) < 0x20 and character not in "\t\n\r" for character in value):
            raise CheckInputError("JSON contains a disallowed control character")
        return
    if isinstance(value, list):
        for item in value:
            _validate_json_tree(
                item,
                depth=depth + 1,
                maximum_depth=maximum_depth,
                maximum_nodes=maximum_nodes,
                node_count=node_count,
            )
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if any(0xD800 <= ord(character) <= 0xDFFF for character in key):
                raise CheckInputError("JSON object key contains a lone Unicode surrogate")
            if any(ord(character) < 0x20 for character in key):
                raise CheckInputError("JSON object key contains a control character")
            _validate_json_tree(
                item,
                depth=depth + 1,
                maximum_depth=maximum_depth,
                maximum_nodes=maximum_nodes,
                node_count=node_count,
            )


def strict_json_load(
    path: Path,
    *,
    maximum_bytes: int = 2 * 1024 * 1024,
    maximum_depth: int = 64,
    maximum_nodes: int = 200_000,
) -> JsonValue:
    """Load bounded strict JSON, rejecting duplicate keys and non-finite numbers."""

    text = read_text(path, maximum_bytes=maximum_bytes)
    try:
        loaded = cast(
            JsonValue,
            json.loads(
                text,
                object_pairs_hook=_pairs_without_duplicates,
                parse_constant=_reject_non_finite,
            ),
        )
    except CheckInputError:
        raise
    except json.JSONDecodeError as exc:
        raise CheckInputError(
            f"{relative_name(path)} contains malformed JSON at line {exc.lineno}, "
            f"column {exc.colno}"
        ) from exc
    _validate_json_tree(
        loaded,
        depth=0,
        maximum_depth=maximum_depth,
        maximum_nodes=maximum_nodes,
        node_count=[0],
    )
    return loaded


def canonical_json_bytes(value: JsonValue) -> bytes:
    """Serialize JSON deterministically, with non-finite numbers forbidden."""

    try:
        rendered = json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    except (TypeError, ValueError) as exc:
        raise CheckInputError("value cannot be represented as canonical JSON") from exc
    return rendered.encode("utf-8")


def sha256_hex(content: bytes) -> str:
    return hashlib.sha256(content, usedforsecurity=True).hexdigest()


def iter_regular_files(base: Path, *, suffixes: tuple[str, ...]) -> list[Path]:
    """List regular files deterministically while refusing every encountered symlink."""

    absolute = assert_no_symlink(base)
    if not absolute.is_dir():
        raise CheckInputError(f"{relative_name(absolute)} is not a directory")
    pending = [absolute]
    files: list[Path] = []
    while pending:
        directory = pending.pop()
        try:
            entries = sorted(os.scandir(directory), key=lambda entry: entry.name)
        except OSError as exc:
            raise CheckInputError(f"cannot inspect {relative_name(directory)}") from exc
        for entry in entries:
            entry_path = Path(entry.path)
            if entry.is_symlink():
                raise CheckInputError(f"{relative_name(entry_path)} is a symlink")
            if entry.is_dir(follow_symlinks=False):
                pending.append(entry_path)
            elif entry.is_file(follow_symlinks=False) and entry.name.endswith(suffixes):
                files.append(entry_path)
    return sorted(files, key=relative_name)


def require_mapping(value: JsonValue, *, context: str) -> dict[str, JsonValue]:
    if not isinstance(value, dict):
        raise CheckInputError(f"{context} must be a JSON object")
    return value


def require_list(value: JsonValue, *, context: str) -> list[JsonValue]:
    if not isinstance(value, list):
        raise CheckInputError(f"{context} must be a JSON array")
    return value


def run(main: object) -> None:
    """Execute a no-argument check main with concise error handling."""

    if not callable(main):
        raise TypeError("main must be callable")
    try:
        result = main()
    except CheckInputError as exc:
        print(f"FAIL {exc}")
        raise SystemExit(1) from None
    except KeyboardInterrupt:
        print("FAIL check interrupted")
        raise SystemExit(130) from None
    except Exception as exc:
        print(f"FAIL check stopped on {type(exc).__name__}")
        raise SystemExit(1) from None
    if not isinstance(result, int):
        print("FAIL check returned an invalid status")
        raise SystemExit(1)
    raise SystemExit(result)


if __name__ == "__main__":
    print("UNAVAILABLE shared check helper is not a standalone command")
    sys.exit(2)
