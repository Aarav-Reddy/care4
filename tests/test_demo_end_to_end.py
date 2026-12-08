"""Synthetic end-to-end demonstration and idempotency tests."""

from __future__ import annotations

from django.test import override_settings
from django.urls import reverse

from apps.care_profiles.models import (
    CareRecipient,
    CommunicationStyleProfile,
    CommunicationStyleProfileVersion,
    CommunicationStyleState,
    FamilyRecipientAccess,
    ProfileState,
    SourceLabel,
)
from apps.care_profiles.services import communication_style_payload
from apps.core.demo import delete_demo_data, demo_uuid, seed_demo
from apps.core.presenter import presenter_journey_context
from apps.governance.audit import verify_chain
from apps.governance.exporting import read_privacy_export
from apps.governance.models import ConsentGrant, ConsentPurpose, PrivacyExport, VaultRecord
from apps.governance.services import consent_details_payload
from apps.organizations.models import (
    Organization,
    OrganizationDataKey,
    OrganizationSigningKey,
    Role,
    User,
)
from apps.simulations.models import (
    Assessment,
    CandidateNoticeAcceptance,
    RecipientResultShare,
    ScenarioSet,
    SessionState,
    SimulationSession,
    SyntheticUtterancePlan,
    SyntheticUtterancePlanState,
)
from apps.simulations.services import (
    read_recipient_result_share,
    simulation_turn_response,
    synthetic_utterance_plan_payload,
    verify_signed_package,
)
from apps.workforce.models import (
    AssessmentComparison,
    AssignmentReview,
    CareWorker,
    OutcomeObservation,
    PracticeRetest,
    ReadinessRecord,
    TrainingModuleProgress,
    TrainingPlan,
    TrainingState,
)
from apps.workforce.records import assignment_matrix_details
from apps.workforce.services import readiness_record_details, training_plan_details
from care4.json_tools import strict_json_loads, validate_schema
from tests.domain_support import Care4DomainTestCase


