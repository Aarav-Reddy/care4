"""Bounded, no-follow reads for canonical and sensitive local files.

The caller supplies a trusted directory and a normalized relative path.  On
POSIX, every directory component is opened through a directory descriptor so
that neither parent nor final symlinks are followed.  The Windows branch uses
the strongest standard-library checks available, but does not claim
equivalence to POSIX descriptor traversal for all reparse-point races.
"""

from __future__ import annotations

import errno
import os
import stat
from pathlib import Path, PurePath, PureWindowsPath

MAXIMUM_BOUNDED_READ_BYTES = 32 * 1024 * 1024
_MAX_RELATIVE_PATH_BYTES = 4096
_MAX_COMPONENTS = 64
_MAX_DIRECTORY_ENTRIES = 4096
_READ_CHUNK_BYTES = 64 * 1024


class SafeFileError(OSError):
    """A file could not be consumed without weakening the read boundary."""


class SafeFileMissingError(SafeFileError):
    """The requested bounded file does not exist."""


def _fail(purpose: str, reason: str) -> SafeFileError:
    return SafeFileError(f"{purpose} {reason}")


def _validate_purpose(purpose: str) -> str:
    if (
        not isinstance(purpose, str)
        or not 1 <= len(purpose) <= 80
        or any(ord(character) < 0x20 for character in purpose)
    ):
        raise SafeFileError("Bounded file purpose is invalid")
    return purpose


def _relative_parts(relative_path: PurePath | str, *, purpose: str) -> tuple[str, ...]:
    try:
        raw = os.fspath(relative_path)
    except TypeError as exc:
        raise _fail(purpose, "path is malformed") from exc
    if not isinstance(raw, str):
        raise _fail(purpose, "path must be text")
    if (
        not raw
        or "\x00" in raw
        or "\\" in raw
        or raw.startswith("/")
        or raw.endswith("/")
        or "//" in raw
        or any(0xD800 <= ord(character) <= 0xDFFF for character in raw)
    ):
        raise _fail(purpose, "path is not a normalized relative path")
    windows_path = PureWindowsPath(raw)
    if windows_path.drive or windows_path.root or windows_path.is_absolute():
        raise _fail(purpose, "path must remain relative to its trusted root")
    try:
        encoded_length = len(raw.encode("utf-8", errors="strict"))
    except UnicodeEncodeError as exc:
        raise _fail(purpose, "path is malformed Unicode") from exc
    parts = tuple(raw.split("/"))
    if (
        encoded_length > _MAX_RELATIVE_PATH_BYTES
        or not parts
        or len(parts) > _MAX_COMPONENTS
        or any(
            part in {"", ".", ".."} or len(part.encode("utf-8", errors="strict")) > 255
            for part in parts
        )
    ):
        raise _fail(purpose, "path is outside the bounded path policy")
    return parts


def _validate_limit(maximum_bytes: int, *, purpose: str) -> int:
    if (
        isinstance(maximum_bytes, bool)
        or not isinstance(maximum_bytes, int)
        or not 0 <= maximum_bytes <= MAXIMUM_BOUNDED_READ_BYTES
    ):
        raise _fail(purpose, "size limit is invalid")
    return maximum_bytes


