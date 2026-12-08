"""Crash-consistent, tenant-scoped physical-file deletion journals."""

from __future__ import annotations

import os
import re
import stat
import uuid
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any

from django.conf import settings
from django.db import IntegrityError, connection, transaction
from django.db.models import Q
from django.utils import timezone

from .models import (
    PhysicalFileDeletion,
    PhysicalFileDeletionArea,
    PhysicalFileDeletionResult,
    PhysicalFileDeletionState,
    PrivacyExport,
    VaultFileRotation,
    VaultRecord,
)

JOURNAL_RETENTION = timedelta(days=7)
MAX_RECOVERY_BATCH = 500
_GENERATED_NAMES: dict[str, re.Pattern[str]] = {
    PhysicalFileDeletionArea.VAULT: re.compile(r"[0-9a-f]{32}\.vault"),
    PhysicalFileDeletionArea.EXPORT: re.compile(r"[0-9a-f]{32}\.export"),
}
_TARGET_TYPES: dict[str, str] = {
    PhysicalFileDeletionArea.VAULT: "VAULT_RECORD",
    PhysicalFileDeletionArea.EXPORT: "PRIVACY_EXPORT",
}
_SAFE_CODE = re.compile(r"[A-Z][A-Z0-9_]{1,63}")


class PhysicalFileDeletionError(OSError):
    """A retryable failure while removing a journaled physical file."""


class PhysicalFileDeletionIntegrityError(ValueError):
    """An unsafe or inconsistent deletion journal that must fail closed."""


@dataclass(frozen=True)
class PhysicalDeletionOutcome:
    journal_id: uuid.UUID
    area: str
    target_uuid: uuid.UUID
    result: str

    @property
    def file_removed(self) -> bool:
        return self.result == PhysicalFileDeletionResult.REMOVED


@dataclass(frozen=True)
class JournalProgress:
    records_deleted: int
    files_deleted: int
    metadata_journal_ids: tuple[uuid.UUID, ...]
    physical_journal_ids: tuple[uuid.UUID, ...]


def _storage_root(area: str) -> Path:
    if area == PhysicalFileDeletionArea.VAULT:
        return Path(getattr(settings, "VAULT_ROOT", settings.DATA_ROOT / "vault"))
    if area == PhysicalFileDeletionArea.EXPORT:
        return Path(getattr(settings, "EXPORT_ROOT", settings.DATA_ROOT / "exports"))
    raise PhysicalFileDeletionIntegrityError("Physical deletion storage area is unsupported")


def _validate_generated_name(area: str, storage_name: str) -> None:
    pattern = _GENERATED_NAMES.get(area)
    if pattern is None or len(storage_name) > 96 or pattern.fullmatch(storage_name) is None:
        raise PhysicalFileDeletionIntegrityError(
            "Physical deletion requires a generated internal basename"
        )


def safe_internal_file_path(*, area: str, organization_id: uuid.UUID, storage_name: str) -> Path:
    """Resolve a generated basename under a tenant root without following symlinks."""

    _validate_generated_name(area, storage_name)
    root = _storage_root(area)
    if root.is_symlink():
        raise PhysicalFileDeletionIntegrityError("Storage root must not be a symlink")
    try:
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
    except OSError as exc:
        raise PhysicalFileDeletionError("Storage root is unavailable") from exc
    tenant_root = root / str(organization_id)
    if tenant_root.is_symlink():
        raise PhysicalFileDeletionIntegrityError("Tenant storage root must not be a symlink")
    try:
        tenant_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    except OSError as exc:
        raise PhysicalFileDeletionError("Tenant storage root is unavailable") from exc
    destination = tenant_root / storage_name
    if destination.is_symlink():
        raise PhysicalFileDeletionIntegrityError("Physical deletion target must not be a symlink")
    return destination


def _regular_file_present(path: Path) -> bool:
    try:
        mode = path.stat(follow_symlinks=False).st_mode
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise PhysicalFileDeletionError("Physical deletion target is unavailable") from exc
    if stat.S_ISLNK(mode):
        raise PhysicalFileDeletionIntegrityError("Physical deletion target must not be a symlink")
    if not stat.S_ISREG(mode):
        raise PhysicalFileDeletionIntegrityError("Physical deletion target is not a regular file")
    return True


def _fsync_directory(directory: Path) -> None:
    if os.name != "posix":
        return
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    try:
        descriptor = os.open(directory, flags)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    except OSError as exc:
        raise PhysicalFileDeletionError(
            "Physical deletion directory synchronization failed"
        ) from exc


