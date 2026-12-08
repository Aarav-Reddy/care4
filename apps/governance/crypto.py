"""Tenant-scoped authenticated encryption and signing-key management."""

from __future__ import annotations

import hashlib
import os
import secrets
import tempfile
import uuid
from datetime import timedelta
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
    PublicFormat,
)
from django.conf import settings
from django.db import IntegrityError, connection, transaction
from django.db.models import F, Q
from django.utils import timezone

from apps.organizations.models import (
    Organization,
    OrganizationDataKey,
    OrganizationSigningKey,
)
from care4.config import ConfigurationError, decode_master_key
from care4.json_tools import (
    StrictJsonError,
    canonical_json_bytes,
    strict_json_loads,
    validate_schema,
)
from care4.safe_files import SafeFileError, read_bounded_regular_file

from .atomic_files import write_private_file_atomic
from .models import VaultFileRotation, VaultFileRotationState, VaultRecord

MAX_JSON_PAYLOAD = 1_048_576
MAX_BINARY_PAYLOAD = 15 * 1024 * 1024
AES_GCM_TAG_BYTES = 16
FILE_ROTATION_LEASE = timedelta(minutes=5)


class VaultError(RuntimeError):
    """Safe vault error without sensitive data."""


class VaultIntegrityError(VaultError):
    pass


class VaultKeyError(VaultError):
    pass


class VaultConflictError(VaultError):
    pass


def _master_key() -> bytes:
    try:
        return decode_master_key(settings.CARE4_MASTER_KEY_V1)
    except ConfigurationError as exc:
        raise VaultKeyError("The local master key is missing or invalid") from exc


def _key_wrap_aad(organization_id: uuid.UUID, key_version: int, master_version: int) -> bytes:
    return canonical_json_bytes(
        {
            "envelope_version": "1.0",
            "key_version": key_version,
            "master_key_version": master_version,
            "organization_uuid": str(organization_id),
            "purpose": "tenant-data-key-wrap",
        }
    )


def _record_aad(
    organization_id: uuid.UUID,
    object_uuid: uuid.UUID,
    record_type: str,
    schema_version: str,
    key_version: int,
) -> bytes:
    return canonical_json_bytes(
        {
            "envelope_version": "1.0",
            "key_version": key_version,
            "object_uuid": str(object_uuid),
            "organization_uuid": str(organization_id),
            "record_type": record_type,
            "schema_version": schema_version,
        }
    )


def _signing_aad(
    organization_id: uuid.UUID, signing_version: int, tenant_key_version: int
) -> bytes:
    return canonical_json_bytes(
        {
            "envelope_version": "1.0",
            "organization_uuid": str(organization_id),
            "purpose": "assessment-signing-private-key",
            "signing_key_version": signing_version,
            "tenant_key_version": tenant_key_version,
        }
    )


def create_initial_keys(
    organization: Organization,
) -> tuple[OrganizationDataKey, OrganizationSigningKey]:
    with transaction.atomic():
        data_key = OrganizationDataKey.objects.filter(
            organization=organization, active=True
        ).first()
        if data_key is None:
            data_key = _create_data_key(organization, 1)
        signing_key = OrganizationSigningKey.objects.filter(
            organization=organization, active=True
        ).first()
        if signing_key is None:
            signing_key = _create_signing_key(organization, data_key, 1)
    return data_key, signing_key


def _create_data_key(
    organization: Organization, key_version: int, *, reason: str = ""
) -> OrganizationDataKey:
    tenant_key = secrets.token_bytes(32)
    nonce = secrets.token_bytes(12)
    master_version = settings.CARE4_MASTER_KEY_VERSION
    ciphertext = AESGCM(_master_key()).encrypt(
        nonce,
        tenant_key,
        _key_wrap_aad(organization.id, key_version, master_version),
    )
    return OrganizationDataKey.objects.create(
        organization=organization,
        key_version=key_version,
        master_key_version=master_version,
        nonce=nonce,
        wrapped_ciphertext=ciphertext,
        rotation_reason_code=reason,
    )


