"""Encrypted communication-style and deterministic utterance-plan domain tests."""

from __future__ import annotations

import json
import uuid
from copy import deepcopy
from datetime import timedelta
from typing import Any, cast

from django.core.exceptions import ValidationError
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from apps.care_profiles.models import (
    CommunicationStyleProfileVersion,
    CommunicationStyleState,
    ProfileState,
    SourceLabel,
)
from apps.care_profiles.services import (
    COMMUNICATION_CHARACTERISTICS,
    CommunicationStyleError,
    communication_style_payload,
    create_communication_style_version,
    draft_from_published,
    publish_communication_style_version,
    stale_communication_styles_for_profile_change,
    update_communication_style_draft,
)
from apps.governance.crypto import put_encrypted_json
from apps.governance.models import (
    AuditEvent,
    AuthorityStatus,
    ClaimedAuthorityBasis,
    ConsentGrant,
    ConsentPurpose,
    ConsentScopeCode,
    ConsentState,
    VaultRecord,
)
from apps.governance.services import transition_consent
from apps.simulations.models import (
    Assessment,
    SyntheticUtterancePlan,
    SyntheticUtterancePlanState,
)
from apps.simulations.services import (
    SyntheticSpeechUnavailableError,
    apply_turn,
    compile_synthetic_utterance_plan,
    create_current_utterance_plan,
    create_initial_utterance_plan,
    current_utterance_plan_payload,
    initial_utterance_plan_payload,
    pause_session,
    resume_session,
    scenario_instance_payload,
    start_session,
    synthetic_utterance_plan_payload,
)
from care4.json_tools import (
    StrictJsonError,
    canonical_json_bytes,
    validate_schema,
)
from tests.domain_support import Care4DomainTestCase


