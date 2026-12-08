"""Privacy lifecycle checks for encrypted synthetic-speech presentation data."""

from __future__ import annotations

import base64
import json
import logging
import uuid
from unittest import mock

from apps.care_profiles.models import (
    CommunicationStyleProfileVersion,
    CommunicationStyleState,
    ProfileState,
)
from apps.care_profiles.services import communication_style_payload, transition_profile
from apps.core.demo import demo_uuid, seed_demo
from apps.governance.crypto import VaultError
from apps.governance.exporting import (
    delete_export_file,
    generate_privacy_export,
    read_privacy_export,
)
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
from apps.governance.services import (
    create_export_request,
    execute_deletion,
    transition_consent,
)
from apps.organizations.models import Organization, User
from apps.simulations.models import (
    Assessment,
    SyntheticUtterancePlan,
    SyntheticUtterancePlanState,
)
from apps.simulations.services import (
    synthetic_utterance_plan_payload,
    verify_signed_package,
)
from scripts import care4 as operator
from tests.domain_support import Care4DomainTestCase


def _class_result(result: dict[str, object], data_class: str) -> dict[str, object]:
    values = result["class_results"]
    assert isinstance(values, list)
    return next(
        item for item in values if isinstance(item, dict) and item.get("data_class") == data_class
    )