def unwrap_data_key(
    organization: Organization,
    key_version: int,
    *,
    master_key: bytes | None = None,
) -> bytes:
    try:
        key = OrganizationDataKey.objects.get(organization=organization, key_version=key_version)
    except OrganizationDataKey.DoesNotExist as exc:
        raise VaultKeyError("Required organization key version is unavailable") from exc
    try:
        return AESGCM(master_key or _master_key()).decrypt(
            bytes(key.nonce),
            bytes(key.wrapped_ciphertext),
            _key_wrap_aad(organization.id, key.key_version, key.master_key_version),
        )
    except InvalidTag as exc:
        raise VaultIntegrityError("Organization key authentication failed") from exc


def active_data_key(organization: Organization) -> tuple[OrganizationDataKey, bytes]:
    try:
        row = OrganizationDataKey.objects.get(organization=organization, active=True)
    except OrganizationDataKey.DoesNotExist as exc:
        raise VaultKeyError("No active organization data key exists") from exc
    return row, unwrap_data_key(organization, row.key_version)


def rotate_tenant_key(organization: Organization, *, reason: str) -> OrganizationDataKey:
    with transaction.atomic():
        Organization.objects.select_for_update().get(id=organization.id)
        current = (
            OrganizationDataKey.objects.select_for_update()
            .filter(organization=organization, active=True)
            .first()
        )
        version = (
            OrganizationDataKey.objects.filter(organization=organization)
            .order_by("-key_version")
            .values_list("key_version", flat=True)
            .first()
            or 0
        ) + 1
        if current is not None:
            current.active = False
            current.retired_at = timezone.now()
            current.save(update_fields=("active", "retired_at"))
        try:
            return _create_data_key(organization, version, reason=reason[:64])
        except IntegrityError as exc:
            raise VaultConflictError("Concurrent organization key rotation") from exc


def _create_signing_key(
    organization: Organization,
    data_key_row: OrganizationDataKey,
    signing_version: int,
) -> OrganizationSigningKey:
    private_key = Ed25519PrivateKey.generate()
    raw_private = private_key.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())
    raw_public = private_key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    nonce = secrets.token_bytes(12)
    tenant_key = unwrap_data_key(organization, data_key_row.key_version)
    encrypted = AESGCM(tenant_key).encrypt(
        nonce,
        raw_private,
        _signing_aad(organization.id, signing_version, data_key_row.key_version),
    )
    return OrganizationSigningKey.objects.create(
        organization=organization,
        signing_key_version=signing_version,
        tenant_key_version=data_key_row.key_version,
        nonce=nonce,
        encrypted_private_key=encrypted,
        public_key=raw_public,
    )


def private_signing_key(row: OrganizationSigningKey) -> Ed25519PrivateKey:
    tenant_key = unwrap_data_key(row.organization, row.tenant_key_version)
    try:
        raw = AESGCM(tenant_key).decrypt(
            bytes(row.nonce),
            bytes(row.encrypted_private_key),
            _signing_aad(row.organization_id, row.signing_key_version, row.tenant_key_version),
        )
    except InvalidTag as exc:
        raise VaultIntegrityError("Signing key authentication failed") from exc
    return Ed25519PrivateKey.from_private_bytes(raw)


def put_encrypted_bytes(
    *,
    organization: Organization,
    object_uuid: uuid.UUID,
    record_type: str,
    schema_version: str,
    plaintext: bytes,
    expected_revision: int | None = None,
) -> VaultRecord:
    if not plaintext or len(plaintext) > MAX_BINARY_PAYLOAD:
        raise VaultError("Encrypted payload must be between 1 byte and 15 MiB")
    key_row, tenant_key = active_data_key(organization)
    nonce = secrets.token_bytes(12)
    aad = _record_aad(
        organization.id, object_uuid, record_type, schema_version, key_row.key_version
    )
    ciphertext = AESGCM(tenant_key).encrypt(nonce, plaintext, aad)
    digest = hashlib.sha256(ciphertext).hexdigest()
    with transaction.atomic():
        existing = (
            VaultRecord.objects.select_for_update()
            .filter(organization=organization, object_uuid=object_uuid, record_type=record_type)
            .first()
        )
        if existing is not None:
            if expected_revision is None or existing.revision != expected_revision:
                raise VaultConflictError("Encrypted record revision conflict")
            existing.schema_version = schema_version
            existing.key_version = key_row.key_version
            existing.nonce = nonce
            existing.ciphertext = ciphertext
            existing.content_digest = digest
            existing.payload_size = len(plaintext)
            existing.revision += 1
            existing.storage_kind = VaultRecord.StorageKind.DATABASE
            existing.storage_name = ""
            existing.save()
            return existing
        if expected_revision not in (None, 0):
            raise VaultConflictError("Encrypted record does not exist at expected revision")
        return VaultRecord.objects.create(
            organization=organization,
            object_uuid=object_uuid,
            record_type=record_type,
            schema_version=schema_version,
            key_version=key_row.key_version,
            nonce=nonce,
            ciphertext=ciphertext,
            content_digest=digest,
            payload_size=len(plaintext),
        )


