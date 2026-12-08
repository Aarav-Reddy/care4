"""Tenant-bound consent-subject selection through the privacy-center UI."""

from __future__ import annotations

from django.urls import reverse

from apps.governance.crypto import decrypt_json
from apps.governance.models import (
    ClaimedAuthorityBasis,
    ConsentGrant,
    ConsentPurpose,
    ConsentScopeCode,
)
from apps.workforce.models import CareWorker
from tests.domain_support import Care4DomainTestCase


class ConsentSubjectUiTests(Care4DomainTestCase):
    @staticmethod
    def _post_data(subject_uuid: object) -> dict[str, object]:
        return {
            "subject_kind": "CARE_WORKER_CANDIDATE",
            "subject_uuid": str(subject_uuid),
            "notice_version": "candidate-privacy-notice-1.0",
            "purpose": ConsentPurpose.ASSESSMENT_RETENTION,
            "claimed_authority_basis": ClaimedAuthorityBasis.SUBJECT_SELF,
            "scope_code": ConsentScopeCode.PURPOSE_SPECIFIC_MINIMUM,
            "collection_types": ["ASSESSMENT_RECORD"],
            "default_retention_days": 30,
            "maximum_retention_days": 365,
            "delete_on_revocation": "on",
            "backup_limitation_acknowledged": "on",
            "supporting_details": "Synthetic review note.",
            "expires_at": "",
        }

    def test_candidate_subject_is_resolved_within_active_tenant(self) -> None:
        self.activate_client(self.privacy_admin, self.north)
        response = self.client.post(
            reverse("governance:consent_create"),
            self._post_data(self.candidate.id),
        )

        self.assertEqual(response.status_code, 302)
        grant = ConsentGrant.objects.get(
            organization=self.north,
            subject_uuid=self.candidate.id,
            purpose=ConsentPurpose.ASSESSMENT_RETENTION,
        )
        self.assertEqual(
            decrypt_json(grant.details_record)["subject_kind"],
            "CARE_WORKER_CANDIDATE",
        )

    def test_worker_identifier_normalizes_to_linked_candidate_and_foreign_is_denied(
        self,
    ) -> None:
        worker = CareWorker.objects.create(
            organization=self.north,
            user=self.candidate,
            display_code="Synthetic Worker W-201",
        )
        foreign_worker = CareWorker.objects.create(
            organization=self.south,
            user=self.south_owner,
            display_code="Synthetic Worker S-901",
        )
        self.activate_client(self.privacy_admin, self.north)

        response = self.client.post(
            reverse("governance:consent_create"),
            self._post_data(worker.id),
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            ConsentGrant.objects.filter(
                organization=self.north,
                subject_uuid=self.candidate.id,
                purpose=ConsentPurpose.ASSESSMENT_RETENTION,
            ).exists()
        )

        response = self.client.post(
            reverse("governance:consent_create"),
            self._post_data(foreign_worker.id),
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            "Subject was not found in the selected category for this organization.",
        )
        self.assertFalse(
            ConsentGrant.objects.filter(
                organization=self.north,
                subject_uuid=self.south_owner.id,
            ).exists()
        )
