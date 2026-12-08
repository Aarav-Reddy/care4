"""Check or explicitly build a bounded Care4 source-only ZIP archive.

The check mode is the normal verification gate and never writes an archive. It
walks only the positive allowlist shared with source hygiene; excluded runtime
and unrelated top-level paths are neither enumerated nor inspected.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import stat
import sys
import tempfile
import unicodedata
import zipfile
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING

sys.dont_write_bytecode = True

if TYPE_CHECKING or __package__:
    from scripts._check_common import REPO_ROOT, Findings
    from scripts.check_source_hygiene import (
        EXPECTED_EXECUTABLES,
        FORBIDDEN_DIRECTORY_NAMES,
        FORBIDDEN_FILENAMES,
        FORBIDDEN_SUFFIXES,
        MAX_SOURCE_FILE_BYTES,
        SOURCE_DIRECTORIES,
        SOURCE_ROOT_FILES,
        TEXT_NAMES,
        TEXT_SUFFIXES,
    )
else:
    from _check_common import REPO_ROOT, Findings
    from check_source_hygiene import (
        EXPECTED_EXECUTABLES,
        FORBIDDEN_DIRECTORY_NAMES,
        FORBIDDEN_FILENAMES,
        FORBIDDEN_SUFFIXES,
        MAX_SOURCE_FILE_BYTES,
        SOURCE_DIRECTORIES,
        SOURCE_ROOT_FILES,
        TEXT_NAMES,
        TEXT_SUFFIXES,
    )

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from care4.safe_files import SafeFileError, read_bounded_regular_file  # noqa: E402

MAX_ARCHIVE_FILES = 5_000
MAX_ARCHIVE_UNCOMPRESSED_BYTES = 64 * 1024 * 1024
MAX_DIRECTORY_ENTRIES = 4_096
MAX_MEMBER_PATH_BYTES = 4_096
MAX_MEMBER_COMPONENTS = 64
ARCHIVE_TIMESTAMP = (1980, 1, 1, 0, 0, 0)
BUILD_OUTPUT_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,119}\.zip$")

FORBIDDEN_ARCHIVE_DIRECTORIES = frozenset(
    {
        *FORBIDDEN_DIRECTORY_NAMES,
        ".git",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        "__pycache__",
        "backups",
        "cache",
        "caches",
        "coverage",
        "exports",
        "htmlcov",
        "node_modules",
        "quarantine",
        "vault",
    }
)
FORBIDDEN_ARCHIVE_FILENAMES = frozenset(
    {
        *FORBIDDEN_FILENAMES,
        ".coverage",
        ".env",
        "coverage.json",
        "coverage.xml",
        "credentials.json",
        "credentials.txt",
        "secrets.json",
        "secrets.txt",
    }
)
FORBIDDEN_ARCHIVE_SUFFIXES = frozenset(
    {
        *FORBIDDEN_SUFFIXES,
        ".apk",
        ".br",
        ".cab",
        ".cpio",
        ".db-shm",
        ".db-wal",
        ".deb",
        ".dmg",
        ".egg",
        ".iso",
        ".jar",
        ".lz4",
        ".old",
        ".rpm",
        ".save",
        ".sqlite-shm",
        ".sqlite-wal",
        ".sqlite3-shm",
        ".sqlite3-wal",
        ".whl",
        ".xpi",
        ".zst",
    }
)
FORBIDDEN_ARCHIVE_DIRECTORY_KEYS = frozenset(
    unicodedata.normalize("NFC", item).casefold() for item in FORBIDDEN_ARCHIVE_DIRECTORIES
)
FORBIDDEN_ARCHIVE_FILENAME_KEYS = frozenset(
    unicodedata.normalize("NFC", item).casefold() for item in FORBIDDEN_ARCHIVE_FILENAMES
)


class SourceArchiveError(ValueError):
    """The source-only release boundary could not be proven."""


@dataclass(frozen=True, slots=True)
class SourceArchiveMember:
    """One already-read, regular, bounded source member."""

    name: str
    content: bytes
    source_mode: int


@dataclass(frozen=True, slots=True)
class SourceArchiveInventory:
    """Stable source members and their manifest digest."""

    members: tuple[SourceArchiveMember, ...]
    uncompressed_bytes: int
    manifest_sha256: str


def _normalized_key(value: str) -> str:
    return unicodedata.normalize("NFC", value).casefold()


def _looks_like_secret_artifact(part: str, folded: str, suffix: str) -> bool:
    if suffix not in {".json", ".txt", ".toml"}:
        return False
    stem = folded[: -len(suffix)]
    tokens = tuple(filter(None, re.split(r"[._-]+", stem)))
    return bool(
        {"credential", "credentials", "password", "passwords", "secret", "secrets"} & set(tokens)
    )


def validate_member_name(name: str) -> None:
    """Reject names that could escape, collide, or carry runtime material."""

    if (
        not isinstance(name, str)
        or not name
        or "\x00" in name
        or "\\" in name
        or name.startswith("/")
        or name.endswith("/")
        or "//" in name
        or any(ord(character) < 0x20 for character in name)
        or any(0xD800 <= ord(character) <= 0xDFFF for character in name)
    ):
        raise SourceArchiveError("archive member is not a normalized relative path")
    windows_path = PureWindowsPath(name)
    if windows_path.drive or windows_path.root or windows_path.is_absolute():
        raise SourceArchiveError("archive member must not be absolute or drive-qualified")
    try:
        encoded_length = len(name.encode("utf-8", errors="strict"))
    except UnicodeEncodeError as exc:
        raise SourceArchiveError("archive member contains malformed Unicode") from exc
    parts = tuple(name.split("/"))
    if (
        encoded_length > MAX_MEMBER_PATH_BYTES
        or not parts
        or len(parts) > MAX_MEMBER_COMPONENTS
        or any(
            part in {"", ".", ".."} or len(part.encode("utf-8", errors="strict")) > 255
            for part in parts
        )
    ):
        raise SourceArchiveError("archive member is outside the bounded path policy")
    allowed_top_level = SOURCE_DIRECTORIES | SOURCE_ROOT_FILES
    if parts[0] not in allowed_top_level:
        raise SourceArchiveError("archive member is outside the positive source allowlist")
    if parts[0] in SOURCE_ROOT_FILES and len(parts) != 1:
        raise SourceArchiveError("archive member nests beneath an allowlisted root file")

    for part in parts:
        folded = _normalized_key(part)
        suffix = Path(part).suffix.casefold()
        if folded in FORBIDDEN_ARCHIVE_DIRECTORY_KEYS:
            raise SourceArchiveError("archive member contains a forbidden path segment")
        if (
            folded in FORBIDDEN_ARCHIVE_FILENAME_KEYS
            or folded.startswith(".env.")
            or folded.startswith(".coverage.")
            or folded.startswith(
                ("bootstrap-credentials.", "credential.", "credentials.", "secret.", "secrets.")
            )
            or _looks_like_secret_artifact(part, folded, suffix)
            or part.startswith("._")
            or part.endswith("~")
        ):
            raise SourceArchiveError("archive member has a forbidden runtime or secret name")
        if suffix in FORBIDDEN_ARCHIVE_SUFFIXES:
            raise SourceArchiveError("archive member has a forbidden binary or archive suffix")


def validate_member_names(names: Iterable[str]) -> None:
    """Validate a complete member list, including case/Unicode-safe uniqueness."""

    seen: set[str] = set()
    for name in names:
        validate_member_name(name)
        key = _normalized_key(name)
        if key in seen:
            raise SourceArchiveError("archive contains duplicate or ambiguous member names")
        seen.add(key)


def _identity(metadata: os.stat_result) -> tuple[int, int, int, int]:
    return (
        metadata.st_dev,
        metadata.st_ino,
        metadata.st_mode,
        metadata.st_size,
    )


def _inventory_digest(members: Iterable[SourceArchiveMember]) -> str:
    digest = hashlib.sha256(usedforsecurity=True)
    for member in members:
        encoded_name = member.name.encode("utf-8", errors="strict")
        digest.update(len(encoded_name).to_bytes(4, "big"))
        digest.update(encoded_name)
        digest.update(len(member.content).to_bytes(8, "big"))
        digest.update(hashlib.sha256(member.content, usedforsecurity=True).digest())
    return digest.hexdigest()


def _read_source_member(
    *,
    repository_root: Path,
    path: Path,
    relative: Path,
    metadata: os.stat_result,
    findings: Findings,
) -> SourceArchiveMember | None:
    name = relative.as_posix()
    if metadata.st_size < 0 or metadata.st_size > MAX_SOURCE_FILE_BYTES:
        findings.error(f"{name} exceeds the bounded source-archive member size")
        return None
    if path.suffix.casefold() not in TEXT_SUFFIXES and path.name not in TEXT_NAMES:
        findings.error(f"{name} has an unexpected distributable source type")
        return None
    if stat.S_IMODE(metadata.st_mode) & 0o111 and name not in EXPECTED_EXECUTABLES:
        findings.error(f"{name} has an unexpected executable bit")
        return None
    try:
        content = read_bounded_regular_file(
            trusted_root=repository_root,
            relative_path=relative,
            maximum_bytes=MAX_SOURCE_FILE_BYTES,
            purpose="Distributable source member",
            allow_empty=True,
        )
        final_metadata = path.lstat()
    except (OSError, SafeFileError, ValueError):
        findings.error(f"{name} could not be read without following links")
        return None
    if not stat.S_ISREG(final_metadata.st_mode) or _identity(metadata) != _identity(final_metadata):
        findings.error(f"{name} changed identity, mode, or size while being inventoried")
        return None
    if b"\x00" in content:
        findings.error(f"{name} is an unexpected binary source artifact")
        return None
    try:
        text = content.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        findings.error(f"{name} is not valid UTF-8 source text")
        return None
    if any(ord(character) < 0x20 and character not in "\n\r\t" for character in text):
        findings.error(f"{name} contains an unexpected control character")
        return None
    return SourceArchiveMember(
        name=name,
        content=content,
        source_mode=stat.S_IMODE(metadata.st_mode),
    )


def _bounded_children(directory: Path, relative: str, findings: Findings) -> list[Path]:
    children: list[Path] = []
    try:
        iterator = directory.iterdir()
        for index, child in enumerate(iterator):
            if index >= MAX_DIRECTORY_ENTRIES:
                findings.error(f"{relative} exceeds the bounded directory-entry limit")
                return []
            children.append(child)
    except OSError:
        findings.error(f"{relative} could not be enumerated")
        return []
    return sorted(children, key=lambda item: item.name, reverse=True)


def collect_source_inventory(
    repository_root: Path,
    findings: Findings,
) -> SourceArchiveInventory:
    """Read only positive-allowlisted source roots into a bounded inventory."""

    if not repository_root.is_absolute() or ".." in repository_root.parts:
        findings.error("repository root must be an absolute normalized path")
        return SourceArchiveInventory((), 0, hashlib.sha256(b"", usedforsecurity=True).hexdigest())
    try:
        root_metadata = repository_root.lstat()
    except OSError:
        findings.error("repository root is unavailable")
        return SourceArchiveInventory((), 0, hashlib.sha256(b"", usedforsecurity=True).hexdigest())
    if stat.S_ISLNK(root_metadata.st_mode) or not stat.S_ISDIR(root_metadata.st_mode):
        findings.error("repository root must be a regular directory, not a symlink")
        return SourceArchiveInventory((), 0, hashlib.sha256(b"", usedforsecurity=True).hexdigest())

    members: list[SourceArchiveMember] = []
    total_bytes = 0
    capacity_exceeded = False
    for root_file in sorted(SOURCE_ROOT_FILES):
        path = repository_root / root_file
        try:
            metadata = path.lstat()
        except OSError:
            findings.error(f"required source root file {root_file} is unavailable")
            continue
        if stat.S_ISLNK(metadata.st_mode):
            findings.error(f"{root_file} is an unexpected source symlink")
            continue
        if not stat.S_ISREG(metadata.st_mode):
            findings.error(f"{root_file} is not a regular source file")
            continue
        try:
            validate_member_name(root_file)
        except SourceArchiveError as exc:
            findings.error(f"{root_file} is not archive-safe ({exc})")
            continue
        member = _read_source_member(
            repository_root=repository_root,
            path=path,
            relative=Path(root_file),
            metadata=metadata,
            findings=findings,
        )
        if member is not None:
            if len(members) >= MAX_ARCHIVE_FILES:
                findings.error("source archive exceeds the bounded member-count limit")
                capacity_exceeded = True
                break
            if total_bytes + len(member.content) > MAX_ARCHIVE_UNCOMPRESSED_BYTES:
                findings.error("source archive exceeds the bounded uncompressed-size limit")
                capacity_exceeded = True
                break
            members.append(member)
            total_bytes += len(member.content)

    for root_directory in sorted(SOURCE_DIRECTORIES):
        if capacity_exceeded:
            break
        directory = repository_root / root_directory
        try:
            metadata = directory.lstat()
        except OSError:
            findings.error(f"required source directory {root_directory} is unavailable")
            continue
        if stat.S_ISLNK(metadata.st_mode):
            findings.error(f"{root_directory} is an unexpected source symlink")
            continue
        if not stat.S_ISDIR(metadata.st_mode):
            findings.error(f"{root_directory} is not a source directory")
            continue
        pending = [directory]
        while pending:
            current = pending.pop()
            current_relative = current.relative_to(repository_root).as_posix()
            for child in _bounded_children(current, current_relative, findings):
                relative = child.relative_to(repository_root)
                name = relative.as_posix()
                try:
                    validate_member_name(name)
                except SourceArchiveError as exc:
                    # Reject by lexical member name before statting or opening a
                    # forbidden subtree or nested archive.
                    findings.error(f"{name} is not archive-safe ({exc})")
                    continue
                try:
                    child_metadata = child.lstat()
                except OSError:
                    findings.error(f"{name} could not be inspected")
                    continue
                if stat.S_ISLNK(child_metadata.st_mode):
                    findings.error(f"{name} is an unexpected source symlink")
                    continue
                if stat.S_ISDIR(child_metadata.st_mode):
                    pending.append(child)
                    continue
                if not stat.S_ISREG(child_metadata.st_mode):
                    findings.error(f"{name} is not a regular source file")
                    continue
                member = _read_source_member(
                    repository_root=repository_root,
                    path=child,
                    relative=relative,
                    metadata=child_metadata,
                    findings=findings,
                )
                if member is not None:
                    if len(members) >= MAX_ARCHIVE_FILES:
                        findings.error("source archive exceeds the bounded member-count limit")
                        capacity_exceeded = True
                        pending.clear()
                        break
                    if total_bytes + len(member.content) > MAX_ARCHIVE_UNCOMPRESSED_BYTES:
                        findings.error("source archive exceeds the bounded uncompressed-size limit")
                        capacity_exceeded = True
                        pending.clear()
                        break
                    members.append(member)
                    total_bytes += len(member.content)

    ordered = tuple(sorted(members, key=lambda item: item.name))
    try:
        validate_member_names(member.name for member in ordered)
    except SourceArchiveError as exc:
        findings.error(str(exc))
    total = sum(len(member.content) for member in ordered)
    return SourceArchiveInventory(ordered, total, _inventory_digest(ordered))


def _validate_build_inventory(inventory: SourceArchiveInventory) -> None:
    members = inventory.members
    if not members or len(members) > MAX_ARCHIVE_FILES:
        raise SourceArchiveError("archive inventory has an invalid member count")
    names = tuple(member.name for member in members)
    validate_member_names(names)
    if names != tuple(sorted(names)):
        raise SourceArchiveError("archive inventory is not in deterministic name order")
    total = 0
    for member in members:
        if not isinstance(member.content, bytes):
            raise SourceArchiveError("archive inventory contains non-byte source content")
        if len(member.content) > MAX_SOURCE_FILE_BYTES:
            raise SourceArchiveError("archive inventory contains an oversized source member")
        if b"\x00" in member.content:
            raise SourceArchiveError("archive inventory contains binary source content")
        try:
            text = member.content.decode("utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            raise SourceArchiveError("archive inventory contains malformed UTF-8") from exc
        if any(ord(character) < 0x20 and character not in "\n\r\t" for character in text):
            raise SourceArchiveError("archive inventory contains a control character")
        if (
            not isinstance(member.source_mode, int)
            or isinstance(member.source_mode, bool)
            or member.source_mode < 0
            or member.source_mode > 0o7777
        ):
            raise SourceArchiveError("archive inventory contains an invalid source mode")
        if member.source_mode & 0o111 and member.name not in EXPECTED_EXECUTABLES:
            raise SourceArchiveError("archive inventory contains an unexpected executable")
        total += len(member.content)
        if total > MAX_ARCHIVE_UNCOMPRESSED_BYTES:
            raise SourceArchiveError("archive inventory exceeds the uncompressed-size limit")
    if total != inventory.uncompressed_bytes:
        raise SourceArchiveError("archive inventory byte count does not match its members")
    if _inventory_digest(members) != inventory.manifest_sha256:
        raise SourceArchiveError("archive inventory digest does not match its members")


def _build_output_path(repository_root: Path, raw_output: Path) -> Path:
    if any(part in {"", ".", ".."} for part in raw_output.parts):
        raise SourceArchiveError("build output must be a normalized repository path")
    output = raw_output if raw_output.is_absolute() else repository_root / raw_output
    try:
        relative = output.relative_to(repository_root)
    except ValueError as exc:
        raise SourceArchiveError("build output must remain inside the repository") from exc
    if (
        len(relative.parts) != 3
        or relative.parts[:2] != (".care4", "release")
        or BUILD_OUTPUT_PATTERN.fullmatch(relative.name) is None
    ):
        raise SourceArchiveError("build output must be .care4/release/<safe-name>.zip")
    return output


def _ensure_private_build_directory(repository_root: Path) -> Path:
    current = repository_root
    for name in (".care4", "release"):
        current /= name
        try:
            metadata = current.lstat()
        except FileNotFoundError:
            current.mkdir(mode=0o700)
            metadata = current.lstat()
        except OSError as exc:
            raise SourceArchiveError("private build directory is unavailable") from exc
        if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISDIR(metadata.st_mode):
            raise SourceArchiveError("private build path contains a link or non-directory")
        if os.name != "nt" and stat.S_IMODE(metadata.st_mode) & 0o077:
            raise SourceArchiveError("private build directory permissions are too broad")
    return current


def build_source_archive(
    *,
    repository_root: Path,
    inventory: SourceArchiveInventory,
    output: Path,
) -> tuple[Path, str]:
    """Create one deterministic archive without replacing an existing path."""

    _validate_build_inventory(inventory)
    destination = _build_output_path(repository_root, output)
    build_directory = _ensure_private_build_directory(repository_root)
    try:
        destination.lstat()
    except FileNotFoundError:
        pass
    except OSError as exc:
        raise SourceArchiveError("archive destination could not be checked") from exc
    else:
        raise SourceArchiveError("archive destination already exists; refusing to overwrite it")

    descriptor, temporary_name = tempfile.mkstemp(
        prefix=".source-archive-",
        suffix=".tmp",
        dir=build_directory,
    )
    temporary = Path(temporary_name)
    try:
        if os.name != "nt":
            os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w+b") as handle:
            with zipfile.ZipFile(
                handle,
                mode="w",
                compression=zipfile.ZIP_DEFLATED,
                compresslevel=9,
                strict_timestamps=True,
            ) as archive:
                archive.comment = b"Care4 source-only local demo archive"
                for member in inventory.members:
                    information = zipfile.ZipInfo(member.name, date_time=ARCHIVE_TIMESTAMP)
                    information.compress_type = zipfile.ZIP_DEFLATED
                    information.create_system = 3
                    normalized_mode = 0o755 if member.source_mode & 0o111 else 0o644
                    information.external_attr = (stat.S_IFREG | normalized_mode) << 16
                    archive.writestr(
                        information,
                        member.content,
                        compress_type=zipfile.ZIP_DEFLATED,
                        compresslevel=9,
                    )
            handle.flush()
            os.fsync(handle.fileno())
            handle.seek(0)
            archive_digest = hashlib.file_digest(handle, "sha256").hexdigest()
        try:
            os.link(temporary, destination, follow_symlinks=False)
        except (FileExistsError, OSError) as exc:
            raise SourceArchiveError(
                "archive could not be published without overwriting an existing path"
            ) from exc
    finally:
        try:
            temporary.unlink()
        except OSError:
            pass
    return destination, archive_digest


def _display_path(path: Path, repository_root: Path) -> str:
    try:
        return path.relative_to(repository_root).as_posix()
    except ValueError:
        return "<outside-repository>"


def main(
    argv: Sequence[str] | None = None,
    *,
    repository_root: Path = REPO_ROOT,
) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="command", required=True)
    subcommands.add_parser(
        "check",
        help="Validate the source-only inventory without creating an archive",
    )
    build = subcommands.add_parser(
        "build",
        help="Explicitly create a source-only archive in the private release directory",
    )
    build.add_argument("--output", type=Path, required=True)
    arguments = parser.parse_args(argv)

    findings = Findings()
    inventory = collect_source_inventory(repository_root, findings)
    if findings.errors:
        return findings.report("distributable source archive gate")
    if arguments.command == "check":
        return findings.report(
            "distributable source archive gate",
            passed_detail=(
                f"{len(inventory.members)} allowlisted UTF-8 source file(s), "
                f"{inventory.uncompressed_bytes} uncompressed byte(s), manifest "
                f"SHA-256 {inventory.manifest_sha256}; no archive created"
            ),
        )
    try:
        destination, digest = build_source_archive(
            repository_root=repository_root,
            inventory=inventory,
            output=arguments.output,
        )
    except SourceArchiveError as exc:
        findings.error(str(exc))
        return findings.report("distributable source archive build")
    return findings.report(
        "distributable source archive build",
        passed_detail=(
            f"{_display_path(destination, repository_root)} created once with "
            f"{len(inventory.members)} member(s), SHA-256 {digest}"
        ),
    )


if __name__ == "__main__":
    raise SystemExit(main())