def _validate_metadata(
    *,
    area: str,
    target_type: str,
    storage_name: str,
    data_class: str,
) -> None:
    _validate_generated_name(area, storage_name)
    if _TARGET_TYPES.get(area) != target_type:
        raise PhysicalFileDeletionIntegrityError(
            "Physical deletion target type does not match its storage area"
        )
    if data_class and _SAFE_CODE.fullmatch(data_class) is None:
        raise PhysicalFileDeletionIntegrityError("Physical deletion data class is invalid")


def stage_vault_record_deletion(
    record: VaultRecord,
    *,
    operation_uuid: uuid.UUID | None = None,
    subject_uuid: uuid.UUID | None = None,
    data_class: str = "",
) -> uuid.UUID | None:
    """Delete metadata transactionally and return a journal for any file payload.

    The caller must detach every protected domain reference in the same transaction.
    File rotation must be reconciled before this function is called.
    """

    if not connection.in_atomic_block:
        raise PhysicalFileDeletionIntegrityError(
            "Vault file deletion staging requires an atomic metadata transaction"
        )
    locked = VaultRecord.objects.select_for_update().get(
        id=record.id,
        organization_id=record.organization_id,
    )
    if locked.storage_kind == VaultRecord.StorageKind.DATABASE:
        locked.delete()
        return None
    if VaultFileRotation.objects.filter(record_id=locked.id).exists():
        raise PhysicalFileDeletionIntegrityError(
            "Vault file rotation must be reconciled before deletion"
        )
    _validate_metadata(
        area=PhysicalFileDeletionArea.VAULT,
        target_type="VAULT_RECORD",
        storage_name=locked.storage_name,
        data_class=data_class,
    )
    path = safe_internal_file_path(
        area=PhysicalFileDeletionArea.VAULT,
        organization_id=locked.organization_id,
        storage_name=locked.storage_name,
    )
    present = _regular_file_present(path)
    try:
        journal = PhysicalFileDeletion.objects.create(
            organization_id=locked.organization_id,
            area=PhysicalFileDeletionArea.VAULT,
            target_uuid=locked.id,
            target_type="VAULT_RECORD",
            storage_name=locked.storage_name,
            file_present_at_stage=present,
            operation_uuid=operation_uuid,
            subject_uuid=subject_uuid,
            data_class=data_class,
            expires_at=timezone.now() + JOURNAL_RETENTION,
        )
    except IntegrityError as exc:
        raise PhysicalFileDeletionIntegrityError(
            "A physical deletion journal already owns this vault target"
        ) from exc
    locked.delete()
    return journal.id


def stage_privacy_export_deletion(
    export: PrivacyExport,
    *,
    operation_uuid: uuid.UUID | None = None,
    subject_uuid: uuid.UUID | None = None,
    data_class: str = "",
) -> uuid.UUID | None:
    """Detach an export filename and durably stage its filesystem deletion."""

    if not connection.in_atomic_block:
        raise PhysicalFileDeletionIntegrityError(
            "Privacy export deletion staging requires an atomic metadata transaction"
        )
    locked = PrivacyExport.objects.select_for_update().get(
        id=export.id,
        organization_id=export.organization_id,
    )
    existing = PhysicalFileDeletion.objects.filter(
        organization_id=locked.organization_id,
        area=PhysicalFileDeletionArea.EXPORT,
        target_uuid=locked.id,
    ).first()
    if existing is not None:
        if (
            existing.organization_id != locked.organization_id
            or existing.target_type != "PRIVACY_EXPORT"
        ):
            raise PhysicalFileDeletionIntegrityError(
                "Privacy export deletion journal is inconsistent"
            )
        if operation_uuid is not None and existing.operation_uuid is None:
            existing.operation_uuid = operation_uuid
            existing.subject_uuid = subject_uuid
            existing.data_class = data_class
            existing.save(
                update_fields=("operation_uuid", "subject_uuid", "data_class", "updated_at")
            )
        return existing.id
    if not locked.storage_name:
        locked.status = "DELETED"
        locked.save(update_fields=("status",))
        return None
    _validate_metadata(
        area=PhysicalFileDeletionArea.EXPORT,
        target_type="PRIVACY_EXPORT",
        storage_name=locked.storage_name,
        data_class=data_class,
    )
    path = safe_internal_file_path(
        area=PhysicalFileDeletionArea.EXPORT,
        organization_id=locked.organization_id,
        storage_name=locked.storage_name,
    )
    present = _regular_file_present(path)
    try:
        journal = PhysicalFileDeletion.objects.create(
            organization_id=locked.organization_id,
            area=PhysicalFileDeletionArea.EXPORT,
            target_uuid=locked.id,
            target_type="PRIVACY_EXPORT",
            storage_name=locked.storage_name,
            file_present_at_stage=present,
            operation_uuid=operation_uuid,
            subject_uuid=subject_uuid or locked.subject_uuid,
            data_class=data_class,
            expires_at=timezone.now() + JOURNAL_RETENTION,
        )
    except IntegrityError as exc:
        raise PhysicalFileDeletionIntegrityError(
            "A physical deletion journal already owns this export target"
        ) from exc
    locked.storage_name = ""
    locked.status = "DELETE_PENDING"
    locked.save(update_fields=("storage_name", "status"))
    return journal.id


