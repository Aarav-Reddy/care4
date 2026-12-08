"""Recipient-specific plan, system draft, reconciliation, and package lifecycle tests."""

from __future__ import annotations

from django.core.exceptions import ValidationError
from django.urls import reverse

from apps.governance.crypto import VaultIntegrityError, put_encrypted_json
from apps.governance.models import ConsentPurpose, VaultRecord
from apps.simulations.models import (
    AssessmentPlanSnapshot,
    AssessmentReconciliation,
    AssessmentState,
    CriterionFinding,
    SignedPackageState,
    SystemDraftDisposition,
)
from apps.simulations.services import (
    AssessmentReviewError,
    add_finding,
    assessment_plan_payload,
    create_signed_package,
    dispose_system_draft_observation,
    ensure_assessment_for_completed_session,
    ensure_assessment_plan_for_scenario_set,
    ensure_system_draft_observations,
    export_signed_package_for_actor,
    finalize_assessment,
    package_is_current_for_export,
    resolve_assessment_reconciliation,
    respond_to_appeal,
    simulation_turn_response,
    submit_appeal,
    submit_second_review,
    system_draft_observation_payload,
    verify_signed_package,
)
from care4.json_tools import canonical_json_bytes
from tests.domain_support import Care4DomainTestCase


class AssessmentPlanAndDraftTests(Care4DomainTestCase):
    def test_plan_snapshot_is_deterministic_bounded_and_idempotent(self) -> None:
        scenario_set, _instance = self.create_scenario_set()
        plan = scenario_set.assessment_plan_snapshot
        payload = assessment_plan_payload(plan)
        baseline_records = VaultRecord.objects.filter(
            organization=self.north,
            record_type="assessment_plan_snapshot",
        ).count()

        replay = ensure_assessment_plan_for_scenario_set(
            scenario_set,
            actor=self.owner,
        )

        self.assertEqual(replay.id, plan.id)
        self.assertEqual(
            VaultRecord.objects.filter(
                organization=self.north,
                record_type="assessment_plan_snapshot",
            ).count(),
            baseline_records,
        )
        self.assertEqual(
            [item["criterion_code"] for item in payload["selected_criteria"]],
            ["RESPECTS_AUTONOMY"],
        )
        self.assertEqual(payload["plan_version"], plan.plan_version)
        self.assertNotIn(b"Synthetic ordinary routine support", canonical_json_bytes(payload))
        self.assertEqual(plan.plan_digest, replay.plan_digest)
        self.activate_client(self.reviewer, self.north)
        response = self.client.get(
            reverse(
                "simulations:scenario_set_detail",
                kwargs={"scenario_set_id": scenario_set.id},
            )
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Recipient-specific assessment plan")
        self.assertContains(response, "Respects autonomy")
        self.assertContains(response, "Excluded criteria")
        self.activate_client(self.auditor, self.north)
        auditor_response = self.client.get(
            reverse(
                "simulations:scenario_set_detail",
                kwargs={"scenario_set_id": scenario_set.id},
            )
        )
        self.assertEqual(auditor_response.status_code, 200)
        self.assertNotContains(auditor_response, "Publish scenarios and assessment plan")
        self.assertEqual(
            self.client.post(
                reverse(
                    "simulations:scenario_set_detail",
                    kwargs={"scenario_set_id": scenario_set.id},
                )
            ).status_code,
            403,
        )
        AssessmentPlanSnapshot.objects.filter(id=plan.id).update(plan_version="9.9")
        plan.refresh_from_db()
        with self.assertRaisesRegex(VaultIntegrityError, "metadata does not match"):
            assessment_plan_payload(plan)

    def test_system_draft_uses_only_structured_transition_and_human_disposition(self) -> None:
        session, turn = self.create_session(completed=True)
        assert turn is not None
        rationale_text = "A private synthetic rationale that the deterministic rule must ignore."
        rationale_record = put_encrypted_json(
            organization=self.north,
            object_uuid=turn.id,
            record_type="candidate_rationale",
            schema_version="1.0",
            value={"schema_version": "1.0", "text": rationale_text},
        )
        type(turn).objects.filter(id=turn.id).update(rationale_record=rationale_record)
        type(session).objects.filter(id=session.id).update(accommodation_requested=True)

        assessment = ensure_assessment_for_completed_session(session)
        draft = assessment.system_draft_observations.get()
        payload = system_draft_observation_payload(draft)
        replay_drafts = ensure_system_draft_observations(assessment)
        self.assertEqual([item.id for item in replay_drafts], [draft.id])
        self.assertEqual(assessment.system_draft_observations.count(), 1)
        serialized = canonical_json_bytes(payload)
        self.assertNotIn(rationale_text.encode(), serialized)
        self.assertNotIn(b"accommodation_requested", serialized.lower())
        self.assertEqual(payload["structured_evidence"]["action_codes"], ["ACKNOWLEDGE_CONCERN"])
        self.assertNotIn("finding", payload)

        draft = dispose_system_draft_observation(
            draft,
            reviewer=self.reviewer,
            disposition=SystemDraftDisposition.ACCEPTED,
            finding=CriterionFinding.DEMONSTRATED,
            explanation="Human reviewer confirmed the structured evidence for this criterion.",
            uncertainty="One representative scenario is limited evidence.",
        )
        self.assertEqual(draft.disposition, SystemDraftDisposition.ACCEPTED)
        assert draft.resulting_finding is not None
        self.assertEqual(draft.resulting_finding.origin, "SYSTEM_DRAFT_ACCEPTED")
        finding_count = assessment.findings.count()
        replay = dispose_system_draft_observation(
            draft,
            reviewer=self.reviewer,
            disposition=SystemDraftDisposition.ACCEPTED,
            finding=CriterionFinding.DEMONSTRATED,
            explanation="Human reviewer confirmed the structured evidence for this criterion.",
            uncertainty="One representative scenario is limited evidence.",
        )
        self.assertEqual(replay.id, draft.id)
        self.assertEqual(assessment.findings.count(), finding_count)

        with self.assertRaisesRegex(ValidationError, "outside"):
            add_finding(
                assessment,
                reviewer=self.reviewer,
                criterion_code="ADAPTS_COMMUNICATION",
                finding=CriterionFinding.NOT_OBSERVABLE,
                turn=turn,
                observed_action="Structured action only.",
                evidence_excerpt="No mapped evidence.",
                explanation="Human review.",
                uncertainty="Not observed.",
            )

        turn.refresh_from_db()
        response_payload = simulation_turn_response(turn)
        assert response_payload is not None
        response_payload["critical_review"] = not response_payload["critical_review"]
        assert turn.response_record is not None
        put_encrypted_json(
            organization=self.north,
            object_uuid=turn.id,
            record_type="simulation_turn_response",
            schema_version="1.0",
            value=response_payload,
            expected_revision=turn.response_record.revision,
        )
        draft.refresh_from_db()
        with self.assertRaisesRegex(VaultIntegrityError, "source evidence does not match"):
            system_draft_observation_payload(draft)

    def test_review_ui_uses_scoped_turn_choices_and_transparent_draft(self) -> None:
        session, _turn = self.create_session(completed=True)
        assessment = ensure_assessment_for_completed_session(session)
        draft = assessment.system_draft_observations.get()
        self.activate_client(self.reviewer, self.north)

        response = self.client.get(
            reverse(
                "simulations:assessment_review",
                kwargs={"assessment_id": assessment.id},
            )
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "System-drafted observations")
        self.assertContains(response, "Turn 1 · scenario 1")
        self.assertNotContains(response, 'name="finding-turn_id"')
        self.assertContains(
            response,
            reverse(
                "simulations:system_draft_disposition",
                kwargs={"draft_id": draft.id},
            ),
        )

        self.activate_client(self.south_owner, self.south)
        denied = self.client.get(
            reverse(
                "simulations:system_draft_disposition",
                kwargs={"draft_id": draft.id},
            )
        )
        self.assertEqual(denied.status_code, 404)


class ReconciliationAndPackageLifecycleTests(Care4DomainTestCase):
    def test_disagreement_blocks_signing_and_new_result_supersedes_old_package(self) -> None:
        session, _turn = self.create_session(completed=True, critical=True)
        assessment = ensure_assessment_for_completed_session(session)
        draft = assessment.system_draft_observations.get()
        dispose_system_draft_observation(
            draft,
            reviewer=self.reviewer,
            disposition=SystemDraftDisposition.AMENDED,
            finding=CriterionFinding.REVIEW_REQUIRED,
            explanation="Human reviewer amended the draft into a critical review finding.",
            uncertainty="The scenario cannot establish real-world intent or suitability.",
        )
        assessment = finalize_assessment(
            assessment,
            reviewer=self.reviewer,
            outcome="TRAINING_DISCUSSION",
            acknowledge_limitations=True,
        )
        self.assertEqual(assessment.state, AssessmentState.REVIEW_PENDING)

        assessment = submit_second_review(
            assessment,
            reviewer=self.second_reviewer,
            decision="DISAGREED",
            acknowledge_limitations=True,
        )
        self.assertEqual(assessment.state, AssessmentState.REVIEW_PENDING)
        reconciliation = AssessmentReconciliation.objects.get(assessment=assessment)
        self.assertEqual(reconciliation.state, "OPEN")
        with self.assertRaisesRegex(AssessmentReviewError, "human-finalized"):
            create_signed_package(assessment, actor=self.reviewer)
        with self.assertRaisesRegex(AssessmentReviewError, "already recorded"):
            submit_second_review(
                assessment,
                reviewer=self.owner,
                decision="DISAGREED",
                acknowledge_limitations=True,
            )

        assessment = resolve_assessment_reconciliation(
            assessment,
            reviewer=self.owner,
            outcome="TRAINING_DISCUSSION",
            explanation="Human reconciliation reviewed both judgments and retained uncertainty.",
            uncertainty="Representative evidence remains incomplete.",
            acknowledge_limitations=True,
        )
        self.assertEqual(assessment.result_version, 1)
        first = create_signed_package(assessment, actor=self.reviewer)
        self.assertEqual(create_signed_package(assessment, actor=self.reviewer).id, first.id)
        self.assertTrue(package_is_current_for_export(first))
        first_payload = verify_signed_package(first)
        self.assertEqual(first_payload["package_schema_version"], "2.0")
        self.assertEqual(first_payload["assessment_result_version"], 1)
        self.assertEqual(
            first_payload["assessment_plan"]["plan_id"],
            str(assessment.assessment_plan_id),
        )

        appeal = submit_appeal(
            assessment,
            candidate=self.candidate,
            request_text="Synthetic request for another accountable human review.",
        )
        self.create_active_consent(
            subject_uuid=self.candidate.id,
            purpose=ConsentPurpose.EXPORT,
        )
        with self.assertRaisesRegex(AssessmentReviewError, "current finalized"):
            export_signed_package_for_actor(
                first,
                actor=self.owner,
                export_format="plaintext",
            )
        with self.assertRaisesRegex(AssessmentReviewError, "human-finalized"):
            create_signed_package(assessment, actor=self.reviewer)
        respond_to_appeal(
            appeal,
            reviewer=self.reviewer,
            response_text="Human reviewer sustained the result while documenting the appeal.",
            amended=False,
        )
        assessment.refresh_from_db()
        first.refresh_from_db()
        self.assertEqual(assessment.result_version, 2)
        self.assertEqual(first.state, SignedPackageState.SUPERSEDED)
        second = create_signed_package(assessment, actor=self.reviewer)
        self.assertEqual(second.supersedes_id, first.id)
        self.assertEqual(second.assessment_result_version, 2)
        self.assertTrue(package_is_current_for_export(second))
        second_payload = verify_signed_package(second)
        self.assertEqual(second_payload["supersedes_package_id"], str(first.id))
        self.assertEqual(second_payload["assessment_result_version"], 2)
