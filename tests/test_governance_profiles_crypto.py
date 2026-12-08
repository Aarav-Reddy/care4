"""Encryption, audit, consent, profile, and routine-media safety tests."""

from __future__ import annotations

import base64
import concurrent.futures
import hashlib
import os
import tempfile
import threading
import uuid
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import OperationalError, close_old_connections
from django.db.models import F
from django.db.models.query import QuerySet
from django.test import TransactionTestCase, override_settings
from django.utils import timezone

from apps.care_profiles.models import (
    InteractionState,
    ProfileDimension,
    ProfileItem,
    ProfileState,
    RoutineCaptureMode,
    RoutineContext,
    RoutineInteraction,
    SourceLabel,
    VerificationStatus,
)
from apps.care_profiles.services import (
    ProfileTransitionError,
    add_profile_item,
    capture_allowed,
    draft_from_published,
    enforce_media_retention,
    store_routine_media,
    transition_profile,
)
from apps.governance.audit import append_event, event_payload, verify_chain
from apps.governance.crypto import (
    VaultConflictError,
    VaultError,
    VaultIntegrityError,
    VaultKeyError,
    create_initial_keys,
    decrypt_bytes,
    decrypt_json,
    put_encrypted_bytes,
    put_encrypted_file,
    put_encrypted_json,
    reencrypt_records,
    rewrap_tenant_keys,
    rotate_tenant_key,
    safe_vault_path,
)
from apps.governance.exporting import generate_privacy_export, read_privacy_export
from apps.governance.models import (
    AuditEvent,
    AuthorityStatus,
    ClaimedAuthorityBasis,
    ConsentGrant,
    ConsentPurpose,
    ConsentScopeCode,
    ConsentState,
    ConsentSubjectKind,
    DeletionDataClass,
    DeletionRequest,
    DeletionState,
    VaultFileRotation,
    VaultFileRotationState,
    VaultRecord,
)
from apps.governance.services import (
    GovernanceTransitionError,
    create_export_request,
    execute_deletion,
    has_active_consent,
    transition_consent,
)
from apps.organizations.models import Organization, OrganizationDataKey
from care4.json_tools import canonical_json_bytes
from tests.domain_support import Care4DomainTestCase


class TenantVaultTests(Care4DomainTestCase):
    def test_json_round_trip_uses_unique_nonces_and_contains_no_plaintext(self) -> None:
        marker = "SYNTHETIC DISTINCTIVE ROUTINE VALUE 9f734"
        first = put_encrypted_json(
            organization=self.north,
            object_uuid=uuid.uuid4(),
            record_type="synthetic_profile",
            schema_version="1.0",
            value={"schema_version": "1.0", "value": marker},
        )
        second = put_encrypted_json(
            organization=self.north,
            object_uuid=uuid.uuid4(),
            record_type="synthetic_profile",
            schema_version="1.0",
            value={"schema_version": "1.0", "value": marker},
        )

        self.assertEqual(decrypt_json(first)["value"], marker)
        self.assertNotEqual(bytes(first.nonce), bytes(second.nonce))
        self.assertNotEqual(bytes(first.ciphertext), bytes(second.ciphertext))
        self.assertNotIn(marker.encode(), bytes(first.ciphertext))

    def test_record_authentication_binds_every_context_field(self) -> None:
        record = put_encrypted_bytes(
            organization=self.north,
            object_uuid=uuid.uuid4(),
            record_type="synthetic_record",
            schema_version="1.0",
            plaintext=b"context-bound synthetic payload",
        )
        mutations = {
            "organization_id": self.south.id,
            "object_uuid": uuid.uuid4(),
            "record_type": "different_record_type",
            "schema_version": "2.0",
            "key_version": record.key_version + 1,
        }
        for field, value in mutations.items():
            with self.subTest(field=field):
                original = getattr(record, field)
                setattr(record, field, value)
                with self.assertRaises((VaultIntegrityError, VaultKeyError)):
                    decrypt_bytes(record)
                setattr(record, field, original)

    def test_ciphertext_nonce_digest_and_size_tampering_fail_closed(self) -> None:
        record = put_encrypted_bytes(
            organization=self.north,
            object_uuid=uuid.uuid4(),
            record_type="synthetic_record",
            schema_version="1.0",
            plaintext=b"tamper-evident synthetic payload",
        )
        original_ciphertext = bytes(record.ciphertext)
        cases = {
            "ciphertext": bytes([original_ciphertext[0] ^ 1]) + original_ciphertext[1:],
            "nonce": b"N" * 12,
            "content_digest": "0" * 64,
            "payload_size": record.payload_size + 1,
        }
        for field, value in cases.items():
            with self.subTest(field=field):
                original = getattr(record, field)
                setattr(record, field, value)
                with self.assertRaises(VaultIntegrityError):
                    decrypt_bytes(record)
                setattr(record, field, original)

    def test_optimistic_revision_checks_prevent_lost_updates(self) -> None:
        object_uuid = uuid.uuid4()
        record = put_encrypted_bytes(
            organization=self.north,
            object_uuid=object_uuid,
            record_type="synthetic_record",
            schema_version="1.0",
            plaintext=b"revision one",
        )
        with self.assertRaises(VaultConflictError):
            put_encrypted_bytes(
                organization=self.north,
                object_uuid=object_uuid,
                record_type="synthetic_record",
                schema_version="1.0",
                plaintext=b"stale update",
                expected_revision=0,
            )
        updated = put_encrypted_bytes(
            organization=self.north,
            object_uuid=object_uuid,
            record_type="synthetic_record",
            schema_version="1.0",
            plaintext=b"revision two",
            expected_revision=record.revision,
        )
        self.assertEqual(updated.revision, 2)
        self.assertEqual(decrypt_bytes(updated), b"revision two")

    def test_rotation_keeps_old_reads_and_moves_new_writes_to_new_key(self) -> None:
        old_record = put_encrypted_bytes(
            organization=self.north,
            object_uuid=uuid.uuid4(),
            record_type="synthetic_record",
            schema_version="1.0",
            plaintext=b"old-key synthetic value",
        )
        self.assertEqual(old_record.key_version, 1)

        new_key = rotate_tenant_key(self.north, reason="SYNTHETIC_TEST_ROTATION")
        new_record = put_encrypted_bytes(
            organization=self.north,
            object_uuid=uuid.uuid4(),
            record_type="synthetic_record",
            schema_version="1.0",
            plaintext=b"new-key synthetic value",
        )

        self.assertEqual(new_key.key_version, 2)
        self.assertEqual(new_record.key_version, 2)
        self.assertEqual(decrypt_bytes(old_record), b"old-key synthetic value")
        progress = reencrypt_records(self.north, batch_size=100)
        old_record.refresh_from_db()
        self.assertIn(str(old_record.id), progress["completed"])
        self.assertEqual(old_record.key_version, 2)
        self.assertEqual(decrypt_bytes(old_record), b"old-key synthetic value")
        self.assertEqual(reencrypt_records(self.north)["completed"], [])

    def test_master_key_rewrap_is_atomic_and_requires_both_exact_keys(self) -> None:
        old_master = base64.urlsafe_b64decode(settings.CARE4_MASTER_KEY_V1)
        new_master = b"R" * 32
        before = list(
            OrganizationDataKey.objects.filter(organization=self.north).values_list(
                "nonce", "wrapped_ciphertext", "master_key_version"
            )
        )
        with self.assertRaises(VaultIntegrityError):
            rewrap_tenant_keys(
                self.north,
                old_master_key=b"W" * 32,
                new_master_key=new_master,
            )
        self.assertEqual(
            list(
                OrganizationDataKey.objects.filter(organization=self.north).values_list(
                    "nonce", "wrapped_ciphertext", "master_key_version"
                )
            ),
            before,
        )
        self.assertEqual(
            rewrap_tenant_keys(
                self.north,
                old_master_key=old_master,
                new_master_key=new_master,
            ),
            1,
        )
        self.assertEqual(
            rewrap_tenant_keys(
                self.north,
                old_master_key=old_master,
                new_master_key=new_master,
            ),
            0,
        )
        with override_settings(
            CARE4_MASTER_KEY_V1=base64.urlsafe_b64encode(new_master).decode("ascii")
        ):
            record = put_encrypted_json(
                organization=self.north,
                object_uuid=uuid.uuid4(),
                record_type="after_rewrap",
                schema_version="1.0",
                value={"schema_version": "1.0", "state": "readable"},
            )
            self.assertEqual(decrypt_json(record)["state"], "readable")
        with self.assertRaises(VaultKeyError):
            rewrap_tenant_keys(
                self.north,
                old_master_key=b"short",
                new_master_key=new_master,
            )

    def test_vault_paths_reject_browser_paths_and_symlinks(self) -> None:
        for name in ("", ".", "..", "../escape.vault", "/absolute.vault", "a\\b.vault"):
            with self.subTest(name=name):
                with self.assertRaises(VaultError):
                    safe_vault_path(self.north.id, name)

        target = self.runtime_root / "vault-target"
        target.mkdir()
        link = self.runtime_root / "vault-link"
        try:
            os.symlink(target, link)
        except (NotImplementedError, OSError):
            self.skipTest("symlinks are unavailable on this platform")
        with override_settings(VAULT_ROOT=link):
            with self.assertRaises(VaultError):
                safe_vault_path(self.north.id, f"{uuid.uuid4().hex}.vault")

    def test_file_ciphertext_reads_reject_symlink_oversize_and_missing_content(self) -> None:
        def stored_file(suffix: str) -> tuple[VaultRecord, Path]:
            record = put_encrypted_file(
                organization=self.north,
                object_uuid=uuid.uuid4(),
                record_type=f"synthetic_bounded_file_{suffix}",
                schema_version="1.0",
                plaintext=f"bounded synthetic payload {suffix}".encode(),
            )
            return record, safe_vault_path(self.north.id, record.storage_name)

        valid_record, _ = stored_file("valid")
        self.assertEqual(decrypt_bytes(valid_record), b"bounded synthetic payload valid")

        oversized_record, oversized_path = stored_file("oversized")
        oversized_path.write_bytes(oversized_path.read_bytes() + b"X")
        with self.assertRaises(VaultIntegrityError):
            decrypt_bytes(oversized_record)

        missing_record, missing_path = stored_file("missing")
        missing_path.unlink()
        with self.assertRaises(VaultIntegrityError):
            decrypt_bytes(missing_record)

        symlink_record, symlink_path = stored_file("symlink")
        ciphertext = symlink_path.read_bytes()
        symlink_path.unlink()
        target = self.runtime_root / "synthetic-ciphertext-target"
        target.write_bytes(ciphertext)
        try:
            symlink_path.symlink_to(target)
        except (NotImplementedError, OSError):
            self.skipTest("symlinks are unavailable on this platform")
        with self.assertRaises((VaultError, VaultIntegrityError)):
            decrypt_bytes(symlink_record)


