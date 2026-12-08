"""Authorized, consent-bound, redacted recipient/family result regressions."""

from __future__ import annotations

import base64
import json
from datetime import timedelta
from uuid import uuid4

from django.core.exceptions import PermissionDenied, ValidationError
from django.urls import reverse
from django.utils import timezone

from apps.care_profiles.models import FamilyRecipientAccess, RecipientSelfAccess
from apps.governance.audit import verify_chain
from apps.governance.crypto import decrypt_linked_json, put_encrypted_json
from apps.governance.exporting import generate_privacy_export, read_privacy_export
from apps.governance.models import (
    AuditEvent,
    ConsentGrant,
    ConsentPurpose,
    ConsentState,
    ConsentSubjectKind,
    VaultRecord,
)
from apps.governance.services import create_export_request, transition_consent
from apps.organizations.models import Role
from apps.simulations.models import (
    CriterionFinding,
    RecipientResultShare,
    RecipientResultShareState,
    SimulationTurn,
)
from apps.simulations.services import (
    RecipientResultShareUnavailableError,
    add_finding,
    create_signed_package,
    finalize_assessment,
    publish_recipient_result_share,
    read_recipient_result_share,
    redacted_result_summary_payload,
    submit_appeal,
)
from apps.workforce.models import CareWorker
from care4.json_tools import canonical_json_bytes
from tests.domain_support import Care4DomainTestCase