def _directory_flags() -> int:
    flags = (
        os.O_RDONLY
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    if hasattr(os, "O_NOFOLLOW_ANY"):
        flags |= os.O_NOFOLLOW_ANY
    elif hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    else:
        raise SafeFileError("POSIX no-follow file support is unavailable")
    return flags


def _file_flags() -> int:
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NONBLOCK", 0)
    if hasattr(os, "O_NOFOLLOW_ANY"):
        flags |= os.O_NOFOLLOW_ANY
    elif hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    else:
        raise SafeFileError("POSIX no-follow file support is unavailable")
    return flags


def _translate_open_error(exc: OSError, *, purpose: str) -> SafeFileError:
    if exc.errno == errno.ENOENT:
        return SafeFileMissingError(f"{purpose} is missing")
    return _fail(purpose, "could not be opened without following links")


def _open_posix_directory(path: Path, *, purpose: str) -> int:
    if not path.is_absolute():
        raise _fail(purpose, "trusted root must be absolute")
    anchor = path.anchor
    if not anchor:
        raise _fail(purpose, "trusted root is malformed")
    try:
        descriptor = os.open(anchor, _directory_flags())
    except OSError as exc:
        raise _translate_open_error(exc, purpose=purpose) from exc
    try:
        for component in path.parts[1:]:
            if component in {"", ".", ".."} or "\x00" in component:
                raise _fail(purpose, "trusted root is malformed")
            try:
                child = os.open(component, _directory_flags(), dir_fd=descriptor)
            except OSError as exc:
                raise _translate_open_error(exc, purpose=purpose) from exc
            try:
                metadata = os.fstat(child)
                if not stat.S_ISDIR(metadata.st_mode):
                    raise _fail(purpose, "trusted root is not a directory")
                os.close(descriptor)
            except BaseException:
                os.close(child)
                raise
            descriptor = child
        metadata = os.fstat(descriptor)
        if not stat.S_ISDIR(metadata.st_mode):
            raise _fail(purpose, "trusted root is not a directory")
        return descriptor
    except BaseException:
        os.close(descriptor)
        raise


def _read_descriptor(
    descriptor: int,
    *,
    maximum_bytes: int,
    allow_empty: bool,
    purpose: str,
) -> bytes:
    before = os.fstat(descriptor)
    if not stat.S_ISREG(before.st_mode):
        raise _fail(purpose, "must be a regular file")
    if before.st_size < 0 or before.st_size > maximum_bytes:
        raise _fail(purpose, "exceeds its bounded size limit")
    if not allow_empty and before.st_size == 0:
        raise _fail(purpose, "must not be empty")
    chunks: list[bytes] = []
    remaining = maximum_bytes + 1
    while remaining:
        chunk = os.read(descriptor, min(_READ_CHUNK_BYTES, remaining))
        if not chunk:
            break
        chunks.append(chunk)
        remaining -= len(chunk)
    content = b"".join(chunks)
    after = os.fstat(descriptor)
    identity_before = (
        before.st_dev,
        before.st_ino,
        stat.S_IFMT(before.st_mode),
        before.st_size,
    )
    identity_after = (
        after.st_dev,
        after.st_ino,
        stat.S_IFMT(after.st_mode),
        after.st_size,
    )
    if identity_before != identity_after or len(content) != after.st_size:
        raise _fail(purpose, "changed while it was being read")
    if len(content) > maximum_bytes:
        raise _fail(purpose, "exceeds its bounded size limit")
    if not allow_empty and not content:
        raise _fail(purpose, "must not be empty")
    return content


def _read_posix(
    *,
    trusted_root: Path,
    parts: tuple[str, ...],
    maximum_bytes: int,
    allow_empty: bool,
    purpose: str,
) -> bytes:
    directory_descriptor = _open_posix_directory(trusted_root, purpose=purpose)
    try:
        for component in parts[:-1]:
            try:
                child = os.open(component, _directory_flags(), dir_fd=directory_descriptor)
            except OSError as exc:
                raise _translate_open_error(exc, purpose=purpose) from exc
            try:
                metadata = os.fstat(child)
                if not stat.S_ISDIR(metadata.st_mode):
                    raise _fail(purpose, "parent path is not a directory")
                os.close(directory_descriptor)
            except BaseException:
                os.close(child)
                raise
            directory_descriptor = child
        try:
            descriptor = os.open(parts[-1], _file_flags(), dir_fd=directory_descriptor)
        except OSError as exc:
            raise _translate_open_error(exc, purpose=purpose) from exc
        try:
            return _read_descriptor(
                descriptor,
                maximum_bytes=maximum_bytes,
                allow_empty=allow_empty,
                purpose=purpose,
            )
        finally:
            os.close(descriptor)
    finally:
        os.close(directory_descriptor)


def _open_posix_relative_directory(
    *, trusted_root: Path, parts: tuple[str, ...], purpose: str
) -> int:
    descriptor = _open_posix_directory(trusted_root, purpose=purpose)
    try:
        for component in parts:
            try:
                child = os.open(component, _directory_flags(), dir_fd=descriptor)
            except OSError as exc:
                raise _translate_open_error(exc, purpose=purpose) from exc
            try:
                metadata = os.fstat(child)
                if not stat.S_ISDIR(metadata.st_mode):
                    raise _fail(purpose, "path is not a directory")
                os.close(descriptor)
            except BaseException:
                os.close(child)
                raise
            descriptor = child
        return descriptor
    except BaseException:
        os.close(descriptor)
        raise


def _is_windows_reparse(metadata: os.stat_result) -> bool:
    attributes = getattr(metadata, "st_file_attributes", 0)
    marker = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    return bool(marker and attributes & marker)


def _windows_identity(
    metadata: os.stat_result,
    *,
    purpose: str,
    include_size: bool,
) -> tuple[int, ...]:
    device = getattr(metadata, "st_dev", None)
    inode = getattr(metadata, "st_ino", None)
    if (
        isinstance(device, bool)
        or isinstance(inode, bool)
        or not isinstance(device, int)
        or not isinstance(inode, int)
        or inode == 0
    ):
        raise _fail(purpose, "file identity is unavailable or ambiguous")
    identity = (device, inode, stat.S_IFMT(metadata.st_mode))
    return (*identity, metadata.st_size) if include_size else identity


def _validate_windows_directory_chain(path: Path, *, purpose: str) -> os.stat_result:
    if not path.is_absolute() or not path.anchor:
        raise _fail(purpose, "trusted root must be absolute")
    cursor = Path(path.anchor)
    try:
        metadata = cursor.lstat()
    except FileNotFoundError as exc:
        raise SafeFileMissingError(f"{purpose} trusted root is missing") from exc
    except OSError as exc:
        raise _fail(purpose, "trusted root is unavailable") from exc
    for component in path.parts[1:]:
        if component in {"", ".", ".."} or "\x00" in component:
            raise _fail(purpose, "trusted root is malformed")
        if (
            stat.S_ISLNK(metadata.st_mode)
            or _is_windows_reparse(metadata)
            or not stat.S_ISDIR(metadata.st_mode)
        ):
            raise _fail(purpose, "trusted root contains a link or non-directory component")
        cursor /= component
        try:
            metadata = cursor.lstat()
        except FileNotFoundError as exc:
            raise SafeFileMissingError(f"{purpose} trusted root is missing") from exc
        except OSError as exc:
            raise _fail(purpose, "trusted root is unavailable") from exc
    if (
        stat.S_ISLNK(metadata.st_mode)
        or _is_windows_reparse(metadata)
        or not stat.S_ISDIR(metadata.st_mode)
    ):
        raise _fail(purpose, "trusted root is not a regular directory")
    _windows_identity(metadata, purpose=purpose, include_size=False)
    return metadata


def _read_windows(
    *,
    trusted_root: Path,
    parts: tuple[str, ...],
    maximum_bytes: int,
    allow_empty: bool,
    purpose: str,
) -> bytes:
    root_metadata = _validate_windows_directory_chain(trusted_root, purpose=purpose)
    cursor = trusted_root
    final_metadata: os.stat_result | None = None
    for index, component in enumerate(parts):
        cursor /= component
        try:
            metadata = cursor.lstat()
        except FileNotFoundError as exc:
            raise SafeFileMissingError(f"{purpose} is missing") from exc
        except OSError as exc:
            raise _fail(purpose, "path is unavailable") from exc
        if stat.S_ISLNK(metadata.st_mode) or _is_windows_reparse(metadata):
            raise _fail(purpose, "path contains a link or reparse point")
        if index < len(parts) - 1 and not stat.S_ISDIR(metadata.st_mode):
            raise _fail(purpose, "parent path is not a directory")
        final_metadata = metadata
    if final_metadata is None or not stat.S_ISREG(final_metadata.st_mode):
        raise _fail(purpose, "must be a regular file")
    expected_identity = _windows_identity(
        final_metadata,
        purpose=purpose,
        include_size=True,
    )
    try:
        resolved_root = trusted_root.resolve(strict=True)
        resolved_path = cursor.resolve(strict=True)
        resolved_path.relative_to(resolved_root)
        resolved_root_metadata = resolved_root.stat()
    except (OSError, ValueError) as exc:
        raise _fail(purpose, "path cannot be confined to its trusted root") from exc
    if _windows_identity(
        resolved_root_metadata,
        purpose=purpose,
        include_size=False,
    ) != _windows_identity(root_metadata, purpose=purpose, include_size=False):
        raise _fail(purpose, "trusted root identity changed during validation")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOINHERIT", 0)
    try:
        descriptor = os.open(resolved_path, flags)
    except OSError as exc:
        raise _translate_open_error(exc, purpose=purpose) from exc
    try:
        opened_identity = _windows_identity(
            os.fstat(descriptor),
            purpose=purpose,
            include_size=True,
        )
        if opened_identity != expected_identity:
            raise _fail(purpose, "file identity changed before opening")
        content = _read_descriptor(
            descriptor,
            maximum_bytes=maximum_bytes,
            allow_empty=allow_empty,
            purpose=purpose,
        )
        try:
            path_after = cursor.lstat()
        except OSError as exc:
            raise _fail(purpose, "file identity changed while reading") from exc
        if (
            stat.S_ISLNK(path_after.st_mode)
            or _is_windows_reparse(path_after)
            or _windows_identity(path_after, purpose=purpose, include_size=True)
            != expected_identity
            or _windows_identity(
                os.fstat(descriptor),
                purpose=purpose,
                include_size=True,
            )
            != expected_identity
        ):
            raise _fail(purpose, "file identity changed while reading")
        return content
    finally:
        os.close(descriptor)


def read_bounded_regular_file(
    *,
    trusted_root: Path,
    relative_path: PurePath | str,
    maximum_bytes: int,
    purpose: str,
    allow_empty: bool = True,
) -> bytes:
    """Read one bounded regular file without accepting an out-of-root path.

    ``purpose`` must be a non-sensitive fixed label suitable for a safe error.
    No absolute or parent-relative path is accepted through ``relative_path``.
    """

    checked_purpose = _validate_purpose(purpose)
    checked_limit = _validate_limit(maximum_bytes, purpose=checked_purpose)
    parts = _relative_parts(relative_path, purpose=checked_purpose)
    root = Path(trusted_root)
    if os.name == "posix":
        return _read_posix(
            trusted_root=root,
            parts=parts,
            maximum_bytes=checked_limit,
            allow_empty=allow_empty,
            purpose=checked_purpose,
        )
    return _read_windows(
        trusted_root=root,
        parts=parts,
        maximum_bytes=checked_limit,
        allow_empty=allow_empty,
        purpose=checked_purpose,
    )


def list_bounded_directory_names(
    *,
    trusted_root: Path,
    relative_directory: PurePath | str,
    purpose: str,
) -> tuple[str, ...]:
    """List one bounded directory without traversing a relative-path symlink."""

    checked_purpose = _validate_purpose(purpose)
    parts = _relative_parts(relative_directory, purpose=checked_purpose)
    root = Path(trusted_root)
    if os.name == "posix":
        descriptor = _open_posix_relative_directory(
            trusted_root=root,
            parts=parts,
            purpose=checked_purpose,
        )
        try:
            names: list[str] = []
            with os.scandir(descriptor) as entries:
                for entry in entries:
                    if len(names) >= _MAX_DIRECTORY_ENTRIES:
                        raise _fail(checked_purpose, "directory has too many entries")
                    names.append(entry.name)
        except OSError as exc:
            raise _fail(checked_purpose, "directory could not be listed safely") from exc
        finally:
            os.close(descriptor)
    else:
        root_metadata = _validate_windows_directory_chain(root, purpose=checked_purpose)
        cursor = root
        for component in parts:
            cursor /= component
            try:
                metadata = cursor.lstat()
            except FileNotFoundError as exc:
                raise SafeFileMissingError(f"{checked_purpose} is missing") from exc
            except OSError as exc:
                raise _fail(checked_purpose, "directory is unavailable") from exc
            if stat.S_ISLNK(metadata.st_mode) or _is_windows_reparse(metadata):
                raise _fail(checked_purpose, "directory contains a link or reparse point")
            if not stat.S_ISDIR(metadata.st_mode):
                raise _fail(checked_purpose, "path is not a directory")
        directory_identity = _windows_identity(
            metadata,
            purpose=checked_purpose,
            include_size=False,
        )
        try:
            resolved_root = root.resolve(strict=True)
            resolved_directory = cursor.resolve(strict=True)
            resolved_directory.relative_to(resolved_root)
            if _windows_identity(
                resolved_root.stat(),
                purpose=checked_purpose,
                include_size=False,
            ) != _windows_identity(
                root_metadata,
                purpose=checked_purpose,
                include_size=False,
            ):
                raise _fail(checked_purpose, "trusted root identity changed")
            names = []
            with os.scandir(resolved_directory) as entries:
                for entry in entries:
                    if len(names) >= _MAX_DIRECTORY_ENTRIES:
                        raise _fail(checked_purpose, "directory has too many entries")
                    names.append(entry.name)
            metadata_after = cursor.lstat()
            if (
                stat.S_ISLNK(metadata_after.st_mode)
                or _is_windows_reparse(metadata_after)
                or _windows_identity(
                    metadata_after,
                    purpose=checked_purpose,
                    include_size=False,
                )
                != directory_identity
            ):
                raise _fail(checked_purpose, "directory identity changed while listing")
        except SafeFileError:
            raise
        except (OSError, ValueError) as exc:
            raise _fail(checked_purpose, "directory could not be listed safely") from exc
    checked_names: list[str] = []
    for name in names:
        if (
            not isinstance(name, str)
            or not name
            or name in {".", ".."}
            or "/" in name
            or "\\" in name
            or "\x00" in name
            or any(0xD800 <= ord(character) <= 0xDFFF for character in name)
        ):
            raise _fail(checked_purpose, "directory contains a malformed entry")
        checked_names.append(name)
    return tuple(sorted(checked_names))
