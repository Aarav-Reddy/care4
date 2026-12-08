"""Comprehensive, tenant-scoped privacy deletion tests using synthetic data only."""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from django.test import override_settings
from django.utils import timezone

from apps.care_profiles.models import (
    CommunicationStyleProfileVersion,
    CommunicationStyleState,
    ProfileDimension,
    ProfileItem,
    ProfileState,
    ProfileVersion,
    RoutineCaptureMode,
    RoutineContext,
    RoutineInteraction,
    SourceLabel,
    VerificationStatus,
)
from apps.care_profiles.services import add_profile_item, store_routine_media
from apps.core.demo import demo_uuid, seed_demo
from apps.governance.crypto import (
    decrypt_json,
    safe_vault_path,
)
from apps.governance.file_deletion import finalize_physical_file_deletion
from apps.governance.forms import DeletionRequestForm
from apps.governance.models import (
    ConsentGrant,
    ConsentPurpose,
    ConsentState,
    ConsentSubjectKind,
    DeletionDataClass,
    DeletionRequest,
    DeletionState,
    PrivacyExport,
    VaultRecord,
)
from apps.governance.services import GovernanceTransitionError, execute_deletion
from apps.governance.subject_inventory import RECIPIENT_DELETION_CLASSES
from apps.organizations.models import Organization, User
from apps.simulations.models import (
    Assessment,
    AssessmentAppeal,
    AssessmentFinding,
    RecipientResultShare,
    RecipientResultShareState,
    ScenarioInstance,
    SessionState,
    SignedAssessmentPackage,
    SimulationSession,
    SimulationTurn,
    SyntheticUtterancePlan,
    SyntheticUtterancePlanState,
)
from apps.workforce.models import (
    AssignmentReview,
    CareWorker,
    OutcomeObservation,
    ReadinessRecord,
    ReadinessState,
    TrainingPlan,
)
from care4.json_tools import validate_schema
from tests.domain_support import Care4DomainTestCase


def _class_result(result: dict[str, object], data_class: str) -> dict[str, object]:
    class_results = result["class_results"]
    assert isinstance(class_results, list)
    return next(
        item
        for item in class_results
        if isinstance(item, dict) and item.get("data_class") == data_class
    )


