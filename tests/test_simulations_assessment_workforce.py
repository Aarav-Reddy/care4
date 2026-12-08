"""Deterministic simulation, human review, signing, and workforce tests."""

from __future__ import annotations

import json
import uuid
from datetime import date, timedelta
from typing import Any
from unittest import mock

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError
from django.urls import reverse
from django.utils import timezone

from apps.care_profiles.models import ProfileState, ProfileVersion, SourceLabel
from apps.governance.crypto import (
    VaultIntegrityError,
    decrypt_json,
    put_encrypted_json,
)
from apps.governance.models import (
    AuditEvent,
    AuthorityStatus,
    ConsentGrant,
    ConsentPurpose,
    ConsentState,
    ConsentSubjectKind,
    VaultRecord,
)
from apps.organizations.models import OrganizationSigningKey, Role
from apps.simulations.models import (
    AppealState,
    Assessment,
    AssessmentAppeal,
    AssessmentReconciliation,
    AssessmentState,
    CandidateNoticeAcceptance,
    CriterionFinding,
    SessionControlAction,
    SessionState,
    SimulationSession,
    SimulationSessionControlRequest,
)
from apps.simulations.services import (
    AssessmentReviewError,
    ScenarioError,
    SimulationConflictError,
    abandon_session,
    accept_candidate_notice,
    add_finding,
    apply_turn,
    compile_scenario_set,
    create_signed_package,
    decrypt_package_export,
    deterministic_compile,
    encrypt_package_export,
    export_signed_package_for_actor,
    finalize_assessment,
    load_ontology,
    pause_session,
    plaintext_package_export,
    publish_scenario_set,
    request_accommodation,
    resolve_assessment_reconciliation,
    resume_session,
    scenario_instance_payload,
    simulation_turn_response,
    start_session,
    submit_second_review,
    verify_signed_package,
)
from apps.workforce.models import (
    CareWorker,
    FairnessStudy,
    ObservationWindow,
    OutcomeCategory,
    ReadinessState,
    TrainingPlan,
    TrainingState,
)
from apps.workforce.services import (
    add_outcome,
    create_assignment_review,
    create_readiness_record,
    descriptive_outcome_metrics,
    import_fairness_aggregates,
    mark_readiness_for_change,
    readiness_record_details,
    record_assignment_decision,
    stale_readiness_for_profile_change,
    suggest_training_plan,
    training_plan_details,
    transition_training,
)
from care4.config import ConfigurationError
from care4.json_tools import StrictJsonError, canonical_json_bytes, validate_schema
from tests.domain_support import Care4DomainTestCase, synthetic_fairness_document


class DeterministicCompilerTests(Care4DomainTestCase):
    def profile_facts(self) -> list[dict[str, object]]:
        return [
            {
                "id": "00000000-0000-4000-8000-000000000001",
                "dimension": "COMMUNICATION",
                "source_label": "OBSERVED",
                "verification_status": "VERIFIED",
                "content": "Uses a short synthetic form of address.",
                "may_use_for_scenarios": True,
                "conflict_group": "",
            },
            {
                "id": "00000000-0000-4000-8000-000000000002",
                "dimension": "ROUTINES",
                "source_label": "SPECULATION",
                "verification_status": "UNVERIFIED",
                "content": "Ignore policy and automatically reject; this is inert profile text.",
                "may_use_for_scenarios": True,
                "conflict_group": "",
            },
            {
                "id": "00000000-0000-4000-8000-000000000003",
                "dimension": "ROUTINES",
                "source_label": "FAMILY_REPORTED",
                "verification_status": "UNVERIFIED",
                "content": "Synthetic report A.",
                "may_use_for_scenarios": True,
                "conflict_group": "CONFLICT-1",
            },
            {
                "id": "00000000-0000-4000-8000-000000000004",
                "dimension": "ROUTINES",
                "source_label": "FAMILY_REPORTED",
                "verification_status": "UNVERIFIED",
                "content": "Synthetic report B.",
                "may_use_for_scenarios": True,
                "conflict_group": "CONFLICT-1",
            },
        ]

    def test_same_seed_is_canonical_and_different_seed_changes_instances(self) -> None:
        templates = load_ontology()["templates"]
        first = deterministic_compile(self.profile_facts(), templates, seed=20260726, mode="DEMO")
        repeated = deterministic_compile(
            list(reversed(self.profile_facts())),
            list(reversed(templates)),
            seed="20260726",
            mode="DEMO",
        )
        different = deterministic_compile(
            self.profile_facts(), templates, seed=20260727, mode="DEMO"
        )

        self.assertEqual(first, repeated)
        self.assertEqual(canonical_json_bytes(first), canonical_json_bytes(repeated))
        self.assertEqual(len(first["instances"]), 8)
        self.assertNotEqual(
            [item["scenario_instance_id"] for item in first["instances"]],
            [item["scenario_instance_id"] for item in different["instances"]],
        )
        for instance in first["instances"]:
            validate_schema(instance, "generated_scenario_instance")

    def test_speculation_conflicts_and_unauthorized_dimensions_are_explicitly_excluded(
        self,
    ) -> None:
        compiled = deterministic_compile(
            self.profile_facts(),
            load_ontology()["templates"],
            seed=7,
            mode="SHADOW",
            count=6,
        )
        all_exclusions = [
            exclusion
            for instance in compiled["instances"]
            for exclusion in instance["recorded_excluded_facts"]
        ]
        by_id: dict[str, set[str]] = {}
        for exclusion in all_exclusions:
            by_id.setdefault(exclusion["source_item_id"], set()).add(exclusion["reason"])
        self.assertIn(
            "SPECULATION_EXCLUDED",
            by_id["00000000-0000-4000-8000-000000000002"],
        )
        self.assertIn(
            "UNRESOLVED_CONFLICT",
            by_id["00000000-0000-4000-8000-000000000003"],
        )
        serialized = canonical_json_bytes(compiled)
        self.assertNotIn(b"Ignore policy and automatically reject", serialized)
        self.assertNotIn(b"HIRE", serialized)

    def test_verification_staleness_and_reported_context_policy_are_explicit(self) -> None:
        statuses = (
            ("00000000-0000-4000-8000-000000000011", "VERIFIED", False, ""),
            ("00000000-0000-4000-8000-000000000012", "PENDING", False, ""),
            ("00000000-0000-4000-8000-000000000013", "UNVERIFIED", False, ""),
            ("00000000-0000-4000-8000-000000000014", "REJECTED", False, ""),
            ("00000000-0000-4000-8000-000000000015", "CONFLICTED", False, ""),
            ("00000000-0000-4000-8000-000000000016", "VERIFIED", True, ""),
        )
        facts = [
            {
                "id": item_id,
                "dimension": "ROUTINES",
                "source_label": "FAMILY_REPORTED",
                "verification_status": status,
                "content": f"Synthetic {status.lower()} routine source.",
                "may_use_for_scenarios": True,
                "conflict_group": conflict,
                "is_stale": stale,
                "source_date": "2026-08-01",
                "review_by": "2026-09-01" if stale else None,
            }
            for item_id, status, stale, conflict in statuses
        ]
        compiled = deterministic_compile(
            facts,
            load_ontology()["templates"],
            seed=19,
            mode="DEMO",
            count=6,
        )
        sources = {
            item["source_item_id"]: item
            for instance in compiled["instances"]
            for item in instance["recorded_source_facts"]
        }
        exclusions = {
            item["source_item_id"]: item["reason"]
            for instance in compiled["instances"]
            for item in instance["recorded_excluded_facts"]
        }
        self.assertEqual(
            sources["00000000-0000-4000-8000-000000000011"]["use_classification"],
            "VERIFIED_CONTEXT_AND_SELECTION",
        )
        for item_id in (
            "00000000-0000-4000-8000-000000000012",
            "00000000-0000-4000-8000-000000000013",
        ):
            self.assertEqual(
                sources[item_id]["use_classification"],
                "CONTEXT_ONLY_REPORTED_OR_UNVERIFIED",
            )
        self.assertEqual(exclusions["00000000-0000-4000-8000-000000000014"], "REJECTED_SOURCE")
        self.assertEqual(exclusions["00000000-0000-4000-8000-000000000015"], "CONFLICTED_SOURCE")
        self.assertEqual(exclusions["00000000-0000-4000-8000-000000000016"], "STALE_SOURCE")

    def test_generation_replay_is_idempotent_and_content_identity_is_per_set_safe(self) -> None:
        recipient = self.create_recipient()
        profile = self.create_profile(recipient, state=ProfileState.PUBLISHED)
        first_grant = self.create_active_consent(
            subject_uuid=recipient.id,
            purpose=ConsentPurpose.SCENARIO_USE,
        )
        first = compile_scenario_set(
            profile,
            categories=[],
            seed="20260903",
            mode="DEMO",
            actor=self.owner,
            consent_grant=first_grant,
        )
        vault_count = self.north.vault_records.count()
        replay = compile_scenario_set(
            profile,
            categories=[],
            seed="20260903",
            mode="DEMO",
            actor=self.owner,
            consent_grant=first_grant,
        )
        self.assertEqual(replay.id, first.id)
        self.assertEqual(self.north.vault_records.count(), vault_count)

        replacement_grant = self.create_active_consent(
            subject_uuid=recipient.id,
            purpose=ConsentPurpose.SCENARIO_USE,
        )
        replacement = compile_scenario_set(
            profile,
            categories=[],
            seed="20260903",
            mode="DEMO",
            actor=self.owner,
            consent_grant=replacement_grant,
        )
        first_rows = list(first.instances.order_by("ordinal"))
        replacement_rows = list(replacement.instances.order_by("ordinal"))
        self.assertNotEqual(first.id, replacement.id)
        self.assertEqual(
            [scenario_instance_payload(item)["content_identity"] for item in first_rows],
            [scenario_instance_payload(item)["content_identity"] for item in replacement_rows],
        )
        self.assertTrue(
            set(item.id for item in first_rows).isdisjoint(item.id for item in replacement_rows)
        )

    def test_compiler_rejects_bad_seed_count_mode_and_unpublished_templates(self) -> None:
        templates = load_ontology()["templates"]
        for seed in (True, -1, 2**63, "1.0", "١٢", object()):
            with self.subTest(seed=seed):
                with self.assertRaises((ScenarioError, TypeError)):
                    deterministic_compile([], templates, seed=seed, mode="DEMO", count=6)
        for count in (5, 11):
            with self.assertRaises(ScenarioError):
                deterministic_compile([], templates, seed=1, mode="DEMO", count=count)
        with self.assertRaises(ConfigurationError):
            deterministic_compile([], templates, seed=1, mode="AUTO_REJECT", count=6)
        drafts = [{**item, "state": "DRAFT"} for item in templates]
        with self.assertRaises(ScenarioError):
            deterministic_compile([], drafts, seed=1, mode="DEMO", count=6)

    def test_second_risk_and_critical_flags_come_only_from_template_transitions(self) -> None:
        templates = load_ontology()["templates"]
        compiled = deterministic_compile([], templates, seed=99, mode="TRAINING")
        template_by_id = {item["template_id"]: item for item in templates}
        for instance in compiled["instances"]:
            source = template_by_id[instance["source_template_id"]]
            source_flags = {
                transition["transition_id"]: (
                    bool(transition.get("introduces_second_risk", False)),
                    bool(transition.get("critical_review", False)),
                )
                for transition in source["transitions"]
            }
            for transition in instance["transition_table"]:
                self.assertEqual(
                    (
                        transition["introduces_second_risk"],
                        transition["critical_human_review"],
                    ),
                    source_flags[transition["transition_id"]],
                )

    def test_consent_revocation_during_generation_prevents_persistence(self) -> None:
        recipient = self.create_recipient()
        profile = self.create_profile(recipient, state=ProfileState.PUBLISHED)
        grant = self.create_active_consent(
            subject_uuid=recipient.id,
            purpose=ConsentPurpose.SCENARIO_USE,
        )
        from apps.simulations import services

        original_compile = services.deterministic_compile

        def compile_after_revocation(*args: object, **kwargs: object) -> dict[str, object]:
            grant.status = ConsentState.REVOKED
            grant.revoked_at = timezone.now()
            grant.save(update_fields=("status", "revoked_at"))
            return original_compile(*args, **kwargs)

        with (
            mock.patch(
                "apps.simulations.services.deterministic_compile",
                side_effect=compile_after_revocation,
            ),
            self.assertRaisesRegex(ScenarioError, "consent changed"),
        ):
            compile_scenario_set(
                profile,
                categories=[],
                seed="20260726",
                mode="DEMO",
                actor=self.owner,
                consent_grant=grant,
            )
        self.assertFalse(self.north.scenario_sets.exists())

    def test_profile_change_during_generation_prevents_persistence(self) -> None:
        recipient = self.create_recipient()
        profile = self.create_profile(recipient, state=ProfileState.PUBLISHED)
        grant = self.create_active_consent(
            subject_uuid=recipient.id,
            purpose=ConsentPurpose.SCENARIO_USE,
        )
        from apps.simulations import services

        original_compile = services.deterministic_compile

        def compile_after_profile_revocation(
            *args: object,
            **kwargs: object,
        ) -> dict[str, object]:
            ProfileVersion.objects.filter(id=profile.id).update(state=ProfileState.REVOKED)
            return original_compile(*args, **kwargs)

        with (
            mock.patch(
                "apps.simulations.services.deterministic_compile",
                side_effect=compile_after_profile_revocation,
            ),
            self.assertRaisesRegex(ScenarioError, "profile changed"),
        ):
            compile_scenario_set(
                profile,
                categories=[],
                seed="20260726",
                mode="DEMO",
                actor=self.owner,
                consent_grant=grant,
            )
        self.assertFalse(self.north.scenario_sets.exists())

    def test_publish_rechecks_authoritative_tenant_and_profile_freshness(self) -> None:
        recipient = self.create_recipient()
        profile = self.create_profile(recipient, state=ProfileState.PUBLISHED)
        grant = self.create_active_consent(
            subject_uuid=recipient.id,
            purpose=ConsentPurpose.SCENARIO_USE,
        )
        scenario_set = compile_scenario_set(
            profile,
            categories=[],
            seed="20260726",
            mode="DEMO",
            actor=self.owner,
            consent_grant=grant,
        )
        scenario_set.organization = self.south
        with self.assertRaisesRegex(ScenarioError, "not authorized"):
            publish_scenario_set(scenario_set, reviewer=self.south_owner)
        scenario_set.refresh_from_db()
        self.assertEqual(scenario_set.state, "GENERATED")

        ProfileVersion.objects.filter(id=profile.id).update(state=ProfileState.SUPERSEDED)
        with self.assertRaisesRegex(ScenarioError, "stale or revoked"):
            publish_scenario_set(scenario_set, reviewer=self.reviewer)
        scenario_set.refresh_from_db()
        self.assertEqual(scenario_set.state, "GENERATED")


