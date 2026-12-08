"""Focused training-progress, retest, comparison, and readiness-basis tests."""

from __future__ import annotations

import uuid
from datetime import timedelta

from django.core.exceptions import PermissionDenied, ValidationError
from django.urls import reverse
from django.utils import timezone

from apps.governance.models import AuditEvent, ConsentPurpose, ConsentState
from apps.organizations.models import Role
from apps.simulations.models import Assessment, AssessmentPlanState, CriterionFinding
from apps.simulations.services import (
    accept_candidate_notice,
    add_finding,
    apply_turn,
    ensure_assessment_plan_for_scenario_set,
    finalize_assessment,
    start_session,
)
from apps.workforce.models import (
    CareWorker,
    PracticeRetestState,
    TrainingCheckpointProgress,
    TrainingModuleProgress,
    TrainingModuleState,
    TrainingPlan,
    TrainingState,
)
from apps.workforce.services import (
    approve_training_module_completion,
    assessment_comparison_details,
    create_assessment_comparison,
    create_current_readiness_from_basis,
    create_practice_retest,
    current_readiness_for,
    readiness_basis_status,
    record_training_checkpoint,
    submit_training_module_completion,
    suggest_training_plan,
    training_plan_modules,
    transition_training,
)
from tests.domain_support import Care4DomainTestCase