def _assert_no_live_reference(journal: PhysicalFileDeletion) -> None:
    if journal.area == PhysicalFileDeletionArea.VAULT:
        if VaultRecord.objects.filter(
            id=journal.target_uuid,
            organization_id=journal.organization_id,
        ).exists():
            raise PhysicalFileDeletionIntegrityError(
                "The staged vault target metadata unexpectedly exists"
            )
        if VaultRecord.objects.filter(
            organization_id=journal.organization_id,
            storage_kind=VaultRecord.StorageKind.FILE,
            storage_name=journal.storage_name,
        ).exists():
            raise PhysicalFileDeletionIntegrityError(
                "A live vault record still references the deletion target"
            )
        if (
            VaultFileRotation.objects.filter(organization_id=journal.organization_id)
            .filter(
                Q(old_storage_name=journal.storage_name) | Q(new_storage_name=journal.storage_name)
            )
            .exists()
        ):
            raise PhysicalFileDeletionIntegrityError(
                "A vault rotation still references the deletion target"
            )
    else:
        target = PrivacyExport.objects.filter(
            id=journal.target_uuid,
            organization_id=journal.organization_id,
        ).first()
        if target is not None and (target.storage_name != "" or target.status != "DELETE_PENDING"):
            raise PhysicalFileDeletionIntegrityError(
                "The staged privacy export metadata is inconsistent"
            )
        if PrivacyExport.objects.filter(
            organization_id=journal.organization_id,
            storage_name=journal.storage_name,
        ).exists():
            raise PhysicalFileDeletionIntegrityError(
                "A live privacy export still references the deletion target"
            )


def finalize_physical_file_deletion(
    journal_id: uuid.UUID,
) -> PhysicalDeletionOutcome:
    """Verify absence or unlink one journaled file without scanning storage."""

    with transaction.atomic():
        journal = PhysicalFileDeletion.objects.select_for_update().get(id=journal_id)
        _validate_metadata(
            area=journal.area,
            target_type=journal.target_type,
            storage_name=journal.storage_name,
            data_class=journal.data_class,
        )
        if journal.state == PhysicalFileDeletionState.COMMITTED:
            return PhysicalDeletionOutcome(
                journal_id=journal.id,
                area=journal.area,
                target_uuid=journal.target_uuid,
                result=journal.result,
            )
        _assert_no_live_reference(journal)
        path = safe_internal_file_path(
            area=journal.area,
            organization_id=journal.organization_id,
            storage_name=journal.storage_name,
        )
        present = _regular_file_present(path)
        if present and not journal.file_present_at_stage:
            raise PhysicalFileDeletionIntegrityError(
                "An unjournaled file appeared at a staged deletion target"
            )
        if present:
            try:
                path.unlink()
            except OSError as exc:
                raise PhysicalFileDeletionError("Physical file deletion failed") from exc
            _fsync_directory(path.parent)
            result = PhysicalFileDeletionResult.REMOVED
        elif journal.file_present_at_stage:
            result = PhysicalFileDeletionResult.ALREADY_ABSENT
        else:
            result = PhysicalFileDeletionResult.MISSING_AT_STAGE
        now = timezone.now()
        journal.state = PhysicalFileDeletionState.COMMITTED
        journal.result = result
        journal.committed_at = now
        journal.save(update_fields=("state", "result", "committed_at", "updated_at"))
        if journal.area == PhysicalFileDeletionArea.EXPORT:
            PrivacyExport.objects.filter(
                id=journal.target_uuid,
                organization_id=journal.organization_id,
                storage_name="",
                status="DELETE_PENDING",
            ).update(status="DELETED")
        return PhysicalDeletionOutcome(
            journal_id=journal.id,
            area=journal.area,
            target_uuid=journal.target_uuid,
            result=result,
        )


