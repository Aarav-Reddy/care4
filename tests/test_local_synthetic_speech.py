"""Template and source-policy integration for browser-local synthetic speech.

Executable behavior is covered by tests/js/synthetic-speech.test.js and is
invoked canonically through scripts/check_browser_js.py.
"""

from __future__ import annotations

from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase
from django.urls import reverse

from apps.simulations.models import SessionState
from apps.simulations.services import start_session
from tests.domain_support import Care4DomainTestCase


class LocalSyntheticSpeechPresentationTests(SimpleTestCase):
    def setUp(self) -> None:
        base_dir = Path(settings.BASE_DIR)
        self.template = (base_dir / "templates/simulations/session.html").read_text(
            encoding="utf-8"
        )
        self.core = (base_dir / "static/js/synthetic-speech-core.js").read_text(encoding="utf-8")
        self.controller = (base_dir / "static/js/local-synthetic-speech.js").read_text(
            encoding="utf-8"
        )
        self.node_tests = (base_dir / "tests/js/synthetic-speech.test.js").read_text(
            encoding="utf-8"
        )

    def test_template_has_disclosed_opt_in_accessible_controls_and_ordered_assets(
        self,
    ) -> None:
        self.assertIn("data-synthetic-speech-controller", self.template)
        self.assertIn(
            'data-capability-code="non_identifying_local_synthetic_speech"',
            self.template,
        )
        self.assertIn(
            '{{ synthetic_speech_plan|json_script:"care4-local-synthetic-speech-plan" }}',
            self.template,
        )
        self.assertIn(
            "{{ synthetic_speech_plan.rendered_display_dialogue }}",
            self.template,
        )
        self.assertNotIn(
            "{{ synthetic_speech_plan.canonical_source_dialogue }}",
            self.template,
        )
        self.assertIn("<strong>The visible dialogue is authoritative.</strong>", self.template)
        self.assertIn(
            "This is a synthetic simulation. It is not the care recipient’s real voice "
            "and does not exactly reproduce how the person will speak or behave.",
            self.template,
        )
        self.assertIn(
            'data-synthetic-speech-control="text-only" checked',
            self.template,
        )
        for action, label in (
            ("play", "Play current synthetic turn"),
            ("pause", "Pause"),
            ("resume", "Resume"),
            ("stop", "Stop"),
            ("replay", "Replay"),
        ):
            self.assertIn(
                f'data-synthetic-speech-action="{action}" disabled>{label}</button>',
                self.template,
            )
        self.assertIn('role="status" aria-live="polite"', self.template)
        core_asset = "{% static 'js/synthetic-speech-core.js' %}"
        controller_asset = "{% static 'js/local-synthetic-speech.js' %}"
        self.assertIn(core_asset, self.template)
        self.assertIn(controller_asset, self.template)
        self.assertLess(self.template.index(core_asset), self.template.index(controller_asset))
        self.assertNotIn("autoplay", self.template.casefold())

    def test_core_enforces_local_voice_v2_safe_integer_and_exact_visible_text(self) -> None:
        for marker in (
            'value.schema_version !== "2.0"',
            "Number.isSafeInteger(value.deterministic_seed)",
            "value.deterministic_seed > MAX_SAFE_SEED",
            "9_007_199_254_740_991",
            "voice.localService === true",
            'value.chunks.map((chunk) => chunk.text).join(" ")',
            "value.rendered_display_dialogue",
            "visibleText !== plan?.rendered_display_dialogue",
            "selected_variant_id",
            "selected_variant_version",
            "catalog_version",
            "base_dialogue_digest",
            "rendered_dialogue_digest",
            "fallback_reason",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, self.core)
        self.assertNotIn("canonical_source_dialogue", self.core)

    def test_plain_text_and_frozen_plan_validation_are_in_active_core(self) -> None:
        for marker in (
            "hasExactKeys(value, PLAN_KEYS)",
            "hasExactKeys(value, REPETITION_KEYS)",
            "hasExactKeys(chunk, CHUNK_KEYS)",
            'value.includes("<")',
            'value.includes(">")',
            "ENTITY_PATTERN.test(value)",
            "FORBIDDEN_CONTROL_PATTERN.test(value)",
            "LONE_SURROGATE_PATTERN.test(value)",
            "totalPause > 20_000",
            "totalLength > 4000",
            "value.chunks.length > 32",
            "value.maximum_repetitions > 3",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, self.core)

    def test_browser_assets_contain_no_remote_capture_or_persistence_path(self) -> None:
        speech_assets = self.core + self.controller
        for forbidden in (
            "fetch(",
            "XMLHttpRequest",
            "WebSocket",
            "EventSource",
            "sendBeacon",
            "getUserMedia",
            "MediaRecorder",
            "SpeechRecognition",
            "AudioContext",
            "new Audio",
            "localStorage",
            "sessionStorage",
            "indexedDB",
            ".innerHTML",
            "createObjectURL",
            "new Blob",
            "new File",
            "http://",
            "https://",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, speech_assets)

    def test_thin_controller_wires_all_cancellation_and_accessibility_controls(self) -> None:
        for marker in (
            'buttons.play.addEventListener("click"',
            'buttons.pause.addEventListener("click"',
            'buttons.resume.addEventListener("click"',
            'buttons.stop.addEventListener("click"',
            'buttons.replay.addEventListener("click"',
            'textOnly.addEventListener("change"',
            'mute.addEventListener("change"',
            'rate.addEventListener("input"',
            'document.addEventListener("submit"',
            '"visibilitychange"',
            '"pagehide"',
            '"beforeunload"',
            '"popstate"',
            '"hashchange"',
            '"error"',
            '"unhandledrejection"',
            '"CANCEL_ACTIVE_PLAYBACK"',
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, self.controller)
        self.assertNotIn("controller.play();", self.controller)

    def test_node_suite_is_behavioral_not_method_name_presence_only(self) -> None:
        for marker in (
            "class FakeSynthesis",
            "class FakeUtterance",
            "class FakeTimers",
            'synthesis.emit("voiceschanged")',
            'synthesis.spoken[0].emit("end")',
            'synthesis.spoken[0].emit("error")',
            "vm.runInContext",
            "assert.equal(synthesis.spoken.length, 0",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, self.node_tests)


