"""Privacy packages remain within one declared subject's ownership boundary."""

from __future__ import annotations

import base64
import hashlib
import json
import uuid
from datetime import timedelta

from django.core.exceptions import PermissionDenied, ValidationError
from django.urls import reverse
from django.utils import timezone

from apps.care_profiles.models import CareRecipient, ProfileState, SourceLabel
from apps.governance.crypto import put_encrypted_json
from apps.governance.exporting import (
    delete_export_file,
    generate_privacy_export,
    read_privacy_export,
)
from apps.governance.forms import PrivacyExportForm
from apps.governance.models import (
    ConsentPurpose,
    ConsentState,
    ConsentSubjectKind,
    PrivacyExport,
)
from apps.governance.services import create_export_request, transition_consent
from apps.organizations.models import Role, User
from apps.simulations.models import (
    Assessment,
    ScenarioInstance,
    ScenarioSet,
    SessionState,
    SimulationSession,
    SimulationTurn,
    SystemDraftObservation,
)
from apps.simulations.services import (
    accept_candidate_notice,
    request_accommodation,
    simulation_turn_response,
)
from apps.workforce.models import CareWorker, ObservationWindow, OutcomeCategory
from apps.workforce.services import add_outcome, create_assignment_review
from care4.json_tools import canonical_json_bytes
from tests.domain_support import Care4DomainTestCase


def _decoded_records(payload: dict[str, object]) -> list[dict[str, object]]:
    records = payload["records"]
    assert isinstance(records, list)
    decoded: list[dict[str, object]] = []
    for wrapper in records:
        assert isinstance(wrapper, dict)
        encoded = wrapper["canonical_json_base64url"]
        assert isinstance(encoded, str)
        value = json.loads(base64.urlsafe_b64decode(encoded.encode("ascii")))
        assert isinstance(value, dict)
        decoded.append({"record_type": wrapper["record_type"], "value": value})
    return decoded