class CanonicalDeletionWorkflowTests(Care4DomainTestCase):
    def _seeded_context(
        self,
    ) -> tuple[dict[str, object], Organization, User, User, uuid.UUID]:
        identifiers = seed_demo()
        organization = Organization.objects.get(id=demo_uuid("organization:north"))
        privacy_admin = User.objects.get(username="demo-privacy-north")
        owner = User.objects.get(username="demo-owner-north")
        recipient_id = uuid.UUID(str(identifiers["recipient_uuid"]))
        return identifiers, organization, privacy_admin, owner, recipient_id

    @override_settings(ROUTINE_RECORDING_ENABLED=True)
    def test_recipient_all_class_deletion_removes_content_and_keeps_minimal_tombstones(
        self,
    ) -> None:
        identifiers, organization, privacy_admin, owner, recipient_id = self._seeded_context()
        organization.recording_enabled = True
        organization.save(update_fields=("recording_enabled",))
        recipient = organization.care_recipients.get(id=recipient_id)
        contribution_consent = ConsentGrant.objects.get(
            organization=organization,
            subject_uuid=recipient_id,
            purpose=ConsentPurpose.PROFILE_CONTRIBUTION,
        )

        draft = ProfileVersion.objects.create(
            organization=organization,
            recipient=recipient,
            contribution_consent_grant=contribution_consent,
            version_number=2,
            state=ProfileState.DRAFT,
            created_by=owner,
        )
        distinctive_item = add_profile_item(
            draft,
            actor=owner,
            dimension=ProfileDimension.OPEN_QUESTION,
            source_label=SourceLabel.FAMILY_REPORTED,
            source_date=date(2026, 7, 27),
            content="SYNTHETIC DELETION MARKER 8f4a7c1b",
            source_reference="Synthetic deletion test source",
            verification_status=VerificationStatus.UNVERIFIED,
        )
        recording_consent = self.create_active_consent(
            organization=organization,
            subject_uuid=recipient_id,
            purpose=ConsentPurpose.ROUTINE_RECORDING,
            actor=privacy_admin,
        )
        media_interaction = RoutineInteraction.objects.create(
            organization=organization,
            recipient=recipient,
            context=RoutineContext.MORNING_GREETING,
            capture_mode=RoutineCaptureMode.AUDIO_RECORDING,
            consent_grant=recording_consent,
            created_by=privacy_admin,
        )
        media_interaction = store_routine_media(
            media_interaction,
            actor=privacy_admin,
            payload=b"OggSsynthetic-comprehensive-deletion-media-padding",
            content_type="audio/ogg",
            filename="synthetic.ogg",
            declared_duration_seconds=8,
            disclosure_visible=True,
            subject_willing=True,
            context_appropriate=True,
            third_parties_authorized=True,
            no_provocation=True,
        )
        media_record_id = media_interaction.media_record_id
        assert media_interaction.media_record is not None
        media_path = safe_vault_path(organization.id, media_interaction.media_record.storage_name)

        partial_session = SimulationSession.objects.get(
            id=uuid.UUID(str(identifiers["partial_session_uuid"]))
        )
        accommodation = partial_session.accommodation_record
        assert accommodation is not None

        target_vault_ids = {
            distinctive_item.content_record_id,
            media_record_id,
            *ProfileItem.objects.filter(profile_version__recipient_id=recipient_id).values_list(
                "content_record_id", flat=True
            ),
            *RoutineInteraction.objects.filter(
                organization=organization, recipient_id=recipient_id
            ).values_list("annotation_record_id", flat=True),
            *ScenarioInstance.objects.filter(
                scenario_set__profile_version__recipient_id=recipient_id
            ).values_list("content_record_id", flat=True),
            *AssignmentReview.objects.filter(recipient_id=recipient_id).values_list(
                "matrix_record_id", flat=True
            ),
            *AssignmentReview.objects.filter(recipient_id=recipient_id).values_list(
                "decision_record_id", flat=True
            ),
            *OutcomeObservation.objects.filter(
                assignment_uuid=uuid.UUID(str(identifiers["assignment_uuid"])),
                subject_kind=ConsentSubjectKind.CARE_RECIPIENT,
                subject_uuid=recipient_id,
            ).values_list("details_record_id", flat=True),
            *ConsentGrant.objects.filter(
                organization=organization, subject_uuid=recipient_id
            ).values_list("details_record_id", flat=True),
            *CommunicationStyleProfileVersion.objects.filter(
                organization=organization,
                source_profile_version__recipient_id=recipient_id,
            ).values_list("content_record_id", flat=True),
            *SyntheticUtterancePlan.objects.filter(
                organization=organization,
                session__recipient_id=recipient_id,
            ).values_list("content_record_id", flat=True),
        }
        target_vault_ids.discard(None)
        candidate_owned_vault_ids = {
            accommodation.id,
            *SimulationTurn.objects.filter(session__recipient_id=recipient_id).values_list(
                "dialogue_record_id", flat=True
            ),
            *SimulationTurn.objects.filter(session__recipient_id=recipient_id).values_list(
                "rationale_record_id", flat=True
            ),
            *AssessmentFinding.objects.filter(
                assessment__session__recipient_id=recipient_id
            ).values_list("evidence_record_id", flat=True),
            *AssessmentAppeal.objects.filter(
                assessment__session__recipient_id=recipient_id
            ).values_list("request_record_id", flat=True),
            *AssessmentAppeal.objects.filter(
                assessment__session__recipient_id=recipient_id
            ).values_list("response_record_id", flat=True),
            *SignedAssessmentPackage.objects.filter(
                assessment__session__recipient_id=recipient_id
            ).values_list("package_record_id", flat=True),
            *RecipientResultShare.objects.filter(recipient_id=recipient_id).values_list(
                "summary_record_id", flat=True
            ),
        }
        candidate_owned_vault_ids.discard(None)
        south = Organization.objects.get(id=demo_uuid("organization:south"))
        south_vault_ids = set(
            VaultRecord.objects.filter(organization=south).values_list("id", flat=True)
        )

        deletion = DeletionRequest.objects.create(
            organization=organization,
            subject_uuid=recipient_id,
            subject_kind=ConsentSubjectKind.CARE_RECIPIENT,
            state=DeletionState.APPROVED,
            requested_classes=list(RECIPIENT_DELETION_CLASSES),
            requested_by=privacy_admin,
            reviewed_by=privacy_admin,
        )
        result = execute_deletion(deletion, actor=privacy_admin)
        repeated = execute_deletion(deletion, actor=privacy_admin)

        self.assertEqual(result, repeated)
        validate_schema(result, "deletion_result")
        self.assertEqual(result["state"], DeletionState.COMPLETED)
        self.assertEqual(
            [item["data_class"] for item in result["class_results"]],
            list(RECIPIENT_DELETION_CLASSES),
        )
        self.assertTrue(
            all(item["status"] in {"COMPLETED", "NOT_FOUND"} for item in result["class_results"])
        )
        self.assertFalse(result["external_backups_deleted_by_application"])
        self.assertTrue(result["retry_safe"])
        self.assertIsNotNone(result["audit_tombstone_event_id"])

        deletion.refresh_from_db()
        self.assertEqual(deletion.state, DeletionState.COMPLETED)
        self.assertIsNotNone(deletion.execution_started_at)
        self.assertIsNotNone(deletion.completed_at)
        result_record = VaultRecord.objects.get(
            organization=organization,
            object_uuid=deletion.id,
            record_type="deletion_result",
        )
        self.assertEqual(decrypt_json(result_record), result)

        self.assertFalse(VaultRecord.objects.filter(id__in=target_vault_ids).exists())
        self.assertEqual(
            VaultRecord.objects.filter(id__in=candidate_owned_vault_ids).count(),
            len(candidate_owned_vault_ids),
        )
        self.assertFalse(media_path.exists())
        self.assertFalse(
            ProfileItem.objects.filter(profile_version__recipient_id=recipient_id).exists()
        )
        self.assertFalse(
            CommunicationStyleProfileVersion.objects.filter(
                organization=organization,
                source_profile_version__recipient_id=recipient_id,
                content_record__isnull=False,
            ).exists()
        )
        self.assertFalse(
            SyntheticUtterancePlan.objects.filter(
                organization=organization,
                session__recipient_id=recipient_id,
                content_record__isnull=False,
            ).exists()
        )
        self.assertFalse(
            CommunicationStyleProfileVersion.objects.filter(
                organization=organization,
                source_profile_version__recipient_id=recipient_id,
            )
            .exclude(state=CommunicationStyleState.REVOKED)
            .exists()
        )
        self.assertFalse(
            SyntheticUtterancePlan.objects.filter(
                organization=organization,
                session__recipient_id=recipient_id,
            )
            .exclude(state=SyntheticUtterancePlanState.REVOKED)
            .exists()
        )
        self.assertTrue(
            ProfileVersion.objects.filter(
                recipient_id=recipient_id, state=ProfileState.REVOKED
            ).exists()
        )
        self.assertFalse(
            RoutineInteraction.objects.filter(
                recipient_id=recipient_id, annotation_record__isnull=False
            ).exists()
        )
        self.assertFalse(
            RoutineInteraction.objects.filter(
                recipient_id=recipient_id, media_record__isnull=False
            ).exists()
        )
        self.assertFalse(
            ScenarioInstance.objects.filter(
                scenario_set__profile_version__recipient_id=recipient_id,
                content_record__isnull=False,
            ).exists()
        )
        self.assertTrue(
            SimulationTurn.objects.filter(session__recipient_id=recipient_id)
            .exclude(response_record__isnull=True)
            .exists()
        )
        self.assertTrue(Assessment.objects.filter(session__recipient_id=recipient_id).exists())
        self.assertFalse(
            RecipientResultShare.objects.filter(
                recipient_id=recipient_id,
                state=RecipientResultShareState.CURRENT,
            ).exists()
        )
        self.assertTrue(RecipientResultShare.objects.filter(recipient_id=recipient_id).exists())
        self.assertTrue(
            TrainingPlan.objects.filter(assessment__session__recipient_id=recipient_id).exists()
        )
        self.assertTrue(
            ReadinessRecord.objects.filter(
                recipient_id=recipient_id,
                state=ReadinessState.REVOKED,
                details_record__isnull=True,
            ).exists()
        )
        assignment = AssignmentReview.objects.get(id=uuid.UUID(str(identifiers["assignment_uuid"])))
        self.assertIsNone(assignment.matrix_record_id)
        self.assertIsNone(assignment.decision_record_id)
        self.assertEqual(assignment.decision_code, "ERASED_BY_VERIFIED_DELETION")
        self.assertFalse(
            OutcomeObservation.objects.filter(
                assignment_uuid=assignment.id,
                subject_kind=ConsentSubjectKind.CARE_RECIPIENT,
                subject_uuid=recipient_id,
            ).exists()
        )
        self.assertTrue(
            PrivacyExport.objects.filter(
                organization=organization,
                subject_uuid=recipient_id,
                status="DELETED",
                storage_name="",
            ).exists()
        )
        self.assertFalse(
            ConsentGrant.objects.filter(
                organization=organization,
                subject_uuid=recipient_id,
                details_record__isnull=False,
            ).exists()
        )
        self.assertFalse(
            ConsentGrant.objects.filter(
                organization=organization,
                subject_uuid=recipient_id,
                status__in=(
                    ConsentState.DRAFT,
                    ConsentState.PENDING_REVIEW,
                    ConsentState.ACTIVE,
                ),
            ).exists()
        )
        self.assertEqual(
            set(VaultRecord.objects.filter(organization=south).values_list("id", flat=True)),
            south_vault_ids,
        )

    def test_user_subject_traverses_worker_simulation_and_assignment_relationships(
        self,
    ) -> None:
        identifiers, organization, privacy_admin, _, recipient_id = self._seeded_context()
        candidate = User.objects.get(username="demo-care-worker-c201")
        worker = CareWorker.objects.get(id=demo_uuid("worker:c201"))
        worker_details_id = worker.confirmed_details_record_id
        profile_record_ids = set(
            ProfileItem.objects.filter(profile_version__recipient_id=recipient_id).values_list(
                "content_record_id", flat=True
            )
        )
        scenario_record_ids = set(
            ScenarioInstance.objects.filter(
                scenario_set__profile_version__recipient_id=recipient_id
            ).values_list("content_record_id", flat=True)
        )
        selected = [
            DeletionDataClass.SIMULATION_RESPONSES,
            DeletionDataClass.ASSESSMENTS,
            DeletionDataClass.ACCOMMODATIONS,
            DeletionDataClass.TRAINING,
            DeletionDataClass.READINESS,
            DeletionDataClass.ASSIGNMENT_SUPPORT,
            DeletionDataClass.OUTCOMES,
            DeletionDataClass.EXPORTS,
        ]
        deletion = DeletionRequest.objects.create(
            organization=organization,
            subject_uuid=candidate.id,
            subject_kind=ConsentSubjectKind.CARE_WORKER_CANDIDATE,
            state=DeletionState.APPROVED,
            requested_classes=selected,
            requested_by=privacy_admin,
            reviewed_by=privacy_admin,
        )

        result = execute_deletion(deletion, actor=privacy_admin)

        self.assertEqual(result["state"], DeletionState.COMPLETED)
        self.assertEqual([item["data_class"] for item in result["class_results"]], selected)
        worker.refresh_from_db()
        self.assertIsNone(worker.confirmed_details_record_id)
        self.assertFalse(VaultRecord.objects.filter(id=worker_details_id).exists())
        self.assertFalse(Assessment.objects.filter(session__candidate=candidate).exists())
        self.assertFalse(TrainingPlan.objects.filter(worker=worker).exists())
        self.assertTrue(
            ReadinessRecord.objects.filter(
                worker=worker,
                state=ReadinessState.REVOKED,
                details_record__isnull=True,
            ).exists()
        )
        assignment = AssignmentReview.objects.get(id=uuid.UUID(str(identifiers["assignment_uuid"])))
        self.assertFalse(assignment.candidate_workers.filter(id=worker.id).exists())
        self.assertEqual(assignment.decision_code, "")
        retained_outcomes = OutcomeObservation.objects.filter(assignment_uuid=assignment.id)
        self.assertTrue(retained_outcomes.exists())
        self.assertFalse(
            retained_outcomes.filter(
                subject_kind=ConsentSubjectKind.CARE_WORKER_CANDIDATE,
                subject_uuid=candidate.id,
            ).exists()
        )
        self.assertTrue(
            retained_outcomes.filter(
                subject_kind=ConsentSubjectKind.CARE_WORKER_CANDIDATE,
                subject_uuid=demo_uuid("user:care-worker-c202"),
            ).exists()
        )
        self.assertTrue(
            SimulationSession.objects.filter(
                candidate=candidate, state=SessionState.INVALIDATED
            ).exists()
        )
        self.assertEqual(
            set(
                ProfileItem.objects.filter(profile_version__recipient_id=recipient_id).values_list(
                    "content_record_id", flat=True
                )
            ),
            profile_record_ids,
        )
        self.assertEqual(
            set(
                ScenarioInstance.objects.filter(
                    scenario_set__profile_version__recipient_id=recipient_id
                ).values_list("content_record_id", flat=True)
            ),
            scenario_record_ids,
        )

    def test_cross_tenant_actor_cannot_execute_or_enumerate_subject_content(
        self,
    ) -> None:
        _, organization, privacy_admin, _, recipient_id = self._seeded_context()
        south_owner = User.objects.get(username="demo-owner-south")
        profile_record_ids = set(
            ProfileItem.objects.filter(profile_version__recipient_id=recipient_id).values_list(
                "content_record_id", flat=True
            )
        )
        deletion = DeletionRequest.objects.create(
            organization=organization,
            subject_uuid=recipient_id,
            state=DeletionState.APPROVED,
            requested_classes=[DeletionDataClass.PROFILE_CONTENT],
            requested_by=privacy_admin,
            reviewed_by=privacy_admin,
        )

        with self.assertRaises(GovernanceTransitionError):
            execute_deletion(deletion, actor=south_owner)

        deletion.refresh_from_db()
        self.assertEqual(deletion.state, DeletionState.APPROVED)
        self.assertEqual(
            set(
                ProfileItem.objects.filter(profile_version__recipient_id=recipient_id).values_list(
                    "content_record_id", flat=True
                )
            ),
            profile_record_ids,
        )


