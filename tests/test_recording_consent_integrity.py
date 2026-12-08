"""Exact-consent and rollback integrity tests for routine media."""

from __future__ import annotations

from datetime import timedelta
from unittest import mock

from django.core.exceptions import ValidationError
from django.test import override_settings
from django.utils import timezone

from apps.care_profiles.models import RoutineCaptureMode, RoutineContext, RoutineInteraction
from apps.care_profiles.services import capture_allowed, store_routine_media
from apps.governance.models import (
    AuthorityStatus,
    ConsentPurpose,
    ConsentState,
    VaultRecord,
)
from tests.domain_support import Care4DomainTestCase


@override_settings(ROUTINE_RECORDING_ENABLED=True)
class RecordingConsentIntegrityTests(Care4DomainTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.north.recording_enabled = True
        self.north.save(update_fields=("recording_enabled",))
        self.recipient = self.create_recipient()
        self.linked_grant = self.create_active_consent(
            subject_uuid=self.recipient.id,
            purpose=ConsentPurpose.ROUTINE_RECORDING,
            actor=self.privacy_admin,
        )
        self.interaction = RoutineInteraction.objects.create(
            organization=self.north,
            recipient=self.recipient,
            context=RoutineContext.MORNING_GREETING,
            capture_mode=RoutineCaptureMode.AUDIO_RECORDING,
            consent_grant=self.linked_grant,
            created_by=self.privacy_admin,
        )
        self.arguments = {
            "interaction": self.interaction,
            "actor": self.privacy_admin,
            "payload": b"OggSsynthetic-consent-integrity-container",
            "content_type": "audio/ogg",
            "filename": "synthetic.ogg",
            "declared_duration_seconds": 12,
            "disclosure_visible": True,
            "subject_willing": True,
            "context_appropriate": True,
            "third_parties_authorized": True,
            "no_provocation": True,
        }

    def test_expired_linked_grant_is_not_replaced_by_another_active_grant(self) -> None:
        self.linked_grant.expires_at = timezone.now() - timedelta(seconds=1)
        type(self.linked_grant).objects.filter(id=self.linked_grant.id).update(
            expires_at=self.linked_grant.expires_at
        )
        self.create_active_consent(
            subject_uuid=self.recipient.id,
            purpose=ConsentPurpose.ROUTINE_RECORDING,
            actor=self.privacy_admin,
        )
        self.interaction.refresh_from_db()

        self.assertFalse(capture_allowed(self.interaction)[0])
        with self.assertRaises(ValidationError):
            store_routine_media(**self.arguments)
        self.assertFalse(VaultRecord.objects.filter(record_type="routine_media").exists())

    def test_finalization_rechecks_authority_status_and_effective_time(self) -> None:
        for changes in (
            {"authority_status": AuthorityStatus.UNVERIFIED},
            {"status": ConsentState.REVOKED},
            {"effective_at": timezone.now() + timedelta(minutes=1)},
        ):
            with self.subTest(changes=changes):
                for field, value in changes.items():
                    setattr(self.linked_grant, field, value)
                type(self.linked_grant).objects.filter(id=self.linked_grant.id).update(**changes)
                with mock.patch(
                    "apps.care_profiles.services.capture_allowed",
                    return_value=(True, "synthetic preflight passed"),
                ):
                    with self.assertRaises(ValidationError):
                        store_routine_media(**self.arguments)
                self.linked_grant.status = ConsentState.ACTIVE
                self.linked_grant.authority_status = AuthorityStatus.ACCEPTED
                self.linked_grant.effective_at = timezone.now() - timedelta(minutes=1)
                self.linked_grant.save(update_fields=("status", "authority_status", "effective_at"))

    def test_post_file_metadata_failure_removes_uncommitted_ciphertext(self) -> None:
        with mock.patch(
            "apps.care_profiles.services.append_event",
            side_effect=RuntimeError("synthetic audit failure"),
        ):
            with self.assertRaisesRegex(RuntimeError, "synthetic audit failure"):
                store_routine_media(**self.arguments)

        self.assertFalse(VaultRecord.objects.filter(record_type="routine_media").exists())
        vault_files = list((self.runtime_root / "vault").rglob("*.vault"))
        self.assertEqual(vault_files, [])
        self.interaction.refresh_from_db()
        self.assertIsNone(self.interaction.media_record_id)
