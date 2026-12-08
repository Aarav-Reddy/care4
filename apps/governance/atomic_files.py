"""Failure-complete private atomic file creation.

The helper deliberately accepts only bytes and generated application paths. It
does not derive paths from user input. On POSIX, file mode and directory
durability are enforced. Windows inherits the repository data root's ACLs;
Python does not provide POSIX-equivalent mode guarantees there.
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO, TypeVar

ResultT = TypeVar("ResultT")


class PrivateAtomicWriteError(OSError):
    """A private atomic write failed without leaving an untracked artifact."""


class PrivateAtomicWriteIntegrityError(RuntimeError):
    """Artifact cleanup or durability could not be verified."""

    def __init__(self, recovery: PrivateAtomicWriteRecovery) -> None:
        super().__init__(
            "Private file cleanup could not be verified; explicit recovery is required"
        )
        self._recovery = recovery

    def recover(self) -> None:
        """Retry cleanup without exposing internal paths or payload content."""

        self._recovery.recover()


def _fsync_directory(directory: Path) -> None:
    """Synchronize a directory entry when the platform supports it."""

    if os.name != "posix":
        return
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    descriptor = os.open(directory, flags)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _write_file(handle: BinaryIO, payload: bytes) -> None:
    handle.write(payload)


@dataclass(repr=False)
class PrivateAtomicWriteRecovery:
    """Opaque, idempotent cleanup state retained only after an integrity error."""

    _temporary: Path | None
    _destination: Path | None
    _complete: bool = field(default=False, init=False)

    def recover(self) -> None:
        if self._complete:
            return
        failures: list[BaseException] = []
        directories: list[Path] = []
        for path in (self._temporary, self._destination):
            if path is None:
                continue
            try:
                path.unlink(missing_ok=True)
            except BaseException as exc:
                failures.append(exc)
            else:
                if path.parent not in directories:
                    directories.append(path.parent)
        for directory in directories:
            try:
                _fsync_directory(directory)
            except BaseException as exc:
                failures.append(exc)
        if failures:
            raise PrivateAtomicWriteIntegrityError(self) from failures[0]
        self._complete = True


def _replacement_was_promoted(temporary: Path, destination: Path) -> bool:
    """Detect a replace implementation that moved the file before raising."""

    try:
        return not temporary.exists() and destination.is_file()
    except OSError:
        return False


def write_private_file_atomic(
    *,
    payload: bytes,
    destination: Path,
    temporary_directory: Path,
    temporary_prefix: str,
    commit_metadata: Callable[[], ResultT],
) -> ResultT:
    """Durably promote private bytes, then atomically commit their metadata.

    The metadata callback must provide its own database transaction. If it
    raises, the promoted file is removed before the original error is
    re-raised. A cleanup failure raises :class:`PrivateAtomicWriteIntegrityError`
    with an opaque, idempotent recovery method.
    """

    descriptor: int | None = None
    temporary: Path | None = None
    promoted = False
    operation_error: BaseException | None = None
    close_error: BaseException | None = None
    try:
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=temporary_prefix,
            dir=temporary_directory,
        )
        temporary = Path(temporary_name)
        if os.name == "posix":
            os.fchmod(descriptor, 0o600)
        try:
            handle = os.fdopen(descriptor, "wb", closefd=True)
        except BaseException:
            raise
        descriptor = None
        with handle:
            _write_file(handle, payload)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.replace(temporary, destination)
        except BaseException:
            promoted = _replacement_was_promoted(temporary, destination)
            raise
        promoted = True
        if os.name == "posix":
            os.chmod(destination, 0o600, follow_symlinks=False)
        _fsync_directory(destination.parent)
        return commit_metadata()
    except BaseException as exc:
        operation_error = exc
        if descriptor is not None:
            try:
                os.close(descriptor)
            except BaseException as descriptor_error:
                close_error = descriptor_error
            finally:
                descriptor = None
        recovery = PrivateAtomicWriteRecovery(
            _temporary=temporary,
            _destination=destination if promoted else None,
        )
        try:
            recovery.recover()
        except PrivateAtomicWriteIntegrityError as cleanup_error:
            raise cleanup_error from operation_error
        if close_error is not None:
            raise PrivateAtomicWriteIntegrityError(recovery) from close_error
        if isinstance(operation_error, OSError):
            raise PrivateAtomicWriteError(
                "Private atomic file creation failed"
            ) from operation_error
        raise