class FileReencryptionTests(TransactionTestCase):
    """Exercise filesystem and database commit boundaries without a test transaction."""

    def setUp(self) -> None:
        super().setUp()
        allowed_tmp = Path(settings.DATA_ROOT) / "tmp"
        allowed_tmp.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._temporary = tempfile.TemporaryDirectory(
            prefix="file-rotation-tests-", dir=allowed_tmp
        )
        self.runtime_root = Path(self._temporary.name)
        self._settings_override = override_settings(
            VAULT_ROOT=self.runtime_root / "vault",
            EXPORT_ROOT=self.runtime_root / "exports",
            REPORT_ROOT=self.runtime_root / "reports",
            TMP_ROOT=self.runtime_root / "tmp",
        )
        self._settings_override.enable()
        self.organization = Organization.objects.create(
            display_name="Synthetic File Rotation Tenant"
        )
        create_initial_keys(self.organization)

    def tearDown(self) -> None:
        self._settings_override.disable()
        self._temporary.cleanup()
        super().tearDown()

    def _old_file_record(self, plaintext: bytes) -> tuple[VaultRecord, Path]:
        record = put_encrypted_file(
            organization=self.organization,
            object_uuid=uuid.uuid4(),
            record_type="synthetic_rotation_media",
            schema_version="1.0",
            plaintext=plaintext,
        )
        old_path = safe_vault_path(self.organization.id, record.storage_name)
        self.assertEqual(record.storage_kind, VaultRecord.StorageKind.FILE)
        self.assertEqual(decrypt_bytes(record), plaintext)
        rotate_tenant_key(self.organization, reason="SYNTHETIC_FILE_ROTATION")
        self.assertEqual(decrypt_bytes(record), plaintext)
        return record, old_path

    def _runtime_files(self) -> list[Path]:
        return sorted(item for item in self.runtime_root.rglob("*") if item.is_file())

    def _assert_no_plaintext_at_rest(self, plaintext: bytes) -> None:
        for item in self._runtime_files():
            self.assertNotIn(plaintext, item.read_bytes(), str(item))
        serialized = repr(
            list(
                VaultRecord.objects.filter(organization=self.organization).values(
                    "ciphertext", "content_digest", "storage_name"
                )
            )
        ).encode()
        self.assertNotIn(plaintext, serialized)

    def test_file_rotation_is_atomic_bounded_idempotent_and_leaves_no_orphan(self) -> None:
        plaintext = b"distinctive synthetic binary rotation payload 4821"
        record, old_path = self._old_file_record(plaintext)
        old_name = record.storage_name

        progress = reencrypt_records(self.organization, batch_size=1)
        record.refresh_from_db()
        new_path = safe_vault_path(self.organization.id, record.storage_name)

        self.assertEqual(progress["completed"], [str(record.id)])
        self.assertNotEqual(record.storage_name, old_name)
        self.assertEqual(record.key_version, 2)
        self.assertEqual(record.revision, 2)
        self.assertEqual(record.storage_kind, VaultRecord.StorageKind.FILE)
        self.assertEqual(decrypt_bytes(record), plaintext)
        self.assertFalse(old_path.exists())
        self.assertTrue(new_path.is_file())
        self.assertEqual(VaultFileRotation.objects.count(), 0)
        self.assertEqual(
            [item for item in self._runtime_files() if item.suffix == ".vault"],
            [new_path],
        )
        self.assertFalse(any((self.runtime_root / "tmp").glob("*")))
        self._assert_no_plaintext_at_rest(plaintext)
        self.assertEqual(reencrypt_records(self.organization)["completed"], [])

    def test_interruption_after_file_replace_preserves_old_envelope_and_retries(self) -> None:
        plaintext = b"synthetic replace interruption payload 7742"
        record, old_path = self._old_file_record(plaintext)
        original_name = record.storage_name
        real_replace = os.replace

        def replace_then_interrupt(source: os.PathLike[str], target: os.PathLike[str]) -> None:
            real_replace(source, target)
            raise OSError("synthetic interruption after replace")

        with mock.patch(
            "apps.governance.crypto.os.replace",
            side_effect=replace_then_interrupt,
        ):
            with self.assertRaises(VaultError):
                reencrypt_records(self.organization)

        record.refresh_from_db()
        self.assertEqual(record.storage_name, original_name)
        self.assertEqual(record.key_version, 1)
        self.assertEqual(record.revision, 1)
        self.assertEqual(decrypt_bytes(record), plaintext)
        self.assertTrue(old_path.is_file())
        self.assertEqual(VaultFileRotation.objects.count(), 0)
        self.assertEqual(
            [item for item in self._runtime_files() if item.suffix == ".vault"],
            [old_path],
        )

        self.assertEqual(
            reencrypt_records(self.organization)["completed"],
            [str(record.id)],
        )
        record.refresh_from_db()
        self.assertEqual(decrypt_bytes(record), plaintext)
        self.assertEqual(reencrypt_records(self.organization)["completed"], [])

    def test_metadata_failure_removes_staged_ciphertext_and_allows_retry(self) -> None:
        plaintext = b"synthetic metadata failure payload 6508"
        record, old_path = self._old_file_record(plaintext)

        with mock.patch(
            "django.db.models.query.QuerySet.update",
            side_effect=OperationalError("synthetic metadata failure"),
        ):
            with self.assertRaises(VaultError):
                reencrypt_records(self.organization)

        record.refresh_from_db()
        self.assertEqual(record.key_version, 1)
        self.assertEqual(record.revision, 1)
        self.assertEqual(decrypt_bytes(record), plaintext)
        self.assertTrue(old_path.is_file())
        self.assertEqual(VaultFileRotation.objects.count(), 0)
        self.assertEqual(
            [item for item in self._runtime_files() if item.suffix == ".vault"],
            [old_path],
        )
        self.assertEqual(
            reencrypt_records(self.organization)["completed"],
            [str(record.id)],
        )

    def test_stale_revision_cas_fails_without_overwriting_or_orphaning(self) -> None:
        plaintext = b"synthetic stale revision payload 1183"
        record, old_path = self._old_file_record(plaintext)
        real_update = QuerySet.update
        injected = False

        def inject_stale_revision(queryset: QuerySet, **values: object) -> int:
            nonlocal injected
            if not injected and queryset.model is VaultRecord and "storage_name" in values:
                injected = True
                real_update(
                    VaultRecord.objects.filter(id=record.id),
                    revision=F("revision") + 1,
                )
            return real_update(queryset, **values)

        with mock.patch(
            "django.db.models.query.QuerySet.update",
            autospec=True,
            side_effect=inject_stale_revision,
        ):
            with self.assertRaises(VaultConflictError):
                reencrypt_records(self.organization)

        record.refresh_from_db()
        self.assertTrue(injected)
        self.assertEqual(record.key_version, 1)
        self.assertEqual(record.revision, 1)
        self.assertEqual(decrypt_bytes(record), plaintext)
        self.assertTrue(old_path.is_file())
        self.assertEqual(VaultFileRotation.objects.count(), 0)
        self.assertEqual(
            [item for item in self._runtime_files() if item.suffix == ".vault"],
            [old_path],
        )

        self.assertEqual(
            reencrypt_records(self.organization)["completed"],
            [str(record.id)],
        )
        record.refresh_from_db()
        self.assertEqual(record.revision, 2)
        self.assertEqual(decrypt_bytes(record), plaintext)

    def test_committed_cleanup_failure_is_journaled_and_resumed(self) -> None:
        plaintext = b"synthetic committed cleanup payload 2259"
        record, old_path = self._old_file_record(plaintext)
        real_unlink = Path.unlink

        def fail_old_unlink(path: Path, *args: object, **kwargs: object) -> None:
            if path == old_path:
                raise OSError("synthetic old-file cleanup failure")
            real_unlink(path, *args, **kwargs)

        with mock.patch(
            "pathlib.Path.unlink",
            autospec=True,
            side_effect=fail_old_unlink,
        ):
            with self.assertRaises(VaultError):
                reencrypt_records(self.organization)

        record.refresh_from_db()
        new_path = safe_vault_path(self.organization.id, record.storage_name)
        journal = VaultFileRotation.objects.get(record=record)
        self.assertEqual(journal.state, VaultFileRotationState.COMMITTED)
        self.assertEqual(record.key_version, 2)
        self.assertEqual(record.revision, 2)
        self.assertEqual(decrypt_bytes(record), plaintext)
        self.assertTrue(old_path.is_file())
        self.assertTrue(new_path.is_file())

        resumed = reencrypt_records(self.organization)
        record.refresh_from_db()
        self.assertEqual(resumed["completed"], [str(record.id)])
        self.assertEqual(record.revision, 2)
        self.assertEqual(decrypt_bytes(record), plaintext)
        self.assertFalse(old_path.exists())
        self.assertTrue(new_path.is_file())
        self.assertFalse(VaultFileRotation.objects.exists())
        self.assertEqual(reencrypt_records(self.organization)["completed"], [])
        self._assert_no_plaintext_at_rest(plaintext)

    def test_expired_staged_journal_is_recovered_without_vault_scanning(self) -> None:
        plaintext = b"synthetic abandoned staging payload 9016"
        record, old_path = self._old_file_record(plaintext)
        staged_name = f"{uuid.uuid4().hex}.vault"
        staged_path = safe_vault_path(self.organization.id, staged_name)
        staged_path.write_bytes(b"\x19" * 64)
        unrelated_path = safe_vault_path(
            self.organization.id,
            f"{uuid.uuid4().hex}.vault",
        )
        unrelated_path.write_bytes(b"\x27" * 64)
        VaultFileRotation.objects.create(
            organization=self.organization,
            record=record,
            old_storage_name=record.storage_name,
            new_storage_name=staged_name,
            expected_revision=record.revision,
            lease_expires_at=timezone.now() - timedelta(seconds=1),
        )

        result = reencrypt_records(self.organization, batch_size=1)
        record.refresh_from_db()

        self.assertEqual(result["completed"], [str(record.id)])
        self.assertEqual(decrypt_bytes(record), plaintext)
        self.assertFalse(old_path.exists())
        self.assertFalse(staged_path.exists())
        self.assertTrue(unrelated_path.is_file())
        self.assertFalse(VaultFileRotation.objects.exists())
        self._assert_no_plaintext_at_rest(plaintext)


