"""Exact, non-substitutable consent bindings for downstream sensitive use."""

from __future__ import annotations

import uuid
from datetime import date, timedelta

from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from apps.care_profiles.models import (
    ProfileState,
    RoutineContext,
    RoutineInteraction,
    SourceLabel,
)
from apps.care_profiles.services import (
    annotate_interaction,
    read_interaction_annotation,
)
from apps.governance.models import ConsentPurpose, ConsentState, ConsentSubjectKind
from apps.organizations.models import Role
from apps.simulations.models import ScenarioSetState, SimulationSession
from apps.simulations.services import (
    ScenarioError,
    add_finding,
    compile_scenario_set,
    finalize_assessment,
    publish_scenario_set,
)
from apps.workforce.models import (
    CareWorker,
    ObservationWindow,
    OutcomeCategory,
    TrainingPlan,
    TrainingState,
)
from apps.workforce.services import (
    add_outcome,
    create_assignment_review,
    descriptive_outcome_metrics,
    record_assignment_decision,
    suggest_training_plan,
    transition_training,
)
from tests.domain_support import Care4DomainTestCase


def _annotation() -> dict[str, object]:
    return {
        "routine": "Synthetic routine.",
        "routine_source_label": SourceLabel.OBSERVED,
        "preceding_event": "A synthetic activity ended.",
        "preceding_event_source_label": SourceLabel.OBSERVED,
        "request_made": "Would you like to continue?",
        "request_made_source_label": SourceLabel.OBSERVED,
        "observed_initial_response": "A short pause was observed.",
        "initial_response_source_label": SourceLabel.OBSERVED,
        "communication_characteristic": "RESPONSE_LATENCY",
        "communication_observation": "A short response delay was observed.",
        "communication_source_label": SourceLabel.OBSERVED,
        "helpful_response_tried": "Quiet response time was allowed.",
        "helpful_response_source_label": SourceLabel.OBSERVED,
        "observed_outcome": "A structured choice was selected.",
        "observed_outcome_source_label": SourceLabel.OBSERVED,
        "reported_unhelpful_response": "Rapid repetition was reported as unhelpful.",
        "reported_unhelpful_source_label": SourceLabel.CARE_WORKER_REPORTED,
        "effectiveness_context": "INSTRUCTION_STYLE",
        "effectiveness_approach": "One question and response time.",
        "appeared_more_effective": True,
        "effectiveness_source_label": SourceLabel.OBSERVED,
    }


class RoutineRetentionConsentBindingTests(Care4DomainTestCase):
    def interaction(self) -> RoutineInteraction:
        recipient = self.create_recipient()
        return RoutineInteraction.objects.create(
            organization=self.north,
            recipient=recipient,
            context=RoutineContext.MORNING_GREETING,
            created_by=self.owner,
        )

    def test_first_annotation_requires_and_binds_exact_routine_retention_grant(self) -> None:
        interaction = self.interaction()
        with self.assertRaisesRegex(ValidationError, "Select an effective"):
            annotate_interaction(
                interaction,
                actor=self.owner,
                annotation=_annotation(),
            )
        for invalid in (
            self.create_active_consent(
                subject_uuid=interaction.recipient_id,
                purpose=ConsentPurpose.ROUTINE_RECORDING,
            ),
            self.create_active_consent(
                subject_uuid=uuid.uuid4(),
                purpose=ConsentPurpose.ROUTINE_RETENTION,
            ),
            self.create_active_consent(
                organization=self.south,
                subject_uuid=interaction.recipient_id,
                purpose=ConsentPurpose.ROUTINE_RETENTION,
                actor=self.south_owner,
            ),
        ):
            with self.subTest(grant=invalid.id):
                with self.assertRaisesRegex(ValidationError, "not currently effective"):
                    annotate_interaction(
                        interaction,
                        actor=self.owner,
                        annotation=_annotation(),
                        retention_consent_grant=invalid,
                    )
        exact = self.create_active_consent(
            subject_uuid=interaction.recipient_id,
            purpose=ConsentPurpose.ROUTINE_RETENTION,
        )
        annotated = annotate_interaction(
            interaction,
            actor=self.owner,
            annotation=_annotation(),
            retention_consent_grant=exact,
        )
        self.assertEqual(annotated.retention_consent_grant_id, exact.id)
        self.assertEqual(
            read_interaction_annotation(annotated, actor=self.owner)["routine"]["text"],
            "Synthetic routine.",
        )

    def test_bound_annotation_never_substitutes_and_revocation_blocks_read_and_write(self) -> None:
        interaction = self.interaction()
        exact = self.create_active_consent(
            subject_uuid=interaction.recipient_id,
            purpose=ConsentPurpose.ROUTINE_RETENTION,
        )
        interaction = annotate_interaction(
            interaction,
            actor=self.owner,
            annotation=_annotation(),
            retention_consent_grant=exact,
        )
        replacement = self.create_active_consent(
            subject_uuid=interaction.recipient_id,
            purpose=ConsentPurpose.ROUTINE_RETENTION,
        )
        with self.assertRaisesRegex(ValidationError, "different"):
            annotate_interaction(
                interaction,
                actor=self.owner,
                annotation=_annotation(),
                retention_consent_grant=replacement,
            )
        exact.status = ConsentState.REVOKED
        exact.revoked_at = timezone.now()
        exact.save(update_fields=("status", "revoked_at"))
        with self.assertRaisesRegex(ValidationError, "not currently effective"):
            read_interaction_annotation(interaction, actor=self.owner)
        with self.assertRaisesRegex(ValidationError, "not currently effective"):
            annotate_interaction(
                interaction,
                actor=self.owner,
                annotation=_annotation(),
            )
        RoutineInteraction.objects.filter(id=interaction.id).update(retention_consent_grant=None)
        interaction.refresh_from_db()
        with self.assertRaisesRegex(ValidationError, "no bound"):
            read_interaction_annotation(interaction, actor=self.owner)