def put_encrypted_json(
    *,
    organization: Organization,
    object_uuid: uuid.UUID,
    record_type: str,
    schema_version: str,
    value: Any,
    expected_revision: int | None = None,
) -> VaultRecord:
    plaintext = canonical_json_bytes(value)
    if len(plaintext) > MAX_JSON_PAYLOAD:
        raise VaultError("Encrypted JSON payload exceeds 1 MiB")
    return put_encrypted_bytes(
        organization=organization,
        object_uuid=object_uuid,
        record_type=record_type,
        schema_version=schema_version,
        plaintext=plaintext,
        expected_revision=expected_revision,
    )


def _ciphertext_for_record(record: VaultRecord) -> bytes:
    if not 1 <= record.payload_size <= MAX_BINARY_PAYLOAD:
        raise VaultIntegrityError("Encrypted record size metadata is invalid")
    expected_ciphertext_size = record.payload_size + AES_GCM_TAG_BYTES
    if record.storage_kind == VaultRecord.StorageKind.DATABASE:
        ciphertext = bytes(record.ciphertext)
        if len(ciphertext) != expected_ciphertext_size:
            raise VaultIntegrityError("Encrypted record ciphertext size is invalid")
        return ciphertext
    path = safe_vault_path(record.organization_id, record.storage_name)
    try:
        ciphertext = read_bounded_regular_file(
            trusted_root=path.parent,
            relative_path=path.name,
            maximum_bytes=expected_ciphertext_size,
            purpose="Encrypted tenant vault file",
            allow_empty=False,
        )
    except SafeFileError as exc:
        raise VaultIntegrityError("Encrypted vault file is missing or unsafe") from exc
    if len(ciphertext) != expected_ciphertext_size:
        raise VaultIntegrityError("Encrypted vault file size metadata mismatch")
    return ciphertext


def verified_ciphertext(record: VaultRecord) -> bytes:
    """Read the authenticated record's bounded ciphertext and check its stored digest."""
    ciphertext = _ciphertext_for_record(record)
    if not secrets.compare_digest(hashlib.sha256(ciphertext).hexdigest(), record.content_digest):
        raise VaultIntegrityError("Encrypted record digest mismatch")
    return ciphertext


def decrypt_bytes(record: VaultRecord) -> bytes:
    ciphertext = verified_ciphertext(record)
    tenant_key = unwrap_data_key(record.organization, record.key_version)
    aad = _record_aad(
        record.organization_id,
        record.object_uuid,
        record.record_type,
        record.schema_version,
        record.key_version,
    )
    try:
        plaintext = AESGCM(tenant_key).decrypt(bytes(record.nonce), ciphertext, aad)
    except InvalidTag as exc:
        raise VaultIntegrityError("Encrypted record authentication failed") from exc
    if len(plaintext) != record.payload_size:
        raise VaultIntegrityError("Encrypted record size metadata mismatch")
    return plaintext


def decrypt_json(record: VaultRecord) -> Any:
    return strict_json_loads(decrypt_bytes(record), max_bytes=MAX_JSON_PAYLOAD)


