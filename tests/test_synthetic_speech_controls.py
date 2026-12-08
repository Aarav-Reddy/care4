"""Organization speech controls remain explicit, role-gated, and cancellable."""

from __future__ import annotations

from django.urls import reverse

from apps.organizations.models import Role
from apps.organizations.policies import is_allowed
from tests.domain_support import Care4DomainTestCase


class OrganizationSyntheticSpeechControlsTests(Care4DomainTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.coordinator = self.make_user(
            "synthetic-speech-coordinator",
            self.north,
            Role.CARE_COORDINATOR,
        )

    def test_role_policy_allows_only_owner_and_privacy_administrator(self) -> None:
        memberships = {
            membership.role: membership
            for membership in self.north.memberships.filter(
                user__in=[
                    self.owner,
                    self.privacy_admin,
                    self.coordinator,
                    self.candidate,
                ]
            ).select_related("organization", "user")
        }

        self.assertTrue(
            is_allowed(
                memberships[Role.ORGANIZATION_OWNER],
                "synthetic_speech.manage",
            )
        )
        self.assertTrue(
            is_allowed(
                memberships[Role.PRIVACY_ADMINISTRATOR],
                "synthetic_speech.manage",
            )
        )
        self.assertFalse(
            is_allowed(
                memberships[Role.CARE_COORDINATOR],
                "synthetic_speech.manage",
            )
        )
        self.assertFalse(
            is_allowed(
                memberships[Role.CARE_WORKER],
                "synthetic_speech.manage",
            )
        )

    def test_privacy_administrator_can_enable_with_confirmation_and_audit(
        self,
    ) -> None:
        self.activate_client(self.privacy_admin, self.north)
        url = reverse("governance:synthetic_speech_controls")

        page = self.client.get(url)

        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "enablement gate, not consent")
        self.assertContains(page, "never the care recipient's real voice")
        response = self.client.post(
            url,
            {
                "synthetic_speech_enabled": "on",
                "acknowledge_speech_boundaries": "on",
            },
        )

        self.assertRedirects(response, url)
        self.north.refresh_from_db()
        self.assertTrue(self.north.synthetic_speech_enabled)
        event = self.north.audit_events.get(action_code="synthetic_speech.controls_updated")
        self.assertEqual(event.actor_uuid, self.privacy_admin.id)
        self.assertEqual(event.object_uuid, self.north.id)
        self.assertEqual(event.result_code, "SUCCESS")

    def test_owner_disable_emits_one_shot_cross_tab_cancellation_signal(
        self,
    ) -> None:
        self.north.synthetic_speech_enabled = True
        self.north.save(update_fields=("synthetic_speech_enabled",))
        self.activate_client(self.owner, self.north)
        url = reverse("governance:synthetic_speech_controls")

        response = self.client.post(
            url,
            {"acknowledge_speech_boundaries": "on"},
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Future synthetic speech presentation is blocked")
        self.assertContains(response, "js/synthetic-speech-cancel.js")
        self.north.refresh_from_db()
        self.assertFalse(self.north.synthetic_speech_enabled)
        next_page = self.client.get(url)
        self.assertNotContains(next_page, "js/synthetic-speech-cancel.js")

    def test_missing_boundary_confirmation_changes_nothing(self) -> None:
        self.activate_client(self.privacy_admin, self.north)
        url = reverse("governance:synthetic_speech_controls")

        response = self.client.post(
            url,
            {"synthetic_speech_enabled": "on"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "This field is required")
        self.north.refresh_from_db()
        self.assertFalse(self.north.synthetic_speech_enabled)
        self.assertFalse(
            self.north.audit_events.filter(action_code="synthetic_speech.controls_updated").exists()
        )

    def test_candidate_and_coordinator_cannot_see_or_use_controls(self) -> None:
        url = reverse("governance:synthetic_speech_controls")
        for user in (self.candidate, self.coordinator):
            with self.subTest(user=user.username):
                self.activate_client(user, self.north)
                self.assertEqual(self.client.get(url).status_code, 403)
                self.assertEqual(
                    self.client.post(
                        url,
                        {
                            "synthetic_speech_enabled": "on",
                            "acknowledge_speech_boundaries": "on",
                        },
                    ).status_code,
                    403,
                )
        self.activate_client(self.candidate, self.north)
        candidate_page = self.client.get(reverse("governance:candidate_privacy_requests"))
        self.assertEqual(candidate_page.status_code, 200)
        self.assertNotContains(candidate_page, url)
        self.north.refresh_from_db()
        self.assertFalse(self.north.synthetic_speech_enabled)