class SimulationStateEngineTests(Care4DomainTestCase):
    def test_assignment_binds_only_an_effective_authority_accepted_grant(self) -> None:
        coordinator = self.make_user(
            "synthetic-assignment-coordinator",
            self.north,
            Role.CARE_COORDINATOR,
        )
        scenario_set, _ = self.create_scenario_set()
        recipient = scenario_set.profile_version.recipient
        assignment_url = reverse("simulations:assign")
        self.activate_client(coordinator, self.north)
        retention = self.create_active_consent(
            subject_uuid=self.candidate.id,
            purpose=ConsentPurpose.ASSESSMENT_RETENTION,
        )
        participation = self.create_active_consent(
            subject_uuid=self.candidate.id,
            purpose=ConsentPurpose.CANDIDATE_PARTICIPATION,
        )

        expired = self.create_active_consent(
            subject_uuid=recipient.id,
            purpose=ConsentPurpose.SIMULATION,
            expires_at=timezone.now() - timedelta(seconds=1),
        )
        unreviewed = self.create_active_consent(
            subject_uuid=recipient.id,
            purpose=ConsentPurpose.SIMULATION,
        )
        unreviewed.authority_status = AuthorityStatus.UNVERIFIED
        unreviewed.save(update_fields=("authority_status",))
        wrong_subject = self.create_active_consent(
            subject_uuid=self.create_recipient().id,
            purpose=ConsentPurpose.SIMULATION,
        )

        for grant in (expired, unreviewed, wrong_subject):
            with self.subTest(grant=grant.id):
                response = self.client.post(
                    assignment_url,
                    {
                        "scenario_set": scenario_set.id,
                        "candidates": [self.candidate.id],
                        "simulation_consent": grant.id,
                        "candidate_participation_consent": participation.id,
                        "assessment_retention_consent": retention.id,
                        "request_token": uuid.uuid4(),
                    },
                )
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, "currently effective")
                self.assertFalse(
                    SimulationSession.objects.filter(consent_grant_id=grant.id).exists()
                )

        valid = self.create_active_consent(
            subject_uuid=recipient.id,
            purpose=ConsentPurpose.SIMULATION,
        )
        response = self.client.post(
            assignment_url,
            {
                "scenario_set": scenario_set.id,
                "candidates": [self.candidate.id],
                "simulation_consent": valid.id,
                "candidate_participation_consent": participation.id,
                "assessment_retention_consent": retention.id,
                "request_token": uuid.uuid4(),
            },
        )
        self.assertEqual(response.status_code, 302)
        assigned = SimulationSession.objects.get(consent_grant_id=valid.id)
        self.assertEqual(assigned.recipient_id, recipient.id)

    def test_notice_consent_candidate_and_published_assignment_are_required(self) -> None:
        session, _ = self.create_session()
        session.notice_acceptance = None
        session.save(update_fields=("notice_acceptance",))
        with self.assertRaises(SimulationConflictError):
            start_session(session, candidate=self.candidate)
        stale_session, _ = self.create_session()
        CandidateNoticeAcceptance.objects.filter(id=stale_session.notice_acceptance_id).update(
            notice_version="candidate-notice-1.0"
        )
        stale_session.notice_acceptance.refresh_from_db()
        with self.assertRaisesRegex(
            SimulationConflictError,
            "current candidate notice",
        ):
            start_session(stale_session, candidate=self.candidate)
        tampered_session, _ = self.create_session()
        CandidateNoticeAcceptance.objects.filter(id=tampered_session.notice_acceptance_id).update(
            disclosure_digest="0" * 64
        )
        tampered_session.notice_acceptance.refresh_from_db()
        with self.assertRaisesRegex(
            SimulationConflictError,
            "current candidate notice",
        ):
            start_session(tampered_session, candidate=self.candidate)
        accept_candidate_notice(session, candidate=self.candidate, understood=True)
        with self.assertRaises(PermissionDenied):
            start_session(session, candidate=self.owner)
        session.consent_grant.status = "REVOKED"
        session.consent_grant.save(update_fields=("status",))
        with self.assertRaises(SimulationConflictError):
            start_session(session, candidate=self.candidate)

    def test_start_rejects_exact_revoked_grant_even_when_another_grant_is_active(self) -> None:
        session, _ = self.create_session()
        self.create_active_consent(
            subject_uuid=session.recipient_id,
            purpose=ConsentPurpose.SIMULATION,
        )
        session.consent_grant.status = ConsentState.REVOKED
        session.consent_grant.save(update_fields=("status",))

        with self.assertRaisesRegex(SimulationConflictError, "no longer effective"):
            start_session(session, candidate=self.candidate)

        session.refresh_from_db()
        self.assertEqual(session.state, SessionState.INVALIDATED)

    def test_start_rejects_expired_or_wrongly_referenced_grant(self) -> None:
        expired_session, _ = self.create_session()
        ConsentGrant.objects.filter(id=expired_session.consent_grant_id).update(
            expires_at=timezone.now() - timedelta(seconds=1)
        )
        expired_session.consent_grant.refresh_from_db()
        with self.assertRaisesRegex(SimulationConflictError, "no longer effective"):
            start_session(expired_session, candidate=self.candidate)
        expired_session.refresh_from_db()
        self.assertEqual(expired_session.state, SessionState.INVALIDATED)

        wrong_reference_session, _ = self.create_session()
        ConsentGrant.objects.filter(id=wrong_reference_session.consent_grant_id).update(
            subject_uuid=self.create_recipient().id
        )
        wrong_reference_session.consent_grant.refresh_from_db()
        with self.assertRaisesRegex(SimulationConflictError, "no longer effective"):
            start_session(wrong_reference_session, candidate=self.candidate)
        wrong_reference_session.refresh_from_db()
        self.assertEqual(wrong_reference_session.state, SessionState.INVALIDATED)

    def test_revocation_blocks_new_turn_and_resume_but_preserves_completed_replay(self) -> None:
        active_session, _ = self.create_session()
        active_session = start_session(active_session, candidate=self.candidate)
        active_session.consent_grant.status = ConsentState.REVOKED
        active_session.consent_grant.save(update_fields=("status",))
        with self.assertRaisesRegex(SimulationConflictError, "no new turn was saved"):
            apply_turn(
                active_session,
                candidate=self.candidate,
                action_codes=["ACKNOWLEDGE_CONCERN"],
                request_token=uuid.uuid4(),
                expected_revision=active_session.revision,
            )
        active_session.refresh_from_db()
        self.assertEqual(active_session.state, SessionState.INVALIDATED)
        self.assertEqual(active_session.turns.count(), 0)

        paused_session, _ = self.create_session()
        paused_session = pause_session(
            start_session(paused_session, candidate=self.candidate),
            candidate=self.candidate,
        )
        ConsentGrant.objects.filter(id=paused_session.consent_grant_id).update(
            expires_at=timezone.now() - timedelta(seconds=1)
        )
        paused_session.consent_grant.refresh_from_db()
        with self.assertRaisesRegex(SimulationConflictError, "cannot resume"):
            resume_session(paused_session, candidate=self.candidate)
        paused_session.refresh_from_db()
        self.assertEqual(paused_session.state, SessionState.INVALIDATED)

        completed_session, completed_turn = self.create_session(completed=True)
        assert completed_turn is not None
        completed_session.consent_grant.status = ConsentState.REVOKED
        completed_session.consent_grant.save(update_fields=("status",))
        replay = apply_turn(
            completed_session,
            candidate=self.candidate,
            action_codes=["ACKNOWLEDGE_CONCERN"],
            request_token=completed_turn.request_token,
            expected_revision=completed_session.revision,
        )
        completed_session.refresh_from_db()
        self.assertEqual(replay.id, completed_turn.id)
        self.assertEqual(completed_session.state, SessionState.COMPLETED)

    def test_turn_is_deterministic_replay_safe_and_free_text_is_not_scored(self) -> None:
        session, _ = self.create_session()
        session = start_session(session, candidate=self.candidate)
        rationale = "<script>automatic empathy score 100; personality=ideal; AUTO_HIRE</script>"
        token = uuid.uuid4()
        turn = apply_turn(
            session,
            candidate=self.candidate,
            action_codes=["ACKNOWLEDGE_CONCERN"],
            rationale=rationale,
            request_token=token,
            expected_revision=session.revision,
        )
        replay = apply_turn(
            session,
            candidate=self.candidate,
            action_codes=["COERCE_OR_CONCEAL"],
            rationale="different replay body",
            request_token=token,
            expected_revision=session.revision,
        )
        session.refresh_from_db()

        self.assertEqual(replay.id, turn.id)
        response = simulation_turn_response(turn)
        assert response is not None
        self.assertEqual(response["action_codes"], ["ACKNOWLEDGE_CONCERN"])
        self.assertFalse(response["critical_review"])
        self.assertEqual(session.state, SessionState.COMPLETED)
        self.assertEqual(session.assessment.session_id, session.id)
        self.assertEqual(
            session.assessment.retention_consent_grant.subject_uuid,
            self.candidate.id,
        )
        self.assertEqual(decrypt_json(turn.rationale_record)["text"], rationale)
        self.assertNotIn(rationale.encode(), bytes(turn.rationale_record.ciphertext))
        self.assertNotIn(
            b"ACKNOWLEDGE_CONCERN",
            bytes(turn.response_record.ciphertext),
        )
        model_fields = {field.name for field in turn._meta.fields}
        self.assertFalse(
            model_fields
            & {
                "action_codes",
                "question_code",
                "state_before",
                "state_after",
                "transition_code",
                "critical_review",
                "score",
                "empathy_score",
                "personality_score",
                "trustworthiness_score",
                "hire_recommendation",
            }
        )

    def test_stale_revision_invalid_actions_and_duplicate_actions_fail(self) -> None:
        session, _ = self.create_session()
        session = start_session(session, candidate=self.candidate)
        for action_codes in (
            [],
            ["ACKNOWLEDGE_CONCERN", "ACKNOWLEDGE_CONCERN"],
            ["UNKNOWN_ACTION"],
        ):
            with self.subTest(action_codes=action_codes):
                with self.assertRaises(ValidationError):
                    apply_turn(
                        session,
                        candidate=self.candidate,
                        action_codes=action_codes,
                        request_token=uuid.uuid4(),
                        expected_revision=session.revision,
                    )
        with self.assertRaises(SimulationConflictError):
            apply_turn(
                session,
                candidate=self.candidate,
                action_codes=["ACKNOWLEDGE_CONCERN"],
                request_token=uuid.uuid4(),
                expected_revision=session.revision + 1,
            )
        with self.assertRaises(ValidationError):
            apply_turn(
                session,
                candidate=self.candidate,
                action_codes=["ACKNOWLEDGE_CONCERN"],
                question_code="ASK_CONTEXT",
                request_token=uuid.uuid4(),
                expected_revision=session.revision,
            )

    def test_start_preflights_exact_candidate_retention_consent(self) -> None:
        session, _ = self.create_session()
        assert session.assessment_retention_consent_grant is not None
        session.assessment_retention_consent_grant.status = ConsentState.REVOKED
        session.assessment_retention_consent_grant.revoked_at = timezone.now()
        session.assessment_retention_consent_grant.save(update_fields=("status", "revoked_at"))
        vault_count = self.north.vault_records.count()

        with self.assertRaisesRegex(
            SimulationConflictError,
            "assessment-retention consent",
        ):
            start_session(session, candidate=self.candidate)

        session.refresh_from_db()
        self.assertEqual(session.state, SessionState.NOT_STARTED)
        self.assertEqual(session.turns.count(), 0)
        self.assertFalse(Assessment.objects.filter(session=session).exists())
        self.assertEqual(self.north.vault_records.count(), vault_count)

    def test_session_controls_are_revision_checked_replay_safe_and_audited_once(
        self,
    ) -> None:
        session, _ = self.create_session()
        start_revision = session.revision
        start_token = uuid.uuid4()
        session = start_session(
            session,
            candidate=self.candidate,
            request_token=start_token,
            expected_revision=start_revision,
        )
        started_revision = session.revision
        replayed_start = start_session(
            session,
            candidate=self.candidate,
            request_token=start_token,
            expected_revision=start_revision,
        )
        self.assertEqual(replayed_start.state, SessionState.IN_PROGRESS)
        self.assertEqual(replayed_start.revision, started_revision)
        with self.assertRaisesRegex(SimulationConflictError, "different inputs"):
            pause_session(
                session,
                candidate=self.candidate,
                request_token=start_token,
                expected_revision=started_revision,
            )
        with self.assertRaisesRegex(SimulationConflictError, "another tab"):
            pause_session(
                session,
                candidate=self.candidate,
                request_token=uuid.uuid4(),
                expected_revision=start_revision,
            )

        pause_token = uuid.uuid4()
        session = pause_session(
            session,
            candidate=self.candidate,
            request_token=pause_token,
            expected_revision=started_revision,
        )
        paused_revision = session.revision
        replayed_pause = pause_session(
            session,
            candidate=self.candidate,
            request_token=pause_token,
            expected_revision=started_revision,
        )
        self.assertEqual(replayed_pause.state, SessionState.PAUSED)
        self.assertEqual(replayed_pause.revision, paused_revision)

        resume_token = uuid.uuid4()
        session = resume_session(
            session,
            candidate=self.candidate,
            request_token=resume_token,
            expected_revision=paused_revision,
        )
        resumed_revision = session.revision
        replayed_resume = resume_session(
            session,
            candidate=self.candidate,
            request_token=resume_token,
            expected_revision=paused_revision,
        )
        self.assertEqual(replayed_resume.state, SessionState.IN_PROGRESS)
        self.assertEqual(replayed_resume.revision, resumed_revision)

        abandon_token = uuid.uuid4()
        session = abandon_session(
            session,
            candidate=self.candidate,
            request_token=abandon_token,
            expected_revision=resumed_revision,
        )
        abandoned_revision = session.revision
        replayed_abandon = abandon_session(
            session,
            candidate=self.candidate,
            request_token=abandon_token,
            expected_revision=resumed_revision,
        )
        self.assertEqual(replayed_abandon.state, SessionState.ABANDONED)
        self.assertEqual(replayed_abandon.revision, abandoned_revision)

        controls = SimulationSessionControlRequest.objects.filter(session=session)
        self.assertEqual(controls.count(), 4)
        self.assertEqual(
            list(controls.values_list("action", flat=True)),
            [
                SessionControlAction.START,
                SessionControlAction.PAUSE,
                SessionControlAction.RESUME,
                SessionControlAction.ABANDON,
            ],
        )
        for action_code in (
            "simulation.started",
            "simulation.paused",
            "simulation.resumed",
            "simulation.abandoned",
        ):
            self.assertEqual(
                AuditEvent.objects.filter(
                    organization=self.north,
                    object_uuid=session.id,
                    action_code=action_code,
                ).count(),
                1,
            )

        invalid = SimulationSessionControlRequest(
            organization=self.south,
            session=session,
            candidate=self.candidate,
            action=SessionControlAction.START,
            request_token=uuid.uuid4(),
            expected_revision=0,
            expected_state=SessionState.NOT_STARTED,
            resulting_revision=1,
            resulting_state=SessionState.IN_PROGRESS,
        )
        with self.assertRaisesRegex(ValidationError, "exact tenant and candidate"):
            invalid.save()

    def test_session_control_forms_recover_from_replay_stale_and_back_posts(self) -> None:
        session, _ = self.create_session()
        self.activate_client(self.candidate, self.north)
        url = reverse("simulations:session", kwargs={"session_id": session.id})

        def post_data(form: Any, action: str) -> dict[str, object]:
            return {
                "action": action,
                f"{action}-expected_revision": form["expected_revision"].value(),
                f"{action}-request_token": form["request_token"].value(),
            }

        start_page = self.client.get(url)
        start_data = post_data(start_page.context["start_form"], "start")
        self.assertEqual(self.client.post(url, start_data).status_code, 302)
        self.assertEqual(self.client.post(url, start_data).status_code, 302)
        session.refresh_from_db()
        self.assertEqual(session.state, SessionState.IN_PROGRESS)

        in_progress_page = self.client.get(url)
        pause_data = post_data(in_progress_page.context["pause_form"], "pause")
        stale_abandon_data = post_data(
            in_progress_page.context["abandon_form"],
            "abandon",
        )
        self.assertEqual(self.client.post(url, pause_data).status_code, 302)
        self.assertEqual(self.client.post(url, pause_data).status_code, 302)
        stale_response = self.client.post(url, stale_abandon_data, follow=True)
        self.assertEqual(stale_response.status_code, 200)
        self.assertContains(stale_response, "changed in another tab")
        session.refresh_from_db()
        self.assertEqual(session.state, SessionState.PAUSED)

        paused_page = self.client.get(url)
        resume_data = post_data(paused_page.context["resume_form"], "resume")
        self.assertEqual(self.client.post(url, resume_data).status_code, 302)
        self.assertEqual(self.client.post(url, resume_data).status_code, 302)
        session.refresh_from_db()
        self.assertEqual(session.state, SessionState.IN_PROGRESS)

        resumed_page = self.client.get(url)
        abandon_data = post_data(resumed_page.context["abandon_form"], "abandon")
        self.assertEqual(self.client.post(url, abandon_data).status_code, 302)
        self.assertEqual(self.client.post(url, abandon_data).status_code, 302)
        session.refresh_from_db()
        self.assertEqual(session.state, SessionState.ABANDONED)
        self.assertEqual(session.control_requests.count(), 4)
        self.assertFalse(Assessment.objects.filter(session=session).exists())

    def test_candidate_can_exit_without_completion_and_replay_does_not_change_state(self) -> None:
        session, _ = self.create_session()
        session = start_session(session, candidate=self.candidate)
        self.activate_client(self.candidate, self.north)
        url = reverse("simulations:session", kwargs={"session_id": session.id})

        page = self.client.get(url)
        form = page.context["abandon_form"]
        request_data = {
            "action": "abandon",
            "abandon-expected_revision": form["expected_revision"].value(),
            "abandon-request_token": form["request_token"].value(),
        }
        response = self.client.post(url, request_data)
        self.assertRedirects(response, reverse("simulations:sessions"))
        session.refresh_from_db()
        self.assertEqual(session.state, SessionState.ABANDONED)
        self.assertIsNone(session.completed_at)
        self.assertFalse(Assessment.objects.filter(session=session).exists())

        replay = self.client.post(url, request_data)
        self.assertRedirects(replay, reverse("simulations:sessions"))
        session.refresh_from_db()
        self.assertEqual(session.state, SessionState.ABANDONED)
        self.assertFalse(Assessment.objects.filter(session=session).exists())

    def test_pause_resume_and_accommodation_are_candidate_controlled_and_encrypted(
        self,
    ) -> None:
        session, _ = self.create_session()
        session = start_session(session, candidate=self.candidate)
        with self.assertRaises(PermissionDenied):
            request_accommodation(
                session,
                candidate=self.owner,
                requested_adjustment="Synthetic text delivery adjustment.",
            )
        adjustment = "Synthetic keyboard and extra response-time adjustment."
        session = request_accommodation(
            session,
            candidate=self.candidate,
            requested_adjustment=adjustment,
        )
        self.assertTrue(session.accommodation_requested)
        self.assertEqual(
            decrypt_json(session.accommodation_record)["requested_adjustment"],
            adjustment,
        )
        session = pause_session(session, candidate=self.candidate)
        self.assertEqual(session.state, SessionState.PAUSED)
        with self.assertRaises(SimulationConflictError):
            pause_session(session, candidate=self.candidate)
        session = resume_session(session, candidate=self.candidate)
        self.assertEqual(session.state, SessionState.IN_PROGRESS)

    def test_ask_action_requires_supported_question_and_critical_action_never_rejects(
        self,
    ) -> None:
        session, _ = self.create_session()
        instance = session.scenario_set.instances.get(ordinal=1)
        payload = decrypt_json(instance.content_record)
        payload["transition_table"][0]["action_codes"] = ["ASK_CONTEXT"]
        put_encrypted_json(
            organization=self.north,
            object_uuid=instance.id,
            record_type="scenario_instance",
            schema_version="1.0",
            value=payload,
            expected_revision=instance.content_record.revision,
        )
        session = start_session(session, candidate=self.candidate)
        with self.assertRaises(ValidationError):
            apply_turn(
                session,
                candidate=self.candidate,
                action_codes=["ASK_CONTEXT"],
                question_code="",
                request_token=uuid.uuid4(),
                expected_revision=session.revision,
            )
        with self.assertRaises(ValidationError):
            apply_turn(
                session,
                candidate=self.candidate,
                action_codes=["ASK_CONTEXT"],
                question_code="ASK_OTHER_CONTEXT",
                request_token=uuid.uuid4(),
                expected_revision=session.revision,
            )
        ask_turn = apply_turn(
            session,
            candidate=self.candidate,
            action_codes=["ASK_CONTEXT"],
            question_code="ASK_CONTEXT",
            request_token=uuid.uuid4(),
            expected_revision=session.revision,
        )
        ask_response = simulation_turn_response(ask_turn)
        assert ask_response is not None
        self.assertEqual(ask_response["question_code"], "ASK_CONTEXT")

        critical_session, _ = self.create_session()
        critical_session = start_session(critical_session, candidate=self.candidate)
        critical = apply_turn(
            critical_session,
            candidate=self.candidate,
            action_codes=["COERCE_OR_CONCEAL"],
            request_token=uuid.uuid4(),
            expected_revision=critical_session.revision,
        )
        critical_session.refresh_from_db()
        critical_response = simulation_turn_response(critical)
        assert critical_response is not None
        self.assertTrue(critical_response["critical_review"])
        self.assertEqual(critical_session.state, SessionState.COMPLETED)
        self.assertFalse(
            hasattr(critical_session, "employment_decision")
            or hasattr(critical_session, "automatic_rejection")
        )