def validate_vault_record_linkage(
    record: VaultRecord,
    *,
    organization_id: uuid.UUID,
    object_uuid: uuid.UUID,
    record_type: str,
    schema_version: str,
    storage_kind: str | None = None,
) -> None:
    """Bind an encrypted record to the domain object requesting its plaintext.

    AEAD authenticates the metadata stored on ``VaultRecord``. Consumers must
    additionally assert that metadata describes the object they are currently
    reading; otherwise a valid ciphertext can be swapped between foreign keys.
    """
    if (
        record.organization_id != organization_id
        or record.object_uuid != object_uuid
        or record.record_type != record_type
        or record.schema_version != schema_version
        or (storage_kind is not None and record.storage_kind != storage_kind)
    ):
        raise VaultIntegrityError("Encrypted record linkage is invalid")


def decrypt_linked_bytes(
    record: VaultRecord,
    *,
    organization_id: uuid.UUID,
    object_uuid: uuid.UUID,
    record_type: str,
    schema_version: str,
    storage_kind: str | None = None,
) -> bytes:
    """Decrypt bytes only after validating their expected domain linkage."""
    validate_vault_record_linkage(
        record,
        organization_id=organization_id,
        object_uuid=object_uuid,
        record_type=record_type,
        schema_version=schema_version,
        storage_kind=storage_kind,
    )
    return decrypt_bytes(record)


def decrypt_linked_json(
    record: VaultRecord,
    *,
    organization_id: uuid.UUID,
    object_uuid: uuid.UUID,
    record_type: str,
    schema_version: str,
    schema_name: str | None = None,
) -> Any:
    """Decrypt linked canonical JSON and optionally validate its closed schema."""
    validate_vault_record_linkage(
        record,
        organization_id=organization_id,
        object_uuid=object_uuid,
        record_type=record_type,
        schema_version=schema_version,
    )
    try:
        payload = decrypt_json(record)
        if schema_name is not None:
            validate_schema(payload, schema_name)
    except StrictJsonError as exc:
        raise VaultIntegrityError("Encrypted JSON payload is invalid") from exc
    return payload


def _ensure_private_directory(path: Path) -> None:
    current = Path(path.anchor)
    for part in path.parts[1:]:
        current /= part
        if current.exists() and current.is_symlink():
            raise VaultError("Vault path contains a symlink")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        path.chmod(0o700)
    except OSError:
        pass


def safe_vault_path(organization_id: uuid.UUID, storage_name: str) -> Path:
    from .file_deletion import (
        PhysicalFileDeletionError,
        PhysicalFileDeletionIntegrityError,
        safe_internal_file_path,
    )
    from .models import PhysicalFileDeletionArea

    try:
        return safe_internal_file_path(
            area=PhysicalFileDeletionArea.VAULT,
            organization_id=organization_id,
            storage_name=storage_name,
        )
    except (PhysicalFileDeletionError, PhysicalFileDeletionIntegrityError) as exc:
        raise VaultError(str(exc)) from exc


def put_encrypted_file(
    *,
    organization: Organization,
    object_uuid: uuid.UUID,
    record_type: str,
    schema_version: str,
    plaintext: bytes,
) -> VaultRecord:
    if not plaintext or len(plaintext) > MAX_BINARY_PAYLOAD:
        raise VaultError("Media must be between 1 byte and 15 MiB")
    key_row, tenant_key = active_data_key(organization)
    nonce = secrets.token_bytes(12)
    ciphertext = AESGCM(tenant_key).encrypt(
        nonce,
        plaintext,
        _record_aad(organization.id, object_uuid, record_type, schema_version, key_row.key_version),
    )
    digest = hashlib.sha256(ciphertext).hexdigest()
    name = f"{uuid.uuid4().hex}.vault"
    destination = safe_vault_path(organization.id, name)
    tmp_root = Path(getattr(settings, "TMP_ROOT", settings.DATA_ROOT / "tmp"))
    _ensure_private_directory(tmp_root)

    def commit_metadata() -> VaultRecord:
        with transaction.atomic():
            return VaultRecord.objects.create(
                organization=organization,
                object_uuid=object_uuid,
                record_type=record_type,
                schema_version=schema_version,
                key_version=key_row.key_version,
                nonce=nonce,
                ciphertext=b"",
                storage_kind=VaultRecord.StorageKind.FILE,
                storage_name=name,
                content_digest=digest,
                payload_size=len(plaintext),
            )

    return write_private_file_atomic(
        payload=ciphertext,
        destination=destination,
        temporary_directory=tmp_root,
        temporary_prefix="vault-",
        commit_metadata=commit_metadata,
    )