class AuditChainTests(Care4DomainTestCase):
    def test_append_chain_is_tenant_local_minimal_and_valid(self) -> None:
        object_id = uuid.uuid4()
        first = append_event(
            organization=self.north,
            actor_uuid=self.owner.id,
            action_code="synthetic.created",
            object_type="synthetic_object",
            object_uuid=object_id,
            result_code="SUCCESS",
        )
        second = append_event(
            organization=self.north,
            actor_uuid=self.owner.id,
            action_code="synthetic.reviewed",
            object_type="synthetic_object",
            object_uuid=object_id,
            result_code="SUCCESS",
        )
        south = append_event(
            organization=self.south,
            actor_uuid=self.south_owner.id,
            action_code="synthetic.created",
            object_type="synthetic_object",
            object_uuid=uuid.uuid4(),
            result_code="SUCCESS",
        )

        self.assertEqual((first.sequence, second.sequence, south.sequence), (1, 2, 1))
        result = verify_chain(self.north)
        self.assertTrue(result["valid"])
        self.assertEqual(result["event_count"], 2)
        self.assertIn("not DBA-proof", result["guarantee"])
        serialized = " ".join(
            str(value) for value in AuditEvent.objects.filter(organization=self.north).values()
        )
        self.assertNotIn("synthetic-sensitive-profile-narrative", serialized)

    def test_modified_missing_and_reordered_events_are_detected(self) -> None:
        events = [
            append_event(
                organization=self.north,
                actor_uuid=self.owner.id,
                action_code=f"synthetic.step_{index}",
                object_type="synthetic_object",
                object_uuid=uuid.uuid4(),
                result_code="SUCCESS",
            )
            for index in range(3)
        ]
        AuditEvent.objects.filter(id=events[1].id).update(action_code="synthetic.modified")
        self.assertFalse(verify_chain(self.north)["valid"])

        AuditEvent.objects.filter(id=events[1].id).update(
            action_code="synthetic.step_1", sequence=4
        )
        result = verify_chain(self.north)
        self.assertFalse(result["valid"])
        self.assertTrue(any("expected" in item for item in result["errors"]))

    def test_model_prevents_application_update_and_delete(self) -> None:
        event = append_event(
            organization=self.north,
            actor_uuid=self.owner.id,
            action_code="synthetic.created",
            object_type="synthetic_object",
            object_uuid=uuid.uuid4(),
            result_code="SUCCESS",
        )
        event.result_code = "DENIED"
        with self.assertRaises(RuntimeError):
            event.save()
        with self.assertRaises(RuntimeError):
            event.delete()

    def test_append_rejects_fields_outside_the_canonical_audit_vocabulary(self) -> None:
        common = {
            "organization": self.north,
            "actor_uuid": self.owner.id,
            "action_code": "synthetic.created",
            "object_type": "synthetic_object",
            "object_uuid": uuid.uuid4(),
            "result_code": "SUCCESS",
        }
        for field, value in (
            ("result_code", "REVIEW_REQUIRED"),
            ("action_code", "synthetic/invalid"),
            ("object_type", "synthetic.object"),
        ):
            with self.subTest(field=field):
                arguments = {**common, field: value}
                with self.assertRaises(ValueError):
                    append_event(**arguments)
        self.assertFalse(AuditEvent.objects.filter(organization=self.north).exists())

    def test_verifier_detects_malformed_canonical_fields_even_with_recomputed_hash(
        self,
    ) -> None:
        event = append_event(
            organization=self.north,
            actor_uuid=self.owner.id,
            action_code="synthetic.created",
            object_type="synthetic_object",
            object_uuid=uuid.uuid4(),
            result_code="SUCCESS",
        )
        AuditEvent.objects.filter(id=event.id).update(action_code="synthetic/invalid")
        event.refresh_from_db()
        recomputed = hashlib.sha256(canonical_json_bytes(event_payload(event))).hexdigest()
        AuditEvent.objects.filter(id=event.id).update(event_hash=recomputed)

        result = verify_chain(self.north)

        self.assertFalse(result["valid"])
        self.assertIn("sequence 1: malformed action code", result["errors"])


