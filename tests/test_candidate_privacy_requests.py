"""Candidate self-service privacy requests stay subject- and tenant-scoped."""

from __future__ import annotations

import uuid
from datetime import timedelta
from unittest.mock import patch

from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.governance.models import (
    ConsentPurpose,
    DeletionDataClass,
    DeletionRequest,
    DeletionState,
    PrivacyExport,
)
from apps.organizations.models import Role
from apps.organizations.policies import is_allowed
from tests.domain_support import Care4DomainTestCase


class CandidatePrivacyRequestTests(Care4DomainTestCase):
    def test_policy_and_page_show_only_the_authenticated_candidate_subject(self) -> None:
        candidate_grant = self.create_active_consent(
            subject_uuid=self.candidate.id,
            purpose=ConsentPurpose.EXPORT,
            notice_version="candidate-private-notice-1.0",
        )
        recipient = self.create_recipient()
        recipient_grant = self.create_active_consent(
            subject_uuid=recipient.id,
            purpose=ConsentPurpose.EXPORT,
            notice_version="recipient-private-notice-1.0",
        )
        south_candidate = self.make_user(
            "synthetic-candidate-south-privacy",
            self.south,
            Role.CARE_WORKER,
        )
        self.create_active_consent(
            organization=self.south,
            subject_uuid=south_candidate.id,
            purpose=ConsentPurpose.EXPORT,
            actor=self.south_owner,
            notice_version="south-private-notice-1.0",
        )
        PrivacyExport.objects.create(
            organization=self.north,
            subject_uuid=self.candidate.id,
            consent_grant=candidate_grant,
            requested_by=self.privacy_admin,
            expires_at=timezone.now() + timedelta(hours=1),
            status="FAILED",
        )
        PrivacyExport.objects.create(
            organization=self.north,
            subject_uuid=recipient.id,
            consent_grant=recipient_grant,
            requested_by=self.privacy_admin,
            expires_at=timezone.now() + timedelta(hours=1),
            status="READY",
        )
        DeletionRequest.objects.create(
            organization=self.north,
            subject_uuid=self.candidate.id,
            state=DeletionState.PARTIAL_FAILED,
            requested_classes=[DeletionDataClass.EXPORTS],
            requested_by=self.privacy_admin,
        )
        DeletionRequest.objects.create(
            organization=self.north,
            subject_uuid=recipient.id,
            state=DeletionState.COMPLETED,
            requested_classes=[DeletionDataClass.EXPORTS],
            requested_by=self.privacy_admin,
        )

        membership = self.candidate.memberships.get(organization=self.north)
        self.assertTrue(is_allowed(membership, "privacy.request"))
        self.assertFalse(is_allowed(membership, "privacy.export"))
        self.assertFalse(is_allowed(membership, "privacy.delete"))

        self.activate_client(self.candidate, self.north)
        response = self.client.get(reverse("governance:candidate_privacy_requests"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "candidate-private-notice-1.0")
        self.assertNotContains(response, "recipient-private-notice-1.0")
        self.assertNotContains(response, "south-private-notice-1.0")
        self.assertNotContains(response, str(recipient.id))
        self.assertNotContains(response, str(south_candidate.id))
        self.assertContains(response, "FAILED")
        self.assertNotContains(response, "READY")
        self.assertContains(response, "Partially failed")
        self.assertNotContains(response, "Completed")

    def test_candidate_export_request_is_own_unbuilt_metadata_with_exact_consent(self) -> None:
        grant = self.create_active_consent(
            subject_uuid=self.candidate.id,
            purpose=ConsentPurpose.EXPORT,
        )
        foreign_subject = uuid.uuid4()
        self.activate_client(self.candidate, self.north)

        response = self.client.post(
            reverse("governance:candidate_privacy_requests"),
            {
                "action": "request_export",
                "acknowledge_sensitive_export": "on",
                "subject_uuid": str(foreign_subject),
            },
        )

        self.assertRedirects(
            response,
            reverse("governance:candidate_privacy_requests"),
        )
        export = PrivacyExport.objects.get(
            organization=self.north,
            requested_by=self.candidate,
        )
        self.assertEqual(export.subject_uuid, self.candidate.id)
        self.assertEqual(export.consent_grant, grant)
        self.assertEqual(export.status, "REQUESTED")
        self.assertEqual(export.storage_name, "")
        self.assertEqual(export.payload_size, 0)
        self.assertFalse(export.raw_media_included)
        self.assertTrue(
            self.north.audit_events.filter(
                action_code="privacy.export_requested",
                object_uuid=export.id,
            ).exists()
        )

    def test_candidate_export_request_fails_closed_without_own_effective_grant(self) -> None:
        recipient = self.create_recipient()
        self.create_active_consent(
            subject_uuid=recipient.id,
            purpose=ConsentPurpose.EXPORT,
        )
        self.activate_client(self.candidate, self.north)

        response = self.client.post(
            reverse("governance:candidate_privacy_requests"),
            {
                "action": "request_export",
                "acknowledge_sensitive_export": "on",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "purpose-specific consent grant is required")
        self.assertFalse(
            PrivacyExport.objects.filter(
                organization=self.north,
                requested_by=self.candidate,
            ).exists()
        )

    def test_candidate_deletion_request_is_own_bounded_metadata_only(self) -> None:
        foreign_subject = uuid.uuid4()
        self.activate_client(self.candidate, self.north)
        response = self.client.post(
            reverse("governance:candidate_privacy_requests"),
            {
                "action": "request_deletion",
                "requested_classes": [
                    DeletionDataClass.SIMULATION_RESPONSES,
                    DeletionDataClass.ASSESSMENTS,
                    DeletionDataClass.EXPORTS,
                ],
                "acknowledge_backup_limitation": "on",
                "subject_uuid": str(foreign_subject),
                "state": "APPROVED",
            },
        )

        self.assertRedirects(
            response,
            reverse("governance:candidate_privacy_requests"),
        )
        deletion = DeletionRequest.objects.get(
            organization=self.north,
            requested_by=self.candidate,
        )
        self.assertEqual(deletion.subject_uuid, self.candidate.id)
        self.assertEqual(deletion.state, "REQUESTED")
        self.assertEqual(
            deletion.requested_classes,
            [
                DeletionDataClass.SIMULATION_RESPONSES,
                DeletionDataClass.ASSESSMENTS,
                DeletionDataClass.EXPORTS,
            ],
        )
        self.assertIsNone(deletion.reviewed_by)
        self.assertTrue(
            self.north.audit_events.filter(
                action_code="privacy.deletion_requested",
                object_uuid=deletion.id,
            ).exists()
        )

        invalid = self.client.post(
            reverse("governance:candidate_privacy_requests"),
            {
                "action": "request_deletion",
                "requested_classes": [DeletionDataClass.PROFILE_CONTENT],
                "acknowledge_backup_limitation": "on",
            },
        )
        self.assertEqual(invalid.status_code, 200)
        self.assertContains(invalid, "Select a valid choice")
        self.assertEqual(
            DeletionRequest.objects.filter(
                organization=self.north,
                requested_by=self.candidate,
            ).count(),
            1,
        )

    def test_candidate_cannot_review_generate_download_or_view_administrator_records(
        self,
    ) -> None:
        self.create_active_consent(
            subject_uuid=self.candidate.id,
            purpose=ConsentPurpose.EXPORT,
        )
        self.activate_client(self.candidate, self.north)
        self.client.post(
            reverse("governance:candidate_privacy_requests"),
            {
                "action": "request_export",
                "acknowledge_sensitive_export": "on",
            },
        )
        export = PrivacyExport.objects.get(requested_by=self.candidate)
        deletion = DeletionRequest.objects.create(
            organization=self.north,
            subject_uuid=self.candidate.id,
            requested_classes=[DeletionDataClass.EXPORTS],
            requested_by=self.candidate,
        )

        self.assertEqual(
            self.client.post(
                reverse("governance:export_generate", kwargs={"export_id": export.id})
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(
                reverse("governance:export_download", kwargs={"export_id": export.id})
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(
                reverse("governance:deletion_review", kwargs={"deletion_id": deletion.id})
            ).status_code,
            403,
        )
        self.assertEqual(self.client.get(reverse("governance:consent_create")).status_code, 403)
        self.assertEqual(self.client.get(reverse("governance:privacy_center")).status_code, 403)
        export.refresh_from_db()
        self.assertEqual(export.status, "REQUESTED")

        self.activate_client(self.privacy_admin, self.north)
        with patch("apps.governance.views.generate_privacy_export") as generate:
            response = self.client.post(
                reverse("governance:export_generate", kwargs={"export_id": export.id})
            )
        self.assertRedirects(response, reverse("governance:privacy_center"))
        generate.assert_called_once_with(export, actor=self.privacy_admin)

    def test_candidate_privacy_link_is_discoverable_and_csrf_protected(self) -> None:
        session, _ = self.create_session()
        self.activate_client(self.candidate, self.north)
        privacy_url = reverse("governance:candidate_privacy_requests")

        for url in (
            reverse("simulations:candidate_notice", kwargs={"session_id": session.id}),
            reverse("simulations:session", kwargs={"session_id": session.id}),
            reverse("help"),
        ):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, privacy_url)

        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.candidate)
        csrf_session = csrf_client.session
        csrf_session["active_organization_uuid"] = str(self.north.id)
        csrf_session.save()
        response = csrf_client.post(
            privacy_url,
            {
                "action": "request_deletion",
                "requested_classes": [DeletionDataClass.EXPORTS],
                "acknowledge_backup_limitation": "on",
            },
        )
        self.assertEqual(response.status_code, 403)
