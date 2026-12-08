"""Crash-consistency tests for journaled vault and export file deletion."""

from __future__ import annotations

import uuid
from datetime import timedelta
from pathlib import Path
from unittest import mock

from django.db import OperationalError, transaction
from django.utils import timezone

from apps.governance.crypto import (
    delete_vault_record,
    put_encrypted_file,
    safe_vault_path,
)
from apps.governance.exporting import delete_export_file, generate_privacy_export
from apps.governance.file_deletion import (
    PhysicalFileDeletionError,
    PhysicalFileDeletionIntegrityError,
    finalize_physical_file_deletion,
    stage_vault_record_deletion,
)
from apps.governance.models import (
    ConsentPurpose,
    ConsentSubjectKind,
    DeletionDataClass,
    DeletionRequest,
    DeletionState,
    PhysicalFileDeletion,
    PhysicalFileDeletionResult,
    PhysicalFileDeletionState,
    PrivacyExport,
    VaultFileRotation,
    VaultRecord,
)
from apps.governance.services import create_export_request, execute_deletion
from tests.domain_support import Care4DomainTestCase


class PhysicalFileDeletionJournalTests(Care4DomainTestCase):
    def _vault_file(self, marker: bytes = b"synthetic journal payload") -> tuple[VaultRecord, Path]:
        record = put_encrypted_file(
            organization=self.north,
            object_uuid=uuid.uuid4(),
            record_type="synthetic_journal_media",
            schema_version="1.0",
            plaintext=marker,
        )
        return record, safe_vault_path(self.north.id, record.storage_name)

    def _ready_export(self) -> tuple[PrivacyExport, Path]:
        recipient = self.create_recipient()
        self.create_active_consent(
            subject_uuid=recipient.id,
            purpose=ConsentPurpose.EXPORT,
            actor=self.privacy_admin,
        )
        export = create_export_request(
            self.north,
            subject_kind=ConsentSubjectKind.CARE_RECIPIENT,
            subject_uuid=recipient.id,
            actor=self.privacy_admin,
            encrypted=True,
        )
        generate_privacy_export(export, actor=self.privacy_admin)
        export.refresh_from_db()
        return (
            export,
            self.runtime_root / "exports" / str(self.north.id) / export.storage_name,
        )

    def test_vault_unlink_failure_leaves_durable_staged_journal_and_no_live_row(
        self,
    ) -> None:
        record, path = self._vault_file()
        real_unlink = Path.unlink

        def fail_target(candidate: Path, *args: object, **kwargs: object) -> None:
            if candidate == path:
                raise OSError("synthetic unlink failure")
            real_unlink(candidate, *args, **kwargs)

        with mock.patch("pathlib.Path.unlink", autospec=True, side_effect=fail_target):
            with self.assertRaises(PhysicalFileDeletionError):
                delete_vault_record(record)

        journal = PhysicalFileDeletion.objects.get(target_uuid=record.id)
        self.assertEqual(journal.state, PhysicalFileDeletionState.STAGED)
        self.assertFalse(VaultRecord.objects.filter(id=record.id).exists())
        self.assertTrue(path.is_file())

        outcome = finalize_physical_file_deletion(journal.id)
        journal.refresh_from_db()
        self.assertEqual(outcome.result, PhysicalFileDeletionResult.REMOVED)
        self.assertEqual(journal.state, PhysicalFileDeletionState.COMMITTED)
        self.assertFalse(path.exists())

    def test_crash_after_unlink_resumes_as_already_absent_without_false_count(
        self,
    ) -> None:
        record, path = self._vault_file()
        with transaction.atomic():
            journal_id = stage_vault_record_deletion(
                record,
                operation_uuid=uuid.uuid4(),
                subject_uuid=uuid.uuid4(),
                data_class=DeletionDataClass.ROUTINE_MEDIA,
            )
        assert journal_id is not None
        real_save = PhysicalFileDeletion.save
        failed = False

        def fail_commit(journal: PhysicalFileDeletion, *args: object, **kwargs: object) -> None:
            nonlocal failed
            if (
                not failed
                and journal.id == journal_id
                and journal.state == PhysicalFileDeletionState.COMMITTED
            ):
                failed = True
                raise OperationalError("synthetic journal commit failure")
            real_save(journal, *args, **kwargs)

        with mock.patch.object(
            PhysicalFileDeletion,
            "save",
            autospec=True,
            side_effect=fail_commit,
        ):
            with self.assertRaises(OperationalError):
                finalize_physical_file_deletion(journal_id)

        self.assertTrue(failed)
        self.assertFalse(path.exists())
        self.assertEqual(
            PhysicalFileDeletion.objects.get(id=journal_id).state,
            PhysicalFileDeletionState.STAGED,
        )
        recovered = finalize_physical_file_deletion(journal_id)
        self.assertEqual(recovered.result, PhysicalFileDeletionResult.ALREADY_ABSENT)
        self.assertFalse(recovered.file_removed)

    def test_missing_at_stage_does_not_authorize_deleting_a_new_file(self) -> None:
        record, path = self._vault_file()
        path.unlink()
        with transaction.atomic():
            journal_id = stage_vault_record_deletion(record)
        assert journal_id is not None
        replacement = b"unrelated synthetic replacement"
        path.write_bytes(replacement)

        with self.assertRaises(PhysicalFileDeletionIntegrityError):
            finalize_physical_file_deletion(journal_id)

        self.assertEqual(path.read_bytes(), replacement)
        self.assertEqual(
            PhysicalFileDeletion.objects.get(id=journal_id).state,
            PhysicalFileDeletionState.STAGED,
        )

    def test_live_vault_reference_blocks_unlink(self) -> None:
        record, path = self._vault_file()
        with transaction.atomic():
            journal_id = stage_vault_record_deletion(record)
        assert journal_id is not None
        VaultRecord.objects.create(
            organization=self.north,
            object_uuid=uuid.uuid4(),
            record_type="synthetic_live_reference",
            schema_version="1.0",
            key_version=record.key_version,
            nonce=record.nonce,
            ciphertext=b"",
            storage_kind=VaultRecord.StorageKind.FILE,
            storage_name=record.storage_name,
            content_digest=record.content_digest,
            payload_size=record.payload_size,
        )

        with self.assertRaises(PhysicalFileDeletionIntegrityError):
            finalize_physical_file_deletion(journal_id)

        self.assertTrue(path.is_file())

    def test_vault_deletion_reconciles_staged_rotation_before_its_own_journal(
        self,
    ) -> None:
        record, old_path = self._vault_file()
        staged_name = f"{uuid.uuid4().hex}.vault"
        staged_path = safe_vault_path(self.north.id, staged_name)
        staged_path.write_bytes(b"synthetic staged replacement ciphertext")
        VaultFileRotation.objects.create(
            organization=self.north,
            record=record,
            old_storage_name=record.storage_name,
            new_storage_name=staged_name,
            expected_revision=record.revision,
            lease_expires_at=timezone.now() + timedelta(minutes=5),
        )

        delete_vault_record(record)

        self.assertFalse(VaultFileRotation.objects.exists())
        self.assertFalse(VaultRecord.objects.filter(id=record.id).exists())
        self.assertFalse(staged_path.exists())
        self.assertFalse(old_path.exists())
        self.assertEqual(
            PhysicalFileDeletion.objects.get(target_uuid=record.id).state,
            PhysicalFileDeletionState.COMMITTED,
        )

    def test_export_unlink_failure_detaches_name_then_resumes(self) -> None:
        export, path = self._ready_export()
        real_unlink = Path.unlink

        def fail_target(candidate: Path, *args: object, **kwargs: object) -> None:
            if candidate == path:
                raise OSError("synthetic export unlink failure")
            real_unlink(candidate, *args, **kwargs)

        with mock.patch("pathlib.Path.unlink", autospec=True, side_effect=fail_target):
            with self.assertRaises(PhysicalFileDeletionError):
                delete_export_file(export)

        export.refresh_from_db()
        journal = PhysicalFileDeletion.objects.get(target_uuid=export.id)
        self.assertEqual(export.status, "DELETE_PENDING")
        self.assertEqual(export.storage_name, "")
        self.assertEqual(journal.state, PhysicalFileDeletionState.STAGED)
        self.assertTrue(path.is_file())

        finalize_physical_file_deletion(journal.id)
        export.refresh_from_db()
        self.assertEqual(export.status, "DELETED")
        self.assertFalse(path.exists())

    def test_final_audit_failure_keeps_checkpoint_and_retry_completes(self) -> None:
        export, path = self._ready_export()
        request = DeletionRequest.objects.create(
            organization=self.north,
            subject_uuid=export.subject_uuid,
            state=DeletionState.APPROVED,
            requested_classes=[DeletionDataClass.EXPORTS],
            requested_by=self.privacy_admin,
            reviewed_by=self.privacy_admin,
        )
        with mock.patch(
            "apps.governance.services.append_event",
            side_effect=OperationalError("synthetic final audit failure"),
        ):
            with self.assertRaises(OperationalError):
                execute_deletion(request, actor=self.privacy_admin)

        request.refresh_from_db()
        export.refresh_from_db()
        self.assertEqual(request.state, DeletionState.EXECUTING)
        self.assertEqual(request.class_results[0]["status"], "COMPLETED")
        self.assertIsNone(request.execution_lease_token)
        self.assertIsNone(request.execution_lease_expires_at)
        self.assertEqual(export.status, "DELETED")
        self.assertFalse(path.exists())

        result = execute_deletion(request, actor=self.privacy_admin)
        self.assertEqual(result["state"], DeletionState.COMPLETED)

    def test_final_result_failure_keeps_checkpoint_and_retry_completes(self) -> None:
        export, path = self._ready_export()
        request = DeletionRequest.objects.create(
            organization=self.north,
            subject_uuid=export.subject_uuid,
            state=DeletionState.APPROVED,
            requested_classes=[DeletionDataClass.EXPORTS],
            requested_by=self.privacy_admin,
            reviewed_by=self.privacy_admin,
        )
        with mock.patch(
            "apps.governance.services._persist_deletion_result",
            side_effect=OperationalError("synthetic final-result failure"),
        ):
            with self.assertRaises(OperationalError):
                execute_deletion(request, actor=self.privacy_admin)

        request.refresh_from_db()
        self.assertEqual(request.state, DeletionState.EXECUTING)
        self.assertEqual(request.class_results[0]["status"], "COMPLETED")
        self.assertIsNone(request.execution_lease_token)
        self.assertIsNone(request.execution_lease_expires_at)
        self.assertFalse(path.exists())
        result = execute_deletion(request, actor=self.privacy_admin)
        self.assertEqual(result["state"], DeletionState.COMPLETED)


class ExportConsentBindingTests(Care4DomainTestCase):
    def test_export_binds_exact_grant_and_revocation_blocks_read_then_retention_deletes(
        self,
    ) -> None:
        recipient = self.create_recipient()
        grant = self.create_active_consent(
            subject_uuid=recipient.id,
            purpose=ConsentPurpose.EXPORT,
            actor=self.privacy_admin,
        )
        export = create_export_request(
            self.north,
            subject_kind=ConsentSubjectKind.CARE_RECIPIENT,
            subject_uuid=recipient.id,
            actor=self.privacy_admin,
            encrypted=True,
        )
        self.assertEqual(export.consent_grant_id, grant.id)
        generate_privacy_export(export, actor=self.privacy_admin)
        grant.status = "REVOKED"
        grant.revoked_at = timezone.now()
        grant.save(update_fields=("status", "revoked_at"))

        from django.core.exceptions import ValidationError

        from apps.governance.exporting import enforce_export_retention, read_privacy_export

        with self.assertRaises(ValidationError):
            read_privacy_export(export, actor=self.privacy_admin)
        self.assertEqual(enforce_export_retention()["failures"], 0)
        export.refresh_from_db()
        self.assertEqual(export.status, "DELETED")