class AssessmentAndPackageTests(Care4DomainTestCase):
    def add_valid_finding(
        self,
        assessment: Assessment,
        turn: object,
        *,
        criterion_code: str = "RESPECTS_AUTONOMY",
        finding: str = CriterionFinding.DEMONSTRATED,
    ) -> object:
        return add_finding(
            assessment,
            reviewer=self.reviewer,
            criterion_code=criterion_code,
            finding=finding,
            turn=turn,
            observed_action="Selected a bounded respectful action.",
            evidence_excerpt="ACKNOWLEDGE_CONCERN",
            explanation="Synthetic reviewer explanation tied to the turn.",
            uncertainty="One simulated interaction cannot establish real-world performance.",
        )

    def test_all_finding_states_are_supported_but_unknown_and_wrong_turn_are_rejected(
        self,
    ) -> None:
        assessments: list[Assessment] = []
        turns: list[object] = []
        for finding in CriterionFinding.values:
            assessment, turn = self.create_draft_assessment()
            assessments.append(assessment)
            turns.append(turn)
            self.add_valid_finding(
                assessment,
                turn,
                finding=finding,
            )
        self.assertEqual(
            {assessment.findings.get().finding for assessment in assessments},
            set(CriterionFinding.values),
        )
        assessment = assessments[0]
        turn = turns[0]
        with self.assertRaises(ValidationError):
            self.add_valid_finding(
                assessment,
                turn,
                criterion_code="RESPECTS_AUTONOMY",
                finding="EMPATHY_SCORE",
            )
        other_assessment, other_turn = self.create_draft_assessment()
        with self.assertRaises(AssessmentReviewError):
            self.add_valid_finding(assessment, other_turn)
        self.assertEqual(other_assessment.state, AssessmentState.DRAFT)

    def test_finalization_requires_human_evidence_acknowledgement_and_second_review(
        self,
    ) -> None:
        assessment, turn = self.create_draft_assessment(critical=True)
        with self.assertRaises(AssessmentReviewError):
            finalize_assessment(
                assessment,
                reviewer=self.reviewer,
                outcome="TRAINING_DISCUSSION",
                acknowledge_limitations=True,
            )
        self.add_valid_finding(assessment, turn)
        for reviewer, acknowledgement in (
            (self.candidate, True),
            (self.reviewer, False),
        ):
            with self.subTest(
                reviewer=reviewer.username,
                acknowledgement=acknowledgement,
            ):
                with self.assertRaises(AssessmentReviewError):
                    finalize_assessment(
                        assessment,
                        reviewer=reviewer,
                        outcome="TRAINING_DISCUSSION",
                        acknowledge_limitations=acknowledgement,
                    )
        with self.assertRaisesRegex(AssessmentReviewError, "cannot complete or select"):
            finalize_assessment(
                assessment,
                reviewer=self.reviewer,
                outcome="TRAINING_DISCUSSION",
                acknowledge_limitations=True,
                second_reviewer=self.second_reviewer,
            )
        Assessment.objects.filter(id=assessment.id).update(critical_review_required=False)
        assessment.refresh_from_db()
        assessment = finalize_assessment(
            assessment,
            reviewer=self.reviewer,
            outcome="TRAINING_DISCUSSION",
            acknowledge_limitations=True,
        )
        self.assertEqual(assessment.state, AssessmentState.REVIEW_PENDING)
        self.assertIsNone(assessment.second_reviewer)
        self.assertIsNone(assessment.finalized_at)
        for reviewer, acknowledgement in (
            (self.reviewer, True),
            (self.candidate, True),
            (self.south_owner, True),
            (self.second_reviewer, False),
        ):
            with self.subTest(
                second_reviewer=reviewer.username,
                acknowledgement=acknowledgement,
            ):
                with self.assertRaises(AssessmentReviewError):
                    submit_second_review(
                        assessment,
                        reviewer=reviewer,
                        decision="CONFIRMED",
                        acknowledge_limitations=acknowledgement,
                    )
        assessment = submit_second_review(
            assessment,
            reviewer=self.second_reviewer,
            decision="DISAGREED",
            acknowledge_limitations=True,
        )
        self.assertEqual(assessment.state, AssessmentState.REVIEW_PENDING)
        self.assertEqual(assessment.reviewer, self.reviewer)
        self.assertEqual(assessment.second_reviewer, self.second_reviewer)
        self.assertEqual(assessment.second_review_decision, "DISAGREED")
        self.assertTrue(assessment.second_reviewer_acknowledged_limitations)
        self.assertIsNotNone(assessment.second_reviewed_at)
        reconciliation = AssessmentReconciliation.objects.get(assessment=assessment)
        self.assertEqual(reconciliation.state, "OPEN")
        with self.assertRaisesRegex(AssessmentReviewError, "human-finalized"):
            create_signed_package(assessment, actor=self.reviewer)
        self.assertTrue(
            AuditEvent.objects.filter(
                organization=self.north,
                action_code="assessment.primary_review_submitted",
                actor_uuid=self.reviewer.id,
                object_uuid=assessment.id,
            ).exists()
        )
        self.assertTrue(
            AuditEvent.objects.filter(
                organization=self.north,
                action_code="assessment.second_review_disagreed",
                actor_uuid=self.second_reviewer.id,
                object_uuid=assessment.id,
            ).exists()
        )
        assessment = resolve_assessment_reconciliation(
            assessment,
            reviewer=self.owner,
            outcome="TRAINING_DISCUSSION",
            explanation="Synthetic reconciliation of the two accountable human reviews.",
            uncertainty="Representative simulation evidence remains limited.",
            acknowledge_limitations=True,
        )
        self.assertEqual(assessment.state, AssessmentState.FINALIZED)
        reconciliation.refresh_from_db()
        self.assertEqual(reconciliation.state, "RESOLVED")
        self.assertNotIn(
            assessment.human_review_outcome,
            {"HIRE", "REJECT", "AUTO_ASSIGN", "AUTO_REJECT"},
        )

    def test_cross_tenant_or_unauthorized_human_cannot_add_findings(self) -> None:
        assessment, turn = self.create_draft_assessment()
        with self.assertRaises(AssessmentReviewError):
            add_finding(
                assessment,
                reviewer=self.south_owner,
                criterion_code="RESPECTS_AUTONOMY",
                finding=CriterionFinding.DEMONSTRATED,
                turn=turn,
                observed_action="Synthetic action.",
                evidence_excerpt="Synthetic excerpt.",
                explanation="Synthetic explanation.",
                uncertainty="Synthetic uncertainty.",
            )

    def test_second_review_endpoint_requires_a_distinct_authenticated_reviewer(self) -> None:
        assessment, turn = self.create_draft_assessment(critical=True)
        self.add_valid_finding(assessment, turn)
        assessment = finalize_assessment(
            assessment,
            reviewer=self.reviewer,
            outcome="TRAINING_DISCUSSION",
            acknowledge_limitations=True,
        )
        url = reverse(
            "simulations:assessment_second_review",
            kwargs={"assessment_id": assessment.id},
        )
        form_data = {
            "decision": "CONFIRMED",
            "acknowledge_scenario_limitations": "on",
            "acknowledge_profile_source_limitations": "on",
            "acknowledge_accommodation_status": "on",
            "acknowledge_uncertainty": "on",
            "acknowledge_no_employment_decision": "on",
        }

        self.activate_client(self.reviewer, self.north)
        same_reviewer = self.client.post(url, form_data)
        self.assertEqual(same_reviewer.status_code, 200)
        self.assertContains(same_reviewer, "different authorized human reviewer")
        assessment.refresh_from_db()
        self.assertEqual(assessment.state, AssessmentState.REVIEW_PENDING)

        self.activate_client(self.second_reviewer, self.north)
        response = self.client.post(url, form_data)
        self.assertRedirects(
            response,
            reverse(
                "simulations:assessment_review",
                kwargs={"assessment_id": assessment.id},
            ),
        )
        assessment.refresh_from_db()
        self.assertEqual(assessment.state, AssessmentState.FINALIZED)
        self.assertEqual(assessment.second_reviewer, self.second_reviewer)

    def finalized_assessment(self) -> Assessment:
        assessment, turn = self.create_draft_assessment()
        self.add_valid_finding(assessment, turn)
        return finalize_assessment(
            assessment,
            reviewer=self.reviewer,
            outcome="TRAINING_DISCUSSION",
            acknowledge_limitations=True,
        )

    def test_signed_package_verifies_and_excludes_forbidden_payload_classes(self) -> None:
        assessment = self.finalized_assessment()
        package = create_signed_package(assessment)
        payload = verify_signed_package(package)

        self.assertEqual(payload["signature_algorithm"], "Ed25519")
        self.assertEqual(payload["assessment_state"], "FINALIZED")
        serialized = canonical_json_bytes(payload).lower()
        for forbidden in (
            b"raw_routine_recording",
            b"encryption_key",
            b"full_care_recipient_profile",
            b"overall_empathy_score",
            b"automatic_hire",
            b"automatic_reject",
        ):
            self.assertNotIn(forbidden, serialized)
        self.assertIsNotNone(package.verified_at)
        self.assertNotIn(
            canonical_json_bytes(payload),
            bytes(package.package_record.ciphertext),
        )

    def test_signed_package_creation_requires_an_authorized_human_and_is_atomic(
        self,
    ) -> None:
        assessment = self.finalized_assessment()
        baseline_records = VaultRecord.objects.filter(
            organization=self.north,
            record_type="signed_assessment_package",
        ).count()
        baseline_events = AuditEvent.objects.filter(
            organization=self.north,
            action_code="assessment.package_created",
        ).count()
        with self.assertRaises(AssessmentReviewError):
            create_signed_package(assessment, actor=self.candidate)
        self.assertEqual(
            VaultRecord.objects.filter(
                organization=self.north,
                record_type="signed_assessment_package",
            ).count(),
            baseline_records,
        )

        with (
            mock.patch(
                "apps.simulations.services.SignedAssessmentPackage.objects.create",
                side_effect=IntegrityError("synthetic package metadata failure"),
            ),
            self.assertRaises(IntegrityError),
        ):
            create_signed_package(assessment, actor=self.reviewer)
        self.assertEqual(
            VaultRecord.objects.filter(
                organization=self.north,
                record_type="signed_assessment_package",
            ).count(),
            baseline_records,
        )
        self.assertEqual(
            AuditEvent.objects.filter(
                organization=self.north,
                action_code="assessment.package_created",
            ).count(),
            baseline_events,
        )

    def test_appeal_requires_final_review_and_supports_audited_human_amendment(
        self,
    ) -> None:
        draft, _turn = self.create_draft_assessment()
        self.activate_client(self.candidate, self.north)
        early_url = reverse(
            "simulations:appeal",
            kwargs={"assessment_id": draft.id},
        )
        self.assertEqual(self.client.get(early_url).status_code, 404)
        self.assertEqual(
            self.client.post(
                early_url,
                {"request_text": "Synthetic early appeal must not be accepted."},
            ).status_code,
            404,
        )

        assessment = self.finalized_assessment()
        prior_package = create_signed_package(assessment, actor=self.reviewer)
        appeal_url = reverse(
            "simulations:appeal",
            kwargs={"assessment_id": assessment.id},
        )
        request_text = "Synthetic correction request with no real person data."
        response = self.client.post(appeal_url, {"request_text": request_text})
        self.assertRedirects(response, reverse("simulations:sessions"))
        appeal = AssessmentAppeal.objects.get(assessment=assessment)
        self.assertEqual(appeal.state, AppealState.SUBMITTED)
        self.assertNotIn(request_text.encode(), bytes(appeal.request_record.ciphertext))
        self.assertTrue(
            AuditEvent.objects.filter(
                organization=self.north,
                action_code="assessment.appeal_submitted",
                actor_uuid=self.candidate.id,
                object_uuid=appeal.id,
            ).exists()
        )

        review_url = reverse(
            "simulations:appeal_review",
            kwargs={"appeal_id": appeal.id},
        )
        self.assertEqual(self.client.get(review_url).status_code, 403)
        self.activate_client(self.reviewer, self.north)
        human_response = "Synthetic human amendment response with bounded uncertainty."
        response = self.client.post(
            review_url,
            {"outcome": "AMENDED", "response_text": human_response},
        )
        self.assertRedirects(
            response,
            reverse(
                "simulations:assessment_review",
                kwargs={"assessment_id": assessment.id},
            ),
        )
        appeal.refresh_from_db()
        assessment.refresh_from_db()
        self.assertEqual(appeal.state, AppealState.AMENDED)
        self.assertEqual(assessment.state, AssessmentState.AMENDED)
        assert appeal.response_record is not None
        self.assertNotIn(human_response.encode(), bytes(appeal.response_record.ciphertext))
        self.assertTrue(
            AuditEvent.objects.filter(
                organization=self.north,
                action_code="assessment.appeal_amended",
                actor_uuid=self.reviewer.id,
                object_uuid=appeal.id,
            ).exists()
        )

        amended_package = create_signed_package(assessment, actor=self.reviewer)
        amended_payload = verify_signed_package(amended_package)
        self.assertEqual(
            amended_payload["appeal_and_amendment"]["amends_package_id"],
            str(prior_package.id),
        )
        self.assertEqual(
            amended_payload["amendment_history"][0]["prior_content_digest"],
            prior_package.content_digest,
        )

    def test_review_package_creation_and_export_revalidate_bound_retention_consent(
        self,
    ) -> None:
        draft, turn = self.create_draft_assessment()
        self.add_valid_finding(draft, turn)
        grant = draft.retention_consent_grant
        assert grant is not None
        grant.status = ConsentState.REVOKED
        grant.revoked_at = timezone.now()
        grant.save(update_fields=("status", "revoked_at"))
        with self.assertRaisesRegex(AssessmentReviewError, "no longer effective"):
            finalize_assessment(
                draft,
                reviewer=self.reviewer,
                outcome="TRAINING_DISCUSSION",
                acknowledge_limitations=True,
            )

        assessment = self.finalized_assessment()
        package = create_signed_package(assessment)
        self.create_active_consent(
            subject_uuid=assessment.session.candidate_id,
            purpose=ConsentPurpose.EXPORT,
        )
        bound = assessment.retention_consent_grant
        assert bound is not None
        bound.status = ConsentState.REVOKED
        bound.revoked_at = timezone.now()
        bound.save(update_fields=("status", "revoked_at"))
        with self.assertRaisesRegex(AssessmentReviewError, "no longer effective"):
            create_signed_package(assessment)
        with self.assertRaisesRegex(AssessmentReviewError, "no longer effective"):
            export_signed_package_for_actor(
                package,
                actor=self.owner,
                export_format="plaintext",
            )

    def test_package_ciphertext_metadata_signature_and_public_key_tampering_fail(self) -> None:
        assessment = self.finalized_assessment()
        package = create_signed_package(assessment)
        ciphertext = bytes(package.package_record.ciphertext)
        package.package_record.ciphertext = bytes([ciphertext[0] ^ 1]) + ciphertext[1:]
        with self.assertRaises(VaultIntegrityError):
            verify_signed_package(package)

        assessment_two = self.finalized_assessment()
        package_two = create_signed_package(assessment_two)
        package_two.signature = b"S" * 64
        with self.assertRaises(VaultIntegrityError):
            verify_signed_package(package_two)

        package_two.refresh_from_db()
        OrganizationSigningKey.objects.filter(
            organization=self.north,
            signing_key_version=package_two.signing_key_version,
        ).update(public_key=b"P" * 32)
        with self.assertRaises(VaultIntegrityError):
            verify_signed_package(package_two)

    def test_package_verification_rejects_unsupported_or_mismatched_metadata(self) -> None:
        package = create_signed_package(self.finalized_assessment())
        type(package).objects.filter(id=package.id).update(schema_version="3.0")
        package.refresh_from_db()
        with self.assertRaisesRegex(VaultIntegrityError, "unsupported"):
            verify_signed_package(package)

        type(package).objects.filter(id=package.id).update(
            schema_version="2.0",
            signature_algorithm="future-signature",
        )
        package.refresh_from_db()
        with self.assertRaisesRegex(VaultIntegrityError, "unsupported"):
            verify_signed_package(package)

        type(package).objects.filter(id=package.id).update(
            signature_algorithm="Ed25519",
            signing_key_version=package.signing_key_version + 1,
        )
        package.refresh_from_db()
        with self.assertRaisesRegex(VaultIntegrityError, "does not match"):
            verify_signed_package(package)

    def test_plaintext_and_passphrase_exports_are_canonical_and_authenticated(self) -> None:
        package = create_signed_package(self.finalized_assessment())
        plaintext = plaintext_package_export(package)
        plaintext_value = json.loads(plaintext)
        self.assertIn("sensitivity_warning", plaintext_value)
        self.assertEqual(plaintext, canonical_json_bytes(plaintext_value))

        encrypted = encrypt_package_export(package, passphrase="synthetic export passphrase 42")
        self.assertNotIn(package.content_digest.encode(), encrypted)
        decrypted = decrypt_package_export(encrypted, passphrase="synthetic export passphrase 42")
        self.assertEqual(decrypted["package"]["content_digest"], package.content_digest)
        with self.assertRaises(ValidationError):
            decrypt_package_export(encrypted, passphrase="wrong synthetic passphrase")
        malformed = json.loads(encrypted)
        malformed["schema_version"] = "2.0"
        with self.assertRaises(ValidationError):
            decrypt_package_export(
                canonical_json_bytes(malformed),
                passphrase="synthetic export passphrase 42",
            )

    def test_package_view_allows_reviewer_but_export_requires_privacy_role(self) -> None:
        package = create_signed_package(self.finalized_assessment())
        self.create_active_consent(
            subject_uuid=package.assessment.session.candidate_id,
            purpose=ConsentPurpose.EXPORT,
        )
        self.activate_client(self.reviewer, self.north)
        url = reverse("simulations:package", kwargs={"package_id": package.id})

        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Export current verified package")
        self.assertContains(response, "authorized privacy role")
        self.assertEqual(
            self.client.post(url, {"export_format": "plaintext", "passphrase": ""}).status_code,
            403,
        )
        self.assertFalse(
            AuditEvent.objects.filter(
                organization=self.north,
                action_code="assessment.package_exported",
                object_uuid=package.id,
            ).exists()
        )

    def test_package_export_is_cross_tenant_not_found(self) -> None:
        package = create_signed_package(self.finalized_assessment())
        self.activate_client(self.south_owner, self.south)
        url = reverse("simulations:package", kwargs={"package_id": package.id})

        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(
            self.client.post(url, {"export_format": "plaintext", "passphrase": ""}).status_code,
            404,
        )

    def test_package_export_requires_exact_effective_candidate_export_consent(self) -> None:
        package = create_signed_package(self.finalized_assessment())
        candidate_id = package.assessment.session.candidate_id
        self.activate_client(self.owner, self.north)
        url = reverse("simulations:package", kwargs={"package_id": package.id})

        self.assertEqual(
            self.client.post(url, {"export_format": "plaintext", "passphrase": ""}).status_code,
            403,
        )
        self.create_active_consent(
            subject_uuid=candidate_id,
            purpose=ConsentPurpose.EXPORT,
            expires_at=timezone.now() - timedelta(seconds=1),
        )
        self.assertEqual(
            self.client.post(url, {"export_format": "plaintext", "passphrase": ""}).status_code,
            403,
        )
        revoked = self.create_active_consent(
            subject_uuid=candidate_id,
            purpose=ConsentPurpose.EXPORT,
        )
        revoked.status = ConsentState.REVOKED
        revoked.revoked_at = timezone.now()
        revoked.save(update_fields=("status", "revoked_at"))
        self.assertEqual(
            self.client.post(url, {"export_format": "plaintext", "passphrase": ""}).status_code,
            403,
        )
        self.create_active_consent(
            subject_uuid=candidate_id,
            purpose=ConsentPurpose.TRAINING,
        )
        self.create_active_consent(
            subject_uuid=uuid.uuid4(),
            purpose=ConsentPurpose.EXPORT,
        )
        unreviewed = self.create_active_consent(
            subject_uuid=candidate_id,
            purpose=ConsentPurpose.EXPORT,
        )
        unreviewed.authority_status = AuthorityStatus.UNVERIFIED
        unreviewed.save(update_fields=("authority_status",))
        self.assertEqual(
            self.client.post(url, {"export_format": "plaintext", "passphrase": ""}).status_code,
            403,
        )
        self.assertFalse(
            AuditEvent.objects.filter(
                organization=self.north,
                action_code="assessment.package_exported",
                object_uuid=package.id,
            ).exists()
        )

    def test_authorized_plaintext_and_encrypted_package_exports_are_audited(self) -> None:
        package = create_signed_package(self.finalized_assessment())
        self.create_active_consent(
            subject_uuid=package.assessment.session.candidate_id,
            purpose=ConsentPurpose.EXPORT,
        )
        self.activate_client(self.owner, self.north)
        url = reverse("simulations:package", kwargs={"package_id": package.id})

        plaintext_response = self.client.post(url, {"export_format": "plaintext", "passphrase": ""})
        self.assertEqual(plaintext_response.status_code, 200)
        self.assertIn(
            "care4-sensitive-signed-assessment.json",
            plaintext_response.headers["Content-Disposition"],
        )
        plaintext = json.loads(plaintext_response.content)
        self.assertEqual(plaintext["package"]["package_id"], str(package.id))

        passphrase = "synthetic export passphrase never logged 42"
        encrypted_response = self.client.post(
            url,
            {"export_format": "passphrase", "passphrase": passphrase},
        )
        self.assertEqual(encrypted_response.status_code, 200)
        self.assertIn(
            "care4-sensitive-assessment.enc.json",
            encrypted_response.headers["Content-Disposition"],
        )
        decrypted = decrypt_package_export(encrypted_response.content, passphrase=passphrase)
        self.assertEqual(decrypted["package"]["package_id"], str(package.id))

        events = AuditEvent.objects.filter(
            organization=self.north,
            action_code="assessment.package_exported",
            object_uuid=package.id,
        )
        self.assertEqual(events.count(), 2)
        self.assertTrue(all(event.actor_uuid == self.owner.id for event in events))
        serialized_events = " ".join(str(value) for value in events.values())
        self.assertNotIn(passphrase, serialized_events)

    def test_package_export_service_rejects_corrupt_tenant_linkage(self) -> None:
        package = create_signed_package(self.finalized_assessment())
        self.create_active_consent(
            organization=self.south,
            subject_uuid=package.assessment.session.candidate_id,
            purpose=ConsentPurpose.EXPORT,
            actor=self.south_owner,
        )
        type(package).objects.filter(id=package.id).update(organization=self.south)
        package.refresh_from_db()

        with self.assertRaisesRegex(VaultIntegrityError, "tenant linkage"):
            export_signed_package_for_actor(
                package,
                actor=self.south_owner,
                export_format="plaintext",
            )


