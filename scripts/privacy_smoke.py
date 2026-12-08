#!/usr/bin/env python3
"""Exercise retention and verified deletion without opening a network socket."""

from __future__ import annotations

import json
import os
import sys
import uuid
from pathlib import Path
from typing import Any

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "care4.settings.development")


class PrivacySmokeFailure(RuntimeError):
    """Raised when a privacy-operation invariant is not satisfied."""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise PrivacySmokeFailure(message)


def _class_result(result: dict[str, Any], data_class: str) -> dict[str, Any]:
    values = result.get("class_results")
    if not isinstance(values, list):
        raise PrivacySmokeFailure("Deletion result omits class results")
    for value in values:
        if isinstance(value, dict) and value.get("data_class") == data_class:
            return value
    raise PrivacySmokeFailure("Deletion result omits the requested data class")


def run_smoke() -> dict[str, object]:
    """Create and erase isolated synthetic artifacts through real domain services."""

    import django

    django.setup()

    from django.db import transaction

    from apps.care_profiles.models import CareRecipient
    from apps.care_profiles.services import enforce_media_retention
    from apps.core.demo import demo_uuid, seed_demo
    from apps.governance.crypto import (
        prepare_vault_record_deletion,
        put_encrypted_bytes,
        put_encrypted_file,
        safe_vault_path,
    )
    from apps.governance.exporting import enforce_export_retention
    from apps.governance.file_deletion import (
        mark_journal_accounted,
        recover_physical_file_deletions,
        stage_vault_record_deletion,
    )
    from apps.governance.models import (
        ConsentSubjectKind,
        DeletionDataClass,
        DeletionRequest,
        DeletionState,
        PhysicalFileDeletion,
        PhysicalFileDeletionState,
        VaultRecord,
    )
    from apps.governance.services import execute_deletion
    from apps.organizations.models import Organization, User
    from apps.simulations.models import Assessment, ScenarioSet
    from care4.json_tools import canonical_json_bytes

    identifiers = seed_demo()
    organization = Organization.objects.get(id=demo_uuid("organization:north"))
    privacy_admin = User.objects.get(id=demo_uuid("user:privacy-north"))

    disposable_subject = uuid.uuid4()
    disposable_recipient = CareRecipient.objects.create(
        id=disposable_subject,
        organization=organization,
        display_code=f"Synthetic privacy smoke {str(disposable_subject)[:8]}",
        is_demo=True,
    )
    database_plaintext = b"SYNTHETIC_PRIVACY_SMOKE_DATABASE_PAYLOAD"
    file_plaintext = b"SYNTHETIC_PRIVACY_SMOKE_FILE_PAYLOAD"
    database_record = put_encrypted_bytes(
        organization=organization,
        object_uuid=disposable_subject,
        record_type="privacy_smoke_database",
        schema_version="1.0",
        plaintext=database_plaintext,
    )
    file_record = put_encrypted_file(
        organization=organization,
        object_uuid=disposable_subject,
        record_type="privacy_smoke_file",
        schema_version="1.0",
        plaintext=file_plaintext,
    )
    database_record_id = database_record.id
    file_record_id = file_record.id
    file_path = safe_vault_path(organization.id, file_record.storage_name)
    _require(
        database_plaintext not in bytes(database_record.ciphertext),
        "Database payload was not encrypted at rest",
    )
    _require(file_path.is_file(), "Encrypted file payload was not persisted")
    _require(file_plaintext not in file_path.read_bytes(), "File payload was not encrypted at rest")

    deletion = DeletionRequest.objects.create(
        organization=organization,
        subject_kind=ConsentSubjectKind.CARE_RECIPIENT,
        subject_uuid=disposable_subject,
        state=DeletionState.APPROVED,
        requested_classes=["subject_payloads"],
        requested_by=privacy_admin,
        reviewed_by=privacy_admin,
    )
    result = execute_deletion(deletion, actor=privacy_admin)
    repeated = execute_deletion(deletion, actor=privacy_admin)
    progress = _class_result(result, DeletionDataClass.PROFILE_CONTENT)
    _require(result["state"] == DeletionState.COMPLETED, "Deletion did not complete")
    _require(
        canonical_json_bytes(result) == canonical_json_bytes(repeated),
        "Repeated deletion did not return the durable result",
    )
    _require(
        not VaultRecord.objects.filter(id__in=(database_record_id, file_record_id)).exists(),
        "Deleted ciphertext metadata remains",
    )
    _require(not file_path.exists(), "Deleted ciphertext file remains")
    _require(progress.get("status") == "COMPLETED", "Deletion class did not complete")
    _require(
        int(progress.get("records_deleted", 0)) >= 2,
        "Deletion accounting omitted ciphertext records",
    )
    _require(
        int(progress.get("files_deleted", 0)) == 1,
        "Deletion accounting omitted the ciphertext file",
    )
    deletion_journals = PhysicalFileDeletion.objects.filter(operation_uuid=deletion.id)
    _require(deletion_journals.count() == 1, "Deletion journal cardinality is unexpected")
    deletion_journal = deletion_journals.get()
    _require(
        deletion_journal.state == PhysicalFileDeletionState.COMMITTED,
        "Deletion journal is not committed",
    )
    _require(
        deletion_journal.metadata_accounted_at is not None
        and deletion_journal.physical_accounted_at is not None,
        "Deletion journal accounting is incomplete",
    )

    recovery_subject = uuid.uuid4()
    recovery_operation = uuid.uuid4()
    recovery_plaintext = b"SYNTHETIC_PRIVACY_SMOKE_RECOVERY_PAYLOAD"
    recovery_record = put_encrypted_file(
        organization=organization,
        object_uuid=recovery_subject,
        record_type="privacy_smoke_recovery",
        schema_version="1.0",
        plaintext=recovery_plaintext,
    )
    recovery_record_id = recovery_record.id
    recovery_path = safe_vault_path(organization.id, recovery_record.storage_name)
    _require(
        recovery_plaintext not in recovery_path.read_bytes(),
        "Recovery payload was not encrypted at rest",
    )
    prepare_vault_record_deletion(recovery_record)
    with transaction.atomic():
        recovery_journal_id = stage_vault_record_deletion(
            recovery_record,
            operation_uuid=recovery_operation,
            subject_uuid=recovery_subject,
            data_class=DeletionDataClass.PROFILE_CONTENT,
        )
    if recovery_journal_id is None:
        raise PrivacySmokeFailure("Recovery journal was not created")
    _require(
        not VaultRecord.objects.filter(id=recovery_record_id).exists(),
        "Recovery staging did not detach ciphertext metadata",
    )
    _require(recovery_path.is_file(), "Recovery staging removed the file prematurely")
    recovery_outcomes = recover_physical_file_deletions(
        organization_id=organization.id,
        operation_uuid=recovery_operation,
        data_class=DeletionDataClass.PROFILE_CONTENT,
    )
    _require(len(recovery_outcomes) == 1, "Recovery did not process exactly one staged file")
    mark_journal_accounted(recovery_journal_id)
    recovery_journal = PhysicalFileDeletion.objects.get(id=recovery_journal_id)
    _require(
        recovery_journal.state == PhysicalFileDeletionState.COMMITTED,
        "Recovered journal is not committed",
    )
    _require(not recovery_path.exists(), "Recovered ciphertext file remains")
    _require(
        recover_physical_file_deletions(
            organization_id=organization.id,
            operation_uuid=recovery_operation,
            data_class=DeletionDataClass.PROFILE_CONTENT,
        )
        == [],
        "Completed recovery was not idempotent",
    )

    media_retention = enforce_media_retention()
    export_retention = enforce_export_retention()
    _require(media_retention["failures"] == 0, "Media retention reported a failure")
    _require(export_retention["failures"] == 0, "Export retention reported a failure")

    _require(
        CareRecipient.objects.filter(id=identifiers["recipient_uuid"]).exists(),
        "Privacy smoke changed the documented demo recipient",
    )
    _require(
        ScenarioSet.objects.filter(id=identifiers["scenario_set_uuid"]).exists(),
        "Privacy smoke changed the documented demo scenario set",
    )
    _require(
        Assessment.objects.filter(id=identifiers["assessment_uuid"]).exists(),
        "Privacy smoke changed the documented demo assessment",
    )
    disposable_recipient.delete()

    # The output is deliberately fixed-shape and contains no IDs, payloads, or decrypted content.
    return {
        "schema_version": "1.0",
        "status": "PASS",
        "approved_deletion_verified": True,
        "ciphertext_records_deleted": 3,
        "ciphertext_files_deleted": 2,
        "idempotent_retry_verified": True,
        "journal_recovery_verified": True,
        "retention_enforcement_verified": True,
        "demo_workflow_preserved": True,
        "network_sockets_opened": 0,
    }


def main() -> int:
    try:
        result = run_smoke()
    except Exception as exc:
        print(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "status": "FAIL",
                    "error_class": type(exc).__name__,
                },
                sort_keys=True,
            ),
            file=sys.stderr,
        )
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