class AuditConcurrencyTests(TransactionTestCase):
    reset_sequences = True

    def test_concurrent_sqlite_appends_are_serialized_and_valid(self) -> None:
        organization = Organization.objects.create(display_name="Synthetic concurrent tenant")
        organization_id = organization.id
        actor_id = uuid.uuid4()
        barrier = threading.Barrier(2)

        def append_from_independent_connection(index: int) -> int:
            close_old_connections()
            try:
                local_organization = Organization.objects.get(id=organization_id)
                barrier.wait(timeout=5)
                event = append_event(
                    organization=local_organization,
                    actor_uuid=actor_id,
                    action_code=f"synthetic.concurrent_{index}",
                    object_type="synthetic_object",
                    object_uuid=uuid.uuid4(),
                    result_code="SUCCESS",
                )
                return event.sequence
            finally:
                close_old_connections()

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
            sequences = sorted(executor.map(append_from_independent_connection, range(2)))

        self.assertEqual(sequences, [1, 2])
        organization.refresh_from_db()
        result = verify_chain(organization)
        self.assertTrue(result["valid"])
        self.assertEqual(result["event_count"], 2)


class ConsentAndProfileTests(Care4DomainTestCase):
    def create_draft_consent(
        self, *, purpose: str = ConsentPurpose.PROFILE_CONTRIBUTION
    ) -> ConsentGrant:
        recipient = self.create_recipient()
        from apps.governance.consent_matrix import minimum_collections

        collection_types = minimum_collections(purpose, "CARE_RECIPIENT")
        grant_id = uuid.uuid4()
        details = put_encrypted_json(
            organization=self.north,
            object_uuid=grant_id,
            record_type="consent_supporting_details",
            schema_version="1.0",
            value={
                "schema_version": "1.0",
                "subject_kind": "CARE_RECIPIENT",
                "collection_types": collection_types,
                "retention_terms": {
                    "default_days": 30,
                    "maximum_days": 365,
                    "delete_on_revocation": True,
                    "backup_limitation_acknowledged": True,
                },
                "supporting_details": "Synthetic authority review detail.",
            },
        )
        return ConsentGrant.objects.create(
            id=grant_id,
            organization=self.north,
            subject_uuid=recipient.id,
            subject_kind="CARE_RECIPIENT",
            collection_types=collection_types,
            grantor_uuid=self.owner.id,
            notice_version="1.0",
            claimed_authority_basis=ClaimedAuthorityBasis.CUSTOMER_REVIEWED_REPRESENTATIVE,
            purpose=purpose,
            scope_code=ConsentScopeCode.PURPOSE_SPECIFIC_MINIMUM,
            details_record=details,
        )

    def test_consent_requires_review_and_revocation_is_terminal(self) -> None:
        grant = self.create_draft_consent()
        with self.assertRaises(GovernanceTransitionError):
            transition_consent(
                grant,
                ConsentState.ACTIVE,
                actor=self.privacy_admin,
                authority_status=AuthorityStatus.ACCEPTED,
            )
        grant = transition_consent(grant, ConsentState.PENDING_REVIEW, actor=self.privacy_admin)
        with self.assertRaises(GovernanceTransitionError):
            transition_consent(grant, ConsentState.ACTIVE, actor=self.privacy_admin)
        grant = transition_consent(
            grant,
            ConsentState.ACTIVE,
            actor=self.privacy_admin,
            authority_status=AuthorityStatus.ACCEPTED,
        )
        self.assertTrue(
            has_active_consent(
                self.north,
                subject_uuid=grant.subject_uuid,
                purpose=ConsentPurpose.PROFILE_CONTRIBUTION,
                scope_code=ConsentScopeCode.PURPOSE_SPECIFIC_MINIMUM,
                notice_version="1.0",
            )
        )
        grant = transition_consent(grant, ConsentState.REVOKED, actor=self.privacy_admin)
        self.assertFalse(
            has_active_consent(
                self.north,
                subject_uuid=grant.subject_uuid,
                purpose=ConsentPurpose.PROFILE_CONTRIBUTION,
            )
        )
        self.assertFalse(
            DeletionRequest.objects.filter(
                organization=self.north,
                subject_uuid=grant.subject_uuid,
                requested_classes=[DeletionDataClass.ROUTINE_MEDIA],
            ).exists()
        )
        with self.assertRaises(GovernanceTransitionError):
            transition_consent(grant, ConsentState.ACTIVE, actor=self.privacy_admin)

    def test_consent_metadata_uses_closed_codes_and_is_immutable(self) -> None:
        recipient = self.create_recipient()
        with self.assertRaises(ValidationError):
            ConsentGrant.objects.create(
                organization=self.north,
                subject_uuid=recipient.id,
                grantor_uuid=self.owner.id,
                notice_version="1.0",
                claimed_authority_basis="UNREVIEWED_FREE_TEXT",
                purpose=ConsentPurpose.PROFILE_CONTRIBUTION,
                scope_code=ConsentScopeCode.PURPOSE_SPECIFIC_MINIMUM,
            )

        grant = self.create_draft_consent()
        grant.scope_code = ConsentScopeCode.CUSTOMER_REVIEWED_LIMITED_SCOPE
        with self.assertRaises(ValidationError):
            grant.save()

    def test_consent_rejects_swapped_encrypted_details(self) -> None:
        grant = self.create_draft_consent()
        wrong_record = put_encrypted_json(
            organization=self.north,
            object_uuid=uuid.uuid4(),
            record_type="consent_supporting_details",
            schema_version="1.0",
            value={
                "schema_version": "1.0",
                "collection_types": ["STRUCTURED_PROFILE"],
                "retention_terms": {
                    "default_days": 30,
                    "maximum_days": 365,
                    "delete_on_revocation": True,
                    "backup_limitation_acknowledged": True,
                },
                "supporting_details": "Synthetic mismatched object.",
            },
        )
        grant.details_record = wrong_record
        with self.assertRaises(ValidationError):
            grant.save()

    def test_consent_transition_rechecks_authoritative_tenant(self) -> None:
        grant = self.create_draft_consent()
        grant.organization = self.south
        with self.assertRaises(GovernanceTransitionError):
            transition_consent(
                grant,
                ConsentState.PENDING_REVIEW,
                actor=self.south_owner,
            )
        self.assertEqual(
            ConsentGrant.objects.get(id=grant.id).status,
            ConsentState.DRAFT,
        )

    def test_recording_retention_revocation_requests_only_affected_routine_data(self) -> None:
        grant = self.create_draft_consent(purpose=ConsentPurpose.ROUTINE_RETENTION)
        grant = transition_consent(grant, ConsentState.PENDING_REVIEW, actor=self.privacy_admin)
        grant = transition_consent(
            grant,
            ConsentState.ACTIVE,
            actor=self.privacy_admin,
            authority_status=AuthorityStatus.ACCEPTED,
        )

        transition_consent(grant, ConsentState.REVOKED, actor=self.privacy_admin)

        deletion = DeletionRequest.objects.get(
            organization=self.north,
            subject_uuid=grant.subject_uuid,
        )
        self.assertEqual(
            deletion.requested_classes,
            [
                DeletionDataClass.ROUTINE_MEDIA,
                DeletionDataClass.ROUTINE_ANNOTATIONS,
            ],
        )
        self.assertTrue(
            self.north.audit_events.filter(
                action_code="privacy.deletion_requested",
                object_uuid=deletion.id,
            ).exists()
        )

    def test_active_consent_is_purpose_tenant_scope_notice_and_expiry_specific(self) -> None:
        subject_id = uuid.uuid4()
        self.create_active_consent(
            subject_uuid=subject_id,
            purpose=ConsentPurpose.SCENARIO_USE,
            expires_at=timezone.now() + timedelta(minutes=5),
        )
        self.assertTrue(
            has_active_consent(
                self.north,
                subject_uuid=subject_id,
                purpose=ConsentPurpose.SCENARIO_USE,
            )
        )
        self.assertFalse(
            has_active_consent(
                self.south,
                subject_uuid=subject_id,
                purpose=ConsentPurpose.SCENARIO_USE,
            )
        )
        self.assertFalse(
            has_active_consent(
                self.north,
                subject_uuid=subject_id,
                purpose=ConsentPurpose.EXPORT,
            )
        )
        self.assertFalse(
            has_active_consent(
                self.north,
                subject_uuid=subject_id,
                purpose=ConsentPurpose.SCENARIO_USE,
                scope_code=ConsentScopeCode.CUSTOMER_REVIEWED_LIMITED_SCOPE,
            )
        )
        self.assertFalse(
            has_active_consent(
                self.north,
                subject_uuid=subject_id,
                purpose=ConsentPurpose.SCENARIO_USE,
                at=timezone.now() + timedelta(hours=1),
            )
        )

    def test_source_labels_preserve_epistemic_status_and_encrypt_content(self) -> None:
        recipient = self.create_recipient()
        profile = self.create_profile(recipient)
        marker = "SYNTHETIC FAMILY REPORT — لا يُعد حقيقة مُلاحظة"
        family_item = add_profile_item(
            profile,
            actor=self.owner,
            dimension=ProfileDimension.COMMUNICATION,
            source_label=SourceLabel.FAMILY_REPORTED,
            source_date=date(2026, 7, 26),
            content=marker,
            source_reference="Synthetic family report",
            verification_status=VerificationStatus.UNVERIFIED,
        )
        speculation = add_profile_item(
            profile,
            actor=self.owner,
            dimension=ProfileDimension.OPEN_QUESTION,
            source_label=SourceLabel.SPECULATION,
            source_date=date(2026, 7, 26),
            content="Synthetic hypothesis; do not treat as fact.",
            source_reference="Synthetic open question",
            may_use_for_scenarios=True,
        )

        self.assertEqual(family_item.source_label, SourceLabel.FAMILY_REPORTED)
        self.assertEqual(
            decrypt_json(family_item.content_record)["source_label"],
            SourceLabel.FAMILY_REPORTED,
        )
        self.assertFalse(speculation.may_use_for_scenarios)
        self.assertNotIn(marker.encode(), bytes(family_item.content_record.ciphertext))

    def test_verified_fact_and_safety_rule_require_authorized_source_review(self) -> None:
        recipient = self.create_recipient()
        profile = self.create_profile(recipient)
        record = put_encrypted_json(
            organization=self.north,
            object_uuid=uuid.uuid4(),
            record_type="profile_item",
            schema_version="1.0",
            value={"schema_version": "1.0", "synthetic": True},
        )
        for source_label in (
            SourceLabel.CLINICAL_OR_CARE_PLAN_FACT,
            SourceLabel.POLICY_OR_SAFETY_RULE,
        ):
            with self.subTest(source_label=source_label):
                item = ProfileItem(
                    organization=self.north,
                    profile_version=profile,
                    dimension=ProfileDimension.CARE_PLAN_RULE,
                    source_label=source_label,
                    verification_status=VerificationStatus.UNVERIFIED,
                    author=self.owner,
                    source_date=date(2026, 7, 26),
                    content_record=record,
                )
                with self.assertRaises(ValidationError):
                    item.full_clean()

    def test_empty_and_safety_conflicted_profiles_cannot_publish(self) -> None:
        recipient = self.create_recipient()
        empty = self.create_profile(recipient)
        empty = transition_profile(empty, ProfileState.UNDER_REVIEW, actor=self.reviewer)
        with self.assertRaises(ProfileTransitionError):
            transition_profile(empty, ProfileState.PUBLISHED, actor=self.reviewer)

        conflicted = self.create_profile(recipient, version=2)
        for statement in (
            "Synthetic report says use route A.",
            "Synthetic report says do not use route A.",
        ):
            add_profile_item(
                conflicted,
                actor=self.owner,
                dimension=ProfileDimension.SAFETY_CONCERN,
                source_label=SourceLabel.FAMILY_REPORTED,
                source_date=date(2026, 7, 26),
                content=statement,
                source_reference="Synthetic conflicting report",
                conflict_group="SYNTHETIC_SAFETY_CONFLICT",
            )
        conflicted = transition_profile(conflicted, ProfileState.UNDER_REVIEW, actor=self.reviewer)
        with self.assertRaises(ProfileTransitionError):
            transition_profile(conflicted, ProfileState.PUBLISHED, actor=self.reviewer)

    def test_published_profile_is_immutable_and_revision_preserves_source_labels(self) -> None:
        recipient = self.create_recipient()
        profile = self.create_profile(recipient)
        add_profile_item(
            profile,
            actor=self.owner,
            dimension=ProfileDimension.ROUTINES,
            source_label=SourceLabel.OBSERVED,
            source_date=date(2026, 7, 26),
            content="Synthetic observation in a routine context.",
            source_reference="Synthetic observation note",
            verification_status=VerificationStatus.VERIFIED,
            reviewer=self.reviewer,
        )
        profile = transition_profile(profile, ProfileState.UNDER_REVIEW, actor=self.reviewer)
        profile = transition_profile(profile, ProfileState.PUBLISHED, actor=self.reviewer)
        profile.version_number = 99
        with self.assertRaises(ValidationError):
            profile.save()

        replacement = self.create_active_consent(
            subject_uuid=recipient.id,
            purpose=ConsentPurpose.PROFILE_CONTRIBUTION,
            actor=self.privacy_admin,
            notice_version="1.1",
        )
        revision = draft_from_published(
            profile,
            actor=self.owner,
            contribution_consent_grant=replacement,
        )
        self.assertEqual(revision.state, ProfileState.DRAFT)
        self.assertEqual(revision.version_number, 2)
        self.assertEqual(
            list(revision.items.values_list("source_label", flat=True)),
            [SourceLabel.OBSERVED],
        )
        self.assertEqual(profile.version_number, 99)
        profile.refresh_from_db()
        self.assertEqual(profile.version_number, 1)


