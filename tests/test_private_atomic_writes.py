"""Failure-injection tests for private atomic ciphertext creation."""

from __future__ import annotations

import os
import stat
import tempfile
import uuid
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.db import OperationalError
from django.test import SimpleTestCase

from apps.governance.atomic_files import (
    PrivateAtomicWriteError,
    PrivateAtomicWriteIntegrityError,
    write_private_file_atomic,
)
from apps.governance.crypto import put_encrypted_file
from apps.governance.exporting import generate_privacy_export
from apps.governance.models import (
    ConsentPurpose,
    ConsentSubjectKind,
    PrivacyExport,
    VaultRecord,
)
from apps.governance.services import create_export_request
from tests.domain_support import Care4DomainTestCase


class PrivateAtomicWritePrimitiveTests(SimpleTestCase):
    def setUp(self) -> None:
        super().setUp()
        shared_tmp = Path(settings.DATA_ROOT) / "tmp"
        shared_tmp.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.temporary = tempfile.TemporaryDirectory(
            prefix="atomic-write-tests-",
            dir=shared_tmp,
        )
        self.root = Path(self.temporary.name)
        self.tmp_root = self.root / "tmp"
        self.destination_root = self.root / "private"
        self.tmp_root.mkdir(mode=0o700)
        self.destination_root.mkdir(mode=0o700)
        self.destination = self.destination_root / "generated.vault"
        self.payload = b"synthetic encrypted bytes only"

    def tearDown(self) -> None:
        self.temporary.cleanup()
        super().tearDown()

    def _write(self, commit_metadata: object | None = None) -> object:
        callback = commit_metadata if callable(commit_metadata) else lambda: "committed"
        return write_private_file_atomic(
            payload=self.payload,
            destination=self.destination,
            temporary_directory=self.tmp_root,
            temporary_prefix="atomic-",
            commit_metadata=callback,
        )

    def _assert_clean(self) -> None:
        self.assertFalse(self.destination.exists())
        self.assertEqual(list(self.tmp_root.iterdir()), [])

    def test_success_fsyncs_and_applies_restrictive_posix_mode(self) -> None:
        self.assertEqual(self._write(), "committed")
        self.assertEqual(self.destination.read_bytes(), self.payload)
        self.assertEqual(list(self.tmp_root.iterdir()), [])
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(self.destination.stat().st_mode), 0o600)

    def test_mkstemp_failure_creates_no_artifact(self) -> None:
        with (
            mock.patch(
                "apps.governance.atomic_files.tempfile.mkstemp",
                side_effect=OSError("synthetic mkstemp failure"),
            ),
            self.assertRaises(PrivateAtomicWriteError),
        ):
            self._write()
        self._assert_clean()

    def test_fchmod_failure_closes_descriptor_and_removes_temporary_file(self) -> None:
        if os.name != "posix":
            self.skipTest("POSIX descriptor modes are unavailable")
        real_mkstemp = tempfile.mkstemp
        descriptors: list[int] = []

        def tracked_mkstemp(*args: object, **kwargs: object) -> tuple[int, str]:
            descriptor, name = real_mkstemp(*args, **kwargs)
            descriptors.append(descriptor)
            return descriptor, name

        with (
            mock.patch(
                "apps.governance.atomic_files.tempfile.mkstemp",
                side_effect=tracked_mkstemp,
            ),
            mock.patch(
                "apps.governance.atomic_files.os.fchmod",
                side_effect=OSError("synthetic fchmod failure"),
            ),
            self.assertRaises(PrivateAtomicWriteError),
        ):
            self._write()
        self.assertEqual(len(descriptors), 1)
        with self.assertRaises(OSError):
            os.fstat(descriptors[0])
        self._assert_clean()

    def test_fdopen_failure_closes_descriptor_and_removes_temporary_file(self) -> None:
        real_mkstemp = tempfile.mkstemp
        descriptors: list[int] = []

        def tracked_mkstemp(*args: object, **kwargs: object) -> tuple[int, str]:
            descriptor, name = real_mkstemp(*args, **kwargs)
            descriptors.append(descriptor)
            return descriptor, name

        with (
            mock.patch(
                "apps.governance.atomic_files.tempfile.mkstemp",
                side_effect=tracked_mkstemp,
            ),
            mock.patch(
                "apps.governance.atomic_files.os.fdopen",
                side_effect=OSError("synthetic fdopen failure"),
            ),
            self.assertRaises(PrivateAtomicWriteError),
        ):
            self._write()
        with self.assertRaises(OSError):
            os.fstat(descriptors[0])
        self._assert_clean()

    def test_write_failure_removes_temporary_file(self) -> None:
        with (
            mock.patch(
                "apps.governance.atomic_files._write_file",
                side_effect=OSError("synthetic write failure"),
            ),
            self.assertRaises(PrivateAtomicWriteError),
        ):
            self._write()
        self._assert_clean()

    def test_file_fsync_failure_removes_temporary_file(self) -> None:
        real_fsync = os.fsync
        calls = 0

        def fail_first_fsync(descriptor: int) -> None:
            nonlocal calls
            calls += 1
            if calls == 1:
                raise OSError("synthetic file fsync failure")
            real_fsync(descriptor)

        with (
            mock.patch(
                "apps.governance.atomic_files.os.fsync",
                side_effect=fail_first_fsync,
            ),
            self.assertRaises(PrivateAtomicWriteError),
        ):
            self._write()
        self._assert_clean()

    def test_replace_failure_removes_temporary_file(self) -> None:
        with (
            mock.patch(
                "apps.governance.atomic_files.os.replace",
                side_effect=OSError("synthetic replace failure"),
            ),
            self.assertRaises(PrivateAtomicWriteError),
        ):
            self._write()
        self._assert_clean()

    def test_replace_then_raise_detects_and_removes_promoted_destination(self) -> None:
        real_replace = os.replace

        def replace_then_raise(source: Path, destination: Path) -> None:
            real_replace(source, destination)
            raise OSError("synthetic post-replace interruption")

        with (
            mock.patch(
                "apps.governance.atomic_files.os.replace",
                side_effect=replace_then_raise,
            ),
            self.assertRaises(PrivateAtomicWriteError),
        ):
            self._write()
        self._assert_clean()

    def test_destination_chmod_failure_removes_promoted_destination(self) -> None:
        if os.name != "posix":
            self.skipTest("POSIX destination modes are unavailable")
        with (
            mock.patch(
                "apps.governance.atomic_files.os.chmod",
                side_effect=OSError("synthetic destination chmod failure"),
            ),
            self.assertRaises(PrivateAtomicWriteError),
        ):
            self._write()
        self._assert_clean()

    def test_promotion_directory_fsync_failure_removes_destination(self) -> None:
        from apps.governance import atomic_files

        real_fsync_directory = atomic_files._fsync_directory
        calls = 0

        def fail_first(directory: Path) -> None:
            nonlocal calls
            calls += 1
            if calls == 1:
                raise OSError("synthetic promotion directory fsync failure")
            real_fsync_directory(directory)

        with (
            mock.patch(
                "apps.governance.atomic_files._fsync_directory",
                side_effect=fail_first,
            ),
            self.assertRaises(PrivateAtomicWriteError),
        ):
            self._write()
        self._assert_clean()

    def test_directory_open_failure_removes_promoted_destination(self) -> None:
        if os.name != "posix":
            self.skipTest("POSIX directory descriptors are unavailable")
        real_open = os.open
        calls = 0

        def fail_first_open(
            path: os.PathLike[str] | str,
            flags: int,
            *args: object,
            **kwargs: object,
        ) -> int:
            nonlocal calls
            calls += 1
            if calls == 1:
                raise OSError("synthetic directory open failure")
            return real_open(path, flags, *args, **kwargs)

        with (
            mock.patch(
                "apps.governance.atomic_files.os.open",
                side_effect=fail_first_open,
            ),
            self.assertRaises(PrivateAtomicWriteError),
        ):
            self._write()
        self._assert_clean()

    def test_metadata_failure_removes_promoted_destination_and_retry_succeeds(self) -> None:
        calls = 0

        def fail_metadata() -> None:
            nonlocal calls
            calls += 1
            raise RuntimeError("synthetic metadata failure")

        with self.assertRaisesRegex(RuntimeError, "synthetic metadata failure"):
            self._write(fail_metadata)
        self._assert_clean()
        self.assertEqual(calls, 1)
        self.assertEqual(self._write(), "committed")
        self.assertEqual(self.destination.read_bytes(), self.payload)

    def test_destination_unlink_failure_is_explicit_and_recovery_is_idempotent(self) -> None:
        real_unlink = Path.unlink

        def fail_destination(path: Path, *args: object, **kwargs: object) -> None:
            if path == self.destination:
                raise OSError("synthetic destination unlink failure")
            real_unlink(path, *args, **kwargs)

        def fail_metadata() -> None:
            raise RuntimeError("synthetic metadata failure")

        with mock.patch(
            "pathlib.Path.unlink",
            autospec=True,
            side_effect=fail_destination,
        ):
            with self.assertRaises(PrivateAtomicWriteIntegrityError) as failure:
                self._write(fail_metadata)
        self.assertTrue(self.destination.is_file())
        failure.exception.recover()
        failure.exception.recover()
        self._assert_clean()

    def test_cleanup_directory_fsync_failure_is_explicit_and_recoverable(self) -> None:
        from apps.governance import atomic_files

        real_fsync_directory = atomic_files._fsync_directory
        calls = 0

        def fail_cleanup_sync(directory: Path) -> None:
            nonlocal calls
            calls += 1
            if calls == 3:
                raise OSError("synthetic cleanup directory fsync failure")
            real_fsync_directory(directory)

        def fail_metadata() -> None:
            raise RuntimeError("synthetic metadata failure")

        with mock.patch(
            "apps.governance.atomic_files._fsync_directory",
            side_effect=fail_cleanup_sync,
        ):
            with self.assertRaises(PrivateAtomicWriteIntegrityError) as failure:
                self._write(fail_metadata)
        self._assert_clean()
        failure.exception.recover()
        failure.exception.recover()

    def test_temporary_unlink_failure_is_explicit_and_recoverable(self) -> None:
        real_unlink = Path.unlink

        def fail_temporary(path: Path, *args: object, **kwargs: object) -> None:
            if path.parent == self.tmp_root and path.name.startswith("atomic-"):
                raise OSError("synthetic temporary unlink failure")
            real_unlink(path, *args, **kwargs)

        with (
            mock.patch(
                "apps.governance.atomic_files._write_file",
                side_effect=OSError("synthetic write failure"),
            ),
            mock.patch(
                "pathlib.Path.unlink",
                autospec=True,
                side_effect=fail_temporary,
            ),
        ):
            with self.assertRaises(PrivateAtomicWriteIntegrityError) as failure:
                self._write()
        self.assertEqual(len(list(self.tmp_root.iterdir())), 1)
        failure.exception.recover()
        failure.exception.recover()
        self._assert_clean()