def prepare_vault_record_deletion(record: VaultRecord) -> None:
    """Reconcile an in-flight file rotation before staging record deletion."""

    rotation = VaultFileRotation.objects.filter(record=record).first()
    if rotation is not None:
        _recover_file_rotation(rotation.id, allow_staged=True)
        record.refresh_from_db()


def delete_vault_record(record: VaultRecord) -> None:
    """Delete one record, journaling file removal outside metadata commit."""

    from .file_deletion import (
        finalize_physical_file_deletion,
        mark_journal_accounted,
        stage_vault_record_deletion,
    )

    if record.storage_kind == VaultRecord.StorageKind.FILE and any(
        not getattr(block, "_from_testcase", False) for block in connection.atomic_blocks
    ):
        raise VaultConflictError(
            "File-backed deletion requires explicit staging outside a surrounding transaction"
        )
    prepare_vault_record_deletion(record)
    with transaction.atomic():
        journal_id = stage_vault_record_deletion(record)
    if journal_id is not None:
        finalize_physical_file_deletion(journal_id)
        mark_journal_accounted(journal_id)


def _fsync_directory(directory: Path) -> None:
    """Durably record a vault-directory mutation on POSIX filesystems."""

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
        raise VaultError("Vault directory synchronization failed") from exc


def _unlink_unreferenced_rotation_file(
    *, organization_id: uuid.UUID, storage_name: str, record_id: uuid.UUID
) -> None:
    referenced_elsewhere = (
        VaultRecord.objects.filter(
            organization_id=organization_id,
            storage_kind=VaultRecord.StorageKind.FILE,
            storage_name=storage_name,
        )
        .exclude(id=record_id)
        .exists()
    )
    if referenced_elsewhere:
        raise VaultIntegrityError("Vault rotation file is referenced by another record")
    path = safe_vault_path(organization_id, storage_name)
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        raise VaultError("Vault rotation cleanup failed") from exc
    _fsync_directory(path.parent)


def _recover_file_rotation(rotation_id: uuid.UUID, *, allow_staged: bool) -> str | None:
    """Reconcile one durable journal without scanning unrelated vault files."""

    with transaction.atomic():
        try:
            rotation = (
                VaultFileRotation.objects.select_for_update()
                .select_related("record")
                .get(id=rotation_id)
            )
        except VaultFileRotation.DoesNotExist:
            return None
        record = rotation.record
        if (
            rotation.organization_id != record.organization_id
            or record.storage_kind != VaultRecord.StorageKind.FILE
            or rotation.old_storage_name == rotation.new_storage_name
        ):
            raise VaultIntegrityError("Vault file rotation journal is inconsistent")

        completed: str | None = None
        if rotation.state == VaultFileRotationState.STAGED:
            if not allow_staged and rotation.lease_expires_at > timezone.now():
                raise VaultConflictError("Vault file rotation is already in progress")
            if (
                record.storage_name != rotation.old_storage_name
                or record.revision != rotation.expected_revision
            ):
                raise VaultIntegrityError("Staged vault file rotation metadata is inconsistent")
            obsolete_name = rotation.new_storage_name
        elif rotation.state == VaultFileRotationState.COMMITTED:
            if (
                record.storage_name != rotation.new_storage_name
                or record.revision != rotation.expected_revision + 1
            ):
                raise VaultIntegrityError("Committed vault file rotation metadata is inconsistent")
            obsolete_name = rotation.old_storage_name
            completed = str(record.id)
        else:
            raise VaultIntegrityError("Vault file rotation state is unsupported")

        _unlink_unreferenced_rotation_file(
            organization_id=rotation.organization_id,
            storage_name=obsolete_name,
            record_id=record.id,
        )
        VaultFileRotation.objects.filter(id=rotation.id).delete()
        return completed


def _recover_pending_file_rotations(organization: Organization, *, batch_size: int) -> list[str]:
    recoverable = list(
        VaultFileRotation.objects.filter(organization=organization)
        .filter(
            Q(state=VaultFileRotationState.COMMITTED)
            | Q(
                state=VaultFileRotationState.STAGED,
                lease_expires_at__lte=timezone.now(),
            )
        )
        .order_by("created_at", "id")
        .values_list("id", flat=True)[:batch_size]
    )
    completed: list[str] = []
    for rotation_id in recoverable:
        record_id = _recover_file_rotation(rotation_id, allow_staged=False)
        if record_id is not None:
            completed.append(record_id)
    return completed