class SyntheticDemoWorkflowTests(Care4DomainTestCase):
    def test_presenter_journey_statuses_fail_closed_without_demo_seed(self) -> None:
        context = presenter_journey_context()
        self.assertEqual(
            {stage["status"] for stage in context["journey_statuses"].values()},
            {"FALLBACK"},
        )

    def test_seed_builds_complete_reviewed_two_tenant_workflow(self) -> None:
        result = seed_demo()
        north = Organization.objects.get(id=demo_uuid("organization:north"))
        south = Organization.objects.get(id=demo_uuid("organization:south"))
        recipient = CareRecipient.objects.get(id=result["recipient_uuid"])
        profile = recipient.profile_versions.get(id=result["profile_uuid"])
        scenario_set = ScenarioSet.objects.get(id=result["scenario_set_uuid"])
        completed = SimulationSession.objects.get(id=result["completed_session_uuid"])
        partial = SimulationSession.objects.get(id=result["partial_session_uuid"])
        utterance_plan = SyntheticUtterancePlan.objects.get(
            id=result["synthetic_utterance_plan_uuid"]
        )
        speech_demo_plan = SyntheticUtterancePlan.objects.get(
            id=result["speech_demo_utterance_plan_uuid"]
        )
        speech_demo = SimulationSession.objects.get(id=result["speech_demo_session_uuid"])
        assessment = Assessment.objects.get(id=result["assessment_uuid"])
        plan = TrainingPlan.objects.get(id=result["training_plan_uuid"])
        readiness = ReadinessRecord.objects.get(id=result["readiness_uuid"])
        assignment = AssignmentReview.objects.get(id=result["assignment_uuid"])
        recipient_result_share = RecipientResultShare.objects.get(
            id=result["recipient_result_share_uuid"]
        )
        self.assertEqual(
            result["recipient_result_share_url"],
            reverse(
                "simulations:recipient_result_detail",
                kwargs={"share_id": recipient_result_share.id},
            ),
        )

        self.assertEqual(result["organizations"], 2)
        self.assertEqual(recipient.organization, north)
        self.assertTrue(north.synthetic_speech_enabled)
        self.assertFalse(south.synthetic_speech_enabled)
        self.assertEqual(profile.state, ProfileState.PUBLISHED)
        self.assertEqual(profile.items.count(), 7)
        self.assertIsNotNone(profile.contribution_consent_grant_id)
        self.assertEqual(
            profile.contribution_consent_grant.purpose,
            ConsentPurpose.PROFILE_CONTRIBUTION,
        )
        self.assertEqual(profile.contribution_consent_grant.subject_uuid, recipient.id)
        self.assertEqual(profile.contribution_consent_grant.organization, north)
        self.assertTrue(
            profile.items.filter(
                source_label=SourceLabel.SPECULATION,
                may_use_for_scenarios=False,
            ).exists()
        )
        self.assertEqual(
            profile.items.filter(conflict_group="DEMO_PREFERENCE_CONFLICT").count(),
            2,
        )
        speech_consent = ConsentGrant.objects.get(
            organization=north,
            subject_uuid=recipient.id,
            purpose=ConsentPurpose.NON_IDENTIFYING_SYNTHETIC_SPEECH_PRESENTATION,
        )
        self.assertEqual(speech_consent.status, "ACTIVE")
        self.assertEqual(speech_consent.authority_status, "ACCEPTED")
        self.assertEqual(
            consent_details_payload(speech_consent)["collection_types"],
            ["SYNTHETIC_SPEECH_CHARACTERISTICS"],
        )
        style = CommunicationStyleProfileVersion.objects.get(
            id=result["communication_style_version_uuid"]
        )
        self.assertEqual(style.state, CommunicationStyleState.PUBLISHED)
        self.assertEqual(style.source_profile_version, profile)
        self.assertEqual(style.consent_grant, speech_consent)
        style_payload = communication_style_payload(style)
        self.assertEqual(style_payload["profile_version"], profile.version_number)
        self.assertEqual(
            style_payload["communication_style_version"],
            style.version_number,
        )
        self.assertEqual(style_payload["speech_pace_category"], "SLOW")
        self.assertEqual(str(style_payload["playback_rate"]), "0.85")
        self.assertEqual(style_payload["initial_response_latency_ms"]["minimum"], 1200)
        self.assertEqual(style_payload["repetition_maximum"], 1)
        self.assertEqual(style_payload["repetition_frequency"], "FREQUENT")
        self.assertEqual(
            style_payload["permitted_repeated_phrases"],
            [
                (
                    "A new request does not clearly fit the available routine, boundary, "
                    "or care-plan information."
                ),
                "The unknowns remain explicit.",
            ],
        )
        self.assertEqual(
            style_payload["permitted_repeated_questions"],
            ["Could you give me a moment?"],
        )
        self.assertEqual(style_payload["forms_of_address"], ["friend"])
        self.assertEqual(style_payload["common_sentence_length"], "SHORT")
        self.assertEqual(style_payload["conversational_turn_length"], "BRIEF")
        self.assertNotIn(
            b"Could you give me a moment?",
            bytes(style.content_record.ciphertext),
        )
        self.assertTrue(
            all(
                provenance["source_label"] == SourceLabel.OBSERVED
                and provenance["may_use_in_simulation"]
                for provenance in style_payload["characteristic_provenance"].values()
            )
        )
        self.assertEqual(scenario_set.state, "PUBLISHED")
        self.assertEqual(scenario_set.instances.count(), 8)
        self.assertEqual(scenario_set.consent_grant.purpose, ConsentPurpose.SCENARIO_USE)
        self.assertEqual(scenario_set.consent_grant.subject_uuid, recipient.id)
        interaction = recipient.routine_interactions.get()
        self.assertEqual(
            interaction.retention_consent_grant.purpose,
            ConsentPurpose.ROUTINE_RETENTION,
        )
        self.assertEqual(interaction.retention_consent_grant.subject_uuid, recipient.id)
        self.assertEqual(completed.state, SessionState.COMPLETED)
        self.assertEqual(partial.state, SessionState.IN_PROGRESS)
        self.assertEqual(speech_demo.state, SessionState.PAUSED)
        self.assertEqual(
            speech_demo.scenario_set.instances.get(ordinal=speech_demo.current_ordinal).category,
            "ORDINARY_ROUTINE_SUPPORT",
        )
        self.assertTrue(partial.accommodation_requested)
        self.assertEqual(utterance_plan.session, partial)
        self.assertEqual(utterance_plan.state, SyntheticUtterancePlanState.CURRENT)
        utterance_payload = synthetic_utterance_plan_payload(
            utterance_plan,
            actor=partial.candidate,
        )
        self.assertEqual(utterance_payload["language"], "en")
        self.assertEqual(str(utterance_payload["rate"]), "0.85")
        self.assertGreaterEqual(utterance_payload["response_latency_ms"], 1200)
        self.assertLessEqual(utterance_payload["response_latency_ms"], 1600)
        self.assertEqual(
            utterance_payload["communication_style_profile_version"],
            style.version_number,
        )
        self.assertEqual(utterance_payload["repetition"]["maximum_repetitions"], 1)
        self.assertEqual(utterance_payload["repetition"]["applied_repetitions"], 0)
        self.assertIsNone(utterance_payload["repetition"]["repeated_text"])
        self.assertEqual(
            utterance_payload["rendered_display_dialogue"],
            utterance_payload["canonical_source_dialogue"],
        )
        speech_demo_payload = synthetic_utterance_plan_payload(
            speech_demo_plan,
            actor=partial.candidate,
        )
        self.assertEqual(speech_demo_payload["repetition"]["applied_repetitions"], 1)
        self.assertEqual(
            speech_demo_payload["repetition"]["repeated_text"],
            "Could you give me a moment?",
        )
        self.assertEqual(
            speech_demo_payload["rendered_display_dialogue"].count("Could you give me a moment?"),
            2,
        )
        self.assertTrue(utterance_payload["disclosure_required"])
        self.activate_client(speech_demo.candidate, north)
        candidate_sessions = self.client.get(reverse("simulations:sessions"))
        self.assertEqual(candidate_sessions.status_code, 200)
        self.assertContains(candidate_sessions, "Ordinary routine support")
        self.assertContains(candidate_sessions, "Paused")
        listed_spotlight = next(
            item for item in candidate_sessions.context["sessions"] if item.id == speech_demo.id
        )
        self.assertEqual(
            listed_spotlight.current_scenario_label,  # type: ignore[attr-defined]
            "Ordinary routine support",
        )
        self.assertEqual(listed_spotlight.state, SessionState.PAUSED)
        resumed_spotlight = self.client.post(
            reverse("simulations:session", kwargs={"session_id": speech_demo.id}),
            {
                "action": "resume",
                "resume-expected_revision": speech_demo.revision,
                "resume-request_token": demo_uuid("test:resume:speech-demo"),
            },
            follow=True,
        )
        self.assertEqual(resumed_spotlight.status_code, 200)
        self.assertContains(resumed_spotlight, "Acknowledge concern")
        self.assertContains(resumed_spotlight, "data-synthetic-speech-controller")
        self.assertNotIn(
            utterance_payload["canonical_source_dialogue"].encode("utf-8"),
            bytes(utterance_plan.content_record.ciphertext),
        )
        self.assertGreater(completed.turns.count(), 0)
        self.assertTrue(assessment.critical_review_required)
        self.assertIsNotNone(assessment.reviewer_id)
        self.assertIsNotNone(assessment.second_reviewer_id)
        self.assertEqual(assessment.second_review_decision, "CONFIRMED")
        self.assertEqual(
            assessment.retention_consent_grant.subject_uuid,
            completed.candidate_id,
        )
        self.assertTrue(assessment.appeals.exists())
        package = assessment.signed_packages.get(id=result["signed_package_uuid"])
        package_payload = verify_signed_package(package)
        self.assertEqual(package_payload["human_review_outcome"], "TRAINING_DISCUSSION")
        self.assertEqual(plan.state, TrainingState.APPROVED)
        self.assertEqual(plan.consent_grant.purpose, ConsentPurpose.TRAINING)
        self.assertEqual(plan.consent_grant.subject_uuid, plan.worker.user_id)
        self.assertEqual(readiness.state, "CURRENT")
        training_details = training_plan_details(plan)
        readiness_details = readiness_record_details(readiness)
        self.assertIsNotNone(training_details)
        self.assertIsNotNone(readiness_details)
        first_turn = completed.turns.select_related("response_record").first()
        assert first_turn is not None
        self.assertIsNotNone(simulation_turn_response(first_turn))
        self.assertNotIn(
            b"ACKNOWLEDGE_CONCERN",
            bytes(first_turn.response_record.ciphertext),
        )
        self.assertIsNotNone(assignment.decided_by_id)
        self.assertEqual(assignment.candidate_workers.count(), 3)
        matrix = assignment_matrix_details(assignment)
        assert matrix is not None
        self.assertEqual(
            [row["display_code"] for row in matrix["rows"]],
            [
                "Demo Care Worker C-201",
                "Demo Care Worker C-202",
                "Demo Care Worker C-203",
            ],
        )
        self.assertNotIn("accommodation", str(matrix).lower())
        self.assertEqual(
            assignment.consent_grant.purpose,
            ConsentPurpose.ASSIGNMENT_SUPPORT,
        )
        self.assertEqual(assignment.consent_grant.subject_uuid, recipient.id)
        self.assertNotIn(assignment.decision_code, {"AUTO_ASSIGN", "AUTO_REJECT"})
        self.assertEqual(
            set(
                OutcomeObservation.objects.filter(
                    organization=north, assignment_uuid=assignment.id
                ).values_list("observation_window", flat=True)
            ),
            {"DAY_30", "DAY_90"},
        )
        self.assertFalse(
            OutcomeObservation.objects.filter(
                organization=north,
                assignment_uuid=assignment.id,
            ).exclude(
                consent_grant__purpose=ConsentPurpose.OUTCOME_FOLLOW_UP,
                consent_grant__subject_kind="CARE_WORKER_CANDIDATE",
                consent_grant__subject_uuid=demo_uuid("user:care-worker-c202"),
                subject_kind="CARE_WORKER_CANDIDATE",
                subject_uuid=demo_uuid("user:care-worker-c202"),
            )
        )
        self.assertFalse(north.routine_interactions.filter(media_record__isnull=False).exists())
        self.assertFalse(
            VaultRecord.objects.filter(
                organization=north,
                record_type__in={
                    "generated_audio",
                    "synthetic_audio",
                    "voice_model",
                    "voiceprint",
                },
            ).exists()
        )
        family_access = FamilyRecipientAccess.objects.get(organization=north)
        self.assertEqual(family_access.recipient, recipient)
        self.assertEqual(family_access.membership.role, "FAMILY_CONTRIBUTOR")
        self.assertTrue(family_access.is_active)
        family_summary = read_recipient_result_share(
            recipient_result_share,
            actor=family_access.membership.user,
        )
        self.assertTrue(family_summary["fictional_data_only"])
        self.assertEqual(
            family_summary["candidate_display_code"],
            "Demo Care Worker C-202",
        )
        self.assertEqual(
            family_summary["training_and_retest"]["training_state"],
            "Completed",
        )
        self.assertEqual(
            family_summary["training_and_retest"]["retest_state"],
            "Completed",
        )
        presenter_context = presenter_journey_context()
        self.assertEqual(presenter_context["result_share"], recipient_result_share)
        self.assertEqual(presenter_context["assignment"], assignment)
        presenter_training = presenter_context["training"]
        self.assertIsNotNone(presenter_training)
        assert presenter_training is not None
        self.assertEqual(
            str(presenter_training.id),
            result["retest_training_plan_uuid"],
        )
        self.assertEqual(presenter_training.state, TrainingState.COMPLETED)
        self.assertEqual(
            presenter_context["assessment"],
            presenter_training.assessment,
        )
        self.assertEqual(
            presenter_training.worker_id,
            demo_uuid("worker:c202"),
        )
        self.assertEqual(
            presenter_context["readiness_report"]["shared_result"]["status"],
            "PASS",
        )
        self.assertTrue(verify_chain(north)["valid"])
        self.assertTrue(
            CareRecipient.objects.filter(
                organization=south, id=demo_uuid("recipient:s301")
            ).exists()
        )
        self.assertFalse(CareRecipient.objects.filter(organization=south, id=recipient.id).exists())

        self.assertEqual(CareWorker.objects.filter(organization=north).count(), 3)
        retest_plan = TrainingPlan.objects.get(id=result["retest_training_plan_uuid"])
        self.assertEqual(retest_plan.state, TrainingState.COMPLETED)
        self.assertTrue(retest_plan.module_progress.exists())
        self.assertFalse(retest_plan.module_progress.exclude(state="REVIEWER_APPROVED").exists())
        retest = PracticeRetest.objects.get(id=result["practice_retest_uuid"])
        self.assertEqual(retest.state, "COMPLETED")
        comparison = AssessmentComparison.objects.get(id=result["retest_comparison_uuid"])
        self.assertEqual(comparison.state, "CURRENT")
        retest_readiness = ReadinessRecord.objects.get(id=result["retest_readiness_uuid"])
        self.assertEqual(retest_readiness.basis_retest, retest)
        self.assertEqual(presenter_context["retest"], retest)
        self.assertEqual(presenter_context["comparison"], comparison)
        self.assertEqual(presenter_context["readiness"], retest_readiness)
        self.assertEqual(presenter_context["readiness"].worker_id, demo_uuid("worker:c202"))
        self.assertEqual(presenter_context["readiness"].training_plan, retest_plan)
        self.assertEqual(
            presenter_context["readiness"].basis_assessment,
            retest.retest_assessment,
        )
        self.assertEqual(
            presenter_context["current_package"],
            recipient_result_share.package,
        )
        self.assertEqual(
            presenter_context["current_package"].assessment_result_version,
            presenter_context["current_package"].assessment.result_version,
        )
        self.assertEqual(
            presenter_context["synthetic_outcome"].assignment_uuid,
            assignment.id,
        )
        self.assertEqual(
            presenter_context["synthetic_outcome"].subject_uuid,
            presenter_training.worker.user_id,
        )
        self.assertEqual(
            presenter_context["synthetic_outcome"].category,
            "FIRST_SHIFT_READINESS",
        )
        self.assertEqual(
            presenter_context["journey_statuses"]["experience"]["status"],
            "AVAILABLE",
        )
        self.assertTrue(
            all(
                stage["status"] == "READY"
                for code, stage in presenter_context["journey_statuses"].items()
                if code != "experience"
            ),
            presenter_context["journey_statuses"],
        )
        incomplete = SimulationSession.objects.get(id=result["incomplete_session_uuid"])
        self.assertEqual(incomplete.state, SessionState.IN_PROGRESS)
        self.assertFalse(Assessment.objects.filter(session=incomplete).exists())

    @override_settings(CARE4_OPERATIONAL_MODE="DEMO")
    def test_presenter_hub_links_use_authorized_traceable_seed_records(self) -> None:
        presenter = User.objects.create_superuser(
            username="synthetic-system-presenter",
            password="Synthetic-only-presenter-password-42!",
        )
        seed_demo()
        north = Organization.objects.get(id=demo_uuid("organization:north"))
        self.activate_client(presenter, north)

        response = self.client.get(reverse("presenter_hub"), REMOTE_ADDR="127.0.0.1")
        self.assertEqual(response.status_code, 200)
        context = response.context
        self.assertIsNotNone(context["current_package"])
        self.assertIsNotNone(context["synthetic_outcome"])
        self.assertEqual(context["readiness"].worker_id, demo_uuid("worker:c202"))
        self.assertEqual(context["readiness"].basis_retest, context["retest"])
        self.assertEqual(context["comparison"].retest, context["retest"])
        self.assertTrue(
            all(stage["status"] == "READY" for stage in context["journey_statuses"].values()),
            context["journey_statuses"],
        )

        linked_paths = (
            reverse(
                "simulations:package",
                kwargs={"package_id": context["current_package"].id},
            ),
            reverse("workforce:outcomes"),
            reverse(
                "workforce:retest_detail",
                kwargs={"retest_id": context["retest"].id},
            ),
            reverse(
                "workforce:comparison_detail",
                kwargs={"comparison_id": context["comparison"].id},
            ),
        )
        for path in linked_paths:
            with self.subTest(path=path):
                self.assertContains(response, f'href="{path}"')
                self.assertEqual(self.client.get(path).status_code, 200)

        system_administrator = self.make_user(
            "synthetic-bounded-system-administrator",
            north,
            Role.SYSTEM_ADMINISTRATOR,
        )
        self.activate_client(system_administrator, north)
        bounded_response = self.client.get(
            reverse("presenter_hub"),
            REMOTE_ADDR="127.0.0.1",
        )
        self.assertEqual(bounded_response.status_code, 200)
        self.assertNotContains(bounded_response, linked_paths[0])
        self.assertNotContains(bounded_response, linked_paths[1])
        self.assertContains(
            bounded_response,
            "Use the authorized presenter profile for governed results and privacy access",
        )

    def test_demo_export_is_schema_valid_encrypted_and_excludes_raw_media(self) -> None:
        result = seed_demo()
        north = Organization.objects.get(id=demo_uuid("organization:north"))
        export = PrivacyExport.objects.get(
            organization=north, subject_uuid=result["recipient_uuid"]
        )
        export_path = self.runtime_root / "exports" / str(north.id) / export.storage_name
        ciphertext = export_path.read_bytes()
        marker = b"During a synthetic routine"
        self.assertNotIn(marker, ciphertext)

        plaintext = read_privacy_export(
            export,
            actor=User.objects.get(username="demo-privacy-north"),
        )
        payload = strict_json_loads(plaintext)
        validate_schema(payload, "privacy_export")
        self.assertFalse(payload["raw_media_included"])
        self.assertNotIn(b"routine_media", plaintext.lower())
        self.assertNotIn(b"synthetic_utterance_plan", plaintext.lower())
        self.assertNotIn(b"Could you give me a moment?", plaintext)
        record_types = {record["record_type"] for record in payload["records"]}
        self.assertTrue(
            {
                "CARE_RECIPIENT_PROFILE",
                "COMMUNICATION_STYLE_PROFILE",
                "PROFILE_SOURCE_ITEM",
                "ROUTINE_INTERACTION_ANNOTATION",
                "ROUTINE_INTERACTION_METADATA",
                "SCENARIO_SET",
                "RECIPIENT_ASSESSMENT_PLAN",
                "AUTHORIZED_REDACTED_RESULT",
                "SUBJECT_CONSENT",
            }.issubset(record_types)
        )
        self.assertFalse(
            record_types
            & {
                "CANDIDATE_PARTICIPATION",
                "CANDIDATE_ASSESSMENT",
                "CANDIDATE_TRAINING",
                "CANDIDATE_RETEST",
                "CANDIDATE_RETEST_COMPARISON",
                "CANDIDATE_READINESS",
                "ASSESSMENT_PACKAGE",
                "TRAINING_PLAN",
                "READINESS_RECORD",
                "ASSIGNMENT_SUPPORT_REVIEW",
                "OUTCOME_OBSERVATION",
            }
        )

    def test_seed_is_idempotent_for_all_persisted_demo_records(self) -> None:
        first = seed_demo()
        north_id = demo_uuid("organization:north")
        tracked_models = (
            CareRecipient,
            CommunicationStyleProfile,
            CommunicationStyleProfileVersion,
            FamilyRecipientAccess,
            ConsentGrant,
            VaultRecord,
            ScenarioSet,
            SimulationSession,
            SyntheticUtterancePlan,
            CandidateNoticeAcceptance,
            Assessment,
            RecipientResultShare,
            TrainingPlan,
            TrainingModuleProgress,
            PracticeRetest,
            AssessmentComparison,
            ReadinessRecord,
            AssignmentReview,
            OutcomeObservation,
            PrivacyExport,
        )
        before = {
            model._meta.label: model.objects.filter(organization_id=north_id).count()
            for model in tracked_models
        }

        second = seed_demo()
        after = {
            model._meta.label: model.objects.filter(organization_id=north_id).count()
            for model in tracked_models
        }

        self.assertEqual(first, second)
        self.assertEqual(before, after)
        current_style = CommunicationStyleProfileVersion.objects.get(
            id=second["communication_style_version_uuid"]
        )
        self.assertEqual(current_style.schema_version, "1.1")
        self.assertEqual(current_style.state, CommunicationStyleState.PUBLISHED)

    def test_demo_deletion_removes_payloads_and_tombstones_organizations(self) -> None:
        result = seed_demo()
        north_id = demo_uuid("organization:north")
        south_id = demo_uuid("organization:south")
        self.assertTrue(VaultRecord.objects.filter(organization_id=north_id).exists())

        deletion = delete_demo_data()

        self.assertEqual(deletion["organizations_tombstoned"], 2)
        for organization_id in (north_id, south_id):
            organization = Organization.objects.get(id=organization_id)
            self.assertFalse(organization.is_active)
            self.assertFalse(organization.synthetic_speech_enabled)
            self.assertTrue(organization.display_name.startswith("Deleted demo organization"))
            self.assertFalse(VaultRecord.objects.filter(organization_id=organization_id).exists())
            self.assertFalse(
                OrganizationDataKey.objects.filter(organization_id=organization_id).exists()
            )
            self.assertFalse(
                OrganizationSigningKey.objects.filter(organization_id=organization_id).exists()
            )
            self.assertTrue(verify_chain(organization)["valid"])
        self.assertFalse(Assessment.objects.filter(id=result["assessment_uuid"]).exists())
        self.assertFalse(
            CommunicationStyleProfileVersion.objects.filter(
                id=result["communication_style_version_uuid"]
            ).exists()
        )
        self.assertFalse(
            SyntheticUtterancePlan.objects.filter(
                id=result["synthetic_utterance_plan_uuid"]
            ).exists()
        )
        self.assertFalse(
            RecipientResultShare.objects.filter(id=result["recipient_result_share_uuid"]).exists()
        )

    def test_demo_reset_reseeds_speech_consent_style_and_plan(self) -> None:
        seed_demo()
        delete_demo_data()

        reset_result = seed_demo()

        north = Organization.objects.get(id=demo_uuid("organization:north"))
        style = CommunicationStyleProfileVersion.objects.get(
            id=reset_result["communication_style_version_uuid"]
        )
        plan = SyntheticUtterancePlan.objects.get(id=reset_result["synthetic_utterance_plan_uuid"])
        self.assertTrue(north.is_active)
        self.assertTrue(north.synthetic_speech_enabled)
        self.assertEqual(style.state, CommunicationStyleState.PUBLISHED)
        self.assertEqual(plan.state, SyntheticUtterancePlanState.CURRENT)
        self.assertTrue(
            ConsentGrant.objects.filter(
                organization=north,
                subject_uuid=style.style_profile.recipient_id,
                purpose=(ConsentPurpose.NON_IDENTIFYING_SYNTHETIC_SPEECH_PRESENTATION),
                status="ACTIVE",
                authority_status="ACCEPTED",
            ).exists()
        )