class CandidateSyntheticSpeechTemplateTests(Care4DomainTestCase):
    def test_in_progress_candidate_page_has_optional_text_first_controller(self) -> None:
        session, _turn = self.create_session()
        start_session(session, candidate=self.candidate)
        self.activate_client(self.candidate, self.north)

        response = self.client.get(
            reverse("simulations:session", kwargs={"session_id": session.id})
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "data-synthetic-speech-controller")
        self.assertContains(
            response,
            'data-capability-code="non_identifying_local_synthetic_speech"',
        )
        self.assertContains(response, "Use text only (default)")
        self.assertContains(response, "/static/js/synthetic-speech-core.js")
        self.assertContains(response, "/static/js/local-synthetic-speech.js")
        self.assertContains(response, "The visible dialogue is authoritative.")
        self.assertNotContains(response, "autoplay")
        self.assertIn("script-src 'self'", response.headers["Content-Security-Policy"])
        self.assertNotIn("unsafe-inline", response.headers["Content-Security-Policy"])
        self.assertNotIn("unsafe-eval", response.headers["Content-Security-Policy"])
        self.assertEqual(
            response.headers["Permissions-Policy"],
            "camera=(), microphone=(), geolocation=()",
        )

    def test_pausing_session_removes_playback_controller_after_transition(self) -> None:
        session, _turn = self.create_session()
        start_session(session, candidate=self.candidate)
        self.activate_client(self.candidate, self.north)
        url = reverse("simulations:session", kwargs={"session_id": session.id})

        page = self.client.get(url)
        pause_form = page.context["pause_form"]
        response = self.client.post(
            url,
            {
                "action": "pause",
                "pause-expected_revision": pause_form["expected_revision"].value(),
                "pause-request_token": pause_form["request_token"].value(),
            },
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        session.refresh_from_db()
        self.assertEqual(session.state, SessionState.PAUSED)
        self.assertNotContains(response, "data-synthetic-speech-controller")
        self.assertNotContains(response, "/static/js/synthetic-speech-core.js")
        self.assertNotContains(response, "/static/js/local-synthetic-speech.js")