class PrivateAtomicWriteIntegrationTests(Care4DomainTestCase):
    def _requested_export(self) -> PrivacyExport:
        recipient = self.create_recipient()
        self.create_active_consent(
            subject_uuid=recipient.id,
            purpose=ConsentPurpose.EXPORT,
            actor=self.privacy_admin,
        )
        return create_export_request(
            self.north,
            subject_kind=ConsentSubjectKind.CARE_RECIPIENT,
            subject_uuid=recipient.id,
            actor=self.privacy_admin,
            encrypted=True,
        )

    def _assert_no_private_artifacts(self) -> None:
        vault_files = list((self.runtime_root / "vault").rglob("*.vault"))
        export_files = list((self.runtime_root / "exports").rglob("*.export"))
        temporary_files = (
            list((self.runtime_root / "tmp").iterdir())
            if (self.runtime_root / "tmp").exists()
            else []
        )
        self.assertEqual(vault_files, [])
        self.assertEqual(export_files, [])
        self.assertEqual(temporary_files, [])

    def test_vault_database_create_failure_leaves_no_row_or_file(self) -> None:
        object_uuid = uuid.uuid4()
        with (
            mock.patch.object(
                VaultRecord.objects,
                "create",
                side_effect=OperationalError("synthetic vault metadata failure"),
            ),
            self.assertRaises(OperationalError),
        ):
            put_encrypted_file(
                organization=self.north,
                object_uuid=object_uuid,
                record_type="synthetic_atomic_media",
                schema_version="1.0",
                plaintext=b"synthetic encrypted media source",
            )
        self.assertFalse(VaultRecord.objects.filter(object_uuid=object_uuid).exists())
        self._assert_no_private_artifacts()

    def test_vault_metadata_and_cleanup_failure_requires_explicit_recovery(self) -> None:
        object_uuid = uuid.uuid4()
        real_unlink = Path.unlink

        def fail_vault_destination(path: Path, *args: object, **kwargs: object) -> None:
            if path.suffix == ".vault":
                raise OSError("synthetic vault destination cleanup failure")
            real_unlink(path, *args, **kwargs)

        with (
            mock.patch.object(
                VaultRecord.objects,
                "create",
                side_effect=OperationalError("synthetic vault metadata failure"),
            ),
            mock.patch(
                "pathlib.Path.unlink",
                autospec=True,
                side_effect=fail_vault_destination,
            ),
        ):
            with self.assertRaises(PrivateAtomicWriteIntegrityError) as failure:
                put_encrypted_file(
                    organization=self.north,
                    object_uuid=object_uuid,
                    record_type="synthetic_atomic_media",
                    schema_version="1.0",
                    plaintext=b"synthetic encrypted media source",
                )
        self.assertFalse(VaultRecord.objects.filter(object_uuid=object_uuid).exists())
        self.assertEqual(len(list((self.runtime_root / "vault").rglob("*.vault"))), 1)
        failure.exception.recover()
        failure.exception.recover()
        self._assert_no_private_artifacts()

    def test_export_database_save_failure_restores_object_and_database_state(self) -> None:
        export = self._requested_export()
        original = {
            "storage_name": export.storage_name,
            "nonce": export.nonce,
            "key_version": export.key_version,
            "content_digest": export.content_digest,
            "payload_size": export.payload_size,
            "status": export.status,
        }
        real_save = PrivacyExport.save

        def fail_ready(target: PrivacyExport, *args: object, **kwargs: object) -> None:
            if target.id == export.id and target.status == "READY":
                raise OperationalError("synthetic export metadata failure")
            real_save(target, *args, **kwargs)

        with (
            mock.patch.object(
                PrivacyExport,
                "save",
                autospec=True,
                side_effect=fail_ready,
            ),
            self.assertRaises(OperationalError),
        ):
            generate_privacy_export(export, actor=self.privacy_admin)
        self.assertEqual(
            {field: getattr(export, field) for field in original},
            original,
        )
        persisted = PrivacyExport.objects.get(id=export.id)
        self.assertEqual(
            {field: getattr(persisted, field) for field in original},
            original,
        )
        self._assert_no_private_artifacts()

    def test_export_audit_failure_rolls_back_ready_metadata_and_file(self) -> None:
        export = self._requested_export()
        with (
            mock.patch(
                "apps.governance.exporting.append_event",
                side_effect=OperationalError("synthetic export audit failure"),
            ),
            self.assertRaises(OperationalError),
        ):
            generate_privacy_export(export, actor=self.privacy_admin)
        export.refresh_from_db()
        self.assertEqual(export.status, "REQUESTED")
        self.assertEqual(export.storage_name, "")
        self.assertIsNone(export.nonce)
        self.assertIsNone(export.key_version)
        self.assertEqual(export.content_digest, "")
        self.assertEqual(export.payload_size, 0)
        self._assert_no_private_artifacts()

    def test_export_cleanup_failure_never_leaves_false_ready_metadata(self) -> None:
        export = self._requested_export()
        real_save = PrivacyExport.save
        real_unlink = Path.unlink

        def fail_ready(target: PrivacyExport, *args: object, **kwargs: object) -> None:
            if target.id == export.id and target.status == "READY":
                raise OperationalError("synthetic export metadata failure")
            real_save(target, *args, **kwargs)

        def fail_export_destination(path: Path, *args: object, **kwargs: object) -> None:
            if path.suffix == ".export":
                raise OSError("synthetic export destination cleanup failure")
            real_unlink(path, *args, **kwargs)

        with (
            mock.patch.object(
                PrivacyExport,
                "save",
                autospec=True,
                side_effect=fail_ready,
            ),
            mock.patch(
                "pathlib.Path.unlink",
                autospec=True,
                side_effect=fail_export_destination,
            ),
        ):
            with self.assertRaises(PrivateAtomicWriteIntegrityError) as failure:
                generate_privacy_export(export, actor=self.privacy_admin)
        self.assertEqual(export.status, "REQUESTED")
        self.assertEqual(export.storage_name, "")
        persisted = PrivacyExport.objects.get(id=export.id)
        self.assertEqual(persisted.status, "REQUESTED")
        self.assertEqual(persisted.storage_name, "")
        self.assertEqual(len(list((self.runtime_root / "exports").rglob("*.export"))), 1)
        failure.exception.recover()
        failure.exception.recover()
        self._assert_no_private_artifacts()