class RecipientResultSharingTests(Care4DomainTestCase):
    private_marker = "PRIVATE-CANDIDATE-NARRATIVE-MUST-NOT-BE-SHARED"

    def setUp(self) -> None:
        super().setUp()
        assessment, turn = self.create_draft_assessment()
        rationale = put_encrypted_json(
            organization=self.north,
            object_uuid=turn.id,
            record_type="candidate_rationale",
            schema_version="1.0",
            value={"schema_version": "1.0", "text": self.private_marker},
        )
        SimulationTurn.objects.filter(id=turn.id).update(rationale_record=rationale)
        type(assessment.session).objects.filter(id=assessment.session_id).update(
            accommodation_requested=True
        )
        add_finding(
            assessment,
            reviewer=self.reviewer,
            criterion_code="RESPECTS_AUTONOMY",
            finding=CriterionFinding.DEMONSTRATED,
            turn=turn,
            observed_action=f"Reviewer-only action note {self.private_marker}",
            evidence_excerpt=f"Reviewer-only excerpt {self.private_marker}",
            explanation=f"Reviewer-only explanation {self.private_marker}",
            uncertainty=f"Reviewer-only uncertainty {self.private_marker}",
        )
        self.assessment = finalize_assessment(
            assessment,
            reviewer=self.reviewer,
            outcome="TRAINING_DISCUSSION",
            acknowledge_limitations=True,
        )
        self.package = create_signed_package(self.assessment, actor=self.reviewer)
        self.recipient = self.assessment.session.recipient
        self.worker = CareWorker.objects.create(
            organization=self.north,
            user=self.candidate,
            display_code="Fictional Worker W-204",
        )
        self.family = self.make_user(
            "synthetic-family-result-viewer",
            self.north,
            Role.FAMILY_CONTRIBUTOR,
        )
        self.family_membership = self.family.memberships.get(
            organization=self.north,
            role=Role.FAMILY_CONTRIBUTOR,
        )
        FamilyRecipientAccess.objects.create(
            organization=self.north,
            membership=self.family_membership,
            recipient=self.recipient,
        )

    def grant_result_sharing(self) -> tuple[ConsentGrant, ConsentGrant]:
        recipient_grant = self.create_active_consent(
            subject_uuid=self.recipient.id,
            purpose=ConsentPurpose.RECIPIENT_RESULT_SHARING,
        )
        candidate_grant = self.create_active_consent(
            subject_uuid=self.candidate.id,
            purpose=ConsentPurpose.RECIPIENT_RESULT_SHARING,
        )
        return recipient_grant, candidate_grant

    def test_publication_is_idempotent_encrypted_and_strictly_redacted(self) -> None:
        recipient_grant, candidate_grant = self.grant_result_sharing()

        share = publish_recipient_result_share(self.package, actor=self.reviewer)
        replay = publish_recipient_result_share(self.package, actor=self.reviewer)

        self.assertEqual(replay.id, share.id)
        self.assertEqual(RecipientResultShare.objects.count(), 1)
        self.assertEqual(
            VaultRecord.objects.filter(record_type="redacted_result_summary").count(),
            1,
        )
        self.assertEqual(share.recipient_consent_grant, recipient_grant)
        self.assertEqual(share.candidate_consent_grant, candidate_grant)
        summary_record = share.summary_record
        assert summary_record is not None
        self.assertNotIn(self.private_marker.encode(), bytes(summary_record.ciphertext))
        document = decrypt_linked_json(
            summary_record,
            organization_id=self.north.id,
            object_uuid=share.id,
            record_type="redacted_result_summary",
            schema_version="1.0",
            schema_name="redacted_result_summary",
        )
        summary = redacted_result_summary_payload(share)
        serialized_document = canonical_json_bytes(document)
        serialized_summary = canonical_json_bytes(summary)
        self.assertNotIn(self.private_marker.encode(), serialized_document)
        self.assertNotIn(str(self.package.id).encode(), serialized_summary)
        self.assertNotIn(self.package.content_digest.encode(), serialized_summary)
        self.assertEqual(summary["candidate_display_code"], "Fictional Worker W-204")
        self.assertEqual(summary["observations"][0]["status"], "DEMONSTRATED")
        self.assertEqual(
            summary["observations"][0]["observed_action_summary"],
            "Acknowledge concern",
        )
        self.assertEqual(summary["practice_areas"], [])
        self.assertTrue(summary["fictional_data_only"])
        self.assertEqual(
            summary["availability_statement"],
            "Available to authorized recipient/family viewers in Care4.",
        )
        self.assertTrue(
            AuditEvent.objects.filter(
                organization=self.north,
                action_code="result.share_published",
                actor_uuid=self.reviewer.id,
                object_uuid=share.id,
                result_code="SUCCESS",
            ).exists()
        )
        self.assertTrue(verify_chain(self.north)["valid"])

    def test_publication_requires_both_exact_subject_consents_and_publisher_role(self) -> None:
        other_recipient = self.create_recipient(code="Synthetic unrelated result subject")
        self.create_active_consent(
            subject_uuid=other_recipient.id,
            purpose=ConsentPurpose.RECIPIENT_RESULT_SHARING,
        )
        self.create_active_consent(
            subject_uuid=self.candidate.id,
            purpose=ConsentPurpose.RECIPIENT_RESULT_SHARING,
        )
        with self.assertRaisesRegex(
            RecipientResultShareUnavailableError,
            "purpose-specific permission",
        ):
            publish_recipient_result_share(self.package, actor=self.reviewer)
        self.assertEqual(RecipientResultShare.objects.count(), 0)
        self.create_active_consent(
            subject_uuid=self.recipient.id,
            purpose=ConsentPurpose.RECIPIENT_RESULT_SHARING,
        )
        with self.assertRaises(PermissionDenied):
            publish_recipient_result_share(self.package, actor=self.candidate)
        self.assertEqual(RecipientResultShare.objects.count(), 0)
        share = publish_recipient_result_share(self.package, actor=self.reviewer)
        self.assertEqual(share.state, RecipientResultShareState.CURRENT)

    def test_family_view_is_exact_recipient_scoped_audited_and_role_limited(self) -> None:
        self.grant_result_sharing()
        share = publish_recipient_result_share(self.package, actor=self.reviewer)
        other_family = self.make_user(
            "synthetic-unmapped-family-result-viewer",
            self.north,
            Role.FAMILY_CONTRIBUTOR,
        )

        self.activate_client(self.family, self.north)
        listing = self.client.get(reverse("simulations:recipient_results"))
        self.assertEqual(listing.status_code, 200)
        self.assertContains(listing, self.recipient.display_code)
        detail = self.client.get(
            reverse(
                "simulations:recipient_result_detail",
                kwargs={"share_id": share.id},
            )
        )
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, "Available to authorized recipient/family viewers")
        self.assertContains(detail, "Fictional Worker W-204")
        self.assertContains(detail, "Acknowledge concern")
        self.assertNotContains(detail, self.private_marker)
        self.assertNotContains(detail, str(self.package.id))
        self.assertNotContains(detail, self.package.content_digest)
        self.assertTrue(
            AuditEvent.objects.filter(
                organization=self.north,
                action_code="result.share_viewed",
                actor_uuid=self.family.id,
                object_uuid=share.id,
            ).exists()
        )

        self.activate_client(other_family, self.north)
        empty = self.client.get(reverse("simulations:recipient_results"))
        self.assertEqual(empty.status_code, 200)
        self.assertNotContains(empty, self.recipient.display_code)
        denied = self.client.get(
            reverse(
                "simulations:recipient_result_detail",
                kwargs={"share_id": share.id},
            )
        )
        self.assertEqual(denied.status_code, 404)

        for actor in (self.owner, self.candidate):
            with self.subTest(actor=actor.username):
                self.activate_client(actor, self.north)
                self.assertEqual(
                    self.client.get(reverse("simulations:recipient_results")).status_code,
                    403,
                )

    def test_cross_tenant_and_cross_recipient_links_fail_closed(self) -> None:
        self.grant_result_sharing()
        share = publish_recipient_result_share(self.package, actor=self.reviewer)
        south_family = self.make_user(
            "synthetic-family-result-south",
            self.south,
            Role.FAMILY_CONTRIBUTOR,
        )
        self.activate_client(south_family, self.south)
        response = self.client.get(
            reverse(
                "simulations:recipient_result_detail",
                kwargs={"share_id": share.id},
            )
        )
        self.assertEqual(response.status_code, 404)

        share.recipient = self.create_recipient(
            organization=self.south,
            code="Synthetic cross-tenant result recipient",
        )
        with self.assertRaises(ValidationError):
            share.full_clean()

    def test_recipient_self_view_requires_the_exact_active_mapping(self) -> None:
        self.grant_result_sharing()
        share = publish_recipient_result_share(self.package, actor=self.reviewer)
        recipient_actor = self.make_user(
            "synthetic-recipient-result-viewer",
            self.north,
            Role.RECIPIENT,
        )
        membership = recipient_actor.memberships.get(
            organization=self.north,
            role=Role.RECIPIENT,
        )
        access = RecipientSelfAccess.objects.create(
            organization=self.north,
            membership=membership,
            recipient=self.recipient,
        )
        detail_url = reverse(
            "simulations:recipient_result_detail",
            kwargs={"share_id": share.id},
        )

        self.activate_client(recipient_actor, self.north)
        self.assertEqual(self.client.get(reverse("simulations:recipient_results")).status_code, 200)
        detail = self.client.get(detail_url)
        self.assertEqual(detail.status_code, 200)
        self.assertNotContains(detail, "Publisher preview")

        access.is_active = False
        access.save(update_fields=("is_active", "updated_at"))
        listing = self.client.get(reverse("simulations:recipient_results"))
        self.assertEqual(listing.status_code, 200)
        self.assertNotContains(listing, self.recipient.display_code)
        self.assertEqual(self.client.get(detail_url).status_code, 404)

    def test_exact_consent_revocation_immediately_expires_access(self) -> None:
        _recipient_grant, candidate_grant = self.grant_result_sharing()
        share = publish_recipient_result_share(self.package, actor=self.reviewer)

        transition_consent(
            candidate_grant,
            ConsentState.REVOKED,
            actor=self.privacy_admin,
        )

        share.refresh_from_db()
        self.assertEqual(share.state, RecipientResultShareState.STALE)
        self.assertEqual(share.stale_reason_code, "CONSENT_REVOKED")
        with self.assertRaises(RecipientResultShareUnavailableError):
            read_recipient_result_share(share, actor=self.family)
        self.activate_client(self.family, self.north)
        response = self.client.get(reverse("simulations:recipient_results"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, self.recipient.display_code)
        self.assertTrue(
            AuditEvent.objects.filter(
                action_code="result.share_staled",
                actor_uuid=self.privacy_admin.id,
                object_uuid=share.id,
            ).exists()
        )

    def test_expired_grant_and_changed_notice_stale_on_read(self) -> None:
        recipient_grant, _candidate_grant = self.grant_result_sharing()
        share = publish_recipient_result_share(self.package, actor=self.reviewer)
        type(recipient_grant).objects.filter(id=recipient_grant.id).update(
            expires_at=timezone.now() - timedelta(seconds=1)
        )
        with self.assertRaises(RecipientResultShareUnavailableError):
            read_recipient_result_share(share, actor=self.family)
        share.refresh_from_db()
        self.assertEqual(share.state, RecipientResultShareState.STALE)
        self.assertEqual(share.stale_reason_code, "CONSENT_OR_NOTICE_UNAVAILABLE")

        # A fresh result basis demonstrates that a superseded notice also fails closed.
        type(recipient_grant).objects.filter(id=recipient_grant.id).update(
            expires_at=timezone.now() + timedelta(days=1)
        )
        fresh_recipient_grant = self.create_active_consent(
            subject_uuid=self.recipient.id,
            purpose=ConsentPurpose.RECIPIENT_RESULT_SHARING,
        )
        fresh_candidate_grant = self.create_active_consent(
            subject_uuid=self.candidate.id,
            purpose=ConsentPurpose.RECIPIENT_RESULT_SHARING,
        )
        fresh = publish_recipient_result_share(self.package, actor=self.reviewer)
        self.assertEqual(fresh.recipient_consent_grant, fresh_recipient_grant)
        self.assertEqual(fresh.candidate_consent_grant, fresh_candidate_grant)
        acceptance = self.assessment.session.notice_acceptance
        assert acceptance is not None
        type(acceptance).objects.filter(id=acceptance.id).update(
            notice_version="candidate-notice-superseded"
        )
        with self.assertRaises(RecipientResultShareUnavailableError):
            read_recipient_result_share(fresh, actor=self.family)
        fresh.refresh_from_db()
        self.assertEqual(fresh.state, RecipientResultShareState.STALE)
        self.assertEqual(fresh.stale_reason_code, "CONSENT_OR_NOTICE_UNAVAILABLE")

    def test_pending_appeal_blocks_publication_and_stales_existing_share(self) -> None:
        self.grant_result_sharing()
        share = publish_recipient_result_share(self.package, actor=self.reviewer)

        submit_appeal(
            self.assessment,
            candidate=self.candidate,
            request_text="Synthetic request for another accountable human review.",
        )

        share.refresh_from_db()
        self.assertEqual(share.state, RecipientResultShareState.STALE)
        self.assertEqual(share.stale_reason_code, "APPEAL_PENDING")
        with self.assertRaisesRegex(
            RecipientResultShareUnavailableError,
            "current human-finalized",
        ):
            publish_recipient_result_share(self.package, actor=self.reviewer)

    def test_publish_view_uses_service_and_never_claims_external_delivery(self) -> None:
        self.grant_result_sharing()
        self.activate_client(self.reviewer, self.north)
        response = self.client.post(
            reverse(
                "simulations:publish_recipient_result",
                kwargs={"package_id": self.package.id},
            ),
            {"request_token": str(uuid4())},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            "available to authorized recipient/family viewers in Care4",
        )
        self.assertContains(response, "Publisher preview")
        self.assertNotContains(response, "emailed")
        self.assertNotContains(response, "sent to the family")
        self.assertEqual(RecipientResultShare.objects.count(), 1)
        share = RecipientResultShare.objects.get()
        self.assertTrue(
            AuditEvent.objects.filter(
                organization=self.north,
                action_code="result.share_previewed",
                actor_uuid=self.reviewer.id,
                object_uuid=share.id,
            ).exists()
        )

    def test_publisher_preview_does_not_grant_candidate_or_unmapped_family_access(self) -> None:
        self.grant_result_sharing()
        share = publish_recipient_result_share(self.package, actor=self.reviewer)
        detail_url = reverse(
            "simulations:recipient_result_detail",
            kwargs={"share_id": share.id},
        )

        self.activate_client(self.owner, self.north)
        preview = self.client.get(detail_url)
        self.assertEqual(preview.status_code, 200)
        self.assertContains(preview, "Publisher preview")
        self.assertNotContains(preview, self.private_marker)

        self.activate_client(self.candidate, self.north)
        self.assertEqual(self.client.get(detail_url).status_code, 404)

        unmapped = self.make_user(
            "synthetic-second-unmapped-family-result-viewer",
            self.north,
            Role.FAMILY_CONTRIBUTOR,
        )
        self.activate_client(unmapped, self.north)
        self.assertEqual(self.client.get(detail_url).status_code, 404)

    def test_each_co_subject_export_gets_only_the_authorized_redacted_projection(self) -> None:
        self.grant_result_sharing()
        share = publish_recipient_result_share(self.package, actor=self.reviewer)
        for subject_kind, subject_uuid in (
            (ConsentSubjectKind.CARE_RECIPIENT, self.recipient.id),
            (ConsentSubjectKind.CARE_WORKER_CANDIDATE, self.candidate.id),
        ):
            with self.subTest(subject_kind=subject_kind):
                self.create_active_consent(
                    subject_uuid=subject_uuid,
                    purpose=ConsentPurpose.EXPORT,
                )
                export = create_export_request(
                    self.north,
                    subject_kind=subject_kind,
                    subject_uuid=subject_uuid,
                    actor=self.privacy_admin,
                    encrypted=True,
                )
                generate_privacy_export(export, actor=self.privacy_admin)
                payload = json.loads(read_privacy_export(export, actor=self.privacy_admin))
                result_records = [
                    record
                    for record in payload["records"]
                    if record["record_type"] == "AUTHORIZED_REDACTED_RESULT"
                ]
                self.assertEqual(len(result_records), 1)
                self.assertEqual(result_records[0]["record_id"], str(share.id))
                exported_result = json.loads(
                    base64.urlsafe_b64decode(result_records[0]["canonical_json_base64url"])
                )
                serialized = json.dumps(exported_result, sort_keys=True)
                self.assertEqual(exported_result["share_id"], str(share.id))
                self.assertNotIn(self.private_marker, serialized)
                self.assertNotIn(str(self.package.id), serialized)
                self.assertNotIn(str(self.recipient.id), serialized)
                self.assertNotIn(str(self.candidate.id), serialized)