class WorkforceProgressRetestTests(Care4DomainTestCase):
    def _finalized_baseline(self) -> Assessment:
        assessment, turn = self.create_draft_assessment()
        add_finding(
            assessment,
            reviewer=self.reviewer,
            criterion_code="RESPECTS_AUTONOMY",
            finding=CriterionFinding.PARTIAL,
            turn=turn,
            observed_action="Used one structured communication approach.",
            evidence_excerpt="ACKNOWLEDGE_CONCERN",
            explanation="A second structured approach was not observed.",
            uncertainty="The representative scenario is bounded.",
        )
        return finalize_assessment(
            assessment,
            reviewer=self.reviewer,
            outcome="TRAINING_DISCUSSION",
            acknowledge_limitations=True,
        )

    def _assigned_plan(self) -> tuple[Assessment, CareWorker, TrainingPlan]:
        baseline = self._finalized_baseline()
        worker = CareWorker.objects.create(
            organization=self.north,
            user=self.candidate,
            display_code="Synthetic Worker C-201",
        )
        consent = self.create_active_consent(
            subject_uuid=self.candidate.id,
            purpose=ConsentPurpose.TRAINING,
        )
        plan = suggest_training_plan(
            baseline,
            worker=worker,
            consent_grant=consent,
        )
        plan = transition_training(plan, TrainingState.APPROVED, actor=self.reviewer)
        plan = transition_training(plan, TrainingState.ASSIGNED, actor=self.reviewer)
        return baseline, worker, plan

    def _complete_plan(self) -> tuple[Assessment, CareWorker, TrainingPlan]:
        baseline, worker, plan = self._assigned_plan()
        for module in training_plan_modules(plan):
            progress = module["progress"]
            assert progress is not None
            for checkpoint in module["checkpoints"]:
                record_training_checkpoint(
                    progress,
                    actor=self.candidate,
                    checkpoint_code=checkpoint["code"],
                    request_token=uuid.uuid4(),
                )
            submit_training_module_completion(progress, actor=self.candidate)
            approve_training_module_completion(progress, actor=self.reviewer)
        plan.refresh_from_db()
        self.assertEqual(plan.state, TrainingState.COMPLETED)
        return baseline, worker, plan

    def test_worker_checkpoints_and_reviewer_approval_are_distinct_and_idempotent(self) -> None:
        _, _, plan = self._assigned_plan()
        module = training_plan_modules(plan)[0]
        progress = module["progress"]
        assert progress is not None
        first_checkpoint = module["checkpoints"][0]
        token = uuid.uuid4()
        row = record_training_checkpoint(
            progress,
            actor=self.candidate,
            checkpoint_code=first_checkpoint["code"],
            request_token=token,
        )
        replay = record_training_checkpoint(
            progress,
            actor=self.candidate,
            checkpoint_code=first_checkpoint["code"],
            request_token=token,
        )
        self.assertEqual(row.id, replay.id)
        self.assertEqual(
            TrainingCheckpointProgress.objects.filter(module_progress=progress).count(),
            1,
        )
        plan.refresh_from_db()
        self.assertEqual(plan.state, TrainingState.IN_PROGRESS)

        with self.assertRaisesRegex(ValidationError, "Complete every module checkpoint"):
            submit_training_module_completion(progress, actor=self.candidate)
        for checkpoint in module["checkpoints"][1:]:
            record_training_checkpoint(
                progress,
                actor=self.candidate,
                checkpoint_code=checkpoint["code"],
                request_token=uuid.uuid4(),
            )
        progress = submit_training_module_completion(progress, actor=self.candidate)
        self.assertEqual(progress.state, TrainingModuleState.WORKER_COMPLETED)
        self.assertEqual(progress.worker_completed_by, self.candidate)
        plan.refresh_from_db()
        self.assertEqual(plan.state, TrainingState.IN_PROGRESS)

        self.candidate.is_superuser = True
        self.candidate.save(update_fields=("is_superuser",))
        with self.assertRaisesRegex(ValidationError, "different actor"):
            approve_training_module_completion(progress, actor=self.candidate)
        self.candidate.is_superuser = False
        self.candidate.save(update_fields=("is_superuser",))

        progress = approve_training_module_completion(progress, actor=self.reviewer)
        self.assertEqual(progress.state, TrainingModuleState.REVIEWER_APPROVED)
        self.assertEqual(progress.reviewer_approved_by, self.reviewer)
        plan.refresh_from_db()
        self.assertEqual(plan.state, TrainingState.COMPLETED)
        self.assertTrue(
            AuditEvent.objects.filter(
                organization=self.north,
                actor_uuid=self.candidate.id,
                action_code="training.module_worker_completed",
            ).exists()
        )
        self.assertTrue(
            AuditEvent.objects.filter(
                organization=self.north,
                actor_uuid=self.reviewer.id,
                action_code="training.module_reviewer_approved",
            ).exists()
        )

    def test_candidate_training_views_are_ownership_scoped(self) -> None:
        _, _, plan = self._assigned_plan()
        module = training_plan_modules(plan)[0]
        progress = module["progress"]
        assert progress is not None
        checkpoint_url = reverse(
            "workforce:training_checkpoint",
            args=(plan.id, progress.id),
        )
        other_candidate = self.make_user(
            "synthetic-other-candidate",
            self.north,
            Role.CARE_WORKER,
        )
        self.activate_client(other_candidate, self.north)
        self.assertEqual(self.client.get(reverse("workforce:training")).status_code, 200)
        self.assertNotContains(
            self.client.get(reverse("workforce:training")),
            "Synthetic Worker C-201",
        )
        self.assertEqual(
            self.client.get(reverse("workforce:training_detail", args=(plan.id,))).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                checkpoint_url,
                {
                    "checkpoint_code": module["checkpoints"][0]["code"],
                    "request_token": str(uuid.uuid4()),
                },
            ).status_code,
            404,
        )

        self.activate_client(self.candidate, self.north)
        response = self.client.get(reverse("workforce:training_detail", args=(plan.id,)))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Respectful communication")
        self.assertContains(response, "Learning objectives and checkpoints")
        self.assertEqual(
            self.client.post(
                checkpoint_url,
                {
                    "checkpoint_code": module["checkpoints"][0]["code"],
                    "request_token": str(uuid.uuid4()),
                },
            ).status_code,
            302,
        )
        self.assertEqual(
            TrainingCheckpointProgress.objects.filter(module_progress=progress).count(),
            1,
        )

    def test_progress_rejects_revoked_consent_cross_tenant_actor_and_duplicate_module(
        self,
    ) -> None:
        with self.assertRaisesRegex(ValidationError, "same organization"):
            CareWorker.objects.create(
                organization=self.north,
                user=self.south_owner,
                display_code="Invalid cross-tenant link",
            )
        _, _, plan = self._assigned_plan()
        module = training_plan_modules(plan)[0]
        progress = module["progress"]
        assert progress is not None

        with self.assertRaises(ValidationError):
            TrainingModuleProgress.objects.create(
                organization=self.north,
                plan=plan,
                module_code=progress.module_code,
                module_version=progress.module_version,
            )
        self.assertEqual(plan.module_progress.count(), 1)

        with self.assertRaisesRegex(ValidationError, "assigned care worker"):
            record_training_checkpoint(
                progress,
                actor=self.south_owner,
                checkpoint_code=module["checkpoints"][0]["code"],
                request_token=uuid.uuid4(),
            )

        assert plan.consent_grant is not None
        plan.consent_grant.status = ConsentState.REVOKED
        plan.consent_grant.revoked_at = timezone.now()
        plan.consent_grant.save(update_fields=("status", "revoked_at"))
        with self.assertRaisesRegex(ValidationError, "no longer effective"):
            record_training_checkpoint(
                progress,
                actor=self.candidate,
                checkpoint_code=module["checkpoints"][0]["code"],
                request_token=uuid.uuid4(),
            )
        self.assertEqual(progress.checkpoints.count(), 0)

    def test_practice_retest_rejects_cross_tenant_actor_and_stale_scenario(self) -> None:
        baseline, _, plan = self._complete_plan()
        assessment_plan = ensure_assessment_plan_for_scenario_set(
            baseline.session.scenario_set,
            actor=self.reviewer,
        )
        assessment_plan.state = AssessmentPlanState.PUBLISHED
        assessment_plan.reviewed_by = self.reviewer
        assessment_plan.published_at = timezone.now()
        assessment_plan.save(update_fields=("state", "reviewed_by", "published_at"))

        with self.assertRaises(PermissionDenied):
            create_practice_retest(
                plan,
                actor=self.south_owner,
                request_token=uuid.uuid4(),
            )

        baseline.session.scenario_set.state = "RETIRED"
        baseline.session.scenario_set.save(update_fields=("state",))
        with self.assertRaisesRegex(ValidationError, "no longer available"):
            create_practice_retest(
                plan,
                actor=self.owner,
                request_token=uuid.uuid4(),
            )

    def test_retest_comparison_and_current_readiness_use_pinned_reviewed_basis(self) -> None:
        baseline, worker, plan = self._complete_plan()
        assignment_reviewer = self.make_user(
            "synthetic-retest-assigner",
            self.north,
            Role.ASSIGNMENT_REVIEWER,
        )
        assessment_plan = ensure_assessment_plan_for_scenario_set(
            baseline.session.scenario_set,
            actor=self.reviewer,
        )
        assessment_plan.state = AssessmentPlanState.PUBLISHED
        assessment_plan.reviewed_by = self.reviewer
        assessment_plan.published_at = timezone.now()
        assessment_plan.save(update_fields=("state", "reviewed_by", "published_at"))
        token = uuid.uuid4()
        retest = create_practice_retest(plan, actor=assignment_reviewer, request_token=token)
        replay = create_practice_retest(plan, actor=assignment_reviewer, request_token=token)
        self.assertEqual(retest.id, replay.id)
        self.assertEqual(retest.state, PracticeRetestState.PLANNED)
        self.assertEqual(retest.profile_version, baseline.session.scenario_set.profile_version)

        accept_candidate_notice(
            retest.retest_session,
            candidate=self.candidate,
            understood=True,
        )
        session = start_session(retest.retest_session, candidate=self.candidate)
        turn = apply_turn(
            session,
            candidate=self.candidate,
            action_codes=["ACKNOWLEDGE_CONCERN"],
            question_code="",
            request_token=uuid.uuid4(),
            expected_revision=session.revision,
            rationale="SYNTHETIC PRIVATE RATIONALE MUST NOT BE COMPARED",
        )
        session.refresh_from_db()
        result = Assessment.objects.get(session=session)
        add_finding(
            result,
            reviewer=self.reviewer,
            criterion_code="RESPECTS_AUTONOMY",
            finding=CriterionFinding.DEMONSTRATED,
            turn=turn,
            observed_action="Selected the structured action.",
            evidence_excerpt="ACKNOWLEDGE_CONCERN",
            explanation="The observable action was reviewed.",
            uncertainty="One bounded practice attempt.",
        )
        result = finalize_assessment(
            result,
            reviewer=self.reviewer,
            outcome="TRAINING_DISCUSSION",
            acknowledge_limitations=True,
        )

        comparison = create_assessment_comparison(retest, actor=self.reviewer)
        comparison_replay = create_assessment_comparison(retest, actor=self.reviewer)
        self.assertEqual(comparison.id, comparison_replay.id)
        details = assessment_comparison_details(comparison)
        assert details is not None
        self.assertEqual(
            details["criteria"],
            [
                {
                    "criterion_code": "RESPECTS_AUTONOMY",
                    "baseline_finding": "PARTIALLY_DEMONSTRATED",
                    "retest_finding": "DEMONSTRATED",
                    "difference_code": "DIFFERENT_REVIEWED_FINDING",
                }
            ],
        )
        self.assertNotIn(
            "SYNTHETIC PRIVATE RATIONALE MUST NOT BE COMPARED",
            str(details),
        )
        retest.refresh_from_db()
        self.assertEqual(retest.state, PracticeRetestState.COMPLETED)

        assert result.retention_consent_grant is not None
        readiness = create_current_readiness_from_basis(
            organization=self.north,
            recipient=result.session.recipient,
            worker=worker,
            basis_assessment=result,
            basis_retest=retest,
            training_plan=plan,
            assessment_retention_consent=result.retention_consent_grant,
            review_date=timezone.localdate(),
            expires_at=timezone.now() + timedelta(days=30),
            reviewed_by=self.reviewer,
        )
        self.assertEqual(
            readiness_basis_status(readiness)["reason"],
            "CURRENT_REVIEWED_BASIS",
        )
        self.assertEqual(
            current_readiness_for(recipient=result.session.recipient, worker=worker),
            readiness,
        )
        assert plan.consent_grant is not None
        plan.consent_grant.status = ConsentState.REVOKED
        plan.consent_grant.revoked_at = timezone.now()
        plan.consent_grant.save(update_fields=("status", "revoked_at"))
        self.assertEqual(
            readiness_basis_status(readiness)["reason"],
            "TRAINING_CONSENT_UNAVAILABLE",
        )
        Assessment.objects.filter(id=result.id).update(amendment_number=1)
        readiness.refresh_from_db()
        self.assertEqual(
            readiness_basis_status(readiness)["reason"],
            "ASSESSMENT_VERSION_CHANGED",
        )
        self.assertIsNone(current_readiness_for(recipient=result.session.recipient, worker=worker))