def recover_physical_file_deletions(
    *,
    organization_id: uuid.UUID | None = None,
    area: str | None = None,
    operation_uuid: uuid.UUID | None = None,
    data_class: str | None = None,
    batch_size: int = 100,
) -> list[PhysicalDeletionOutcome]:
    if batch_size < 1 or batch_size > MAX_RECOVERY_BATCH:
        raise PhysicalFileDeletionIntegrityError(
            "Physical deletion recovery batch must be between 1 and 500"
        )
    query = PhysicalFileDeletion.objects.filter(state=PhysicalFileDeletionState.STAGED)
    if organization_id is not None:
        query = query.filter(organization_id=organization_id)
    if area is not None:
        query = query.filter(area=area)
    if operation_uuid is not None:
        query = query.filter(operation_uuid=operation_uuid)
    if data_class is not None:
        query = query.filter(data_class=data_class)
    ids = list(query.order_by("created_at", "id").values_list("id", flat=True)[:batch_size])
    return [finalize_physical_file_deletion(journal_id) for journal_id in ids]


def adopt_subject_file_deletions(
    *,
    organization_id: uuid.UUID,
    subject_uuid: uuid.UUID,
    operation_uuid: uuid.UUID,
    data_class: str,
) -> None:
    if _SAFE_CODE.fullmatch(data_class) is None:
        raise PhysicalFileDeletionIntegrityError("Physical deletion data class is invalid")
    PhysicalFileDeletion.objects.filter(
        organization_id=organization_id,
        subject_uuid=subject_uuid,
        operation_uuid__isnull=True,
        data_class=data_class,
    ).update(operation_uuid=operation_uuid, updated_at=timezone.now())


def unaccounted_journal_progress(*, operation_uuid: uuid.UUID, data_class: str) -> JournalProgress:
    journals = list(
        PhysicalFileDeletion.objects.filter(
            operation_uuid=operation_uuid,
            data_class=data_class,
        ).order_by("created_at", "id")
    )
    metadata = tuple(journal.id for journal in journals if journal.metadata_accounted_at is None)
    physical = tuple(
        journal.id
        for journal in journals
        if journal.physical_accounted_at is None
        and journal.state == PhysicalFileDeletionState.COMMITTED
    )
    return JournalProgress(
        records_deleted=sum(
            1
            for journal in journals
            if journal.id in metadata and journal.area == PhysicalFileDeletionArea.VAULT
        ),
        files_deleted=sum(
            1
            for journal in journals
            if journal.id in physical and journal.result == PhysicalFileDeletionResult.REMOVED
        ),
        metadata_journal_ids=metadata,
        physical_journal_ids=physical,
    )


def mark_journal_progress_accounted(progress: JournalProgress) -> None:
    now = timezone.now()
    if progress.metadata_journal_ids:
        PhysicalFileDeletion.objects.filter(
            id__in=progress.metadata_journal_ids,
            metadata_accounted_at__isnull=True,
        ).update(metadata_accounted_at=now, updated_at=now)
    if progress.physical_journal_ids:
        PhysicalFileDeletion.objects.filter(
            id__in=progress.physical_journal_ids,
            physical_accounted_at__isnull=True,
            state=PhysicalFileDeletionState.COMMITTED,
        ).update(physical_accounted_at=now, updated_at=now)


def mark_journal_accounted(journal_id: uuid.UUID) -> None:
    now = timezone.now()
    PhysicalFileDeletion.objects.filter(
        id=journal_id,
        state=PhysicalFileDeletionState.COMMITTED,
    ).update(
        metadata_accounted_at=now,
        physical_accounted_at=now,
        updated_at=now,
    )


def prune_expired_file_deletion_journals(*, at: Any | None = None) -> int:
    now = at or timezone.now()
    deletable = PhysicalFileDeletion.objects.filter(
        state=PhysicalFileDeletionState.COMMITTED,
        expires_at__lte=now,
    ).filter(
        Q(operation_uuid__isnull=True)
        | Q(metadata_accounted_at__isnull=False, physical_accounted_at__isnull=False)
    )
    return deletable.delete()[0]