class SyntheticUtteranceDomainTests(Care4DomainTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.north.synthetic_speech_enabled = True
        self.north.save(update_fields=("synthetic_speech_enabled",))

    def speech_consent(
        self,
        subject_id: uuid.UUID,
        *,
        collection_types: list[str] | None = None,
        grantor_uuid: uuid.UUID | None = None,
    ) -> ConsentGrant:
        grant_id = uuid.uuid4()
        details = put_encrypted_json(
            organization=self.north,
            object_uuid=grant_id,
            record_type="consent_supporting_details",
            schema_version="1.0",
            value={
                "schema_version": "1.0",
                "subject_kind": "CARE_RECIPIENT",
                "collection_types": collection_types or ["SYNTHETIC_SPEECH_CHARACTERISTICS"],
                "retention_terms": {
                    "default_days": 30,
                    "maximum_days": 365,
                    "delete_on_revocation": True,
                    "backup_limitation_acknowledged": True,
                },
                "supporting_details": "Synthetic purpose-specific test details.",
            },
        )
        selected_collections = collection_types or ["SYNTHETIC_SPEECH_CHARACTERISTICS"]
        return ConsentGrant.objects.create(
            id=grant_id,
            organization=self.north,
            subject_uuid=subject_id,
            subject_kind="CARE_RECIPIENT",
            collection_types=selected_collections,
            grantor_uuid=grantor_uuid or self.owner.id,
            notice_version="1.0",
            claimed_authority_basis=(ClaimedAuthorityBasis.CUSTOMER_REVIEWED_REPRESENTATIVE),
            authority_status=AuthorityStatus.ACCEPTED,
            purpose=(ConsentPurpose.NON_IDENTIFYING_SYNTHETIC_SPEECH_PRESENTATION),
            status=ConsentState.ACTIVE,
            scope_code=ConsentScopeCode.PURPOSE_SPECIFIC_MINIMUM,
            effective_at=timezone.now() - timedelta(minutes=1),
            reviewed_by=self.owner,
            details_record=details,
        )

    def style_document(
        self,
        *,
        may_use_fields: bool = True,
        pace: str = "SLOW",
        rate: float = 0.85,
        clause_pause: int = 250,
        sentence_pause: int = 600,
        repetition_frequency: str = "NONE",
        repetition_maximum: int = 0,
        repeated_phrases: list[str] | None = None,
        common_sentence_length: str = "SHORT",
        conversational_turn_length: str = "BRIEF",
        one_instruction_at_a_time: bool = True,
    ) -> dict[str, Any]:
        provenance = {
            name: {
                "source_label": SourceLabel.OBSERVED,
                "verification_state": "VERIFIED",
                "reviewer_pseudonymous_id": str(self.owner.id),
                "may_use_in_simulation": may_use_fields,
            }
            for name in sorted(COMMUNICATION_CHARACTERISTICS)
        }
        return {
            "preferred_language": "en-GB",
            "speech_pace_category": pace,
            "playback_rate": rate,
            "initial_response_latency_ms": {"minimum": 0, "maximum": 0},
            "between_clause_pause_ms": clause_pause,
            "between_sentence_pause_ms": sentence_pause,
            "repetition_frequency": repetition_frequency,
            "repetition_maximum": repetition_maximum,
            "permitted_repeated_phrases": repeated_phrases or [],
            "permitted_repeated_questions": [],
            "preferred_vocabulary": ["tea"],
            "forms_of_address": ["friend"],
            "common_sentence_length": common_sentence_length,
            "observed_unfinished_sentence_pattern": ("Objectively observed unfinished clause."),
            "unfinished_sentence_presentation_mode": "NONE",
            "conversational_turn_length": conversational_turn_length,
            "acknowledgement_phrases": ["All right."],
            "one_instruction_at_a_time": one_instruction_at_a_time,
            "characteristic_provenance": provenance,
            "may_use_in_simulation": True,
        }

    def published_style(
        self,
        session: Any,
        *,
        document: dict[str, Any] | None = None,
        grant: ConsentGrant | None = None,
    ) -> tuple[CommunicationStyleProfileVersion, ConsentGrant]:
        profile = session.scenario_set.profile_version
        grant = grant or self.speech_consent(session.recipient_id)
        style = create_communication_style_version(
            profile,
            actor=self.owner,
            consent_grant=grant,
            document=document or self.style_document(),
        )
        return publish_communication_style_version(
            style,
            reviewer=self.owner,
        ), grant

    def replace_initial_dialogue(self, session: Any, dialogue: str) -> None:
        scenario = session.scenario_set.instances.get(ordinal=session.current_ordinal)
        payload = scenario_instance_payload(scenario)
        payload["initial_state"]["synthetic_dialogue"] = dialogue
        put_encrypted_json(
            organization=self.north,
            object_uuid=scenario.id,
            record_type="scenario_instance",
            schema_version="1.0",
            value=payload,
            expected_revision=scenario.content_record.revision,
        )

    def test_paused_plan_is_exactly_reactivated_without_duplicate_ciphertext(self) -> None:
        session, _turn = self.create_session()
        self.published_style(session)
        session = start_session(session, candidate=self.candidate)
        first_payload = create_initial_utterance_plan(session, actor=self.candidate)
        plan = SyntheticUtterancePlan.objects.get(session=session)
        original_record_id = plan.content_record_id

        session = pause_session(session, candidate=self.candidate)
        plan.refresh_from_db()
        self.assertEqual(plan.state, SyntheticUtterancePlanState.STALE)
        self.assertEqual(plan.stale_reason_code, "SESSION_PAUSED")

        self.activate_client(self.candidate, self.north)
        resumed_page = self.client.post(
            reverse("simulations:session", args=(session.id,)),
            {
                "action": "resume",
                "resume-expected_revision": session.revision,
                "resume-request_token": uuid.uuid4(),
            },
            follow=True,
        )
        self.assertEqual(resumed_page.status_code, 200)
        replay_payload = initial_utterance_plan_payload(session, actor=self.candidate)
        plan.refresh_from_db()
        self.assertEqual(replay_payload, first_payload)
        self.assertEqual(plan.state, SyntheticUtterancePlanState.CURRENT)
        self.assertEqual(plan.stale_reason_code, "")
        self.assertEqual(plan.content_record_id, original_record_id)
        self.assertEqual(SyntheticUtterancePlan.objects.filter(session=session).count(), 1)
        self.assertTrue(
            AuditEvent.objects.filter(
                organization=self.north,
                action_code="synthetic_utterance_plan.reactivated",
                object_uuid=plan.id,
                result_code="SUCCESS",
            ).exists()
        )

    def test_resume_uses_last_turn_and_honors_withdrawn_speech_consent(self) -> None:
        session, _turn = self.create_session(terminal=False)
        _style, grant = self.published_style(session)
        session = start_session(session, candidate=self.candidate)
        create_initial_utterance_plan(session, actor=self.candidate)
        apply_turn(
            session,
            candidate=self.candidate,
            action_codes=["ACKNOWLEDGE_CONCERN"],
            expected_revision=session.revision,
            request_token=uuid.uuid4(),
        )
        session = pause_session(session, candidate=self.candidate)
        session = resume_session(session, candidate=self.candidate)
        expected_dialogue = "The simulated person remains engaged."
        plan = current_utterance_plan_payload(
            session, actor=self.candidate, canonical_source_dialogue=expected_dialogue
        )
        self.assertIsNotNone(plan)
        self.assertIsNone(initial_utterance_plan_payload(session, actor=self.candidate))

        session = pause_session(session, candidate=self.candidate)
        transition_consent(grant, ConsentState.REVOKED, actor=self.privacy_admin)
        session = resume_session(session, candidate=self.candidate)
        self.assertEqual(session.state, "IN_PROGRESS")
        self.assertEqual(session.turns.count(), 1)
        self.assertFalse(
            SyntheticUtterancePlan.objects.filter(
                session=session, state=SyntheticUtterancePlanState.CURRENT
            ).exists()
        )

    def test_only_the_authorized_family_grantor_can_choose_sample_settings(self) -> None:
        from apps.care_profiles.models import FamilyRecipientAccess
        from apps.care_profiles.sample_speech import active_style, may_authorize
        from apps.organizations.models import Role

        session, _ = self.create_session()
        representative = self.make_user("fictional-authority", self.north, Role.FAMILY_CONTRIBUTOR)
        relative = self.make_user("fictional-relative", self.north, Role.FAMILY_CONTRIBUTOR)
        grant = self.speech_consent(session.recipient_id, grantor_uuid=representative.id)
        style, _ = self.published_style(session, grant=grant)
        self.assertTrue(active_style(style))
        self.assertFalse(may_authorize(style, representative))
        for user in (representative, relative):
            FamilyRecipientAccess.objects.create(
                membership=user.memberships.get(organization=self.north),
                recipient=session.recipient,
                organization=self.north,
            )
        self.assertTrue(may_authorize(style, representative))
        self.assertFalse(may_authorize(style, relative))
        self.assertFalse(may_authorize(style, self.south_owner))

    @override_settings(
        CARE4_OPERATIONAL_MODE="TRAINING",
        SAMPLE_VOICE_REVIEW_ENABLED=True,
        ROUTINE_RECORDING_ENABLED=True,
    )
    def test_separate_sample_authorization_review_and_source_withdrawal(self) -> None:
        from unittest.mock import patch

        from apps.care_profiles.models import (
            RecipientSelfAccess,
            RoutineCaptureMode,
            RoutineContext,
        )
        from apps.care_profiles.sample_speech import approved_sample_style, pending_permission
        from apps.care_profiles.services import create_routine_interaction, store_routine_media
        from apps.organizations.models import Role

        self.client.defaults["HTTP_HOST"] = "127.0.0.1"
        defaults = cast(dict[str, Any], self.client.defaults)
        defaults["wsgi.multiprocess"] = False
        multiple: dict[str, Any] = {"wsgi.multiprocess": True}
        unknown: dict[str, Any] = {"wsgi.multiprocess": None}
        session, _ = self.create_session()
        scene = session.scenario_set.instances.get(ordinal=1)
        instance = scenario_instance_payload(scene)
        instance["source_template_id"] = "ordinary_routine_support"
        instance["operational_mode"] = "TRAINING"
        instance["initial_state"]["synthetic_dialogue"] = "Please give me a moment."
        assert scene.content_record is not None
        put_encrypted_json(
            organization=self.north,
            object_uuid=scene.id,
            record_type="scenario_instance",
            schema_version="1.0",
            value=instance,
            expected_revision=scene.content_record.revision,
        )
        type(scene).objects.filter(pk=scene.pk).update(template_id="ordinary_routine_support")
        type(session.scenario_set).objects.filter(pk=session.scenario_set_id).update(
            operational_mode="TRAINING"
        )
        recipient = session.recipient
        recipient.is_demo = False  # Exercise the TRAINING boundary with a synthetic fixture.
        recipient.save(update_fields=("is_demo",))
        self.north.recording_enabled = True
        self.north.save(update_fields=("recording_enabled",))
        style, speech_grant = self.published_style(session)
        session = start_session(session, candidate=self.candidate)
        plan = create_initial_utterance_plan(session, actor=self.candidate)
        voice_url = reverse("simulations:voice_delivery", args=(session.id,))
        subject = self.make_user("fictional-sample-speaker", self.north, Role.RECIPIENT)
        RecipientSelfAccess.objects.create(
            recipient=recipient,
            organization=self.north,
            membership=subject.memberships.get(organization=self.north),
        )
        recording = self.create_active_consent(
            subject_uuid=recipient.id, purpose=ConsentPurpose.ROUTINE_RECORDING
        )
        sample = create_routine_interaction(
            recipient,
            actor=self.owner,
            context=RoutineContext.MORNING_GREETING,
            capture_mode=RoutineCaptureMode.AUDIO_RECORDING,
            recording_consent_grant=recording,
        )
        store_routine_media(
            sample,
            actor=self.owner,
            payload=b"OggSsynthetic-consent-integrity-container",
            content_type="audio/ogg",
            filename="fixture.ogg",
            declared_duration_seconds=2,
            disclosure_visible=True,
            subject_willing=True,
            context_appropriate=True,
            third_parties_authorized=True,
            no_provocation=True,
        )
        url = reverse("care_profiles:sample_voice_review", args=(style.id,))
        self.activate_client(self.candidate, self.north)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.get(voice_url).status_code, 404)
        self.activate_client(subject, self.north)
        self.assertEqual(self.client.get(url, **multiple).status_code, 404)
        self.assertEqual(self.client.get(url, **unknown).status_code, 404)
        with override_settings(SAMPLE_VOICE_REVIEW_ENABLED=False):
            self.assertEqual(self.client.get(url).status_code, 404)
        self.assertContains(self.client.get(url), "Authorize a sample")
        payload = {
            "action": "authorize",
            "sample": sample.id,
            "pronunciation": "NON_RHOTIC",
            "pause": "LONG",
            "articulation": "SOFT_ENDING",
            "authorize": "on",
        }
        self.client.post(url, payload)
        self.assertIsNone(approved_sample_style(style))
        self.activate_client(self.owner, self.north)
        pending = self.client.get(url)
        token = pending.context["permission"]["token"]
        self.assertContains(pending, "Open the authorized sample")
        self.client.post(url, {"action": "review", "heard": "yes", "token": token})
        self.assertIsNone(approved_sample_style(style))
        sample_url = reverse("care_profiles:sample_voice_audio", args=(style.id,))
        self.assertEqual(self.client.get(sample_url).status_code, 404)
        opened = self.client.post(url, {"action": "listen", "token": token}, follow=True)
        self.assertEqual(opened.content, b"OggSsynthetic-consent-integrity-container")
        self.assertEqual(opened.headers["Content-Disposition"], "inline")
        self.assertIn("no-store", opened.headers["Cache-Control"])
        self.client.post(url, {"action": "review", "heard": "yes", "token": token})
        self.assertEqual(approved_sample_style(style), "NON_RHOTIC.LONG.SOFT_ENDING")
        self.activate_client(self.candidate, self.north)
        self.assertEqual(self.client.get(sample_url).status_code, 403)
        self.assertEqual(
            self.client.get(voice_url).json(),
            {"style": "NON_RHOTIC.LONG.SOFT_ENDING", "plan": plan["derivation_id"]},
        )
        self.assertEqual(self.client.get(voice_url, **multiple).status_code, 404)
        self.activate_client(subject, self.north)
        self.client.post(url, {"action": "withdraw"})
        self.assertIsNone(approved_sample_style(style))
        self.activate_client(self.candidate, self.north)
        self.assertEqual(self.client.get(voice_url).status_code, 404)
        self.activate_client(subject, self.north)
        self.client.post(url, payload)
        self.activate_client(self.owner, self.north)
        self.client.post(url, {"action": "review", "heard": "yes", "token": token})
        self.assertIsNone(approved_sample_style(style))
        token = self.client.get(url).context["permission"]["token"]
        self.client.post(url, {"action": "reject", "token": token})
        self.assertIsNone(self.client.get(url).context["permission"])
        self.activate_client(subject, self.north)
        self.client.post(url, payload)
        self.activate_client(self.owner, self.north)
        token = self.client.get(url).context["permission"]["token"]
        self.client.post(url, {"action": "listen", "token": token}, follow=True)
        self.client.post(url, {"action": "review", "heard": "yes", "token": token})
        self.assertIsNotNone(approved_sample_style(style))
        type(recording).objects.filter(pk=recording.pk).update(
            expires_at=timezone.now() - timedelta(seconds=1)
        )
        self.assertIsNone(approved_sample_style(style))
        type(recording).objects.filter(pk=recording.pk).update(expires_at=None)
        self.assertIsNotNone(approved_sample_style(style))
        sample.refresh_from_db()
        media_id = sample.media_record_id
        type(sample).objects.filter(pk=sample.pk).update(media_record=None)
        self.assertIsNone(approved_sample_style(style))
        type(sample).objects.filter(pk=sample.pk).update(media_record_id=media_id)
        self.assertIsNotNone(approved_sample_style(style))
        media = sample.media_record
        assert media is not None
        type(media).objects.filter(pk=media.pk).update(content_digest="0" * 64)
        self.assertIsNone(approved_sample_style(style))
        type(media).objects.filter(pk=media.pk).update(content_digest=media.content_digest)
        self.assertIsNotNone(approved_sample_style(style))
        transition_consent(speech_grant, ConsentState.REVOKED, actor=self.privacy_admin)
        self.assertIsNone(approved_sample_style(style))
        with patch("apps.care_profiles.sample_speech.monotonic", return_value=float("inf")):
            self.assertIsNone(pending_permission(style))

    def test_strict_style_and_plan_schema_rejection_matrix(self) -> None:
        session, _turn = self.create_session()
        style, _grant = self.published_style(session)
        start_session(session, candidate=self.candidate)
        style_payload = communication_style_payload(style)
        plan_payload = create_initial_utterance_plan(
            session,
            actor=self.candidate,
        )
        validate_schema(style_payload, "communication_style_profile")
        validate_schema(plan_payload, "synthetic_utterance_plan")

        def unknown_field(payload: dict[str, Any]) -> None:
            payload["unknown_contract_field"] = True

        def unsupported_style_version(payload: dict[str, Any]) -> None:
            payload["schema_version"] = "2.0"

        def unsupported_plan_version(payload: dict[str, Any]) -> None:
            payload["schema_version"] = "3.0"

        def style_overlong_text(payload: dict[str, Any]) -> None:
            payload["observed_unfinished_sentence_pattern"] = "x" * 501

        def style_low_rate(payload: dict[str, Any]) -> None:
            payload["playback_rate"] = 0.74

        def style_high_rate(payload: dict[str, Any]) -> None:
            payload["playback_rate"] = 1.26

        def style_pause_out_of_bounds(payload: dict[str, Any]) -> None:
            payload["between_sentence_pause_ms"] = 3001

        def style_latency_out_of_bounds(payload: dict[str, Any]) -> None:
            payload["initial_response_latency_ms"]["maximum"] = 10_001

        def style_repetition_out_of_bounds(payload: dict[str, Any]) -> None:
            payload["repetition_maximum"] = 4

        def style_missing_source_label(payload: dict[str, Any]) -> None:
            del payload["characteristic_provenance"]["preferred_language"]["source_label"]

        def style_invalid_source_label(payload: dict[str, Any]) -> None:
            payload["characteristic_provenance"]["preferred_language"]["source_label"] = (
                "MODEL_INFERRED"
            )

        style_cases = {
            "unknown field": unknown_field,
            "unsupported version": unsupported_style_version,
            "overlong text": style_overlong_text,
            "rate below minimum": style_low_rate,
            "rate above maximum": style_high_rate,
            "pause above maximum": style_pause_out_of_bounds,
            "latency above maximum": style_latency_out_of_bounds,
            "repetition above maximum": style_repetition_out_of_bounds,
            "missing source label": style_missing_source_label,
            "invalid source label": style_invalid_source_label,
        }
        for label, mutate in style_cases.items():
            with self.subTest(schema="communication_style_profile", case=label):
                invalid = deepcopy(style_payload)
                mutate(invalid)
                with self.assertRaises(StrictJsonError):
                    validate_schema(invalid, "communication_style_profile")

        def plan_overlong_dialogue(payload: dict[str, Any]) -> None:
            payload["canonical_source_dialogue"] = "x" * 4001

        def plan_overlong_chunk(payload: dict[str, Any]) -> None:
            payload["chunks"][0]["text"] = "x" * 501

        def plan_low_rate(payload: dict[str, Any]) -> None:
            payload["rate"] = 0.74

        def plan_high_rate(payload: dict[str, Any]) -> None:
            payload["rate"] = 1.26

        def plan_pause_out_of_bounds(payload: dict[str, Any]) -> None:
            payload["chunks"][0]["pause_after_ms"] = 3001

        def plan_latency_out_of_bounds(payload: dict[str, Any]) -> None:
            payload["response_latency_ms"] = 10_001

        def plan_repetition_out_of_bounds(payload: dict[str, Any]) -> None:
            payload["repetition"]["applied_repetitions"] = 4

        plan_cases = {
            "unknown field": unknown_field,
            "unsupported version": unsupported_plan_version,
            "overlong dialogue": plan_overlong_dialogue,
            "overlong chunk": plan_overlong_chunk,
            "rate below minimum": plan_low_rate,
            "rate above maximum": plan_high_rate,
            "pause above maximum": plan_pause_out_of_bounds,
            "latency above maximum": plan_latency_out_of_bounds,
            "repetition above maximum": plan_repetition_out_of_bounds,
        }
        for label, mutate in plan_cases.items():
            with self.subTest(schema="synthetic_utterance_plan", case=label):
                invalid = deepcopy(plan_payload)
                mutate(invalid)
                with self.assertRaises(StrictJsonError):
                    validate_schema(invalid, "synthetic_utterance_plan")

    def test_post_creates_rendered_plan_and_following_gets_are_read_only(
        self,
    ) -> None:
        session, _turn = self.create_session()
        self.published_style(session)
        self.activate_client(self.candidate, self.north)
        url = reverse(
            "simulations:session",
            kwargs={"session_id": session.id},
        )

        before_start = self.client.get(url)
        self.assertEqual(before_start.status_code, 200)
        self.assertEqual(SyntheticUtterancePlan.objects.count(), 0)

        start_form = before_start.context["start_form"]
        started = self.client.post(
            url,
            {
                "action": "start",
                "start-expected_revision": start_form["expected_revision"].value(),
                "start-request_token": start_form["request_token"].value(),
            },
        )
        self.assertEqual(started.status_code, 302)
        self.assertEqual(SyntheticUtterancePlan.objects.count(), 1)
        session.refresh_from_db()
        plan = SyntheticUtterancePlan.objects.get(session=session)
        self.assertIsNotNone(plan.content_record)
        plan_record_revision = plan.content_record.revision
        session_revision = session.revision
        plan_count = SyntheticUtterancePlan.objects.count()
        vault_count = VaultRecord.objects.count()
        audit_count = AuditEvent.objects.count()

        first_get = self.client.get(url)
        second_get = self.client.get(url)

        self.assertEqual(first_get.status_code, 200)
        self.assertEqual(second_get.status_code, 200)
        self.assertContains(
            first_get,
            'id="care4-local-synthetic-speech-plan"',
        )
        script_open = '<script id="care4-local-synthetic-speech-plan" type="application/json">'
        wire_text = first_get.content.decode().split(script_open, 1)[1].split("</script>", 1)[0]
        wire_plan = json.loads(wire_text)
        self.assertEqual(wire_plan["rate"], 0.85)
        self.assertEqual(wire_plan["volume"], 1)
        validate_schema(wire_plan, "synthetic_utterance_browser_plan")
        self.assertContains(first_get, plan.derivation_id)
        self.assertContains(first_get, "A synthetic routine begins.")
        plan.refresh_from_db()
        session.refresh_from_db()
        self.assertEqual(SyntheticUtterancePlan.objects.count(), plan_count)
        self.assertEqual(VaultRecord.objects.count(), vault_count)
        self.assertEqual(AuditEvent.objects.count(), audit_count)
        self.assertEqual(plan.content_record.revision, plan_record_revision)
        self.assertEqual(session.revision, session_revision)

    def test_exact_get_is_read_only_and_post_creation_is_deterministic(self) -> None:
        session, _turn = self.create_session()
        self.published_style(
            session,
            document=self.style_document(
                repetition_frequency="FREQUENT",
                repetition_maximum=1,
                repeated_phrases=["A synthetic routine begins."],
            ),
        )
        start_session(session, candidate=self.candidate)
        session.refresh_from_db()
        before = (
            session.state,
            session.revision,
            session.engine_state,
            session.current_ordinal,
            session.turns.count(),
            Assessment.objects.count(),
        )

        self.assertIsNone(initial_utterance_plan_payload(session, actor=self.candidate))
        self.assertEqual(SyntheticUtterancePlan.objects.count(), 0)
        first = create_initial_utterance_plan(session, actor=self.candidate)
        second = create_initial_utterance_plan(session, actor=self.candidate)
        read_only = initial_utterance_plan_payload(
            session,
            actor=self.candidate,
        )

        self.assertEqual(first, second)
        self.assertEqual(read_only, first)
        self.assertEqual(SyntheticUtterancePlan.objects.count(), 1)
        self.assertEqual(first["repetition"]["applied_repetitions"], 0)
        self.assertIsNone(first["repetition"]["repeated_text"])
        self.assertEqual(
            first["rendered_display_dialogue"],
            first["canonical_source_dialogue"],
        )
        session.refresh_from_db()
        self.assertEqual(
            (
                session.state,
                session.revision,
                session.engine_state,
                session.current_ordinal,
                session.turns.count(),
                Assessment.objects.count(),
            ),
            before,
        )
        plan = SyntheticUtterancePlan.objects.get()
        self.assertNotIn(
            b"A synthetic routine begins.",
            bytes(plan.content_record.ciphertext),
        )

    def test_clause_sentence_boundaries_and_short_turn_chunking_are_preserved(
        self,
    ) -> None:
        session, _turn = self.create_session()
        dialogue = "First bounded clause, second bounded sentence. Final bounded question?"
        self.replace_initial_dialogue(session, dialogue)
        self.published_style(session)
        start_session(session, candidate=self.candidate)

        payload = create_current_utterance_plan(
            session,
            canonical_source_dialogue=dialogue,
            actor=self.candidate,
        )

        self.assertEqual(
            [chunk["text"] for chunk in payload["chunks"]],
            [
                "First bounded clause,",
                "second bounded sentence.",
                "Final bounded question?",
            ],
        )
        self.assertEqual(
            [chunk["pause_after_ms"] for chunk in payload["chunks"]],
            [250, 600, 600],
        )
        self.assertEqual(payload["canonical_source_dialogue"], dialogue)
        self.assertEqual(payload["rendered_display_dialogue"], dialogue)

    def test_conversational_categories_change_only_chunk_boundaries(self) -> None:
        dialogue = " ".join(f"word{index:02d}" for index in range(40)) + "."
        brief_session, _turn = self.create_session()
        self.replace_initial_dialogue(brief_session, dialogue)
        self.published_style(brief_session)
        start_session(brief_session, candidate=self.candidate)
        brief = create_current_utterance_plan(
            brief_session,
            canonical_source_dialogue=dialogue,
            actor=self.candidate,
        )

        extended_session, _turn = self.create_session()
        self.replace_initial_dialogue(extended_session, dialogue)
        self.published_style(
            extended_session,
            document=self.style_document(
                common_sentence_length="LONG",
                conversational_turn_length="EXTENDED",
                one_instruction_at_a_time=False,
            ),
        )
        start_session(extended_session, candidate=self.candidate)
        extended = create_current_utterance_plan(
            extended_session,
            canonical_source_dialogue=dialogue,
            actor=self.candidate,
        )

        self.assertGreater(len(brief["chunks"]), len(extended["chunks"]))
        self.assertEqual(brief["canonical_source_dialogue"], dialogue)
        self.assertEqual(extended["canonical_source_dialogue"], dialogue)
        self.assertEqual(brief["rendered_display_dialogue"], dialogue)
        self.assertEqual(extended["rendered_display_dialogue"], dialogue)

    def test_approved_matching_vocabulary_is_a_text_preserving_boundary(
        self,
    ) -> None:
        dialogue = "Please choose the warm tea before we continue with the represented routine."
        allowed_session, _turn = self.create_session()
        self.replace_initial_dialogue(allowed_session, dialogue)
        self.published_style(
            allowed_session,
            document=self.style_document(
                common_sentence_length="LONG",
                conversational_turn_length="EXTENDED",
                one_instruction_at_a_time=False,
            ),
        )
        start_session(allowed_session, candidate=self.candidate)
        allowed = create_current_utterance_plan(
            allowed_session,
            canonical_source_dialogue=dialogue,
            actor=self.candidate,
        )

        neutral_session, _turn = self.create_session()
        self.replace_initial_dialogue(neutral_session, dialogue)
        neutral_document = self.style_document(
            may_use_fields=False,
            common_sentence_length="LONG",
            conversational_turn_length="EXTENDED",
            one_instruction_at_a_time=False,
        )
        neutral_document["characteristic_provenance"]["observed_unfinished_sentence_pattern"][
            "may_use_in_simulation"
        ] = True
        self.published_style(neutral_session, document=neutral_document)
        start_session(neutral_session, candidate=self.candidate)
        neutral = create_current_utterance_plan(
            neutral_session,
            canonical_source_dialogue=dialogue,
            actor=self.candidate,
        )

        self.assertIn("tea", [chunk["text"] for chunk in allowed["chunks"]])
        self.assertEqual(len(neutral["chunks"]), 1)
        self.assertGreater(len(allowed["chunks"]), len(neutral["chunks"]))
        self.assertEqual(allowed["canonical_source_dialogue"], dialogue)
        self.assertEqual(allowed["rendered_display_dialogue"], dialogue)
        self.assertEqual(neutral["rendered_display_dialogue"], dialogue)

    def test_indivisible_plain_text_is_not_changed_by_chunking(self) -> None:
        approved_phrase = "x" * 150
        dialogue = f"Begin {approved_phrase} end."
        session, _turn = self.create_session()
        self.replace_initial_dialogue(session, dialogue)
        document = self.style_document()
        document["preferred_vocabulary"] = [approved_phrase]
        self.published_style(session, document=document)
        start_session(session, candidate=self.candidate)

        payload = create_current_utterance_plan(
            session,
            canonical_source_dialogue=dialogue,
            actor=self.candidate,
        )

        self.assertTrue(payload["chunks"])
        self.assertLessEqual(
            max(len(chunk["text"]) for chunk in payload["chunks"]),
            500,
        )
        self.assertEqual(payload["rendered_display_dialogue"], dialogue)
        self.assertEqual(
            " ".join(chunk["text"] for chunk in payload["chunks"]),
            dialogue,
        )

    def test_repetition_requires_a_whole_phrase_not_a_substring(self) -> None:
        session, _turn = self.create_session()
        self.published_style(
            session,
            document=self.style_document(
                repetition_frequency="FREQUENT",
                repetition_maximum=1,
                repeated_phrases=["he"],
            ),
        )
        start_session(session, candidate=self.candidate)

        payload = create_initial_utterance_plan(session, actor=self.candidate)

        self.assertEqual(payload["repetition"]["applied_repetitions"], 0)
        self.assertIsNone(payload["repetition"]["repeated_text"])
        self.assertEqual(
            payload["rendered_display_dialogue"],
            "A synthetic routine begins.",
        )

    def test_disallowed_characteristics_compile_to_neutral_presentation(self) -> None:
        session, _turn = self.create_session()
        neutral_document = self.style_document(
            may_use_fields=False,
            pace="FAST",
            rate=1.2,
            clause_pause=1500,
            sentence_pause=3000,
            repetition_frequency="FREQUENT",
            repetition_maximum=3,
            repeated_phrases=["A synthetic routine begins."],
        )
        neutral_document["characteristic_provenance"]["observed_unfinished_sentence_pattern"][
            "may_use_in_simulation"
        ] = True
        style, _grant = self.published_style(
            session,
            document=neutral_document,
        )
        start_session(session, candidate=self.candidate)

        payload = create_initial_utterance_plan(session, actor=self.candidate)

        self.assertEqual(payload["language"], "und")
        self.assertEqual(payload["rate"], 1.0)
        self.assertEqual(payload["response_latency_ms"], 0)
        self.assertEqual(payload["repetition"]["frequency"], "NONE")
        self.assertTrue(all(chunk["pause_after_ms"] == 0 for chunk in payload["chunks"]))
        self.assertEqual(
            payload["communication_style_profile_version"],
            style.version_number,
        )

    def test_pace_and_rate_must_be_consistent_and_both_authorized(self) -> None:
        session, _turn = self.create_session()
        grant = self.speech_consent(session.recipient_id)
        with self.assertRaisesMessage(
            CommunicationStyleError,
            "Playback rate is inconsistent",
        ):
            create_communication_style_version(
                session.scenario_set.profile_version,
                actor=self.owner,
                consent_grant=grant,
                document=self.style_document(pace="SLOW", rate=0.91),
            )
        document = self.style_document(pace="SLOW", rate=0.90)
        document["characteristic_provenance"]["speech_pace_category"]["may_use_in_simulation"] = (
            False
        )
        with self.assertRaisesMessage(
            CommunicationStyleError,
            "Playback-rate provenance must inherit speech-pace provenance",
        ):
            create_communication_style_version(
                session.scenario_set.profile_version,
                actor=self.owner,
                consent_grant=grant,
                document=document,
            )
        document["characteristic_provenance"]["playback_rate"]["may_use_in_simulation"] = False
        style = create_communication_style_version(
            session.scenario_set.profile_version,
            actor=self.owner,
            consent_grant=grant,
            document=document,
        )
        publish_communication_style_version(style, reviewer=self.owner)
        start_session(session, candidate=self.candidate)

        payload = create_initial_utterance_plan(session, actor=self.candidate)

        self.assertEqual(payload["rate"], 1.0)

    def test_feature_gate_and_consent_collection_scope_fail_closed(self) -> None:
        session, _turn = self.create_session()
        with self.assertRaisesMessage(
            ValidationError,
            "Consent contains a collection outside its purpose scope",
        ):
            self.speech_consent(
                session.recipient_id,
                collection_types=["STRUCTURED_PROFILE"],
            )
        self.assertFalse(
            ConsentGrant.objects.filter(
                organization=self.north,
                subject_uuid=session.recipient_id,
                purpose=ConsentPurpose.NON_IDENTIFYING_SYNTHETIC_SPEECH_PRESENTATION,
            ).exists()
        )
        self.published_style(session)
        start_session(session, candidate=self.candidate)
        self.north.synthetic_speech_enabled = False
        self.north.save(update_fields=("synthetic_speech_enabled",))
        session.organization.synthetic_speech_enabled = False

        with self.assertRaises(SyntheticSpeechUnavailableError) as raised:
            create_initial_utterance_plan(session, actor=self.candidate)

        self.assertEqual(raised.exception.code, "FEATURE_DISABLED")

    def test_consent_revocation_removes_plan_ciphertext_and_blocks_access(
        self,
    ) -> None:
        session, _turn = self.create_session()
        style, grant = self.published_style(session)
        start_session(session, candidate=self.candidate)
        payload = create_initial_utterance_plan(session, actor=self.candidate)
        plan = SyntheticUtterancePlan.objects.get(derivation_id=payload["derivation_id"])
        plan_record_id = plan.content_record_id
        style_record_id = style.content_record_id

        transition_consent(
            grant,
            ConsentState.REVOKED,
            actor=self.privacy_admin,
        )

        style.refresh_from_db()
        plan.refresh_from_db()
        self.assertEqual(style.state, CommunicationStyleState.REVOKED)
        self.assertEqual(plan.state, SyntheticUtterancePlanState.REVOKED)
        self.assertIsNone(style.content_record_id)
        self.assertIsNone(plan.content_record_id)
        self.assertFalse(
            VaultRecord.objects.filter(id__in=[style_record_id, plan_record_id]).exists()
        )
        with self.assertRaises(SyntheticSpeechUnavailableError) as raised:
            synthetic_utterance_plan_payload(plan, actor=self.candidate)
        self.assertEqual(raised.exception.code, "PLAN_UNAVAILABLE")

    def test_exact_derivation_prevents_latest_or_wrong_dialogue_selection(
        self,
    ) -> None:
        session, _turn = self.create_session()
        self.published_style(session)
        start_session(session, candidate=self.candidate)
        initial = scenario_instance_payload(session.scenario_set.instances.get(ordinal=1))[
            "initial_state"
        ]["synthetic_dialogue"]
        created = create_current_utterance_plan(
            session,
            canonical_source_dialogue=initial,
            actor=self.candidate,
        )

        exact = current_utterance_plan_payload(
            session,
            canonical_source_dialogue=initial,
            actor=self.candidate,
        )

        self.assertEqual(exact, created)
        with self.assertRaises(SyntheticSpeechUnavailableError) as raised:
            current_utterance_plan_payload(
                session,
                canonical_source_dialogue="Not canonical scenario dialogue.",
                actor=self.candidate,
            )
        self.assertEqual(raised.exception.code, "DIALOGUE_NOT_CANONICAL")

    def test_actor_profile_session_and_expired_consent_boundaries_fail_closed(
        self,
    ) -> None:
        session, _turn = self.create_session()
        style, grant = self.published_style(session)
        start_session(session, candidate=self.candidate)
        dialogue = scenario_instance_payload(session.scenario_set.instances.get(ordinal=1))[
            "initial_state"
        ]["synthetic_dialogue"]

        with self.assertRaises(SyntheticSpeechUnavailableError) as wrong_actor:
            create_current_utterance_plan(
                session,
                canonical_source_dialogue=dialogue,
                actor=self.south_owner,
            )
        self.assertEqual(wrong_actor.exception.code, "NOT_AUTHORIZED")

        type(grant).objects.filter(id=grant.id).update(
            expires_at=timezone.now() - timedelta(seconds=1)
        )
        with self.assertRaises(SyntheticSpeechUnavailableError) as expired:
            create_current_utterance_plan(
                session,
                canonical_source_dialogue=dialogue,
                actor=self.candidate,
            )
        self.assertEqual(expired.exception.code, "CONSENT_UNAVAILABLE")

        type(grant).objects.filter(id=grant.id).update(expires_at=None)
        type(style.source_profile_version).objects.filter(
            id=style.source_profile_version_id
        ).update(state=ProfileState.SUPERSEDED)
        with self.assertRaises(SyntheticSpeechUnavailableError) as stale_profile:
            create_current_utterance_plan(
                session,
                canonical_source_dialogue=dialogue,
                actor=self.candidate,
            )
        self.assertEqual(stale_profile.exception.code, "PROFILE_UNAVAILABLE")

        type(style.source_profile_version).objects.filter(
            id=style.source_profile_version_id
        ).update(state=ProfileState.PUBLISHED)
        type(session).objects.filter(id=session.id).update(state="ABANDONED")
        session.refresh_from_db()
        with self.assertRaises(SyntheticSpeechUnavailableError) as ended:
            create_current_utterance_plan(
                session,
                canonical_source_dialogue=dialogue,
                actor=self.candidate,
            )
        self.assertEqual(ended.exception.code, "SESSION_UNAVAILABLE")

    def test_malformed_unicode_is_a_safe_domain_error_before_hashing(self) -> None:
        session, _turn = self.create_session()
        style, _grant = self.published_style(session)
        scenario = session.scenario_set.instances.get(ordinal=1)

        with self.assertRaises(SyntheticSpeechUnavailableError) as raised:
            compile_synthetic_utterance_plan(
                session,
                scenario,
                communication_style_version=style,
                canonical_source_dialogue="\ud800",
                deterministic_seed=1,
                actor=self.candidate,
            )

        self.assertEqual(raised.exception.code, "PRESENTATION_INVALID")

    def test_explicit_seed_is_stable_and_changes_only_authorized_presentation(
        self,
    ) -> None:
        session, _turn = self.create_session()
        document = self.style_document()
        document["initial_response_latency_ms"] = {
            "minimum": 10,
            "maximum": 10_000,
        }
        style, _grant = self.published_style(session, document=document)
        start_session(session, candidate=self.candidate)
        scenario = session.scenario_set.instances.get(ordinal=1)
        dialogue = scenario_instance_payload(scenario)["initial_state"]["synthetic_dialogue"]

        first_plan = compile_synthetic_utterance_plan(
            session,
            scenario,
            communication_style_version=style,
            canonical_source_dialogue=dialogue,
            deterministic_seed=1,
            actor=self.candidate,
        )
        repeated_plan = compile_synthetic_utterance_plan(
            session,
            scenario,
            communication_style_version=style,
            canonical_source_dialogue=dialogue,
            deterministic_seed=1,
            actor=self.candidate,
        )
        second_plan = compile_synthetic_utterance_plan(
            session,
            scenario,
            communication_style_version=style,
            canonical_source_dialogue=dialogue,
            deterministic_seed=2,
            actor=self.candidate,
        )
        first = synthetic_utterance_plan_payload(
            first_plan,
            actor=self.candidate,
        )
        repeated = synthetic_utterance_plan_payload(
            repeated_plan,
            actor=self.candidate,
        )
        second = synthetic_utterance_plan_payload(
            second_plan,
            actor=self.candidate,
        )

        self.assertEqual(first_plan.id, repeated_plan.id)
        self.assertEqual(
            canonical_json_bytes(first),
            canonical_json_bytes(repeated),
        )
        self.assertNotEqual(first["derivation_id"], second["derivation_id"])
        self.assertNotEqual(
            first["response_latency_ms"],
            second["response_latency_ms"],
        )
        self.assertEqual(
            first["canonical_source_dialogue"],
            second["canonical_source_dialogue"],
        )

    def test_payload_binds_source_profile_and_style_versions_separately(self) -> None:
        session, _turn = self.create_session()
        profile = session.scenario_set.profile_version
        grant = self.speech_consent(session.recipient_id)
        first = create_communication_style_version(
            profile,
            actor=self.owner,
            consent_grant=grant,
            document=self.style_document(),
        )
        first = publish_communication_style_version(first, reviewer=self.owner)
        CommunicationStyleProfileVersion.objects.filter(id=first.id).update(
            state=CommunicationStyleState.SUPERSEDED
        )
        type(profile).objects.filter(id=profile.id).update(state=ProfileState.SUPERSEDED)
        replacement_profile = type(profile).objects.create(
            organization=self.north,
            recipient=session.recipient,
            contribution_consent_grant=profile.contribution_consent_grant,
            version_number=7,
            state=ProfileState.PUBLISHED,
            created_by=self.owner,
            published_at=timezone.now(),
        )

        second = create_communication_style_version(
            replacement_profile,
            actor=self.owner,
            consent_grant=grant,
            document=self.style_document(),
        )
        payload = communication_style_payload(second)

        self.assertEqual(payload["profile_version"], 7)
        self.assertEqual(payload["communication_style_version"], 2)

    def test_published_style_revision_creates_a_new_encrypted_draft(self) -> None:
        session, _turn = self.create_session()
        original, _grant = self.published_style(session)
        original_payload = communication_style_payload(original)

        replacement_consent = self.create_active_consent(
            subject_uuid=session.recipient_id,
            purpose=ConsentPurpose.PROFILE_CONTRIBUTION,
            notice_version="revision-1.1",
        )
        profile_draft = draft_from_published(
            session.scenario_set.profile_version,
            actor=self.owner,
            contribution_consent_grant=replacement_consent,
        )
        copied = CommunicationStyleProfileVersion.objects.get(source_profile_version=profile_draft)
        copied_payload = communication_style_payload(copied)

        self.assertEqual(copied.state, CommunicationStyleState.DRAFT)
        self.assertNotEqual(copied.id, original.id)
        self.assertNotEqual(copied.content_record_id, original.content_record_id)
        self.assertEqual(
            copied_payload["profile_version"],
            profile_draft.version_number,
        )
        self.assertEqual(
            copied_payload["communication_style_version"],
            copied.version_number,
        )
        self.assertEqual(
            copied_payload["preferred_language"],
            original_payload["preferred_language"],
        )

        edited = self.style_document(pace="MODERATE", rate=1.0)
        revision = copied.content_record.revision
        update_communication_style_draft(
            copied,
            actor=self.owner,
            document=edited,
            expected_revision=revision,
        )
        copied.refresh_from_db()
        self.assertEqual(
            communication_style_payload(copied)["speech_pace_category"],
            "MODERATE",
        )
        with self.assertRaisesMessage(
            CommunicationStyleError,
            "changed; reload",
        ):
            update_communication_style_draft(
                copied,
                actor=self.owner,
                document=edited,
                expected_revision=revision,
            )

    def test_profile_change_stales_plan_without_erasing_historical_ciphertext(
        self,
    ) -> None:
        session, _turn = self.create_session()
        style, _grant = self.published_style(session)
        start_session(session, candidate=self.candidate)
        payload = create_initial_utterance_plan(session, actor=self.candidate)
        plan = SyntheticUtterancePlan.objects.get(derivation_id=payload["derivation_id"])
        record_id = plan.content_record_id
        replacement_profile = type(style.source_profile_version).objects.create(
            organization=self.north,
            recipient=session.recipient,
            contribution_consent_grant=(style.source_profile_version.contribution_consent_grant),
            version_number=style.source_profile_version.version_number + 1,
            state=ProfileState.PUBLISHED,
            created_by=self.owner,
            published_at=timezone.now(),
        )

        changed = stale_communication_styles_for_profile_change(
            replacement_profile,
            actor_uuid=self.owner.id,
        )

        self.assertEqual(changed, 1)
        style.refresh_from_db()
        plan.refresh_from_db()
        self.assertEqual(style.state, CommunicationStyleState.SUPERSEDED)
        self.assertEqual(plan.state, SyntheticUtterancePlanState.STALE)
        self.assertEqual(plan.content_record_id, record_id)
        self.assertTrue(VaultRecord.objects.filter(id=record_id).exists())
        with self.assertRaises(SyntheticSpeechUnavailableError) as raised:
            synthetic_utterance_plan_payload(plan, actor=self.candidate)
        self.assertEqual(raised.exception.code, "PLAN_UNAVAILABLE")

    def test_plan_content_presence_must_match_revocation_state(self) -> None:
        session, _turn = self.create_session()
        self.published_style(session)
        start_session(session, candidate=self.candidate)
        payload = create_initial_utterance_plan(session, actor=self.candidate)
        plan = SyntheticUtterancePlan.objects.get(derivation_id=payload["derivation_id"])

        plan.content_record = None
        with self.assertRaisesMessage(
            ValidationError,
            "Only a revoked synthetic utterance plan",
        ):
            plan.full_clean()

        plan.refresh_from_db()
        plan.state = SyntheticUtterancePlanState.REVOKED
        with self.assertRaisesMessage(
            ValidationError,
            "must not retain content",
        ):
            plan.full_clean()
