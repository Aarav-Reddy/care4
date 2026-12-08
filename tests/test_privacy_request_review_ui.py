"""Tenant-scoped privacy-request review transitions."""

from __future__ import annotations

from django.urls import reverse

from apps.governance.models import (
    ConsentPurpose,
    ConsentState,
    ConsentSubjectKind,
    DeletionDataClass,
    DeletionRequest,
    DeletionState,
)
from apps.governance.services import (
    deletion_request_details_payload,
    deletion_review_payload,
    transition_consent,
)
from apps.simulations.models import SessionState, SimulationSession
from tests.domain_support import Care4DomainTestCase


class PrivacyRequestReviewUiTests(Care4DomainTestCase):
    def test_candidate_participation_revocation_invalidates_unfinished_session(self) -> None:
        session, _turn = self.create_session()
        SimulationSession.objects.filter(id=session.id).update(
            state=SessionState.IN_PROGRESS,
            revision=1,
        )
        grant = session.candidate_participation_consent_grant
        assert grant is not None

        transition_consent(grant, ConsentState.REVOKED, actor=self.privacy_admin)

        session.refresh_from_db()
        self.assertEqual(session.state, SessionState.INVALIDATED)
        self.assertEqual(session.revision, 2)
        self.assertTrue(
            self.north.audit_events.filter(
                action_code="consent.revocation_consequences_applied",
                object_uuid=grant.id,
            ).exists()
        )

    def test_auditor_has_read_only_consent_detail_without_mutation_controls(self) -> None:
        recipient = self.create_recipient()
        grant = self.create_active_consent(
            subject_uuid=recipient.id,
            purpose=ConsentPurpose.PROFILE_CONTRIBUTION,
        )
        self.activate_client(self.auditor, self.north)
        detail_url = reverse(
            "governance:consent_review",
            kwargs={"grant_id": grant.id},
        )

        detail = self.client.get(detail_url)
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, "read-only view")
        self.assertNotContains(detail, "Apply reviewed transition")
        self.assertEqual(
            self.client.post(
                detail_url,
                {"target": "REVOKED", "authority_status": "ACCEPTED"},
            ).status_code,
            403,
        )
        grant.refresh_from_db()
        self.assertEqual(grant.status, "ACTIVE")

    def test_administrator_request_rejects_a_cross_tenant_subject(self) -> None:
        south_recipient = self.create_recipient(
            organization=self.south,
            code="Synthetic South Recipient",
        )
        self.activate_client(self.privacy_admin, self.north)

        response = self.client.post(
            reverse("governance:deletion_request"),
            {
                "subject_kind": ConsentSubjectKind.CARE_RECIPIENT,
                "subject_uuid": str(south_recipient.id),
                "request_reason": "Synthetic cross-tenant request must be rejected.",
                "requested_classes": [DeletionDataClass.PROFILE_CONTENT],
                "acknowledge_backup_limitation": "on",
                "typed_confirmation": "REQUEST DELETION",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Select a valid choice")
        self.assertFalse(DeletionRequest.objects.filter(organization=self.north).exists())

    def test_authority_review_is_explicit_and_rejection_is_audited(self) -> None:
        recipient = self.create_recipient()
        self.activate_client(self.privacy_admin, self.north)
        request_payload = {
            "subject_kind": ConsentSubjectKind.CARE_RECIPIENT,
            "subject_uuid": str(recipient.id),
            "request_reason": "Synthetic recipient requested deletion after identity review.",
            "requested_classes": [DeletionDataClass.PROFILE_CONTENT],
            "acknowledge_backup_limitation": "on",
            "typed_confirmation": "REQUEST DELETION",
        }
        response = self.client.post(
            reverse("governance:deletion_request"),
            request_payload,
        )
        deletion = DeletionRequest.objects.get(organization=self.north)
        self.assertRedirects(
            response,
            reverse("governance:deletion_review", kwargs={"deletion_id": deletion.id}),
        )
        self.assertTrue(
            self.north.audit_events.filter(
                action_code="privacy.deletion_requested",
                object_uuid=deletion.id,
            ).exists()
        )
        request_details = deletion_request_details_payload(deletion)
        assert request_details is not None
        self.assertEqual(
            request_details["request_reason"],
            request_payload["request_reason"],
        )
        self.assertEqual(deletion.subject_kind, ConsentSubjectKind.CARE_RECIPIENT)

        duplicate = self.client.post(reverse("governance:deletion_request"), request_payload)
        self.assertRedirects(duplicate, response.url)
        self.assertEqual(DeletionRequest.objects.filter(organization=self.north).count(), 1)

        review_url = reverse(
            "governance:deletion_review",
            kwargs={"deletion_id": deletion.id},
        )
        direct_approval = self.client.post(review_url, {"action": "approve"})
        self.assertEqual(direct_approval.status_code, 200)
        deletion.refresh_from_db()
        self.assertEqual(deletion.state, DeletionState.REQUESTED)

        self.assertRedirects(
            self.client.post(review_url, {"action": "begin_review"}),
            review_url,
        )
        deletion.refresh_from_db()
        self.assertEqual(deletion.state, DeletionState.AUTHORITY_REVIEW)
        self.assertEqual(deletion.reviewed_by, self.privacy_admin)

        review_page = self.client.get(review_url)
        self.assertContains(review_page, recipient.display_code)
        self.assertContains(review_page, "Impact preview")
        self.assertNotContains(review_page, str(recipient.id))
        self.assertRedirects(
            self.client.post(
                review_url,
                {
                    "action": "reject",
                    "reject-authority_evidence": (
                        "Synthetic request identity checked against the tenant record."
                    ),
                    "reject-review_reason": "Synthetic request does not meet deletion policy.",
                    "reject-hold_reason_code": "",
                    "reject-typed_confirmation": "REJECT DELETION",
                },
            ),
            review_url,
        )
        deletion.refresh_from_db()
        self.assertEqual(deletion.state, DeletionState.REJECTED)
        self.assertIsNotNone(deletion.review_record_id)
        review_details = deletion_review_payload(deletion)
        assert review_details is not None
        self.assertEqual(review_details["decision"], DeletionState.REJECTED)
        self.assertTrue(
            self.north.audit_events.filter(
                action_code="privacy.deletion_authority_review_started",
                object_uuid=deletion.id,
            ).exists()
        )
        self.assertTrue(
            self.north.audit_events.filter(
                action_code="privacy.deletion_rejected",
                object_uuid=deletion.id,
            ).exists()
        )

    def test_approval_and_execution_require_bound_impact_and_typed_subject(self) -> None:
        recipient = self.create_recipient(code="Synthetic deletion approval subject")
        self.activate_client(self.privacy_admin, self.north)
        create_response = self.client.post(
            reverse("governance:deletion_request"),
            {
                "subject_kind": ConsentSubjectKind.CARE_RECIPIENT,
                "subject_uuid": str(recipient.id),
                "request_reason": "Synthetic verified deletion exercise.",
                "requested_classes": [DeletionDataClass.PROFILE_CONTENT],
                "acknowledge_backup_limitation": "on",
                "typed_confirmation": "REQUEST DELETION",
            },
        )
        deletion = DeletionRequest.objects.get(organization=self.north)
        review_url = reverse(
            "governance:deletion_review",
            kwargs={"deletion_id": deletion.id},
        )
        self.assertRedirects(create_response, review_url)
        self.client.post(review_url, {"action": "begin_review"})
        approval = self.client.post(
            review_url,
            {
                "action": "approve",
                "approve-authority_evidence": "Synthetic tenant record and authority checked.",
                "approve-review_reason": "Request scope is specific and authorized.",
                "approve-hold_reason_code": "",
                "approve-typed_confirmation": "APPROVE DELETION",
            },
        )
        self.assertRedirects(approval, review_url)
        deletion.refresh_from_db()
        self.assertEqual(deletion.state, DeletionState.APPROVED)
        self.assertEqual(len(deletion.approved_impact_digest), 64)
        self.assertIsNotNone(deletion.review_record_id)

        wrong = self.client.post(
            review_url,
            {
                "action": "execute",
                "execute-impact_digest": deletion.approved_impact_digest,
                "execute-typed_confirmation": "DELETE SOMEONE ELSE",
            },
        )
        self.assertEqual(wrong.status_code, 200)
        deletion.refresh_from_db()
        self.assertEqual(deletion.state, DeletionState.APPROVED)

        completed = self.client.post(
            review_url,
            {
                "action": "execute",
                "execute-impact_digest": deletion.approved_impact_digest,
                "execute-typed_confirmation": (f"DELETE Recipient — {recipient.display_code}"),
            },
        )
        self.assertRedirects(completed, review_url)
        deletion.refresh_from_db()
        self.assertEqual(deletion.state, DeletionState.COMPLETED)