class SyntheticSpeechPrivacyLifecycleTests(Care4DomainTestCase):
    def _seeded(
        self,
    ) -> tuple[
        dict[str, object],
        Organization,
        User,
        CommunicationStyleProfileVersion,
        SyntheticUtterancePlan,
    ]:
        identifiers = seed_demo()
        organization = Organization.objects.get(id=demo_uuid("organization:north"))
        privacy_admin = User.objects.get(username="demo-privacy-north")
        style = CommunicationStyleProfileVersion.objects.get(
            id=uuid.UUID(str(identifiers["communication_style_version_uuid"]))
        )
        plan = SyntheticUtterancePlan.objects.get(
            id=uuid.UUID(str(identifiers["synthetic_utterance_plan_uuid"]))
        )
        return identifiers, organization, privacy_admin, style, plan

    def _approved_deletion(
        self,
        *,
        organization: Organization,
        privacy_admin: User,
        subject_uuid: uuid.UUID,
        data_class: str,
    ) -> DeletionRequest:
        return DeletionRequest.objects.create(
            organization=organization,
            subject_uuid=subject_uuid,
            state=DeletionState.APPROVED,
            requested_classes=[data_class],
            requested_by=privacy_admin,
            reviewed_by=privacy_admin,
        )

    def test_profile_content_deletion_erases_style_and_plan_ciphertext_idempotently(
        self,
    ) -> None:
        identifiers, organization, privacy_admin, style, plan = self._seeded()
        style_record_id = style.content_record_id
        plan_record_id = plan.content_record_id
        south = Organization.objects.get(id=demo_uuid("organization:south"))
        south_record_ids = set(
            VaultRecord.objects.filter(organization=south).values_list("id", flat=True)
        )
        deletion = self._approved_deletion(
            organization=organization,
            privacy_admin=privacy_admin,
            subject_uuid=uuid.UUID(str(identifiers["recipient_uuid"])),
            data_class=DeletionDataClass.PROFILE_CONTENT,
        )

        first = execute_deletion(deletion, actor=privacy_admin)
        repeated = execute_deletion(deletion, actor=privacy_admin)

        self.assertEqual(first, repeated)
        self.assertEqual(first["state"], DeletionState.COMPLETED)
        self.assertEqual(
            _class_result(first, DeletionDataClass.PROFILE_CONTENT)["status"],
            "COMPLETED",
        )
        style.refresh_from_db()
        plan.refresh_from_db()
        self.assertEqual(style.state, CommunicationStyleState.REVOKED)
        self.assertEqual(plan.state, SyntheticUtterancePlanState.REVOKED)
        self.assertEqual(plan.stale_reason_code, "PROFILE_CONTENT_DELETED")
        self.assertIsNone(style.content_record_id)
        self.assertIsNone(plan.content_record_id)
        self.assertFalse(
            VaultRecord.objects.filter(id__in=[style_record_id, plan_record_id]).exists()
        )
        self.assertTrue(CommunicationStyleProfileVersion.objects.filter(id=style.id).exists())
        self.assertTrue(SyntheticUtterancePlan.objects.filter(id=plan.id).exists())
        self.assertEqual(
            set(VaultRecord.objects.filter(organization=south).values_list("id", flat=True)),
            south_record_ids,
        )

    def test_simulation_response_deletion_erases_plan_but_not_source_style(
        self,
    ) -> None:
        identifiers, organization, privacy_admin, style, plan = self._seeded()
        style_record_id = style.content_record_id
        plan_record_id = plan.content_record_id
        deletion = self._approved_deletion(
            organization=organization,
            privacy_admin=privacy_admin,
            subject_uuid=demo_uuid("user:care-worker-c201"),
            data_class=DeletionDataClass.SIMULATION_RESPONSES,
        )

        result = execute_deletion(deletion, actor=privacy_admin)

        self.assertEqual(result["state"], DeletionState.COMPLETED)
        style.refresh_from_db()
        plan.refresh_from_db()
        self.assertEqual(style.state, CommunicationStyleState.PUBLISHED)
        self.assertEqual(style.content_record_id, style_record_id)
        self.assertTrue(VaultRecord.objects.filter(id=style_record_id).exists())
        self.assertEqual(plan.state, SyntheticUtterancePlanState.REVOKED)
        self.assertEqual(plan.stale_reason_code, "SIMULATION_RESPONSES_DELETED")
        self.assertIsNone(plan.content_record_id)
        self.assertFalse(VaultRecord.objects.filter(id=plan_record_id).exists())

    def test_consent_revocation_erases_superseded_style_ciphertext(self) -> None:
        _, _, privacy_admin, style, plan = self._seeded()
        style_record_id = style.content_record_id
        plan_record_id = plan.content_record_id
        CommunicationStyleProfileVersion.objects.filter(id=style.id).update(
            state=CommunicationStyleState.SUPERSEDED
        )
        SyntheticUtterancePlan.objects.filter(id=plan.id).update(
            state=SyntheticUtterancePlanState.STALE,
            stale_reason_code="COMMUNICATION_STYLE_SUPERSEDED",
        )

        transition_consent(
            style.consent_grant,
            ConsentState.REVOKED,
            actor=privacy_admin,
        )

        style.refresh_from_db()
        plan.refresh_from_db()
        self.assertEqual(style.state, CommunicationStyleState.REVOKED)
        self.assertEqual(plan.state, SyntheticUtterancePlanState.REVOKED)
        self.assertEqual(plan.stale_reason_code, "PRESENTATION_CONSENT_REVOKED")
        self.assertIsNone(style.content_record_id)
        self.assertIsNone(plan.content_record_id)
        self.assertFalse(
            VaultRecord.objects.filter(id__in=[style_record_id, plan_record_id]).exists()
        )

    def test_source_profile_revocation_erases_style_and_plan_ciphertext(self) -> None:
        _, _, _, style, plan = self._seeded()
        owner = User.objects.get(username="demo-owner-north")
        style_record_id = style.content_record_id
        plan_record_id = plan.content_record_id

        transition_profile(
            style.source_profile_version,
            ProfileState.REVOKED,
            actor=owner,
        )

        style.refresh_from_db()
        plan.refresh_from_db()
        self.assertEqual(style.state, CommunicationStyleState.REVOKED)
        self.assertEqual(plan.state, SyntheticUtterancePlanState.REVOKED)
        self.assertEqual(plan.stale_reason_code, "SOURCE_PROFILE_REVOKED")
        self.assertIsNone(style.content_record_id)
        self.assertIsNone(plan.content_record_id)
        self.assertFalse(
            VaultRecord.objects.filter(id__in=[style_record_id, plan_record_id]).exists()
        )

    def test_retry_after_vault_failure_does_not_double_count_or_restore_content(
        self,
    ) -> None:
        identifiers, organization, privacy_admin, style, plan = self._seeded()
        style_record_id = style.content_record_id
        plan_record_id = plan.content_record_id
        deletion = self._approved_deletion(
            organization=organization,
            privacy_admin=privacy_admin,
            subject_uuid=uuid.UUID(str(identifiers["recipient_uuid"])),
            data_class=DeletionDataClass.PROFILE_CONTENT,
        )
        from apps.governance import services

        real_delete = services.delete_vault_record
        failed = False

        def fail_style_once(record: VaultRecord) -> None:
            nonlocal failed
            if record.id == style_record_id and not failed:
                failed = True
                raise VaultError("Synthetic retryable vault failure")
            real_delete(record)

        with mock.patch(
            "apps.governance.services.delete_vault_record",
            side_effect=fail_style_once,
        ):
            first = execute_deletion(deletion, actor=privacy_admin)

        self.assertEqual(first["state"], DeletionState.PARTIAL_FAILED)
        first_class = _class_result(first, DeletionDataClass.PROFILE_CONTENT)
        self.assertEqual(first_class["status"], "FAILED_REVIEW_REQUIRED")
        first_count = int(first_class["records_deleted"])
        self.assertGreater(first_count, 0)
        self.assertFalse(VaultRecord.objects.filter(id=plan_record_id).exists())
        self.assertTrue(VaultRecord.objects.filter(id=style_record_id).exists())

        completed = execute_deletion(deletion, actor=privacy_admin)
        repeated = execute_deletion(deletion, actor=privacy_admin)

        self.assertEqual(completed, repeated)
        self.assertEqual(completed["state"], DeletionState.COMPLETED)
        completed_class = _class_result(
            completed,
            DeletionDataClass.PROFILE_CONTENT,
        )
        self.assertEqual(completed_class["status"], "COMPLETED")
        self.assertEqual(int(completed_class["records_deleted"]), first_count + 1)
        style.refresh_from_db()
        plan.refresh_from_db()
        self.assertIsNone(style.content_record_id)
        self.assertIsNone(plan.content_record_id)
        self.assertFalse(
            VaultRecord.objects.filter(id__in=[style_record_id, plan_record_id]).exists()
        )

    def test_style_and_derived_utterance_content_is_excluded_from_outputs(
        self,
    ) -> None:
        identifiers, organization, _, style, plan = self._seeded()
        style_payload = communication_style_payload(style)
        speech_demo_plan = SyntheticUtterancePlan.objects.get(
            id=uuid.UUID(str(identifiers["speech_demo_utterance_plan_uuid"]))
        )
        plan_payload = synthetic_utterance_plan_payload(
            speech_demo_plan,
            actor=speech_demo_plan.session.candidate,
        )
        style_phrase = style_payload["permitted_repeated_questions"][0]
        rendered_utterance = plan_payload["rendered_display_dialogue"]
        markers = (style_phrase, rendered_utterance)

        export = PrivacyExport.objects.get(
            organization=organization,
            subject_uuid=uuid.UUID(str(identifiers["recipient_uuid"])),
        )
        privacy_admin = User.objects.get(username="demo-privacy-north")
        exported_payload = json.loads(
            read_privacy_export(export, actor=privacy_admin).decode("utf-8")
        )
        decoded_export_records = [
            (
                wrapper["record_type"],
                json.loads(
                    base64.urlsafe_b64decode(
                        wrapper["canonical_json_base64url"].encode("ascii")
                    ).decode("utf-8")
                ),
            )
            for wrapper in exported_payload["records"]
        ]
        exported_content = json.dumps(
            decoded_export_records,
            ensure_ascii=False,
            sort_keys=True,
        )
        style_exports = [
            value
            for record_type, value in decoded_export_records
            if record_type == "COMMUNICATION_STYLE_PROFILE"
        ]
        package = Assessment.objects.get(
            id=uuid.UUID(str(identifiers["assessment_uuid"]))
        ).signed_packages.get(id=uuid.UUID(str(identifiers["signed_package_uuid"])))
        signed_package = json.dumps(
            verify_signed_package(package),
            ensure_ascii=False,
            sort_keys=True,
        )
        audit_metadata = json.dumps(
            list(
                organization.audit_events.order_by("sequence").values(
                    "action_code",
                    "object_type",
                    "result_code",
                    "policy_version",
                )
            ),
            sort_keys=True,
        )
        captured_logs: list[tuple[object, ...]] = []

        def capture_log(
            _logger: logging.Logger,
            _level: int,
            message: object,
            args: tuple[object, ...],
            **_kwargs: object,
        ) -> None:
            captured_logs.append((message, *args))

        with mock.patch.object(logging.Logger, "_log", new=capture_log):
            communication_style_payload(style)
            synthetic_utterance_plan_payload(
                speech_demo_plan,
                actor=speech_demo_plan.session.candidate,
            )
        log_text = repr(captured_logs)

        expected_style_export = {
            **style_payload,
            "playback_rate": float(style_payload["playback_rate"]),
        }
        self.assertEqual(style_exports, [expected_style_export])
        self.assertIn(style_phrase, exported_content)
        self.assertNotIn(rendered_utterance, exported_content)
        self.assertNotIn("SYNTHETIC_UTTERANCE_PLAN", exported_content)
        self.assertNotIn("canonical_source_dialogue", exported_content)
        self.assertNotIn("rendered_display_dialogue", exported_content)
        self.assertNotIn('"chunks"', exported_content)

        for marker in markers:
            with self.subTest(marker=marker[:40]):
                self.assertNotIn(marker, signed_package)
                self.assertNotIn(marker, audit_metadata)
                self.assertNotIn(marker, log_text)
                summary, _digest = operator._output_summary(marker.encode("utf-8"))
                self.assertNotIn(marker, summary)

    def test_export_omits_style_when_its_exact_purpose_consent_is_not_effective(
        self,
    ) -> None:
        identifiers, organization, privacy_admin, style, _plan = self._seeded()
        ConsentGrant.objects.filter(
            organization=organization,
            id=style.consent_grant_id,
            purpose=(ConsentPurpose.NON_IDENTIFYING_SYNTHETIC_SPEECH_PRESENTATION),
        ).update(status=ConsentState.EXPIRED)
        export = create_export_request(
            organization,
            subject_kind=ConsentSubjectKind.CARE_RECIPIENT,
            subject_uuid=uuid.UUID(str(identifiers["recipient_uuid"])),
            actor=privacy_admin,
            encrypted=True,
        )
        self.addCleanup(delete_export_file, export)

        generate_privacy_export(export, actor=privacy_admin)
        payload = json.loads(read_privacy_export(export, actor=privacy_admin).decode("utf-8"))

        self.assertNotIn(
            "COMMUNICATION_STYLE_PROFILE",
            {wrapper["record_type"] for wrapper in payload["records"]},
        )
        style.refresh_from_db()
        self.assertIsNotNone(style.content_record_id)