def _new_rotation_destination(organization: Organization) -> tuple[str, Path]:
    for _attempt in range(10):
        storage_name = f"{uuid.uuid4().hex}.vault"
        destination = safe_vault_path(organization.id, storage_name)
        if (
            not destination.exists()
            and not VaultRecord.objects.filter(
                organization=organization,
                storage_kind=VaultRecord.StorageKind.FILE,
                storage_name=storage_name,
            ).exists()
            and not VaultFileRotation.objects.filter(
                organization=organization,
                new_storage_name=storage_name,
            ).exists()
        ):
            return storage_name, destination
    raise VaultConflictError("Unable to allocate a unique vault rotation name")


def _write_rotation_ciphertext(destination: Path, ciphertext: bytes) -> None:
    tmp_root = Path(getattr(settings, "TMP_ROOT", settings.DATA_ROOT / "tmp"))
    _ensure_private_directory(tmp_root)
    descriptor, temporary_name = tempfile.mkstemp(prefix="vault-rotation-", dir=tmp_root)
    temporary = Path(temporary_name)
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "wb", closefd=True) as handle:
            handle.write(ciphertext)
            handle.flush()
            os.fsync(handle.fileno())
        if destination.exists():
            raise VaultConflictError("Vault rotation destination already exists")
        os.replace(temporary, destination)
        destination.chmod(0o600)
        _fsync_directory(destination.parent)
    finally:
        temporary.unlink(missing_ok=True)


def _commit_file_rotation(
    *,
    rotation: VaultFileRotation,
    record: VaultRecord,
    new_key_version: int,
    nonce: bytes,
    content_digest: str,
) -> None:
    with transaction.atomic():
        updated = VaultRecord.objects.filter(
            id=record.id,
            organization_id=record.organization_id,
            storage_kind=VaultRecord.StorageKind.FILE,
            storage_name=rotation.old_storage_name,
            key_version=record.key_version,
            revision=rotation.expected_revision,
        ).update(
            key_version=new_key_version,
            nonce=nonce,
            content_digest=content_digest,
            storage_name=rotation.new_storage_name,
            revision=F("revision") + 1,
            updated_at=timezone.now(),
        )
        if updated != 1:
            raise VaultConflictError("Encrypted file record revision conflict")
        journal_updated = VaultFileRotation.objects.filter(
            id=rotation.id,
            state=VaultFileRotationState.STAGED,
        ).update(
            state=VaultFileRotationState.COMMITTED,
            updated_at=timezone.now(),
        )
        if journal_updated != 1:
            raise VaultIntegrityError("Vault file rotation journal update failed")


def _reencrypt_file_record(organization: Organization, record: VaultRecord) -> str:
    if connection.in_atomic_block:
        raise VaultConflictError("File re-encryption requires a top-level operation")
    old_path = safe_vault_path(record.organization_id, record.storage_name)
    if not old_path.is_file():
        raise VaultError("Encrypted vault file is unavailable")
    plaintext = decrypt_bytes(record)
    new_key_row, new_key = active_data_key(organization)
    nonce = secrets.token_bytes(12)
    ciphertext = AESGCM(new_key).encrypt(
        nonce,
        plaintext,
        _record_aad(
            organization.id,
            record.object_uuid,
            record.record_type,
            record.schema_version,
            new_key_row.key_version,
        ),
    )
    storage_name, destination = _new_rotation_destination(organization)
    try:
        rotation = VaultFileRotation.objects.create(
            organization=organization,
            record=record,
            old_storage_name=record.storage_name,
            new_storage_name=storage_name,
            expected_revision=record.revision,
            lease_expires_at=timezone.now() + FILE_ROTATION_LEASE,
        )
    except IntegrityError as exc:
        raise VaultConflictError("Vault file rotation is already in progress") from exc

    try:
        _write_rotation_ciphertext(destination, ciphertext)
        _commit_file_rotation(
            rotation=rotation,
            record=record,
            new_key_version=new_key_row.key_version,
            nonce=nonce,
            content_digest=hashlib.sha256(ciphertext).hexdigest(),
        )
    except BaseException as exc:
        try:
            completed = _recover_file_rotation(rotation.id, allow_staged=True)
        except Exception as recovery_exc:
            raise VaultError("Vault file rotation recovery is required") from recovery_exc
        if completed is not None and isinstance(exc, Exception):
            return completed
        if isinstance(exc, (VaultError, KeyboardInterrupt, SystemExit)):
            raise
        raise VaultError("Encrypted vault file rotation failed") from exc

    completed = _recover_file_rotation(rotation.id, allow_staged=True)
    if completed is None:
        raise VaultIntegrityError("Committed vault file rotation was not recoverable")
    return completed


