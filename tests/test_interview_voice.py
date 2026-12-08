"""Test scoped microphone access, consent checks, and the fictional conversation."""

import uuid
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.test import override_settings
from django.urls import reverse

from apps.core.demo import demo_uuid, seed_demo
from apps.governance.models import ConsentGrant, ConsentState
from apps.simulations.interview_voice import interview_reply
from apps.simulations.models import SimulationSession
from apps.simulations.services import (
    SyntheticSpeechUnavailableError,
    create_current_utterance_plan,
    current_utterance_plan_payload,
    resume_session,
)
from care4.asr_assets import ASSETS as ASR_ASSETS
from tests.domain_support import Care4DomainTestCase


class InterviewVoiceTests(Care4DomainTestCase):
    def test_microphone_rechecks_current_actor_session_grants_and_files(self) -> None:
        seed_demo()
        session = SimulationSession.objects.get(id=demo_uuid("session:synthetic-speech-ordinary"))
        page = reverse("simulations:session", args=[session.id])
        ready = "/local-asr/ready"
        self.client.defaults["HTTP_HOST"] = "127.0.0.1:8001"
        self.assertEqual(self.client.get(ready).status_code, 403)
        self.activate_client(self.candidate, self.north)
        self.assertEqual(self.client.get(ready).status_code, 404)
        self.activate_client(session.candidate, session.organization)
        self.assertEqual(self.client.get(ready).status_code, 404)
        self.assertIn("microphone=()", self.client.get(page)["Permissions-Policy"])
        session = resume_session(session, candidate=session.candidate)
        reply = interview_reply(
            session,
            "ordinary_routine_support",
            "1.0",
            "The simulated person explains that one final step remains.",
        )
        result = self.client.post(
            page,
            {
                "action": "turn",
                "action_codes": "ASK_CLARIFYING_QUESTION",
                "question_code": "ASK_CLARIFYING_QUESTION",
                "expected_revision": session.revision,
                "request_token": str(uuid.uuid4()),
            },
        )
        self.assertRedirects(result, page, fetch_redirect_response=False)
        session.refresh_from_db()
        self.assertEqual(session.engine_state, "INFORMED")
        saved = current_utterance_plan_payload(
            session, actor=session.candidate, canonical_source_dialogue=reply
        )
        assert saved is not None
        self.assertEqual(saved["rendered_display_dialogue"], reply)
        with self.assertRaises(SyntheticSpeechUnavailableError):
            create_current_utterance_plan(
                session, actor=session.candidate, canonical_source_dialogue="Unapproved words"
            )
        file = self.runtime_root / "part.bin"
        file.write_bytes(b"synthetic")
        asset = (
            file.relative_to(Path(settings.BASE_DIR)).as_posix(),
            9,
            sha256(b"synthetic").hexdigest(),
        )
        with patch.dict(ASR_ASSETS, {"model-1.bin": asset}, clear=True):
            result = self.client.get(page)
            self.assertContains(result, "data-candidate-dictation")
            self.assertIn("microphone=(self)", result["Permissions-Policy"])
            self.assertIn("camera=()", result["Permissions-Policy"])
            self.assertNotIn("wasm-unsafe-eval", result["Content-Security-Policy"])
            self.assertEqual(self.client.get(ready).status_code, 204)
            self.assertEqual(self.client.get("/local-asr/model-1.bin").content, b"synthetic")
            self.assertIn(
                "wasm-unsafe-eval",
                self.client.get("/local-asr/worker.js")["Content-Security-Policy"],
            )
            self.assertEqual(self.client.post(ready).status_code, 405)
            self.assertEqual(self.client.get(ready, {"text": "example"}).status_code, 404)
            self.assertEqual(self.client.get(ready, REMOTE_ADDR="192.0.2.5").status_code, 404)
            self.assertEqual(self.client.get("/local-asr/unlisted.bin").status_code, 404)
            with override_settings(CARE4_OPERATIONAL_MODE="TRAINING"):
                self.assertEqual(self.client.get(ready).status_code, 404)
            with override_settings(CARE4_CUSTOMER_DEMO=True):
                self.assertEqual(self.client.get(ready).status_code, 404)
            for grant in (
                session.candidate_participation_consent_grant_id,
                session.assessment_retention_consent_grant_id,
                session.consent_grant_id,
                session.scenario_set.consent_grant_id,
            ):
                with self.subTest(grant=grant):
                    assert grant is not None
                    row = ConsentGrant.objects.filter(pk=grant)
                    old_state = row.values_list("status", flat=True).get()
                    row.update(status=ConsentState.REVOKED)
                    self.assertEqual(self.client.get(ready).status_code, 404)
                    self.assertEqual(self.client.get("/local-asr/model-1.bin").status_code, 404)
                    row.update(status=old_state)
            file.write_bytes(b"different")
            self.assertEqual(self.client.get(ready).status_code, 404)
            result = self.client.get(page)
            self.assertNotContains(result, "data-candidate-dictation")
            self.assertIn("microphone=()", result["Permissions-Policy"])
            self.assertContains(result, 'name="action_codes"')

    def test_unscripted_source_and_other_sessions_keep_their_own_words(self) -> None:
        utterance = "The simulated person explains that one final step remains."
        session, _turn = self.create_session()
        self.assertEqual(
            interview_reply(session, "ordinary_routine_support", "1.0", utterance), utterance
        )
        session.pk = demo_uuid("session:synthetic-speech-ordinary")
        session.organization_id = demo_uuid("organization:north")
        session.candidate_id = demo_uuid("user:care-worker-c201")
        session.recipient_id = demo_uuid("recipient:a104")
        self.assertIn(
            "one more step", interview_reply(session, "ordinary_routine_support", "1.0", utterance)
        )
        self.assertEqual(interview_reply(session, "medication", "1.0", utterance), utterance)
        self.assertEqual(
            interview_reply(session, "ordinary_routine_support", "2.0", utterance), utterance
        )
        self.assertEqual(
            interview_reply(session, "ordinary_routine_support", "1.0", "New text"), "New text"
        )