class DeletionFailureAndHoldTests(Care4DomainTestCase):
    def _create_media(self, *, suffix: str) -> tuple[RoutineInteraction, Path]:
        self.north.recording_enabled = True
        self.north.save(update_fields=("recording_enabled",))
        recipient = getattr(self, "_media_recipient", None)
        if recipient is None:
            recipient = self.create_recipient()
            self._media_recipient = recipient
            self._media_consent = self.create_active_consent(
                subject_uuid=recipient.id,
                purpose=ConsentPurpose.ROUTINE_RECORDING,
                actor=self.privacy_admin,
            )
        interaction = RoutineInteraction.objects.create(
            organization=self.north,
            recipient=recipient,
            context=RoutineContext.MORNING_GREETING,
            capture_mode=RoutineCaptureMode.AUDIO_RECORDING,
            consent_grant=self._media_consent,
            created_by=self.privacy_admin,
        )
        interaction = store_routine_media(
            interaction,
            actor=self.privacy_admin,
            payload=f"OggSsynthetic-{suffix}-media-padding".encode(),
            content_type="audio/ogg",
            filename=f"synthetic-{suffix}.ogg",
            declared_duration_seconds=5,
            disclosure_visible=True,
            subject_willing=True,
            context_appropriate=True,
            third_parties_authorized=True,
            no_provocation=True,
        )
        assert interaction.media_record is not None
        return interaction, safe_vault_path(self.north.id, interaction.media_record.storage_name)

    @override_settings(ROUTINE_RECORDING_ENABLED=True)
    def test_partial_filesystem_failure_preserves_counts_and_retry_is_idempotent(
        self,
    ) -> None:
        first_interaction, first_path = self._create_media(suffix="first")
        second_interaction, second_path = self._create_media(suffix="second")
        deletion = DeletionRequest.objects.create(
            organization=self.north,
            subject_uuid=self._media_recipient.id,
            state=DeletionState.APPROVED,
            requested_classes=[DeletionDataClass.ROUTINE_MEDIA],
            requested_by=self.privacy_admin,
            reviewed_by=self.privacy_admin,
        )
        calls = 0

        def fail_second(journal_id: uuid.UUID) -> object:
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("synthetic retryable filesystem failure")
            return finalize_physical_file_deletion(journal_id)

        with mock.patch(
            "apps.governance.services.finalize_physical_file_deletion",
            side_effect=fail_second,
        ):
            first = execute_deletion(deletion, actor=self.privacy_admin)

        first_result = _class_result(first, DeletionDataClass.ROUTINE_MEDIA)
        self.assertEqual(first["state"], DeletionState.PARTIAL_FAILED)
        self.assertEqual(first_result["status"], "FAILED_RETRYABLE")
        self.assertEqual(first_result["records_deleted"], 2)
        self.assertEqual(first_result["files_deleted"], 1)
        self.assertEqual(first_result["safe_error_code"], "DELETE_RETRY_REQUIRED")

        second = execute_deletion(deletion, actor=self.privacy_admin)
        repeated = execute_deletion(deletion, actor=self.privacy_admin)
        second_result = _class_result(second, DeletionDataClass.ROUTINE_MEDIA)
        self.assertEqual(second, repeated)
        self.assertEqual(second["state"], DeletionState.COMPLETED)
        self.assertEqual(second_result["status"], "COMPLETED")
        self.assertEqual(second_result["records_deleted"], 2)
        self.assertEqual(second_result["files_deleted"], 2)
        first_interaction.refresh_from_db()
        second_interaction.refresh_from_db()
        self.assertIsNone(first_interaction.media_record_id)
        self.assertIsNone(second_interaction.media_record_id)
        self.assertFalse(first_path.exists())
        self.assertFalse(second_path.exists())

    @override_settings(ROUTINE_RECORDING_ENABLED=True)
    def test_documented_media_hold_is_reported_and_retried_after_release(self) -> None:
        interaction, path = self._create_media(suffix="held")
        interaction.hold_reason_code = "SYNTHETIC_PRIVACY_HOLD"
        interaction.hold_until = timezone.now() + timedelta(days=1)
        interaction.save(update_fields=("hold_reason_code", "hold_until"))
        deletion = DeletionRequest.objects.create(
            organization=self.north,
            subject_uuid=self._media_recipient.id,
            state=DeletionState.APPROVED,
            requested_classes=[DeletionDataClass.ROUTINE_MEDIA],
            requested_by=self.privacy_admin,
            reviewed_by=self.privacy_admin,
        )

        held = execute_deletion(deletion, actor=self.privacy_admin)

        held_result = _class_result(held, DeletionDataClass.ROUTINE_MEDIA)
        self.assertEqual(held["state"], DeletionState.PARTIAL_FAILED)
        self.assertEqual(held_result["status"], "HELD")
        self.assertEqual(
            held["holds"],
            [
                {
                    "data_class": DeletionDataClass.ROUTINE_MEDIA,
                    "hold_code": "SYNTHETIC_PRIVACY_HOLD",
                    "reviewer_pseudonymous_id": str(self.privacy_admin.id),
                }
            ],
        )
        self.assertTrue(path.exists())
        interaction.refresh_from_db()
        self.assertIsNotNone(interaction.media_record_id)

        interaction.hold_reason_code = ""
        interaction.hold_until = timezone.now() - timedelta(seconds=1)
        interaction.save(update_fields=("hold_reason_code", "hold_until"))
        completed = execute_deletion(deletion, actor=self.privacy_admin)

        self.assertEqual(completed["state"], DeletionState.COMPLETED)
        self.assertEqual(
            _class_result(completed, DeletionDataClass.ROUTINE_MEDIA)["status"],
            "COMPLETED",
        )
        self.assertEqual(completed["holds"], [])
        self.assertFalse(path.exists())