class RoutineMediaTests(Care4DomainTestCase):
    def make_interaction(self) -> RoutineInteraction:
        recipient = self.create_recipient()
        consent = self.create_active_consent(
            subject_uuid=recipient.id,
            purpose=ConsentPurpose.ROUTINE_RECORDING,
            actor=self.privacy_admin,
        )
        return RoutineInteraction.objects.create(
            organization=self.north,
            recipient=recipient,
            context=RoutineContext.MORNING_GREETING,
            capture_mode=RoutineCaptureMode.AUDIO_RECORDING,
            consent_grant=consent,
            created_by=self.privacy_admin,
        )

    def test_recording_requires_global_organization_and_active_consent_gates(self) -> None:
        interaction = self.make_interaction()
        allowed, reason = capture_allowed(interaction)
        self.assertFalse(allowed)
        self.assertIn("Global", reason)
        with override_settings(ROUTINE_RECORDING_ENABLED=True):
            allowed, reason = capture_allowed(interaction)
            self.assertFalse(allowed)
            self.assertIn("Organization", reason)
            self.north.recording_enabled = True
            self.north.save(update_fields=("recording_enabled",))
            allowed, reason = capture_allowed(interaction)
            self.assertTrue(allowed)
            self.assertIn("satisfied", reason)
            interaction.consent_grant.status = ConsentState.REVOKED
            interaction.consent_grant.save(update_fields=("status",))
            self.assertFalse(capture_allowed(interaction)[0])

    @override_settings(ROUTINE_RECORDING_ENABLED=True)
    def test_media_is_bounded_signature_checked_encrypted_and_retained(self) -> None:
        self.north.recording_enabled = True
        self.north.save(update_fields=("recording_enabled",))
        interaction = self.make_interaction()
        marker = b"OggS-SYNTHETIC-DISTINCTIVE-AUDIO-BYTES-42"
        stored = store_routine_media(
            interaction,
            actor=self.privacy_admin,
            payload=marker,
            content_type="audio/ogg",
            filename="synthetic.ogg",
            declared_duration_seconds=12,
            disclosure_visible=True,
            subject_willing=True,
            context_appropriate=True,
            third_parties_authorized=True,
            no_provocation=True,
        )
        self.assertEqual(stored.state, InteractionState.MEDIA_RETAINED)
        self.assertEqual(decrypt_bytes(stored.media_record), marker)
        vault_file = safe_vault_path(self.north.id, stored.media_record.storage_name)
        self.assertTrue(vault_file.is_file())
        self.assertNotIn(marker, vault_file.read_bytes())
        self.assert_no_plaintext_in_vault(marker)
        self.assertLessEqual(
            stored.media_expires_at,
            stored.uploaded_at + timedelta(days=self.north.raw_media_retention_days, seconds=1),
        )

    @override_settings(ROUTINE_RECORDING_ENABLED=True)
    def test_media_rejects_missing_attestation_duration_size_and_unknown_context(self) -> None:
        self.north.recording_enabled = True
        self.north.save(update_fields=("recording_enabled",))
        interaction = self.make_interaction()
        base = {
            "interaction": interaction,
            "actor": self.privacy_admin,
            "payload": b"OggS-synthetic",
            "content_type": "audio/ogg",
            "filename": "synthetic.ogg",
            "declared_duration_seconds": 30,
            "disclosure_visible": True,
            "subject_willing": True,
            "context_appropriate": True,
            "third_parties_authorized": True,
            "no_provocation": True,
        }
        for field, value in (
            ("disclosure_visible", False),
            ("subject_willing", False),
            ("context_appropriate", False),
            ("third_parties_authorized", False),
            ("no_provocation", False),
            ("declared_duration_seconds", 121),
            ("payload", b""),
        ):
            with self.subTest(field=field):
                arguments = {**base, field: value}
                with self.assertRaises(ValidationError):
                    store_routine_media(**arguments)
        with override_settings(MAX_ROUTINE_UPLOAD_BYTES=8):
            with self.assertRaises(ValidationError):
                store_routine_media(**base)
        RoutineInteraction.objects.filter(id=interaction.id).update(context="INTIMATE_BATHING")
        interaction.refresh_from_db()
        with self.assertRaises(ValidationError):
            store_routine_media(**{**base, "interaction": interaction})

    @override_settings(ROUTINE_RECORDING_ENABLED=True)
    def test_media_rejects_mime_extension_magic_and_browser_paths(self) -> None:
        self.north.recording_enabled = True
        self.north.save(update_fields=("recording_enabled",))
        interaction = self.make_interaction()
        base = {
            "interaction": interaction,
            "actor": self.privacy_admin,
            "declared_duration_seconds": 30,
            "disclosure_visible": True,
            "subject_willing": True,
            "context_appropriate": True,
            "third_parties_authorized": True,
            "no_provocation": True,
        }
        cases = (
            {
                "payload": b"<script>alert(1)</script>",
                "content_type": "audio/ogg",
                "filename": "x.ogg",
            },
            {"payload": b"PK\x03\x04synthetic", "content_type": "audio/ogg", "filename": "x.ogg"},
            {"payload": b"OggSsynthetic", "content_type": "audio/ogg", "filename": "x.webm"},
            {"payload": b"OggSsynthetic", "content_type": "video/webm", "filename": "x.webm"},
            {"payload": b"OggSsynthetic", "content_type": "text/html", "filename": "x.html"},
            {"payload": b"OggSsynthetic", "content_type": "audio/ogg", "filename": "../x.ogg"},
            {"payload": b"OggSsynthetic", "content_type": "audio/ogg", "filename": "/x.ogg"},
            {"payload": b"OggS", "content_type": "audio/ogg", "filename": "x.ogg"},
            {
                "payload": b"\x1a\x45\xdf\xa3",
                "content_type": "video/webm",
                "filename": "x.webm",
            },
            {"payload": b"ftyp", "content_type": "video/mp4", "filename": "x.mp4"},
        )
        for case in cases:
            with self.subTest(case=case):
                with self.assertRaises(ValidationError):
                    store_routine_media(**base, **case)

    @override_settings(ROUTINE_RECORDING_ENABLED=True)
    def test_revocation_during_finalization_and_duplicate_finalization_fail(self) -> None:
        self.north.recording_enabled = True
        self.north.save(update_fields=("recording_enabled",))
        interaction = self.make_interaction()
        arguments = {
            "interaction": interaction,
            "actor": self.privacy_admin,
            "payload": b"OggSsynthetic-container-padding-00000000",
            "content_type": "audio/ogg",
            "filename": "synthetic.ogg",
            "declared_duration_seconds": 30,
            "disclosure_visible": True,
            "subject_willing": True,
            "context_appropriate": True,
            "third_parties_authorized": True,
            "no_provocation": True,
        }
        stored = store_routine_media(**arguments)
        with self.assertRaises(ValidationError):
            store_routine_media(**{**arguments, "interaction": stored})

        second = self.make_interaction()
        second.consent_grant.status = ConsentState.REVOKED
        second.consent_grant.save(update_fields=("status",))
        with self.assertRaises(ValidationError):
            store_routine_media(**{**arguments, "interaction": second})

    @override_settings(ROUTINE_RECORDING_ENABLED=True)
    def test_retention_honors_hold_then_deletes_idempotently(self) -> None:
        self.north.recording_enabled = True
        self.north.save(update_fields=("recording_enabled",))
        interaction = self.make_interaction()
        stored = store_routine_media(
            interaction,
            actor=self.privacy_admin,
            payload=b"OggSsynthetic-retention-container-padding",
            content_type="audio/ogg",
            filename="synthetic.ogg",
            declared_duration_seconds=30,
            disclosure_visible=True,
            subject_willing=True,
            context_appropriate=True,
            third_parties_authorized=True,
            no_provocation=True,
        )
        now = timezone.now()
        stored.media_expires_at = now - timedelta(seconds=1)
        stored.hold_until = now + timedelta(days=1)
        stored.hold_reason_code = "SYNTHETIC_PRIVACY_HOLD"
        stored.save(update_fields=("media_expires_at", "hold_until", "hold_reason_code"))
        self.assertEqual(
            enforce_media_retention(at=now),
            {"deleted": 0, "held": 1, "failures": 0},
        )
        stored.hold_until = now - timedelta(seconds=1)
        stored.save(update_fields=("hold_until",))
        self.assertEqual(
            enforce_media_retention(at=now),
            {"deleted": 1, "held": 0, "failures": 0},
        )
        stored.refresh_from_db()
        self.assertEqual(stored.state, InteractionState.MEDIA_DELETED)
        self.assertIsNone(stored.media_record_id)
        self.assertEqual(
            enforce_media_retention(at=now),
            {"deleted": 0, "held": 0, "failures": 0},
        )


