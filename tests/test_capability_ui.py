"""Canonical capability-manifest rendering regressions."""

from __future__ import annotations

from django.urls import reverse

from tests.domain_support import Care4DomainTestCase


class CapabilityUiTests(Care4DomainTestCase):
    def test_page_renders_canonical_codes_statuses_and_governance_boundaries(self) -> None:
        self.activate_client(self.owner, self.north)

        response = self.client.get(reverse("capabilities"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "server_rendered_local_interface")
        self.assertContains(response, "ACTIVE_LOCAL")
        self.assertContains(response, "exact_voice_cloning")
        self.assertContains(response, "PROHIBITED")
        self.assertContains(response, "Exact fidelity requires independent evidence")
        self.assertContains(response, "self_voice_pronunciation_analysis")
        self.assertContains(response, "self_voice_synthesis")
        self.assertContains(response, "non_identifying_local_synthetic_speech")
        self.assertContains(response, "UNAVAILABLE_SERVER_SIDE")
        self.assertContains(response, "text_simulation")
        self.assertContains(response, "remote_text_to_speech")
        self.assertContains(response, "care_recipient_raw_audio_playback_to_candidate")
        self.assertContains(response, "generated_voice_export")
        self.assertContains(response, "candidate_audio_capture")
        self.assertContains(response, "candidate_voice_analysis")
        self.assertContains(response, "Browser and device support cannot be verified")