class DeletionRequestFormTests(Care4DomainTestCase):
    def test_form_uses_only_canonical_schema_classes_in_canonical_order(self) -> None:
        recipient = self.create_recipient(code="Synthetic deletion-form recipient")
        selected = list(reversed(RECIPIENT_DELETION_CLASSES))
        form = DeletionRequestForm(
            data={
                "subject_kind": ConsentSubjectKind.CARE_RECIPIENT,
                "subject_uuid": str(recipient.id),
                "request_reason": "Synthetic subject requested this reviewed deletion.",
                "requested_classes": selected,
                "acknowledge_backup_limitation": "on",
                "typed_confirmation": "REQUEST DELETION",
            },
            organization=self.north,
        )

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(
            form.cleaned_data["requested_classes"],
            list(RECIPIENT_DELETION_CLASSES),
        )
        self.assertEqual(
            [value for value, _label in form.fields["requested_classes"].choices],
            list(DeletionDataClass.values),
        )

    def test_form_rejects_legacy_or_duplicate_class_values(self) -> None:
        recipient = self.create_recipient(code="Synthetic invalid deletion-form recipient")
        for selected in (
            ["routine_media"],
            [DeletionDataClass.PROFILE_CONTENT, DeletionDataClass.PROFILE_CONTENT],
            [DeletionDataClass.ASSESSMENTS],
        ):
            with self.subTest(selected=selected):
                form = DeletionRequestForm(
                    data={
                        "subject_kind": ConsentSubjectKind.CARE_RECIPIENT,
                        "subject_uuid": str(recipient.id),
                        "request_reason": "Synthetic deletion test request.",
                        "requested_classes": selected,
                        "acknowledge_backup_limitation": "on",
                        "typed_confirmation": "REQUEST DELETION",
                    },
                    organization=self.north,
                )
                self.assertFalse(form.is_valid())