class PrivacyDeletionTests(Care4DomainTestCase):
    @override_settings(ROUTINE_RECORDING_ENABLED=True)
    def test_subject_media_deletion_removes_interaction_ciphertext_and_file(self) -> None:
        self.north.recording_enabled = True
        self.north.save(update_fields=("recording_enabled",))
        recipient = self.create_recipient()
        consent = self.create_active_consent(
            subject_uuid=recipient.id,
            purpose=ConsentPurpose.ROUTINE_RECORDING,
            actor=self.privacy_admin,
        )
        interaction = RoutineInteraction.objects.create(
            organization=self.north,
            recipient=recipient,
            context=RoutineContext.MORNING_GREETING,
            capture_mode=RoutineCaptureMode.AUDIO_RECORDING,
            consent_grant=consent,
            created_by=self.privacy_admin,
        )
        interaction = store_routine_media(
            interaction,
            actor=self.privacy_admin,
            payload=b"OggSsynthetic-deletion-media-container-padding",
            content_type="audio/ogg",
            filename="synthetic.ogg",
            declared_duration_seconds=10,
            disclosure_visible=True,
            subject_willing=True,
            context_appropriate=True,
            third_parties_authorized=True,
            no_provocation=True,
        )
        record_id = interaction.media_record_id
        media_path = safe_vault_path(self.north.id, interaction.media_record.storage_name)
        request = DeletionRequest.objects.create(
            organization=self.north,
            subject_uuid=recipient.id,
            state=DeletionState.APPROVED,
            requested_classes=["routine_media"],
            requested_by=self.privacy_admin,
            reviewed_by=self.privacy_admin,
        )

        result = execute_deletion(request, actor=self.privacy_admin)

        interaction.refresh_from_db()
        request.refresh_from_db()
        self.assertEqual(
            [
                item
                for item in result["class_results"]
                if item["status"] in {"HELD", "FAILED_RETRYABLE", "FAILED_REVIEW_REQUIRED"}
            ],
            [],
        )
        self.assertEqual(request.state, DeletionState.COMPLETED)
        self.assertIsNone(interaction.media_record_id)
        self.assertEqual(interaction.state, InteractionState.MEDIA_DELETED)
        self.assertFalse(VaultRecord.objects.filter(id=record_id).exists())
        self.assertFalse(media_path.exists())

    def test_export_deletion_removes_generated_file_and_is_idempotent(self) -> None:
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
        export_path = self.runtime_root / "exports" / str(self.north.id) / export.storage_name
        self.assertTrue(export_path.is_file())
        self.assertNotIn(
            canonical_json_bytes({"recipient": str(recipient.id)}),
            export_path.read_bytes(),
        )
        request = DeletionRequest.objects.create(
            organization=self.north,
            subject_uuid=recipient.id,
            state=DeletionState.APPROVED,
            requested_classes=["exports"],
            requested_by=self.privacy_admin,
            reviewed_by=self.privacy_admin,
        )

        first = execute_deletion(request, actor=self.privacy_admin)
        second = execute_deletion(request, actor=self.privacy_admin)

        export.refresh_from_db()
        self.assertEqual(first, second)
        self.assertEqual(export.status, "DELETED")
        self.assertEqual(export.storage_name, "")
        self.assertFalse(export_path.exists())

    def test_deletion_partial_failure_is_reported_and_retry_is_resumable(self) -> None:
        recipient = self.create_recipient(code="Synthetic deletion subject")
        subject_id = recipient.id
        record = put_encrypted_json(
            organization=self.north,
            object_uuid=subject_id,
            record_type="synthetic_subject_payload",
            schema_version="1.0",
            value={"schema_version": "1.0", "value": "Synthetic deletion payload."},
        )
        request = DeletionRequest.objects.create(
            organization=self.north,
            subject_uuid=subject_id,
            subject_kind=ConsentSubjectKind.CARE_RECIPIENT,
            state=DeletionState.APPROVED,
            requested_classes=["subject_payloads"],
            requested_by=self.privacy_admin,
            reviewed_by=self.privacy_admin,
        )
        with mock.patch(
            "apps.governance.services.delete_vault_record",
            side_effect=OSError("synthetic filesystem failure"),
        ):
            first = execute_deletion(request, actor=self.privacy_admin)
        request.refresh_from_db()
        self.assertEqual(request.state, DeletionState.PARTIAL_FAILED)
        self.assertEqual(
            [
                item["data_class"]
                for item in first["class_results"]
                if item["status"] == "FAILED_RETRYABLE"
            ],
            [DeletionDataClass.PROFILE_CONTENT],
        )
        self.assertTrue(VaultRecord.objects.filter(id=record.id).exists())

        second = execute_deletion(request, actor=self.privacy_admin)
        request.refresh_from_db()
        self.assertEqual(request.state, DeletionState.COMPLETED)
        self.assertEqual(
            [
                item
                for item in second["class_results"]
                if item["status"] in {"HELD", "FAILED_RETRYABLE", "FAILED_REVIEW_REQUIRED"}
            ],
            [],
        )
        self.assertFalse(VaultRecord.objects.filter(id=record.id).exists())

    def test_export_tamper_expiry_and_wrong_tenant_actor_fail_closed(self) -> None:
        recipient = self.create_recipient()
        self.create_active_consent(
            subject_uuid=recipient.id,
            purpose=ConsentPurpose.EXPORT,
            actor=self.privacy_admin,
        )
        with self.assertRaises(GovernanceTransitionError):
            create_export_request(
                self.north,
                subject_kind=ConsentSubjectKind.CARE_RECIPIENT,
                subject_uuid=recipient.id,
                actor=self.south_owner,
                encrypted=True,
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
        self.assertEqual(
            generate_privacy_export(export, actor=self.privacy_admin).id,
            export.id,
        )
        plaintext = read_privacy_export(export, actor=self.privacy_admin)
        self.assertIn(b'"raw_media_included":false', plaintext)
        export.expires_at = timezone.now() - timedelta(seconds=1)
        with self.assertRaises(ValidationError):
            export.save(update_fields=("expires_at",))
            read_privacy_export(export, actor=self.privacy_admin)
        export.expires_at = timezone.now() + timedelta(hours=1)
        export.save(update_fields=("expires_at",))
        path = self.runtime_root / "exports" / str(self.north.id) / export.storage_name
        ciphertext = path.read_bytes()
        path.write_bytes(bytes([ciphertext[0] ^ 1]) + ciphertext[1:])
        with self.assertRaises(VaultIntegrityError):
            read_privacy_export(export, actor=self.privacy_admin)

    def test_export_ciphertext_read_rejects_symlink(self) -> None:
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
        path = self.runtime_root / "exports" / str(self.north.id) / export.storage_name
        ciphertext = path.read_bytes()
        path.unlink()
        target = self.runtime_root / "synthetic-export-ciphertext-target"
        target.write_bytes(ciphertext)
        try:
            path.symlink_to(target)
        except (NotImplementedError, OSError):
            self.skipTest("symlinks are unavailable on this platform")
        with self.assertRaises((ValidationError, VaultIntegrityError)):
            read_privacy_export(export, actor=self.privacy_admin)