class SubjectOwnedPrivacyExportTests(Care4DomainTestCase):
    def _completed_candidate_session(
        self,
        *,
        scenario_set: ScenarioSet,
        scenario_instance: ScenarioInstance,
        recipient: CareRecipient,
        candidate: User,
        accommodation_canary: str,
        rationale_canary: str,
        dialogue_canary: str,
    ) -> SimulationSession:
        simulation_grant = self.create_active_consent(
            subject_uuid=recipient.id,
            purpose=ConsentPurpose.SIMULATION,
        )
        participation_grant = self.create_active_consent(
            subject_uuid=candidate.id,
            purpose=ConsentPurpose.CANDIDATE_PARTICIPATION,
        )
        retention_grant = self.create_active_consent(
            subject_uuid=candidate.id,
            purpose=ConsentPurpose.ASSESSMENT_RETENTION,
        )
        session = SimulationSession.objects.create(
            organization=self.north,
            scenario_set=scenario_set,
            recipient=recipient,
            candidate=candidate,
            consent_grant=simulation_grant,
            candidate_participation_consent_grant=participation_grant,
            assessment_retention_consent_grant=retention_grant,
        )
        accept_candidate_notice(session, candidate=candidate, understood=True)
        session.refresh_from_db()
        request_accommodation(
            session,
            candidate=candidate,
            requested_adjustment=accommodation_canary,
        )
        session.refresh_from_db()

        turn_id = uuid.uuid4()
        response_payload = {
            "schema_version": "1.0",
            "action_codes": ["ACKNOWLEDGE_CONCERN"],
            "question_code": None,
            "state_before": "INITIAL",
            "state_after": "COMPLETE",
            "transition_code": "INITIAL:ACKNOWLEDGE_CONCERN",
            "critical_review": False,
        }
        response = put_encrypted_json(
            organization=self.north,
            object_uuid=turn_id,
            record_type="simulation_turn_response",
            schema_version="1.0",
            value=response_payload,
        )
        dialogue = put_encrypted_json(
            organization=self.north,
            object_uuid=turn_id,
            record_type="synthetic_dialogue",
            schema_version="1.0",
            value={
                "schema_version": "1.0",
                "synthetic_response": dialogue_canary,
                "revealed_context_codes": [],
            },
        )
        rationale = put_encrypted_json(
            organization=self.north,
            object_uuid=turn_id,
            record_type="candidate_rationale",
            schema_version="1.0",
            value={"schema_version": "1.0", "text": rationale_canary},
        )
        SimulationTurn.objects.create(
            id=turn_id,
            organization=self.north,
            session=session,
            scenario_instance=scenario_instance,
            sequence=1,
            request_token=uuid.uuid4(),
            response_record=response,
            dialogue_record=dialogue,
            rationale_record=rationale,
        )
        session.state = SessionState.COMPLETED
        session.engine_state = "COMPLETE"
        session.revision = 2
        session.started_at = timezone.now() - timedelta(minutes=2)
        session.completed_at = timezone.now()
        session.save(
            update_fields=(
                "state",
                "engine_state",
                "revision",
                "started_at",
                "completed_at",
                "updated_at",
            )
        )
        return session

    def _generate(
        self,
        *,
        subject_kind: str,
        subject_uuid: uuid.UUID,
    ) -> tuple[PrivacyExport, dict[str, object]]:
        export = create_export_request(
            self.north,
            subject_kind=subject_kind,
            subject_uuid=subject_uuid,
            actor=self.privacy_admin,
            encrypted=True,
        )
        generate_privacy_export(export, actor=self.privacy_admin)
        self.addCleanup(delete_export_file, export)
        payload = json.loads(read_privacy_export(export, actor=self.privacy_admin).decode("utf-8"))
        assert isinstance(payload, dict)
        return export, payload

    def test_recipient_export_excludes_candidate_private_records(self) -> None:
        recipient = self.create_recipient(code="Synthetic Recipient Export Boundary")
        profile = self.create_profile(recipient, state=ProfileState.PUBLISHED)
        scenario_set, scenario_instance = self.create_scenario_set(
            recipient=recipient,
            profile=profile,
        )
        candidate_b = self.make_user(
            "synthetic-export-candidate-b",
            self.north,
            Role.CARE_WORKER,
        )
        private_values = (
            "CANDIDATE-A-ACCOMMODATION-CANARY",
            "CANDIDATE-A-RATIONALE-CANARY",
            "CANDIDATE-B-ACCOMMODATION-CANARY",
            "CANDIDATE-B-RATIONALE-CANARY",
        )
        self._completed_candidate_session(
            scenario_set=scenario_set,
            scenario_instance=scenario_instance,
            recipient=recipient,
            candidate=self.candidate,
            accommodation_canary=private_values[0],
            rationale_canary=private_values[1],
            dialogue_canary="RECIPIENT-DIALOGUE-A",
        )
        self._completed_candidate_session(
            scenario_set=scenario_set,
            scenario_instance=scenario_instance,
            recipient=recipient,
            candidate=candidate_b,
            accommodation_canary=private_values[2],
            rationale_canary=private_values[3],
            dialogue_canary="RECIPIENT-DIALOGUE-B",
        )
        self.create_active_consent(
            subject_uuid=recipient.id,
            purpose=ConsentPurpose.EXPORT,
        )

        _export, payload = self._generate(
            subject_kind=ConsentSubjectKind.CARE_RECIPIENT,
            subject_uuid=recipient.id,
        )

        self.assertEqual(payload["subject_kind"], ConsentSubjectKind.CARE_RECIPIENT)
        self.assertFalse(payload["media_manifest"]["raw_care_recipient_media_included"])
        self.assertFalse(payload["co_subject_manifest"]["unrelated_subject_records_included"])
        decoded = _decoded_records(payload)
        observed_types = {record["record_type"] for record in decoded}
        self.assertFalse(
            observed_types
            & {
                "CANDIDATE_PARTICIPATION",
                "CANDIDATE_ASSESSMENT",
                "CANDIDATE_TRAINING",
                "CANDIDATE_READINESS",
                "ASSESSMENT_PACKAGE",
                "ASSIGNMENT_SUPPORT_REVIEW",
            }
        )
        decoded_text = json.dumps(decoded, sort_keys=True)
        self.assertNotIn(str(self.candidate.id), decoded_text)
        self.assertNotIn(str(candidate_b.id), decoded_text)
        for private_value in private_values:
            self.assertNotIn(private_value, decoded_text)

    def test_candidate_export_is_own_only_and_redacts_co_subject_content(self) -> None:
        recipient = self.create_recipient(code="Synthetic Recipient Co-subject Boundary")
        profile = self.create_profile(recipient, state=ProfileState.PUBLISHED)
        scenario_set, scenario_instance = self.create_scenario_set(
            recipient=recipient,
            profile=profile,
        )
        candidate_b = self.make_user(
            "synthetic-export-candidate-own-only-b",
            self.north,
            Role.CARE_WORKER,
        )
        candidate_a_session = self._completed_candidate_session(
            scenario_set=scenario_set,
            scenario_instance=scenario_instance,
            recipient=recipient,
            candidate=self.candidate,
            accommodation_canary="CANDIDATE-A-OWN-ACCOMMODATION",
            rationale_canary="CANDIDATE-A-PRIVATE-RATIONALE",
            dialogue_canary="RECIPIENT-PRIVATE-DIALOGUE-A",
        )
        candidate_b_session = self._completed_candidate_session(
            scenario_set=scenario_set,
            scenario_instance=scenario_instance,
            recipient=recipient,
            candidate=candidate_b,
            accommodation_canary="CANDIDATE-B-PRIVATE-ACCOMMODATION",
            rationale_canary="CANDIDATE-B-PRIVATE-RATIONALE",
            dialogue_canary="RECIPIENT-PRIVATE-DIALOGUE-B",
        )
        assessment = Assessment.objects.create(
            organization=self.north,
            session=candidate_a_session,
            retention_consent_grant=(candidate_a_session.assessment_retention_consent_grant),
            rubric_version="1.0",
        )
        turn = candidate_a_session.turns.get()
        response_payload = simulation_turn_response(turn)
        assert response_payload is not None
        draft_id = uuid.uuid4()
        draft_record = put_encrypted_json(
            organization=self.north,
            object_uuid=draft_id,
            record_type="system_draft_observation",
            schema_version="1.0",
            value={
                "schema_version": "1.0",
                "draft_id": str(draft_id),
                "organization_id": str(self.north.id),
                "assessment_id": str(assessment.id),
                "session_id": str(candidate_a_session.id),
                "turn_id": str(turn.id),
                "scenario_instance_id": str(turn.scenario_instance_id),
                "criterion_code": "RESPECTS_AUTONOMY",
                "rubric_version": "1.0",
                "structured_evidence": {
                    "action_codes": ["ACKNOWLEDGE_CONCERN"],
                    "state_before": "INITIAL",
                    "state_after": "COMPLETE",
                    "transition_code": "INITIAL:ACKNOWLEDGE_CONCERN",
                    "critical_human_review": False,
                },
                "reason_code": "STRUCTURED_TRANSITION_OBSERVED",
                "explanation": "A deterministic structured transition was observed.",
                "generator_version": "1.0",
                "rule_version": "1.0",
                "source_response_digest": hashlib.sha256(
                    canonical_json_bytes(response_payload)
                ).hexdigest(),
                "uncertainty_and_limitations": [
                    "This draft does not evaluate free text, voice, timing, or accommodation."
                ],
            },
        )
        SystemDraftObservation.objects.create(
            id=draft_id,
            organization=self.north,
            assessment=assessment,
            turn=turn,
            criterion_code="RESPECTS_AUTONOMY",
            rubric_version="1.0",
            generator_version="1.0",
            rule_version="1.0",
            reason_code="STRUCTURED_TRANSITION_OBSERVED",
            draft_record=draft_record,
        )
        self.create_active_consent(
            subject_uuid=self.candidate.id,
            purpose=ConsentPurpose.EXPORT,
        )

        export, payload = self._generate(
            subject_kind=ConsentSubjectKind.CARE_WORKER_CANDIDATE,
            subject_uuid=self.candidate.id,
        )

        self.assertEqual(payload["subject_kind"], ConsentSubjectKind.CARE_WORKER_CANDIDATE)
        export.refresh_from_db()
        self.assertEqual(export.authorized_by, self.privacy_admin)
        export.authorized_by = self.owner
        with self.assertRaises(ValidationError):
            export.save(update_fields=("authorized_by",))
        export.refresh_from_db()
        decoded = _decoded_records(payload)
        participation = [
            record["value"]
            for record in decoded
            if record["record_type"] == "CANDIDATE_PARTICIPATION"
        ]
        self.assertEqual(
            [record["session_id"] for record in participation],
            [str(candidate_a_session.id)],
        )
        self.assertEqual(
            participation[0]["requested_adjustment"],
            "CANDIDATE-A-OWN-ACCOMMODATION",
        )
        self.assertTrue(participation[0]["turns"][0]["rationale_present"])
        assessment_records = [
            record["value"] for record in decoded if record["record_type"] == "CANDIDATE_ASSESSMENT"
        ]
        self.assertEqual(len(assessment_records), 1)
        self.assertEqual(
            assessment_records[0]["system_drafts"][0]["reason_code"],
            "STRUCTURED_TRANSITION_OBSERVED",
        )
        self.assertFalse(assessment_records[0]["system_drafts"][0]["human_free_text_included"])
        decoded_text = json.dumps(decoded, sort_keys=True)
        self.assertNotIn(str(recipient.id), decoded_text)
        self.assertNotIn(str(candidate_b.id), decoded_text)
        self.assertNotIn(str(candidate_b_session.id), decoded_text)
        self.assertNotIn("CANDIDATE-A-PRIVATE-RATIONALE", decoded_text)
        self.assertNotIn("CANDIDATE-B-PRIVATE-ACCOMMODATION", decoded_text)
        self.assertNotIn("CANDIDATE-B-PRIVATE-RATIONALE", decoded_text)
        self.assertNotIn("RECIPIENT-PRIVATE-DIALOGUE-A", decoded_text)
        self.assertNotIn("RECIPIENT-PRIVATE-DIALOGUE-B", decoded_text)

        before = self.north.audit_events.filter(
            action_code="privacy.export_downloaded",
            object_uuid=export.id,
        ).count()
        read_privacy_export(export, actor=self.candidate)
        self.assertEqual(
            self.north.audit_events.filter(
                action_code="privacy.export_downloaded",
                object_uuid=export.id,
                actor_uuid=self.candidate.id,
            ).count(),
            1,
        )
        self.assertEqual(
            self.north.audit_events.filter(
                action_code="privacy.export_downloaded",
                object_uuid=export.id,
            ).count(),
            before + 1,
        )

    def test_requests_are_idempotent_and_export_use_is_actor_authorized(self) -> None:
        recipient = self.create_recipient(code="Synthetic Recipient Idempotent Export")
        self.create_active_consent(
            subject_uuid=recipient.id,
            purpose=ConsentPurpose.EXPORT,
        )
        first = create_export_request(
            self.north,
            subject_kind=ConsentSubjectKind.CARE_RECIPIENT,
            subject_uuid=recipient.id,
            actor=self.privacy_admin,
            encrypted=True,
        )
        second = create_export_request(
            self.north,
            subject_kind=ConsentSubjectKind.CARE_RECIPIENT,
            subject_uuid=recipient.id,
            actor=self.privacy_admin,
            encrypted=True,
        )
        self.assertEqual(first.id, second.id)
        self.assertEqual(len(first.request_fingerprint), 64)

        with self.assertRaises(PermissionDenied):
            generate_privacy_export(first, actor=self.reviewer)
        generate_privacy_export(first, actor=self.privacy_admin)
        self.addCleanup(delete_export_file, first)
        with self.assertRaises(PermissionDenied):
            read_privacy_export(first, actor=self.reviewer)

    def test_each_export_contains_only_outcomes_owned_by_that_subject(self) -> None:
        recipient = self.create_recipient(code="Synthetic Recipient Outcome Export")
        worker = CareWorker.objects.create(
            organization=self.north,
            display_code="Synthetic Candidate Outcome Export",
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
        shared = {
            "organization": self.north,
            "assignment_uuid": assignment.id,
            "category": OutcomeCategory.RETENTION,
            "observation_window": ObservationWindow.FIRST_SHIFT,
            "observed_on": timezone.localdate(),
            "purpose_code": ConsentPurpose.OUTCOME_FOLLOW_UP,
            "authority_basis_code": "SYNTHETIC_AUTHORITY",
            "source_code": "SYNTHETIC_REVIEWER",
            "source_label": SourceLabel.OBSERVED,
            "verification_status": "VERIFIED",
            "reviewer": self.owner,
        }
        recipient_outcome = add_outcome(
            **shared,
            details="Synthetic recipient-owned follow-up.",
            consent_grant=self.create_active_consent(
                subject_uuid=recipient.id,
                purpose=ConsentPurpose.OUTCOME_FOLLOW_UP,
            ),
            subject_kind=ConsentSubjectKind.CARE_RECIPIENT,
            subject_uuid=recipient.id,
        )
        candidate_outcome = add_outcome(
            **shared,
            details="Synthetic candidate-owned follow-up.",
            consent_grant=self.create_active_consent(
                subject_uuid=self.candidate.id,
                purpose=ConsentPurpose.OUTCOME_FOLLOW_UP,
            ),
            subject_kind=ConsentSubjectKind.CARE_WORKER_CANDIDATE,
            subject_uuid=self.candidate.id,
        )
        self.create_active_consent(
            subject_uuid=recipient.id,
            purpose=ConsentPurpose.EXPORT,
        )
        self.create_active_consent(
            subject_uuid=self.candidate.id,
            purpose=ConsentPurpose.EXPORT,
        )

        _recipient_export, recipient_payload = self._generate(
            subject_kind=ConsentSubjectKind.CARE_RECIPIENT,
            subject_uuid=recipient.id,
        )
        _candidate_export, candidate_payload = self._generate(
            subject_kind=ConsentSubjectKind.CARE_WORKER_CANDIDATE,
            subject_uuid=self.candidate.id,
        )

        recipient_outcomes = [
            row["value"]
            for row in _decoded_records(recipient_payload)
            if row["record_type"] == "OUTCOME_OBSERVATION"
        ]
        candidate_outcomes = [
            row["value"]
            for row in _decoded_records(candidate_payload)
            if row["record_type"] == "OUTCOME_OBSERVATION"
        ]
        self.assertEqual(
            [row["outcome_id"] for row in recipient_outcomes],
            [str(recipient_outcome.id)],
        )
        self.assertEqual(
            [row["outcome_id"] for row in candidate_outcomes],
            [str(candidate_outcome.id)],
        )

    def test_export_form_uses_readable_tenant_choices_and_rejects_kind_mismatch(self) -> None:
        recipient = self.create_recipient(code="Synthetic Recipient Readable Choice")
        south_recipient = self.create_recipient(
            organization=self.south,
            code="Synthetic Recipient Other Tenant",
        )
        self.create_active_consent(
            subject_uuid=recipient.id,
            purpose=ConsentPurpose.EXPORT,
        )
        form = PrivacyExportForm(organization=self.north)
        rendered_choices = str(form["subject_uuid"])
        self.assertIn("Recipient — Synthetic Recipient Readable Choice", rendered_choices)
        self.assertIn("Candidate — synthetic-candidate-north", rendered_choices)
        self.assertNotIn("Synthetic Recipient Other Tenant", rendered_choices)
        self.assertNotIn(str(south_recipient.id), rendered_choices)

        self.activate_client(self.privacy_admin, self.north)
        response = self.client.post(
            reverse("governance:export_request"),
            {
                "subject_kind": ConsentSubjectKind.CARE_RECIPIENT,
                "subject_uuid": str(self.candidate.id),
                "acknowledge_sensitive_download": "on",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "selected care recipient is unavailable")
        self.assertFalse(self.north.privacy_exports.filter(subject_uuid=self.candidate.id).exists())

    def test_export_consent_revocation_expires_download_and_allows_new_grant(self) -> None:
        recipient = self.create_recipient(code="Synthetic Recipient Revoked Export")
        grant = self.create_active_consent(
            subject_uuid=recipient.id,
            purpose=ConsentPurpose.EXPORT,
            actor=self.privacy_admin,
        )
        export = create_export_request(
            self.north,
            subject_kind=ConsentSubjectKind.CARE_RECIPIENT,
            subject_uuid=recipient.id,
            actor=self.privacy_admin,
            encrypted=True,
        )
        generate_privacy_export(export, actor=self.privacy_admin)
        self.addCleanup(delete_export_file, export)

        transition_consent(grant, ConsentState.REVOKED, actor=self.privacy_admin)

        export.refresh_from_db()
        self.assertEqual(export.status, "EXPIRED")
        with self.assertRaises(ValidationError):
            read_privacy_export(export, actor=self.privacy_admin)
        replacement_grant = self.create_active_consent(
            subject_uuid=recipient.id,
            purpose=ConsentPurpose.EXPORT,
            actor=self.privacy_admin,
        )
        replacement = create_export_request(
            self.north,
            subject_kind=ConsentSubjectKind.CARE_RECIPIENT,
            subject_uuid=recipient.id,
            actor=self.privacy_admin,
            encrypted=True,
        )
        self.assertNotEqual(replacement.id, export.id)
        self.assertEqual(replacement.consent_grant, replacement_grant)