class ScenarioUseConsentBindingTests(Care4DomainTestCase):
    def test_generation_and_publication_use_only_the_selected_exact_grant(self) -> None:
        recipient = self.create_recipient()
        profile = self.create_profile(recipient, state=ProfileState.PUBLISHED)
        wrong = self.create_active_consent(
            subject_uuid=recipient.id,
            purpose=ConsentPurpose.SIMULATION,
        )
        with self.assertRaisesRegex(ScenarioError, "selected scenario-use"):
            compile_scenario_set(
                profile,
                categories=[],
                seed="4242",
                mode="DEMO",
                actor=self.owner,
                consent_grant=wrong,
                count=6,
            )
        exact = self.create_active_consent(
            subject_uuid=recipient.id,
            purpose=ConsentPurpose.SCENARIO_USE,
        )
        scenario_set = compile_scenario_set(
            profile,
            categories=[],
            seed="4242",
            mode="DEMO",
            actor=self.owner,
            consent_grant=exact,
            count=6,
        )
        self.assertEqual(scenario_set.consent_grant_id, exact.id)
        exact.status = ConsentState.REVOKED
        exact.revoked_at = timezone.now()
        exact.save(update_fields=("status", "revoked_at"))
        self.create_active_consent(
            subject_uuid=recipient.id,
            purpose=ConsentPurpose.SCENARIO_USE,
        )
        with self.assertRaisesRegex(ScenarioError, "exact scenario-use"):
            publish_scenario_set(scenario_set, reviewer=self.reviewer)
        self.assertEqual(
            scenario_set.__class__.objects.get(id=scenario_set.id).state,
            ScenarioSetState.GENERATED,
        )
        scenario_set.__class__.objects.filter(id=scenario_set.id).update(consent_grant=None)
        scenario_set.refresh_from_db()
        with self.assertRaisesRegex(ScenarioError, "no bound"):
            publish_scenario_set(scenario_set, reviewer=self.reviewer)

    def test_new_assignment_revalidates_scenario_sets_original_grant(self) -> None:
        coordinator = self.make_user(
            "synthetic-scenario-consent-coordinator",
            self.north,
            Role.CARE_COORDINATOR,
        )
        scenario_set, _ = self.create_scenario_set()
        original = scenario_set.consent_grant
        assert original is not None
        original.status = ConsentState.REVOKED
        original.revoked_at = timezone.now()
        original.save(update_fields=("status", "revoked_at"))
        self.create_active_consent(
            subject_uuid=scenario_set.profile_version.recipient_id,
            purpose=ConsentPurpose.SCENARIO_USE,
        )
        simulation_grant = self.create_active_consent(
            subject_uuid=scenario_set.profile_version.recipient_id,
            purpose=ConsentPurpose.SIMULATION,
        )
        retention_grant = self.create_active_consent(
            subject_uuid=self.candidate.id,
            purpose=ConsentPurpose.ASSESSMENT_RETENTION,
        )
        participation_grant = self.create_active_consent(
            subject_uuid=self.candidate.id,
            purpose=ConsentPurpose.CANDIDATE_PARTICIPATION,
        )
        self.activate_client(coordinator, self.north)
        response = self.client.post(
            reverse("simulations:assign"),
            {
                "scenario_set": scenario_set.id,
                "candidates": [self.candidate.id],
                "simulation_consent": simulation_grant.id,
                "candidate_participation_consent": participation_grant.id,
                "assessment_retention_consent": retention_grant.id,
                "request_token": uuid.uuid4(),
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "exact scenario-use consent")
        self.assertFalse(SimulationSession.objects.filter(scenario_set=scenario_set).exists())


class WorkforcePurposeConsentBindingTests(Care4DomainTestCase):
    def finalized_assessment(self):
        assessment, turn = self.create_draft_assessment()
        add_finding(
            assessment,
            reviewer=self.reviewer,
            criterion_code="RESPECTS_AUTONOMY",
            finding="PARTIALLY_DEMONSTRATED",
            turn=turn,
            observed_action="Selected one structured communication action.",
            evidence_excerpt="Synthetic structured action.",
            explanation="A bounded synthetic observation for a training-consent test.",
            uncertainty="This does not establish real-world performance.",
        )
        return finalize_assessment(
            assessment,
            reviewer=self.reviewer,
            outcome="TRAINING_DISCUSSION",
            acknowledge_limitations=True,
        )

    def worker(self, code: str = "Synthetic Consent Worker") -> CareWorker:
        return CareWorker.objects.create(
            organization=self.north,
            user=self.candidate,
            display_code=code,
        )

    def assignment(self):
        recipient = self.create_recipient()
        worker = self.worker(f"Synthetic Assignment Worker {uuid.uuid4().hex[:6]}")
        grant = self.create_active_consent(
            subject_uuid=recipient.id,
            purpose=ConsentPurpose.ASSIGNMENT_SUPPORT,
        )
        review = create_assignment_review(
            recipient=recipient,
            workers=[worker],
            requirements=[],
            actor=self.reviewer,
            consent_grant=grant,
        )
        return recipient, review

    def test_training_binding_revalidates_and_legacy_null_fails_closed(self) -> None:
        assessment = self.finalized_assessment()
        worker = self.worker()
        wrong = self.create_active_consent(
            subject_uuid=worker.user_id or worker.id,
            purpose=ConsentPurpose.ASSIGNMENT_SUPPORT,
        )
        with self.assertRaisesRegex(ValidationError, "exact training"):
            suggest_training_plan(
                assessment,
                worker=worker,
                consent_grant=wrong,
            )
        exact = self.create_active_consent(
            subject_uuid=worker.user_id or worker.id,
            purpose=ConsentPurpose.TRAINING,
        )
        plan = suggest_training_plan(
            assessment,
            worker=worker,
            consent_grant=exact,
        )
        self.assertEqual(plan.consent_grant_id, exact.id)
        exact.status = ConsentState.REVOKED
        exact.revoked_at = timezone.now()
        exact.save(update_fields=("status", "revoked_at"))
        replacement = self.create_active_consent(
            subject_uuid=worker.user_id or worker.id,
            purpose=ConsentPurpose.TRAINING,
        )
        with self.assertRaisesRegex(ValidationError, "bound to this plan"):
            transition_training(plan, TrainingState.APPROVED, actor=self.reviewer)
        plan.consent_grant = replacement
        with self.assertRaisesRegex(ValidationError, "cannot be replaced"):
            plan.save(update_fields=("consent_grant",))
        TrainingPlan.objects.filter(id=plan.id).update(consent_grant=None)
        plan.refresh_from_db()
        with self.assertRaisesRegex(ValidationError, "bound to this plan"):
            transition_training(plan, TrainingState.APPROVED, actor=self.reviewer)

    def test_assignment_binding_revalidates_without_substitution(self) -> None:
        recipient, review = self.assignment()
        exact = review.consent_grant
        assert exact is not None
        exact.status = ConsentState.REVOKED
        exact.revoked_at = timezone.now()
        exact.save(update_fields=("status", "revoked_at"))
        replacement = self.create_active_consent(
            subject_uuid=recipient.id,
            purpose=ConsentPurpose.ASSIGNMENT_SUPPORT,
        )
        with self.assertRaisesRegex(ValidationError, "bound to this review"):
            record_assignment_decision(
                review,
                actor=self.reviewer,
                decision_code="CONTINUE_HUMAN_DISCUSSION",
                reason="Synthetic human reason.",
                overrides="",
                unresolved_risk="Synthetic unresolved evidence.",
                additional_training_required=False,
            )
        review.consent_grant = replacement
        with self.assertRaisesRegex(ValidationError, "cannot be replaced"):
            review.save(update_fields=("consent_grant",))
        review.__class__.objects.filter(id=review.id).update(consent_grant=None)
        review.refresh_from_db()
        with self.assertRaisesRegex(ValidationError, "bound to this review"):
            record_assignment_decision(
                review,
                actor=self.reviewer,
                decision_code="CONTINUE_HUMAN_DISCUSSION",
                reason="Synthetic human reason.",
                overrides="",
                unresolved_risk="Synthetic unresolved evidence.",
                additional_training_required=False,
            )

    def test_assignment_creation_rejects_wrong_tenant_subject_and_purpose(self) -> None:
        recipient = self.create_recipient()
        worker = self.worker("Synthetic Wrong Consent Worker")
        invalid = (
            self.create_active_consent(
                subject_uuid=uuid.uuid4(),
                purpose=ConsentPurpose.ASSIGNMENT_SUPPORT,
            ),
            self.create_active_consent(
                subject_uuid=recipient.id,
                purpose=ConsentPurpose.TRAINING,
            ),
            self.create_active_consent(
                organization=self.south,
                subject_uuid=recipient.id,
                purpose=ConsentPurpose.ASSIGNMENT_SUPPORT,
                actor=self.south_owner,
            ),
        )
        for grant in invalid:
            with self.subTest(grant=grant.id):
                with self.assertRaisesRegex(ValidationError, "exact assignment-support"):
                    create_assignment_review(
                        recipient=recipient,
                        workers=[worker],
                        requirements=[],
                        actor=self.reviewer,
                        consent_grant=grant,
                    )

    def test_outcome_binding_uses_assignment_recipient_and_blocks_revoked_metrics(self) -> None:
        recipient, review = self.assignment()
        expired = self.create_active_consent(
            subject_uuid=recipient.id,
            purpose=ConsentPurpose.OUTCOME_FOLLOW_UP,
            expires_at=timezone.now() - timedelta(seconds=1),
        )
        arguments = {
            "organization": self.north,
            "assignment_uuid": review.id,
            "category": OutcomeCategory.RETENTION,
            "observation_window": ObservationWindow.DAY_30,
            "observed_on": date(2026, 7, 26),
            "purpose_code": ConsentPurpose.OUTCOME_FOLLOW_UP,
            "authority_basis_code": "SYNTHETIC_CUSTOMER_AUTHORITY",
            "source_code": "SYNTHETIC_REVIEWER_REPORT",
            "source_label": SourceLabel.CARE_WORKER_REPORTED,
            "verification_status": "VERIFIED",
            "details": "Synthetic outcome observation without a causal claim.",
            "reviewer": self.reviewer,
            "subject_kind": ConsentSubjectKind.CARE_RECIPIENT,
            "subject_uuid": recipient.id,
        }
        with self.assertRaisesRegex(ValidationError, "exact outcome-follow-up"):
            add_outcome(**arguments, consent_grant=expired)
        exact = self.create_active_consent(
            subject_uuid=recipient.id,
            purpose=ConsentPurpose.OUTCOME_FOLLOW_UP,
        )
        outcome = add_outcome(**arguments, consent_grant=exact)
        self.assertEqual(outcome.consent_grant_id, exact.id)
        replacement = self.create_active_consent(
            subject_uuid=recipient.id,
            purpose=ConsentPurpose.OUTCOME_FOLLOW_UP,
        )
        outcome.consent_grant = replacement
        with self.assertRaisesRegex(ValidationError, "cannot be replaced"):
            outcome.save(update_fields=("consent_grant",))
        exact.status = ConsentState.REVOKED
        exact.revoked_at = timezone.now()
        exact.save(update_fields=("status", "revoked_at"))
        metrics = descriptive_outcome_metrics(self.north)
        self.assertEqual(metrics["denominator"], 1)
        self.assertEqual(metrics["available_data_count"], 0)
        self.assertEqual(metrics["missing_data_count"], 1)
        outcome.__class__.objects.filter(id=outcome.id).update(consent_grant=None)
        metrics = descriptive_outcome_metrics(self.north)
        self.assertEqual(metrics["denominator"], 1)
        self.assertEqual(metrics["missing_data_count"], 1)