def reencrypt_records(
    organization: Organization, *, batch_size: int = 100, after_id: uuid.UUID | None = None
) -> dict[str, Any]:
    if batch_size < 1 or batch_size > 500:
        raise VaultError("Batch size must be between 1 and 500")
    if (
        connection.in_atomic_block
        and VaultFileRotation.objects.filter(organization=organization).exists()
    ):
        raise VaultConflictError("Pending file rotation requires a top-level operation")
    completed = _recover_pending_file_rotations(organization, batch_size=batch_size)
    processed: list[str] = []
    active, _ = active_data_key(organization)
    query = VaultRecord.objects.filter(organization=organization).exclude(
        key_version=active.key_version
    )
    if after_id is not None:
        query = query.filter(id__gt=after_id)
    records = list(query.order_by("id")[:batch_size])
    for record in records:
        if record.storage_kind == VaultRecord.StorageKind.FILE:
            record_id = _reencrypt_file_record(organization, record)
        else:
            plaintext = decrypt_bytes(record)
            put_encrypted_bytes(
                organization=organization,
                object_uuid=record.object_uuid,
                record_type=record.record_type,
                schema_version=record.schema_version,
                plaintext=plaintext,
                expected_revision=record.revision,
            )
            record_id = str(record.id)
        completed.append(record_id)
        processed.append(record_id)
    pending_committed = VaultFileRotation.objects.filter(
        organization=organization,
        state=VaultFileRotationState.COMMITTED,
    ).count()
    return {
        "completed": completed,
        "next_after_id": processed[-1] if processed else None,
        "remaining": (
            query.exclude(id__in=[item.id for item in records]).count() + pending_committed
        ),
    }


def rewrap_tenant_keys(
    organization: Organization, *, old_master_key: bytes, new_master_key: bytes
) -> int:
    if len(old_master_key) != 32 or len(new_master_key) != 32:
        raise VaultKeyError("Old and new master keys must each contain 32 bytes")
    with transaction.atomic():
        Organization.objects.select_for_update().get(id=organization.id)
        rows = list(
            OrganizationDataKey.objects.select_for_update()
            .filter(organization=organization)
            .order_by("key_version")
        )
        replacements: list[tuple[OrganizationDataKey, bytes, bytes, int]] = []
        for row in rows:
            try:
                raw = unwrap_data_key(
                    organization,
                    row.key_version,
                    master_key=old_master_key,
                )
            except VaultIntegrityError:
                try:
                    unwrap_data_key(
                        organization,
                        row.key_version,
                        master_key=new_master_key,
                    )
                except VaultIntegrityError as new_error:
                    raise VaultIntegrityError(
                        "Organization key matches neither supplied master key"
                    ) from new_error
                # This row was committed by an interrupted prior invocation.
                # Leaving it unchanged makes the operation safely resumable.
                continue
            new_master_version = row.master_key_version + 1
            nonce = secrets.token_bytes(12)
            wrapped = AESGCM(new_master_key).encrypt(
                nonce,
                raw,
                _key_wrap_aad(organization.id, row.key_version, new_master_version),
            )
            replacements.append((row, nonce, wrapped, new_master_version))
        for row, nonce, wrapped, version in replacements:
            row.nonce = nonce
            row.wrapped_ciphertext = wrapped
            row.master_key_version = version
            row.save(update_fields=("nonce", "wrapped_ciphertext", "master_key_version"))
    return len(replacements)
