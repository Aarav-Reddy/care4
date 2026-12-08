"""Central purpose-specific consent policy tests."""

from __future__ import annotations

import uuid
from datetime import timedelta

from django.utils import timezone

from apps.governance.consent_policy import (
    ConsentUnavailableError,
    effective_consent_queryset,
    require_effective_consent,
)
from apps.governance.models import AuthorityStatus, ConsentGrant, ConsentPurpose, ConsentState
from tests.domain_support import Care4DomainTestCase


class EffectiveConsentPolicyTests(Care4DomainTestCase):
    def test_exact_active_reviewed_grant_is_returned(self) -> None:
        subject_uuid = uuid.uuid4()
        grant = self.create_active_consent(
            subject_uuid=subject_uuid,
            purpose=ConsentPurpose.TRAINING,
        )

        self.assertEqual(
            require_effective_consent(
                self.north,
                subject_uuid=subject_uuid,
                purpose=ConsentPurpose.TRAINING,
                grant_id=grant.id,
                scope_code=grant.scope_code,
                notice_version=grant.notice_version,
            ),
            grant,
        )

    def test_no_other_grant_can_replace_an_invalid_exact_grant(self) -> None:
        subject_uuid = uuid.uuid4()
        invalid = self.create_active_consent(
            subject_uuid=subject_uuid,
            purpose=ConsentPurpose.TRAINING,
            expires_at=timezone.now() - timedelta(seconds=1),
        )
        self.create_active_consent(
            subject_uuid=subject_uuid,
            purpose=ConsentPurpose.TRAINING,
        )

        with self.assertRaises(ConsentUnavailableError):
            require_effective_consent(
                self.north,
                subject_uuid=subject_uuid,
                purpose=ConsentPurpose.TRAINING,
                grant_id=invalid.id,
            )

    def test_state_authority_time_tenant_subject_and_purpose_fail_closed(self) -> None:
        subject_uuid = uuid.uuid4()
        for state, authority, effective_at, expires_at in (
            (
                ConsentState.DRAFT,
                AuthorityStatus.ACCEPTED,
                timezone.now() - timedelta(minutes=1),
                None,
            ),
            (
                ConsentState.PENDING_REVIEW,
                AuthorityStatus.ACCEPTED,
                timezone.now() - timedelta(minutes=1),
                None,
            ),
            (
                ConsentState.REVOKED,
                AuthorityStatus.ACCEPTED,
                timezone.now() - timedelta(minutes=1),
                None,
            ),
            (
                ConsentState.EXPIRED,
                AuthorityStatus.ACCEPTED,
                timezone.now() - timedelta(minutes=1),
                None,
            ),
            (
                ConsentState.REJECTED,
                AuthorityStatus.REJECTED,
                timezone.now() - timedelta(minutes=1),
                None,
            ),
            (
                ConsentState.ACTIVE,
                AuthorityStatus.UNVERIFIED,
                timezone.now() - timedelta(minutes=1),
                None,
            ),
            (
                ConsentState.ACTIVE,
                AuthorityStatus.ACCEPTED,
                timezone.now() + timedelta(minutes=1),
                None,
            ),
            (
                ConsentState.ACTIVE,
                AuthorityStatus.ACCEPTED,
                timezone.now() - timedelta(minutes=1),
                timezone.now() - timedelta(seconds=1),
            ),
        ):
            with self.subTest(state=state, authority=authority, expires_at=expires_at):
                grant = self.create_active_consent(
                    subject_uuid=subject_uuid,
                    purpose=ConsentPurpose.OUTCOME_FOLLOW_UP,
                )
                ConsentGrant.objects.filter(id=grant.id).update(
                    status=state,
                    authority_status=authority,
                    effective_at=effective_at,
                    expires_at=expires_at,
                )
                self.assertFalse(
                    effective_consent_queryset(
                        self.north,
                        subject_uuid=subject_uuid,
                        purpose=ConsentPurpose.OUTCOME_FOLLOW_UP,
                        grant_id=grant.id,
                    ).exists()
                )

        valid = self.create_active_consent(
            subject_uuid=subject_uuid,
            purpose=ConsentPurpose.OUTCOME_FOLLOW_UP,
        )
        for organization, requested_subject, purpose in (
            (self.south, subject_uuid, ConsentPurpose.OUTCOME_FOLLOW_UP),
            (self.north, uuid.uuid4(), ConsentPurpose.OUTCOME_FOLLOW_UP),
            (self.north, subject_uuid, ConsentPurpose.EXPORT),
        ):
            with self.subTest(
                organization=organization.id,
                requested_subject=requested_subject,
                purpose=purpose,
            ):
                self.assertFalse(
                    effective_consent_queryset(
                        organization,
                        subject_uuid=requested_subject,
                        purpose=purpose,
                        grant_id=valid.id,
                    ).exists()
                )
