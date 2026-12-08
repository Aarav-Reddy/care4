"""Tenant, consent, review, and browser-boundary tests for workforce workflows."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, date, datetime, timedelta

from django.core.exceptions import ValidationError
from django.test import Client
from django.urls import reverse

from apps.care_profiles.models import SourceLabel
from apps.governance.crypto import decrypt_json, put_encrypted_json
from apps.governance.models import (
    AuditEvent,
    ConsentPurpose,
    ConsentState,
    ConsentSubjectKind,
    VaultRecord,
)
from apps.organizations.models import Role
from apps.workforce.models import (
    AssignmentReview,
    CareWorker,
    FairnessStudy,
    ObservationWindow,
    OutcomeCategory,
    OutcomeObservation,
    ReadinessRecord,
    ReadinessState,
    TrainingPlan,
    TrainingState,
)
from apps.workforce.services import (
    READINESS_SYSTEM_ACTOR_UUID,
    add_outcome,
    assignment_review_status,
    create_assignment_review,
    create_readiness_record,
    expire_due_readiness,
    readiness_record_details,
    record_assignment_decision,
    set_readiness_state_and_trigger,
    transition_training,
)
from tests.domain_support import (
    Care4DomainTestCase,
    synthetic_fairness_document,
)


class WorkforceUiTests(Care4DomainTestCase):
    def make_worker(
        self,
        code: str,
        *,
        organization: object | None = None,
        user: object | None = None,
        confirmed: list[str] | None = None,
    ) -> CareWorker:
        tenant = organization or self.north
        worker_id = uuid.uuid4()
        record = put_encrypted_json(
            organization=tenant,
            object_uuid=worker_id,
            record_type="care_worker_confirmed_details",
            schema_version="1.0",
            value={
                "schema_version": "1.0",
                "confirmed_requirements": confirmed or [],
                "explicit_conflicts": [],
                "missing_evidence": [],
                "stale_evidence": [],
                "reviewed_simulation_observations": [],
                "training_status": "UNKNOWN",
            },
        )
        return CareWorker.objects.create(
            id=worker_id,
            organization=tenant,
            user=user,
            display_code=code,
            confirmed_details_record=record,
        )

    def make_assignment(
        self,
        *,
        worker_code: str = "Synthetic Worker A-101",
    ) -> AssignmentReview:
        recipient = self.create_recipient()
        worker = self.make_worker(worker_code)
        consent = self.create_active_consent(
            subject_uuid=recipient.id,
            purpose=ConsentPurpose.ASSIGNMENT_SUPPORT,
        )
        return create_assignment_review(
            recipient=recipient,
            workers=[worker],
            requirements=[
                {
                    "code": "LANGUAGE_CONFIRMED",
                    "description": "Synthetic customer-confirmed task language.",
                    "required": True,
                    "source": "SYNTHETIC_CUSTOMER_RECORD",
                }
            ],
            actor=self.owner,
            consent_grant=consent,
        )

    def make_fairness_study(self, *, organization: object | None = None) -> FairnessStudy:
        tenant = organization or self.north
        study_id = uuid.uuid4()
        record = put_encrypted_json(
            organization=tenant,
            object_uuid=study_id,
            record_type="fairness_registry",
            schema_version="1.0",
            value={"schema_version": "1.0", "purpose": "SYNTHETIC_REVIEW"},
        )
        reviewer = self.owner if tenant == self.north else self.south_owner
        return FairnessStudy.objects.create(
            id=study_id,
            organization=tenant,
            validation_study_identifier=f"SYNTHETIC-STUDY-{str(study_id)[:8]}",
            assessment_version="1.0",
            registry_record=record,
            reviewer=reviewer,
        )

    def test_assignment_create_is_tenant_scoped_prg_and_neutrally_rendered(self) -> None:
        recipient = self.create_recipient()
        worker_z = self.make_worker("Synthetic Worker Z-909")
        worker_a = self.make_worker(
            "Synthetic Worker A-101",
            confirmed=["LANGUAGE_CONFIRMED"],
        )
        consent = self.create_active_consent(
            subject_uuid=recipient.id,
            purpose=ConsentPurpose.ASSIGNMENT_SUPPORT,
        )
        self.activate_client(self.owner, self.north)
        response = self.client.post(
            reverse("workforce:assignment_create"),
            {
                "recipient": str(recipient.id),
                "workers": [str(worker_z.id), str(worker_a.id)],
                "consent_grant": str(consent.id),
                "requirement_code": "LANGUAGE_CONFIRMED",
                "requirement_description": (
                    "Synthetic task requirement <script>alert('not executable')</script>"
                ),
                "requirement_source": "SYNTHETIC_CUSTOMER_RECORD",
                "requirement_is_required": "on",
                "job_or_care_relevance_confirmed": "on",
                "organization": str(self.south.id),
            },
        )
        self.assertEqual(response.status_code, 302)
        review = AssignmentReview.objects.get(recipient=recipient)
        self.assertEqual(review.organization, self.north)
        self.assertEqual(review.consent_grant, consent)
        self.assertTrue(
            AuditEvent.objects.filter(
                organization=self.north,
                action_code="assignment_review.created",
                object_uuid=review.id,
            ).exists()
        )

        detail = self.client.get(reverse("workforce:assignment_detail", args=(review.id,)))
        self.assertEqual(detail.status_code, 200)
        rendered = detail.content.decode()
        self.assertLess(
            rendered.index("Synthetic Worker A-101"),
            rendered.index("Synthetic Worker Z-909"),
        )
        self.assertNotIn("<script>alert", rendered)
        self.assertIn("&lt;script&gt;", rendered)
        self.assertContains(detail, "does not rank")
        self.assertContains(detail, "without automatic action")

    def test_assignment_form_rejects_cross_tenant_and_non_allowlisted_fields(self) -> None:
        recipient = self.create_recipient()
        worker = self.make_worker("Synthetic Worker A-202")
        south_worker = self.make_worker(
            "Synthetic South Worker S-101",
            organization=self.south,
        )
        consent = self.create_active_consent(
            subject_uuid=recipient.id,
            purpose=ConsentPurpose.ASSIGNMENT_SUPPORT,
        )
        self.activate_client(self.owner, self.north)
        base = {
            "recipient": str(recipient.id),
            "workers": [str(worker.id)],
            "consent_grant": str(consent.id),
            "requirement_code": "LANGUAGE_CONFIRMED",
            "requirement_description": "Synthetic task-relevant requirement.",
            "requirement_source": "SYNTHETIC_CUSTOMER_RECORD",
            "requirement_is_required": "on",
            "job_or_care_relevance_confirmed": "on",
        }
        cross_tenant = self.client.post(
            reverse("workforce:assignment_create"),
            {**base, "workers": [str(south_worker.id)]},
        )
        self.assertEqual(cross_tenant.status_code, 200)
        self.assertEqual(AssignmentReview.objects.count(), 0)

        protected_proxy = self.client.post(
            reverse("workforce:assignment_create"),
            {**base, "requirement_code": "ETHNICITY_PROXY"},
        )
        self.assertEqual(protected_proxy.status_code, 200)
        self.assertContains(protected_proxy, "Select a valid choice")
        self.assertEqual(AssignmentReview.objects.count(), 0)

        too_long = self.client.post(
            reverse("workforce:assignment_create"),
            {**base, "requirement_description": "x" * 501},
        )
        self.assertEqual(too_long.status_code, 200)
        self.assertEqual(AssignmentReview.objects.count(), 0)

    def test_assignment_decision_is_human_only_bounded_and_cross_tenant_hidden(self) -> None:
        review = self.make_assignment()
        self.activate_client(self.owner, self.north)
        url = reverse("workforce:assignment_decision", args=(review.id,))
        self.assertEqual(self.client.get(url).status_code, 405)
        invalid = self.client.post(
            url,
            {
                "decision_code": "AUTO_ASSIGN",
                "reason": "Synthetic invalid automatic action.",
                "overrides": "",
                "unresolved_risk": "",
            },
        )
        self.assertEqual(invalid.status_code, 200)
        review.refresh_from_db()
        self.assertEqual(review.decision_code, "")

        valid = self.client.post(
            url,
            {
                "decision_code": "REQUEST_MORE_INFORMATION",
                "reason": "Synthetic evidence remains incomplete.",
                "overrides": "No override.",
                "unresolved_risk": "Human follow-up remains necessary.",
                "additional_training_required": "on",
            },
        )
        self.assertEqual(valid.status_code, 302)
        review.refresh_from_db()
        self.assertEqual(review.decision_code, "REQUEST_MORE_INFORMATION")
        self.assertTrue(review.additional_training_required)
        self.assertEqual(
            decrypt_json(review.decision_record)["reason"],
            "Synthetic evidence remains incomplete.",
        )
        self.assertTrue(
            AuditEvent.objects.filter(
                organization=self.north,
                action_code="assignment_review.decision_recorded",
                object_uuid=review.id,
            ).exists()
        )

        self.activate_client(self.south_owner, self.south)
        self.assertEqual(
            self.client.get(reverse("workforce:assignment_detail", args=(review.id,))).status_code,
            404,
        )

    def test_assignment_decision_fails_closed_for_revoked_or_newer_evidence(self) -> None:
        revoked_review = self.make_assignment()
        revoked_review.consent_grant.status = ConsentState.REVOKED
        revoked_review.consent_grant.save(update_fields=("status",))
        self.assertEqual(
            assignment_review_status(revoked_review)["state"],
            "UNAVAILABLE",
        )
        with self.assertRaisesMessage(ValidationError, "no longer effective"):
            record_assignment_decision(
                revoked_review,
                actor=self.owner,
                decision_code="REQUEST_MORE_INFORMATION",
                reason="Synthetic authorization is unavailable.",
                overrides="",
                unresolved_risk="Human review remains necessary.",
                additional_training_required=False,
            )

        current_review = self.make_assignment(worker_code="Synthetic Worker A-102")
        worker = current_review.candidate_workers.get()
        TrainingPlan.objects.create(
            organization=self.north,
            worker=worker,
        )
        self.assertEqual(assignment_review_status(current_review)["state"], "STALE")
        self.activate_client(self.owner, self.north)
        response = self.client.get(
            reverse("workforce:assignment_detail", args=(current_review.id,))
        )
        self.assertContains(response, "New assessment, training, retest")
        self.assertNotContains(response, "Record human decision</button>")
        with self.assertRaisesMessage(ValidationError, "New assessment, training"):
            record_assignment_decision(
                current_review,
                actor=self.owner,
                decision_code="REQUEST_MORE_INFORMATION",
                reason="Synthetic evidence changed.",
                overrides="",
                unresolved_risk="A fresh neutral comparison is required.",
                additional_training_required=False,
            )

    def test_training_transition_requires_role_and_bound_effective_consent(self) -> None:
        worker = self.make_worker(
            "Synthetic Worker T-101",
            user=self.candidate,
        )
        consent = self.create_active_consent(
            subject_uuid=self.candidate.id,
            purpose=ConsentPurpose.TRAINING,
        )
        plan_id = uuid.uuid4()
        details = put_encrypted_json(
            organization=self.north,
            object_uuid=plan_id,
            record_type="training_plan_details",
            schema_version="1.0",
            value={
                "schema_version": "1.0",
                "module_codes": ["RESPECTFUL_COMMUNICATION"],
                "suggestion_basis": ["RESPECTS_AUTONOMY"],
            },
        )
        plan = TrainingPlan.objects.create(
            id=plan_id,
            organization=self.north,
            worker=worker,
            consent_grant=consent,
            details_record=details,
        )
        self.activate_client(self.auditor, self.north)
        self.assertEqual(
            self.client.get(reverse("workforce:training_detail", args=(plan.id,))).status_code,
            200,
        )
        self.assertEqual(
            self.client.post(
                reverse("workforce:training_transition", args=(plan.id,)),
                {"target": TrainingState.APPROVED},
            ).status_code,
            403,
        )

        self.activate_client(self.owner, self.north)
        response = self.client.post(
            reverse("workforce:training_transition", args=(plan.id,)),
            {"target": TrainingState.APPROVED},
        )
        self.assertEqual(response.status_code, 302)
        plan.refresh_from_db()
        self.assertEqual(plan.state, TrainingState.APPROVED)

        consent.status = ConsentState.REVOKED
        consent.save(update_fields=("status",))
        self.create_active_consent(
            subject_uuid=self.candidate.id,
            purpose=ConsentPurpose.TRAINING,
        )
        denied = self.client.post(
            reverse("workforce:training_transition", args=(plan.id,)),
            {"target": TrainingState.ASSIGNED},
            follow=True,
        )
        self.assertEqual(denied.status_code, 200)
        self.assertContains(denied, "not changed")
        plan.refresh_from_db()
        self.assertEqual(plan.state, TrainingState.APPROVED)

    def test_outcome_create_binds_constant_purpose_encrypts_and_handles_duplicate(self) -> None:
        assignment = self.make_assignment()
        consent = self.create_active_consent(
            subject_uuid=assignment.recipient_id,
            purpose=ConsentPurpose.OUTCOME_FOLLOW_UP,
        )
        marker = "SYNTHETIC UI OUTCOME DISTINCTIVE PLAINTEXT"
        self.activate_client(self.owner, self.north)
        payload = {
            "assignment": str(assignment.id),
            "outcome_subject": (f"{ConsentSubjectKind.CARE_RECIPIENT}|{assignment.recipient_id}"),
            "consent_grant": str(consent.id),
            "category": OutcomeCategory.RETENTION,
            "observation_window": ObservationWindow.DAY_30,
            "observed_on": date(2026, 7, 26).isoformat(),
            "authority_basis_code": "SYNTHETIC_CUSTOMER_AUTHORITY",
            "source_code": "SYNTHETIC_SUPERVISOR_REPORT",
            "source_label": SourceLabel.OBSERVED,
            "verification_status": "VERIFIED",
            "details": marker,
            "purpose_code": "AUTO_ASSIGN",
            "organization": str(self.south.id),
        }
        missing_subject = dict(payload)
        missing_subject.pop("outcome_subject")
        incomplete = self.client.post(reverse("workforce:outcome_create"), missing_subject)
        self.assertEqual(incomplete.status_code, 200)
        self.assertContains(incomplete, "This field is required")
        self.assertFalse(OutcomeObservation.objects.filter(assignment_uuid=assignment.id).exists())

        response = self.client.post(reverse("workforce:outcome_create"), payload)
        self.assertEqual(response.status_code, 302)
        outcome = OutcomeObservation.objects.get(assignment_uuid=assignment.id)
        self.assertEqual(outcome.organization, self.north)
        self.assertEqual(outcome.purpose_code, ConsentPurpose.OUTCOME_FOLLOW_UP)
        self.assertEqual(outcome.consent_grant, consent)
        self.assertNotIn(marker.encode(), bytes(outcome.details_record.ciphertext))
        self.assertTrue(
            AuditEvent.objects.filter(
                organization=self.north,
                action_code="outcome.created",
                object_uuid=outcome.id,
            ).exists()
        )

        records_before = VaultRecord.objects.count()
        duplicate = self.client.post(reverse("workforce:outcome_create"), payload)
        self.assertEqual(duplicate.status_code, 200)
        self.assertEqual(
            OutcomeObservation.objects.filter(assignment_uuid=assignment.id).count(), 1
        )
        self.assertEqual(VaultRecord.objects.count(), records_before)

    def test_candidate_owned_outcome_requires_the_candidate_grant(self) -> None:
        recipient = self.create_recipient()
        worker = self.make_worker(
            "Synthetic Worker Outcome C-201",
            user=self.candidate,
        )
        assignment = create_assignment_review(
            recipient=recipient,
            workers=[worker],
            requirements=[],
            actor=self.owner,
            consent_grant=self.create_active_consent(
                subject_uuid=recipient.id,
                purpose=ConsentPurpose.ASSIGNMENT_SUPPORT,
            ),
        )
        candidate_consent = self.create_active_consent(
            subject_uuid=self.candidate.id,
            purpose=ConsentPurpose.OUTCOME_FOLLOW_UP,
        )
        outcome = add_outcome(
            organization=self.north,
            assignment_uuid=assignment.id,
            category=OutcomeCategory.CAREGIVER_SATISFACTION,
            observation_window=ObservationWindow.FIRST_SHIFT,
            observed_on=date(2026, 9, 3),
            purpose_code=ConsentPurpose.OUTCOME_FOLLOW_UP,
            authority_basis_code="SYNTHETIC_WORKER_AUTHORITY",
            source_code="SYNTHETIC_WORKER_REPORT",
            source_label=SourceLabel.CARE_WORKER_REPORTED,
            verification_status="UNVERIFIED",
            details="Synthetic candidate-owned follow-up without a causal claim.",
            reviewer=self.owner,
            consent_grant=candidate_consent,
            subject_kind=ConsentSubjectKind.CARE_WORKER_CANDIDATE,
            subject_uuid=self.candidate.id,
        )
        self.assertEqual(outcome.subject_uuid, self.candidate.id)
        self.assertEqual(
            outcome.subject_kind,
            ConsentSubjectKind.CARE_WORKER_CANDIDATE,
        )
        recipient_consent = self.create_active_consent(
            subject_uuid=recipient.id,
            purpose=ConsentPurpose.OUTCOME_FOLLOW_UP,
        )
        with self.assertRaisesMessage(ValidationError, "outcome subject"):
            add_outcome(
                organization=self.north,
                assignment_uuid=assignment.id,
                category=OutcomeCategory.TRAINING_COMPLETION,
                observation_window=ObservationWindow.DAY_30,
                observed_on=date(2026, 9, 3),
                purpose_code=ConsentPurpose.OUTCOME_FOLLOW_UP,
                authority_basis_code="SYNTHETIC_WORKER_AUTHORITY",
                source_code="SYNTHETIC_WORKER_REPORT",
                source_label=SourceLabel.CARE_WORKER_REPORTED,
                verification_status="UNVERIFIED",
                details="Synthetic mismatched subject attempt.",
                reviewer=self.owner,
                consent_grant=recipient_consent,
                subject_kind=ConsentSubjectKind.CARE_WORKER_CANDIDATE,
                subject_uuid=self.candidate.id,
            )

    def test_fairness_import_is_strict_linked_descriptive_and_not_auditor_mutable(self) -> None:
        study = self.make_fairness_study()
        document = synthetic_fairness_document(self.north, study_id=study.id)
        self.activate_client(self.auditor, self.north)
        self.assertEqual(
            self.client.get(reverse("workforce:fairness_import")).status_code,
            403,
        )

        self.activate_client(self.owner, self.north)
        response = self.client.post(
            reverse("workforce:fairness_import"),
            {"study": str(study.id), "document": json.dumps(document)},
        )
        self.assertEqual(response.status_code, 302)
        study.refresh_from_db()
        assert study.aggregate_record is not None
        aggregate = decrypt_json(study.aggregate_record)
        self.assertTrue(aggregate["descriptive_only"])
        self.assertTrue(
            AuditEvent.objects.filter(
                organization=self.north,
                action_code="fairness.aggregate_imported",
                object_uuid=study.id,
            ).exists()
        )

        other = self.make_fairness_study()
        mismatch = synthetic_fairness_document(self.north, study_id=study.id)
        mismatch_response = self.client.post(
            reverse("workforce:fairness_import"),
            {"study": str(other.id), "document": json.dumps(mismatch)},
        )
        self.assertEqual(mismatch_response.status_code, 200)
        other.refresh_from_db()
        self.assertIsNone(other.aggregate_record)

    def test_fairness_import_rejects_undeclared_and_duplicate_cells(self) -> None:
        study = self.make_fairness_study()
        base = synthetic_fairness_document(self.north, study_id=study.id)
        self.activate_client(self.owner, self.north)
        for mutate in ("undeclared_group", "undeclared_metric", "duplicate_pair"):
            document = json.loads(json.dumps(base))
            if mutate == "undeclared_group":
                document["cells"][1]["group_code"] = "COMPARISON_GROUP_2"
            elif mutate == "undeclared_metric":
                document["cells"][1]["metric_code"] = "TRAINING_COMPLETED"
            else:
                document["cells"][1] = dict(document["cells"][0])
            with self.subTest(mutate=mutate):
                response = self.client.post(
                    reverse("workforce:fairness_import"),
                    {"study": str(study.id), "document": json.dumps(document)},
                )
                self.assertEqual(response.status_code, 200)
                study.refresh_from_db()
                self.assertIsNone(study.aggregate_record)

    def test_mutations_require_csrf_and_authorized_active_membership(self) -> None:
        assignment = self.make_assignment()
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.owner)
        session = csrf_client.session
        session["active_organization_uuid"] = str(self.north.id)
        session.save()
        self.assertEqual(
            csrf_client.post(
                reverse("workforce:assignment_decision", args=(assignment.id,)),
                {
                    "decision_code": "REQUEST_MORE_INFORMATION",
                    "reason": "Synthetic no-CSRF request.",
                },
            ).status_code,
            403,
        )

        privacy_only = self.privacy_admin
        self.activate_client(privacy_only, self.north)
        for route_name in (
            "workforce:assignment_create",
            "workforce:outcome_create",
            "workforce:fairness_import",
        ):
            with self.subTest(route_name=route_name):
                self.assertEqual(self.client.get(reverse(route_name)).status_code, 403)

        suspended = self.make_user(
            "synthetic-suspended-workforce-reviewer",
            self.north,
            Role.ASSIGNMENT_REVIEWER,
            membership_status="SUSPENDED",
        )
        self.activate_client(suspended, self.north)
        self.assertEqual(
            self.client.get(reverse("workforce:assignment_create")).status_code,
            403,
        )

    def test_readiness_expiration_boundary_is_deterministic_audited_and_idempotent(
        self,
    ) -> None:
        recipient = self.create_recipient()
        profile = self.create_profile(recipient, state="PUBLISHED")
        worker = self.make_worker("Synthetic Worker R-404")
        boundary = datetime(2026, 7, 27, 12, 0, tzinfo=UTC)
        due = create_readiness_record(
            organization=self.north,
            recipient=recipient,
            worker=worker,
            profile_version=profile,
            scenario_versions=["1.0"],
            rubric_version="1.0",
            training_plan=None,
            state=ReadinessState.CURRENT,
            review_date=date(2026, 7, 1),
            expires_at=boundary,
            reviewed_by=self.owner,
            at=boundary - timedelta(seconds=1),
        )
        future = create_readiness_record(
            organization=self.north,
            recipient=recipient,
            worker=worker,
            profile_version=profile,
            scenario_versions=["1.0"],
            rubric_version="1.0",
            training_plan=None,
            state=ReadinessState.CURRENT,
            review_date=date(2026, 7, 1),
            expires_at=boundary + timedelta(microseconds=1),
            reviewed_by=self.owner,
            at=boundary - timedelta(seconds=1),
        )

        self.assertEqual(
            expire_due_readiness(organization=self.north, at=boundary),
            1,
        )
        due.refresh_from_db()
        future.refresh_from_db()
        self.assertEqual(due.state, ReadinessState.EXPIRED)
        self.assertEqual(future.state, ReadinessState.CURRENT)
        due_details = readiness_record_details(due)
        assert due_details is not None
        self.assertEqual(
            due_details["condition_change_trigger"],
            "REVIEW_PERIOD_EXPIRED",
        )
        expiration_event = AuditEvent.objects.get(
            organization=self.north,
            action_code="readiness.expired",
            object_uuid=due.id,
        )
        self.assertEqual(expiration_event.actor_uuid, READINESS_SYSTEM_ACTOR_UUID)
        self.assertEqual(
            expire_due_readiness(organization=self.north, at=boundary),
            0,
        )
        ReadinessRecord.objects.filter(id=future.id).update(
            expires_at=boundary,
            details_record=None,
        )
        with self.assertRaisesRegex(ValidationError, "details are unavailable"):
            expire_due_readiness(organization=self.north, at=boundary)
        future.refresh_from_db()
        self.assertEqual(future.state, ReadinessState.CURRENT)

    def test_readiness_integrity_and_audited_transition_table(self) -> None:
        recipient = self.create_recipient()
        profile = self.create_profile(recipient, state="PUBLISHED")
        other_recipient = self.create_recipient(code="Synthetic Recipient R-Other")
        other_profile = self.create_profile(other_recipient, state="PUBLISHED")
        worker = self.make_worker("Synthetic Worker R-Integrity")
        other_worker = self.make_worker("Synthetic Worker R-Other")
        boundary = datetime(2026, 7, 27, 12, 0, tzinfo=UTC)
        readiness = create_readiness_record(
            organization=self.north,
            recipient=recipient,
            worker=worker,
            profile_version=profile,
            scenario_versions=["1.0"],
            rubric_version="1.0",
            training_plan=None,
            state=ReadinessState.CURRENT,
            review_date=date(2026, 7, 26),
            expires_at=boundary + timedelta(days=30),
            reviewed_by=self.owner,
            at=boundary,
        )
        self.assertTrue(
            AuditEvent.objects.filter(
                organization=self.north,
                actor_uuid=self.owner.id,
                action_code="readiness.created",
                object_uuid=readiness.id,
            ).exists()
        )

        readiness.state = ReadinessState.STALE
        with self.assertRaisesRegex(ValidationError, "audited transition service"):
            readiness.save(update_fields=("state",))
        readiness.refresh_from_db()

        transitioned = set_readiness_state_and_trigger(
            readiness,
            state=ReadinessState.STALE,
            trigger="SYNTHETIC_PROFILE_BASIS_CHANGED",
            actor=self.owner,
        )
        self.assertEqual(transitioned.state, ReadinessState.STALE)
        details = readiness_record_details(transitioned)
        assert details is not None
        self.assertEqual(
            details["condition_change_trigger"],
            "SYNTHETIC_PROFILE_BASIS_CHANGED",
        )
        stale_events = AuditEvent.objects.filter(
            organization=self.north,
            action_code="readiness.stale",
            object_uuid=readiness.id,
        )
        self.assertEqual(stale_events.count(), 1)
        self.assertEqual(stale_events.get().actor_uuid, self.owner.id)
        set_readiness_state_and_trigger(
            transitioned,
            state=ReadinessState.STALE,
            trigger="SYNTHETIC_DUPLICATE_RETRY",
            actor=self.owner,
        )
        self.assertEqual(stale_events.count(), 1)
        with self.assertRaisesRegex(ValidationError, "not allowed"):
            set_readiness_state_and_trigger(
                transitioned,
                state=ReadinessState.CURRENT,
                trigger="SYNTHETIC_UNSAFE_REACTIVATION",
                actor=self.owner,
            )

        valid = ReadinessRecord.objects.get(id=readiness.id)
        valid.profile_version = other_profile
        with self.assertRaisesRegex(ValidationError, "care recipient"):
            valid.save(update_fields=("profile_version",))
        valid.refresh_from_db()
        valid.expires_at = datetime(2026, 8, 1)
        with self.assertRaisesRegex(ValidationError, "explicit timezone"):
            valid.save(update_fields=("expires_at",))

        plan_id = uuid.uuid4()
        plan_details = put_encrypted_json(
            organization=self.north,
            object_uuid=plan_id,
            record_type="training_plan_details",
            schema_version="1.0",
            value={
                "schema_version": "1.0",
                "module_codes": ["RESPECTFUL_COMMUNICATION"],
                "suggestion_basis": ["RESPECTS_AUTONOMY"],
            },
        )
        other_plan = TrainingPlan.objects.create(
            id=plan_id,
            organization=self.north,
            worker=other_worker,
            consent_grant=self.create_active_consent(
                subject_uuid=other_worker.id,
                purpose=ConsentPurpose.TRAINING,
            ),
            details_record=plan_details,
        )
        invalid_arguments = (
            {
                "profile_version": other_profile,
                "training_plan": None,
                "state": ReadinessState.CURRENT,
                "review_date": date(2026, 7, 26),
                "expires_at": boundary + timedelta(days=30),
            },
            {
                "profile_version": profile,
                "training_plan": other_plan,
                "state": ReadinessState.CURRENT,
                "review_date": date(2026, 7, 26),
                "expires_at": boundary + timedelta(days=30),
            },
            {
                "profile_version": profile,
                "training_plan": None,
                "state": ReadinessState.STALE,
                "review_date": date(2026, 7, 26),
                "expires_at": boundary + timedelta(days=30),
            },
            {
                "profile_version": profile,
                "training_plan": None,
                "state": ReadinessState.CURRENT,
                "review_date": date(2026, 7, 28),
                "expires_at": boundary + timedelta(days=30),
            },
            {
                "profile_version": profile,
                "training_plan": None,
                "state": ReadinessState.CURRENT,
                "review_date": date(2026, 7, 26),
                "expires_at": datetime(2026, 8, 1),
            },
        )
        for mutation in invalid_arguments:
            with self.subTest(mutation=mutation):
                with self.assertRaises(ValidationError):
                    create_readiness_record(
                        organization=self.north,
                        recipient=recipient,
                        worker=worker,
                        scenario_versions=["1.0"],
                        rubric_version="1.0",
                        reviewed_by=self.owner,
                        at=boundary,
                        **mutation,
                    )

    def test_authorization_is_rechecked_from_locked_workforce_rows(self) -> None:
        worker = self.make_worker("Synthetic Worker Locked-Auth")
        training_consent = self.create_active_consent(
            subject_uuid=worker.id,
            purpose=ConsentPurpose.TRAINING,
        )
        plan_id = uuid.uuid4()
        plan_details = put_encrypted_json(
            organization=self.north,
            object_uuid=plan_id,
            record_type="training_plan_details",
            schema_version="1.0",
            value={
                "schema_version": "1.0",
                "module_codes": ["RESPECTFUL_COMMUNICATION"],
                "suggestion_basis": ["RESPECTS_AUTONOMY"],
            },
        )
        plan = TrainingPlan.objects.create(
            id=plan_id,
            organization=self.north,
            worker=worker,
            consent_grant=training_consent,
            details_record=plan_details,
        )
        plan.organization = self.south
        with self.assertRaisesRegex(ValidationError, "not authorized"):
            transition_training(
                plan,
                TrainingState.APPROVED,
                actor=self.south_owner,
            )
        plan.refresh_from_db()
        self.assertEqual(plan.state, TrainingState.DRAFT)

        recipient = self.create_recipient()
        profile = self.create_profile(recipient, state="PUBLISHED")
        boundary = datetime(2026, 7, 27, 12, 0, tzinfo=UTC)
        readiness = create_readiness_record(
            organization=self.north,
            recipient=recipient,
            worker=worker,
            profile_version=profile,
            scenario_versions=["1.0"],
            rubric_version="1.0",
            training_plan=None,
            state=ReadinessState.CURRENT,
            review_date=date(2026, 7, 26),
            expires_at=boundary + timedelta(days=30),
            reviewed_by=self.owner,
            at=boundary,
        )
        readiness.organization = self.south
        with self.assertRaisesRegex(ValidationError, "not authorized"):
            set_readiness_state_and_trigger(
                readiness,
                state=ReadinessState.REVIEW_REQUIRED,
                trigger="SYNTHETIC_AUTHORIZATION_RECHECK",
                actor=self.south_owner,
            )
        readiness.refresh_from_db()
        self.assertEqual(readiness.state, ReadinessState.CURRENT)
