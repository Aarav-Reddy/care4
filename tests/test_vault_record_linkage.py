"""Regression tests for encrypted-record parent linkage and swap resistance."""

from __future__ import annotations

import uuid
from datetime import date

from apps.care_profiles.models import (
    ProfileDimension,
    RoutineContext,
    RoutineInteraction,
    SourceLabel,
)
from apps.care_profiles.services import (
    add_profile_item,
    profile_item_payload,
    routine_annotation_payload,
    routine_media_bytes,
)
from apps.governance.crypto import (
    VaultIntegrityError,
    decrypt_linked_json,
    put_encrypted_file,
    put_encrypted_json,
)
from apps.governance.models import ConsentPurpose, VaultRecord
from apps.governance.services import consent_details_payload
from apps.simulations.models import CriterionFinding
from apps.simulations.services import (
    add_finding,
    apply_turn,
    assessment_finding_evidence,
    scenario_instance_payload,
    simulation_turn_dialogue,
    simulation_turn_rationale,
    start_session,
)

from .domain_support import Care4DomainTestCase


class VaultRecordLinkageTests(Care4DomainTestCase):
    def test_generic_linked_decryption_rejects_swaps_and_ciphertext_tampering(self) -> None:
        object_id = uuid.uuid4()
        record = put_encrypted_json(
            organization=self.north,
            object_uuid=object_id,
            record_type="synthetic_linkage_test",
            schema_version="1.0",
            value={"schema_version": "1.0", "value": "Synthetic payload."},
        )
        self.assertEqual(
            decrypt_linked_json(
                record,
                organization_id=self.north.id,
                object_uuid=object_id,
                record_type="synthetic_linkage_test",
                schema_version="1.0",
            )["value"],
            "Synthetic payload.",
        )
        invalid_contexts = (
            {
                "organization_id": self.south.id,
                "object_uuid": object_id,
                "record_type": "synthetic_linkage_test",
                "schema_version": "1.0",
            },
            {
                "organization_id": self.north.id,
                "object_uuid": uuid.uuid4(),
                "record_type": "synthetic_linkage_test",
                "schema_version": "1.0",
            },
            {
                "organization_id": self.north.id,
                "object_uuid": object_id,
                "record_type": "different_type",
                "schema_version": "1.0",
            },
            {
                "organization_id": self.north.id,
                "object_uuid": object_id,
                "record_type": "synthetic_linkage_test",
                "schema_version": "2.0",
            },
        )
        for context in invalid_contexts:
            with self.subTest(context=context), self.assertRaises(VaultIntegrityError):
                decrypt_linked_json(record, **context)

        VaultRecord.objects.filter(id=record.id).update(
            ciphertext=bytes(record.ciphertext) + b"\x00"
        )
        record.refresh_from_db()
        with self.assertRaises(VaultIntegrityError):
            decrypt_linked_json(
                record,
                organization_id=self.north.id,
                object_uuid=object_id,
                record_type="synthetic_linkage_test",
                schema_version="1.0",
            )

    def test_profile_and_consent_accessors_reject_cross_tenant_record_swaps(self) -> None:
        recipient = self.create_recipient()
        profile = self.create_profile(recipient)
        item = add_profile_item(
            profile,
            actor=self.owner,
            dimension=ProfileDimension.ROUTINES,
            source_label=SourceLabel.OBSERVED,
            source_date=date(2026, 7, 26),
            content="Synthetic observed routine.",
            source_reference="Synthetic reviewer note.",
        )
        original_payload = profile_item_payload(item)
        foreign_record = put_encrypted_json(
            organization=self.south,
            object_uuid=item.id,
            record_type="profile_item",
            schema_version="1.0",
            value=original_payload,
        )
        item.content_record = foreign_record
        with self.assertRaises(VaultIntegrityError):
            profile_item_payload(item)

        grant = self.create_active_consent(
            subject_uuid=recipient.id,
            purpose=ConsentPurpose.EXPORT,
        )
        linked_details = grant.details_record
        assert linked_details is not None
        grant.details_record = linked_details
        details = consent_details_payload(grant)
        self.assertEqual(
            details["collection_types"],
            ["EXPORT_PACKAGE"],
        )
        foreign_details = put_encrypted_json(
            organization=self.south,
            object_uuid=grant.id,
            record_type="consent_supporting_details",
            schema_version="1.0",
            value=details,
        )
        grant.details_record = foreign_details
        with self.assertRaises(VaultIntegrityError):
            consent_details_payload(grant)

    def test_routine_accessors_reject_record_swaps(self) -> None:
        recipient = self.create_recipient()
        interaction = RoutineInteraction.objects.create(
            organization=self.north,
            recipient=recipient,
            context=RoutineContext.MORNING_GREETING,
            created_by=self.owner,
        )
        media_plaintext = b"\x1a\x45\xdf\xa3synthetic-media"
        media_record = put_encrypted_file(
            organization=self.north,
            object_uuid=interaction.id,
            record_type="routine_media",
            schema_version="1.0",
            plaintext=media_plaintext,
        )
        interaction.media_record = media_record
        self.assertEqual(routine_media_bytes(interaction), media_plaintext)
        foreign_media = put_encrypted_file(
            organization=self.south,
            object_uuid=interaction.id,
            record_type="routine_media",
            schema_version="1.0",
            plaintext=media_plaintext,
        )
        interaction.media_record = foreign_media
        with self.assertRaises(VaultIntegrityError):
            routine_media_bytes(interaction)

        annotation_payload = {
            "schema_version": "1.0",
            "annotation_id": str(interaction.id),
            "organization_id": str(self.north.id),
            "recipient_pseudonymous_id": str(recipient.id),
            "routine": {"text": "Synthetic greeting.", "source_label": "OBSERVED"},
            "immediately_preceded_by": {
                "text": "Synthetic arrival.",
                "source_label": "OBSERVED",
            },
            "request_made": {
                "text": "Synthetic routine request.",
                "source_label": "OBSERVED",
            },
            "initial_response": {
                "text": "Synthetic observed response.",
                "source_label": "OBSERVED",
            },
            "communication_characteristics": [],
            "helpful_response_tried": None,
            "observed_outcome": None,
            "previously_reported_unhelpful_response": None,
            "effectiveness_observations": [],
            "annotator_pseudonymous_id": str(self.owner.id),
            "observed_at": "2026-07-26T00:00:00Z",
            "media_id": None,
        }
        annotation_record = put_encrypted_json(
            organization=self.north,
            object_uuid=interaction.id,
            record_type="routine_annotation",
            schema_version="1.0",
            value=annotation_payload,
        )
        interaction.annotation_record = annotation_record
        self.assertEqual(
            routine_annotation_payload(interaction)["annotation_id"],
            str(interaction.id),
        )
        swapped_annotation = put_encrypted_json(
            organization=self.north,
            object_uuid=uuid.uuid4(),
            record_type="routine_annotation",
            schema_version="1.0",
            value=annotation_payload,
        )
        interaction.annotation_record = swapped_annotation
        with self.assertRaises(VaultIntegrityError):
            routine_annotation_payload(interaction)

    def test_scenario_turn_and_assessment_accessors_bind_exact_parent_rows(self) -> None:
        scenario_set, scenario = self.create_scenario_set()
        self.assertEqual(
            scenario_instance_payload(scenario)["scenario_instance_id"],
            str(scenario.id),
        )
        south_recipient = self.create_recipient(
            organization=self.south,
            code="Synthetic Recipient South R-201",
        )
        _, south_scenario = self.create_scenario_set(
            recipient=south_recipient,
            actor=self.south_owner,
        )
        scenario.content_record = south_scenario.content_record
        with self.assertRaises(VaultIntegrityError):
            scenario_instance_payload(scenario)

        session, _ = self.create_session()
        started = start_session(session, candidate=self.candidate)
        turn = apply_turn(
            started,
            candidate=self.candidate,
            action_codes=["ACKNOWLEDGE_CONCERN"],
            rationale="Synthetic candidate rationale.",
            request_token=uuid.uuid4(),
            expected_revision=started.revision,
        )
        self.assertEqual(turn.rationale_record.object_uuid, turn.id)
        self.assertEqual(turn.dialogue_record.object_uuid, turn.id)
        self.assertEqual(
            simulation_turn_rationale(turn)["text"],
            "Synthetic candidate rationale.",
        )
        self.assertIn("synthetic_response", simulation_turn_dialogue(turn))
        swapped_dialogue = put_encrypted_json(
            organization=self.north,
            object_uuid=uuid.uuid4(),
            record_type="synthetic_dialogue",
            schema_version="1.0",
            value={
                "schema_version": "1.0",
                "synthetic_response": "Swapped synthetic dialogue.",
                "revealed_context_codes": [],
            },
        )
        turn.dialogue_record = swapped_dialogue
        with self.assertRaises(VaultIntegrityError):
            simulation_turn_dialogue(turn)

        assessment = turn.session.assessment
        finding = add_finding(
            assessment,
            reviewer=self.reviewer,
            criterion_code="RESPECTS_AUTONOMY",
            finding=CriterionFinding.DEMONSTRATED,
            turn=turn,
            observed_action="Synthetic structured acknowledgement.",
            evidence_excerpt="Synthetic bounded excerpt.",
            explanation="Synthetic human reviewer explanation.",
            uncertainty="Synthetic evidence remains representative.",
        )
        self.assertEqual(
            assessment_finding_evidence(finding)["observed_candidate_action"],
            "Synthetic structured acknowledgement.",
        )
        swapped_evidence = put_encrypted_json(
            organization=self.north,
            object_uuid=uuid.uuid4(),
            record_type="assessment_evidence",
            schema_version="1.0",
            value={
                "schema_version": "1.0",
                "observed_candidate_action": "Swapped action.",
                "evidence_excerpt": "",
                "reviewer_explanation": "Synthetic reviewer explanation.",
                "uncertainty_or_missing_information": "",
            },
        )
        finding.evidence_record = swapped_evidence
        with self.assertRaises(VaultIntegrityError):
            assessment_finding_evidence(finding)