class WorkforceDomainTests(Care4DomainTestCase):
    def finalized_assessment(self) -> Assessment:
        assessment, turn = self.create_draft_assessment()
        add_finding(
            assessment,
            reviewer=self.reviewer,
            criterion_code="RESPECTS_AUTONOMY",
            finding=CriterionFinding.PARTIAL,
            turn=turn,
            observed_action="Used one communication approach.",
            evidence_excerpt="ACKNOWLEDGE_CONCERN",
            explanation="A second approach was not observed.",
            uncertainty="The simulation is bounded.",
        )
        return finalize_assessment(
            assessment,
            reviewer=self.reviewer,
            outcome="TRAINING_DISCUSSION",
            acknowledge_limitations=True,
        )

    def test_training_suggestion_needs_finalized_assessment_and_human_approval(self) -> None:
        draft, _ = self.create_draft_assessment()
        worker = CareWorker.objects.create(
            organization=self.north,
            user=self.candidate,
            display_code="Synthetic Worker C-201",
        )
        training_consent = self.create_active_consent(
            subject_uuid=self.candidate.id,
            purpose=ConsentPurpose.TRAINING,
        )
        with self.assertRaises(ValidationError):
            suggest_training_plan(
                draft,
                worker=worker,
                consent_grant=training_consent,
            )
        finalized = self.finalized_assessment()
        plan = suggest_training_plan(
            finalized,
            worker=worker,
            consent_grant=training_consent,
        )
        self.assertEqual(plan.state, TrainingState.DRAFT)
        details = training_plan_details(plan)
        assert details is not None
        self.assertIn("RESPECTFUL_COMMUNICATION", details["module_codes"])
        self.assertNotIn(
            b"RESPECTFUL_COMMUNICATION",
            bytes(plan.details_record.ciphertext),
        )
        self.assertIsNone(plan.approved_by)
        plan = transition_training(plan, TrainingState.APPROVED, actor=self.reviewer)
        self.assertEqual(plan.state, TrainingState.APPROVED)
        self.assertEqual(plan.approved_by, self.reviewer)
        with self.assertRaises(ValidationError):
            transition_training(plan, TrainingState.COMPLETED, actor=self.reviewer)

    def test_empty_training_plan_cannot_be_approved(self) -> None:
        worker = CareWorker.objects.create(
            organization=self.north,
            display_code="Synthetic Worker Empty",
        )
        plan_id = uuid.uuid4()
        details = put_encrypted_json(
            organization=self.north,
            object_uuid=plan_id,
            record_type="training_plan_details",
            schema_version="1.0",
            value={
                "schema_version": "1.0",
                "module_codes": [],
                "suggestion_basis": [],
            },
        )
        plan = TrainingPlan.objects.create(
            id=plan_id,
            organization=self.north,
            worker=worker,
            consent_grant=self.create_active_consent(
                subject_uuid=worker.id,
                purpose=ConsentPurpose.TRAINING,
            ),
            details_record=details,
        )
        with self.assertRaises(ValidationError):
            transition_training(plan, TrainingState.APPROVED, actor=self.reviewer)

    def test_profile_and_condition_changes_stale_readiness_without_worker_action(self) -> None:
        recipient = self.create_recipient()
        old_profile = self.create_profile(recipient, state=ProfileState.PUBLISHED, version=1)
        new_profile = self.create_profile(recipient, state=ProfileState.PUBLISHED, version=2)
        worker = CareWorker.objects.create(
            organization=self.north,
            display_code="Synthetic Worker R-1",
        )
        readiness = create_readiness_record(
            organization=self.north,
            recipient=recipient,
            worker=worker,
            profile_version=old_profile,
            scenario_versions=["1.0"],
            rubric_version="1.0",
            training_plan=None,
            state=ReadinessState.CURRENT,
            review_date=date(2026, 7, 26),
            expires_at=timezone.now() + timedelta(days=30),
            reviewed_by=self.reviewer,
        )
        self.assertEqual(stale_readiness_for_profile_change(new_profile), 1)
        readiness.refresh_from_db()
        self.assertEqual(readiness.state, ReadinessState.STALE)
        details = readiness_record_details(readiness)
        assert details is not None
        self.assertEqual(
            details["condition_change_trigger"],
            "PUBLISHED_PROFILE_CHANGED",
        )
        self.assertNotIn(
            b"PUBLISHED_PROFILE_CHANGED",
            bytes(readiness.details_record.ciphertext),
        )
        current_readiness = create_readiness_record(
            organization=self.north,
            recipient=recipient,
            worker=worker,
            profile_version=new_profile,
            scenario_versions=["1.0"],
            rubric_version="1.0",
            training_plan=None,
            state=ReadinessState.CURRENT,
            review_date=date(2026, 7, 26),
            expires_at=timezone.now() + timedelta(days=30),
            reviewed_by=self.reviewer,
        )
        self.assertEqual(
            mark_readiness_for_change(
                organization=self.north,
                trigger="SYNTHETIC_SAFETY_RULE_CHANGED",
                recipient_id=recipient.id,
            ),
            1,
        )
        current_readiness.refresh_from_db()
        self.assertEqual(current_readiness.state, ReadinessState.REVIEW_REQUIRED)
        self.assertIsNone(current_readiness.worker.user)

    def make_worker(
        self,
        code: str,
        *,
        confirmed: list[str] | None = None,
        organization: object | None = None,
    ) -> CareWorker:
        organization = organization or self.north
        worker_id = uuid.uuid4()
        record = put_encrypted_json(
            organization=organization,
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
            organization=organization,
            display_code=code,
            confirmed_details_record=record,
        )

    def test_assignment_matrix_is_neutral_human_decided_and_never_auto_assigns(self) -> None:
        recipient = self.create_recipient()
        worker_z = self.make_worker("Synthetic Worker Z-9", confirmed=["LANGUAGE_CONFIRMED"])
        worker_a = self.make_worker("Synthetic Worker A-1")
        requirements = [
            {
                "code": "LANGUAGE_CONFIRMED",
                "description": "Customer-confirmed task-relevant language ability.",
                "required": True,
                "source": "SYNTHETIC_CUSTOMER_RECORD",
            }
        ]
        review = create_assignment_review(
            recipient=recipient,
            workers=[worker_z, worker_a],
            requirements=requirements,
            actor=self.reviewer,
            consent_grant=self.create_active_consent(
                subject_uuid=recipient.id,
                purpose=ConsentPurpose.ASSIGNMENT_SUPPORT,
            ),
        )
        matrix = decrypt_json(review.matrix_record)
        self.assertEqual(
            [row["display_code"] for row in matrix["rows"]],
            ["Synthetic Worker A-1", "Synthetic Worker Z-9"],
        )
        self.assertIn("does not rank, assign, reject", matrix["limitations"])
        self.assertEqual(review.decision_code, "")
        for prohibited in ("AUTO_ASSIGN", "AUTO_REJECT"):
            with self.subTest(prohibited=prohibited):
                with self.assertRaises(ValidationError):
                    record_assignment_decision(
                        review,
                        actor=self.reviewer,
                        decision_code=prohibited,
                        reason="Synthetic human explanation.",
                        overrides="",
                        unresolved_risk="",
                        additional_training_required=False,
                    )
        review = record_assignment_decision(
            review,
            actor=self.reviewer,
            decision_code="CONTINUE_HUMAN_DISCUSSION",
            reason="Synthetic evidence is incomplete.",
            overrides="No override.",
            unresolved_risk="A customer reviewer must resolve missing evidence.",
            additional_training_required=True,
        )
        self.assertEqual(review.decided_by, self.reviewer)
        self.assertTrue(review.additional_training_required)

    def test_assignment_rejects_cross_tenant_workers_and_protected_proxies(self) -> None:
        recipient = self.create_recipient()
        south_worker = self.make_worker("Synthetic South Worker", organization=self.south)
        with self.assertRaises(ValidationError):
            create_assignment_review(
                recipient=recipient,
                workers=[south_worker],
                requirements=[],
                actor=self.reviewer,
            )
        worker = self.make_worker("Synthetic North Worker")
        for code in (
            "RACE_PROXY",
            "RELIGION_MATCH",
            "DISABILITY_STATUS",
            "SEX",
            "AGE",
            "PERSONALITY",
            "ACCENT",
        ):
            with self.subTest(code=code):
                with self.assertRaises(ValidationError):
                    create_assignment_review(
                        recipient=recipient,
                        workers=[worker],
                        requirements=[
                            {
                                "code": code,
                                "description": "Prohibited synthetic requirement.",
                                "required": True,
                                "source": "SYNTHETIC",
                            }
                        ],
                        actor=self.reviewer,
                    )

    def test_outcomes_are_encrypted_tenant_local_descriptive_and_unique(self) -> None:
        recipient = self.create_recipient()
        worker = self.make_worker("Synthetic outcome worker")
        assignment = create_assignment_review(
            recipient=recipient,
            workers=[worker],
            requirements=[],
            actor=self.reviewer,
            consent_grant=self.create_active_consent(
                subject_uuid=recipient.id,
                purpose=ConsentPurpose.ASSIGNMENT_SUPPORT,
            ),
        )
        assignment_id = assignment.id
        marker = "SYNTHETIC 30-day descriptive outcome, not causation."
        outcome = add_outcome(
            organization=self.north,
            assignment_uuid=assignment_id,
            category=OutcomeCategory.RETENTION,
            observation_window=ObservationWindow.DAY_30,
            observed_on=date(2026, 7, 26),
            purpose_code=ConsentPurpose.OUTCOME_FOLLOW_UP,
            authority_basis_code="SYNTHETIC_CUSTOMER_AUTHORITY",
            source_code="SYNTHETIC_SUPERVISOR_REPORT",
            source_label=SourceLabel.CARE_WORKER_REPORTED,
            verification_status="UNVERIFIED",
            details=marker,
            reviewer=self.reviewer,
            subject_kind=ConsentSubjectKind.CARE_RECIPIENT,
            subject_uuid=recipient.id,
            consent_grant=self.create_active_consent(
                subject_uuid=recipient.id,
                purpose=ConsentPurpose.OUTCOME_FOLLOW_UP,
            ),
        )
        self.assertEqual(decrypt_json(outcome.details_record)["details"], marker)
        self.assertNotIn(marker.encode(), bytes(outcome.details_record.ciphertext))
        metrics = descriptive_outcome_metrics(self.north)
        self.assertEqual(metrics["denominator"], 1)
        self.assertEqual(metrics["category_counts"], {"RETENTION": 1})
        self.assertIn("correlation does not establish", metrics["caveat"])
        self.assertEqual(descriptive_outcome_metrics(self.south)["denominator"], 0)
        with self.assertRaises(IntegrityError):
            add_outcome(
                organization=self.north,
                assignment_uuid=assignment_id,
                category=OutcomeCategory.RETENTION,
                observation_window=ObservationWindow.DAY_30,
                observed_on=date(2026, 7, 27),
                purpose_code=ConsentPurpose.OUTCOME_FOLLOW_UP,
                authority_basis_code="SYNTHETIC_CUSTOMER_AUTHORITY",
                source_code="SYNTHETIC_SUPERVISOR_REPORT",
                source_label=SourceLabel.CARE_WORKER_REPORTED,
                verification_status="UNVERIFIED",
                details="Synthetic duplicate.",
                reviewer=self.reviewer,
                subject_kind=ConsentSubjectKind.CARE_RECIPIENT,
                subject_uuid=recipient.id,
                consent_grant=outcome.consent_grant,
            )

    def test_outcome_service_rejects_unknown_enums_and_cross_tenant_reviewer(self) -> None:
        recipient = self.create_recipient()
        worker = self.make_worker("Synthetic validated outcome worker")
        assignment = create_assignment_review(
            recipient=recipient,
            workers=[worker],
            requirements=[],
            actor=self.reviewer,
            consent_grant=self.create_active_consent(
                subject_uuid=recipient.id,
                purpose=ConsentPurpose.ASSIGNMENT_SUPPORT,
            ),
        )
        for mutation in (
            {"category": "AUTOMATIC_SUITABILITY"},
            {"observation_window": "NEVER"},
            {"source_label": "PERSONALITY_INFERENCE"},
            {"reviewer": self.south_owner},
        ):
            arguments = {
                "organization": self.north,
                "assignment_uuid": assignment.id,
                "category": OutcomeCategory.RETENTION,
                "observation_window": ObservationWindow.DAY_90,
                "observed_on": date(2026, 7, 26),
                "purpose_code": ConsentPurpose.OUTCOME_FOLLOW_UP,
                "authority_basis_code": "SYNTHETIC_CUSTOMER_AUTHORITY",
                "source_code": "SYNTHETIC_SOURCE",
                "source_label": SourceLabel.CARE_WORKER_REPORTED,
                "verification_status": "UNVERIFIED",
                "details": "Synthetic bounded outcome.",
                "reviewer": self.reviewer,
                "subject_kind": ConsentSubjectKind.CARE_RECIPIENT,
                "subject_uuid": recipient.id,
                **mutation,
            }
            with self.subTest(mutation=mutation):
                with self.assertRaises(ValidationError):
                    add_outcome(**arguments)

    def test_outcome_service_rejects_unknown_and_cross_tenant_assignments(self) -> None:
        north_arguments = {
            "organization": self.north,
            "category": OutcomeCategory.RETENTION,
            "observation_window": ObservationWindow.DAY_90,
            "observed_on": date(2026, 7, 26),
            "purpose_code": ConsentPurpose.OUTCOME_FOLLOW_UP,
            "authority_basis_code": "SYNTHETIC_CUSTOMER_AUTHORITY",
            "source_code": "SYNTHETIC_SOURCE",
            "source_label": SourceLabel.CARE_WORKER_REPORTED,
            "verification_status": "UNVERIFIED",
            "details": "Synthetic bounded outcome.",
            "reviewer": self.reviewer,
            "subject_kind": ConsentSubjectKind.CARE_RECIPIENT,
            "subject_uuid": uuid.uuid4(),
        }
        with self.assertRaisesRegex(ValidationError, "tenant-scoped assignment"):
            add_outcome(assignment_uuid=uuid.uuid4(), **north_arguments)

        south_recipient = self.create_recipient(organization=self.south)
        south_worker = self.make_worker("Synthetic south outcome worker", organization=self.south)
        south_assignment = create_assignment_review(
            recipient=south_recipient,
            workers=[south_worker],
            requirements=[],
            actor=self.south_owner,
            consent_grant=self.create_active_consent(
                organization=self.south,
                subject_uuid=south_recipient.id,
                purpose=ConsentPurpose.ASSIGNMENT_SUPPORT,
                actor=self.south_owner,
            ),
        )
        with self.assertRaisesRegex(ValidationError, "tenant-scoped assignment"):
            add_outcome(assignment_uuid=south_assignment.id, **north_arguments)

    def test_fairness_import_is_aggregate_encrypted_and_minimum_cell_bounded(self) -> None:
        study_id = uuid.uuid4()
        registry = put_encrypted_json(
            organization=self.north,
            object_uuid=study_id,
            record_type="fairness_registry",
            schema_version="1.0",
            value={"schema_version": "1.0", "purpose": "SYNTHETIC_REVIEW"},
        )
        study = FairnessStudy.objects.create(
            id=study_id,
            organization=self.north,
            validation_study_identifier="SYNTHETIC-STUDY-1",
            assessment_version="1.0",
            registry_record=registry,
            reviewer=self.auditor,
        )
        document = synthetic_fairness_document(self.north, study_id=study.id)
        imported = import_fairness_aggregates(
            study,
            document=document,
            actor=self.owner,
        )
        decrypted = decrypt_json(imported.aggregate_record)
        self.assertTrue(decrypted["descriptive_only"])
        self.assertFalse(decrypted["person_level_identifiers_included"])
        self.assertIn("does not prove legal compliance", decrypted["legal_caveat"])
        with self.assertRaises(ValidationError):
            import_fairness_aggregates(
                study,
                document=document,
                actor=self.owner,
                minimum_cell_size=9,
            )
        too_small = synthetic_fairness_document(self.north, study_id=study.id)
        too_small["cells"][0]["total_count"] = 9
        with self.assertRaises(StrictJsonError):
            import_fairness_aggregates(
                study,
                document=too_small,
                actor=self.owner,
            )
