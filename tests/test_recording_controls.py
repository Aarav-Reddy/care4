"""Organization recording controls remain explicit, gated, and reviewable."""

from __future__ import annotations

from django.test import override_settings
from django.urls import reverse

from apps.organizations.models import Role
from apps.organizations.policies import is_allowed
from tests.domain_support import Care4DomainTestCase


class OrganizationRecordingControlsTests(Care4DomainTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.coordinator = self.make_user(
            "synthetic-recording-coordinator",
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
        self.assertTrue(is_allowed(memberships[Role.ORGANIZATION_OWNER], "recording.manage"))
        self.assertTrue(is_allowed(memberships[Role.PRIVACY_ADMINISTRATOR], "recording.manage"))
        self.assertFalse(is_allowed(memberships[Role.CARE_COORDINATOR], "recording.manage"))
        self.assertFalse(is_allowed(memberships[Role.CARE_WORKER], "recording.manage"))

    @override_settings(ROUTINE_RECORDING_ENABLED=False)
    def test_privacy_administrator_can_update_with_confirmation_and_audit(self) -> None:
        self.activate_client(self.privacy_admin, self.north)
        url = reverse("governance:recording_controls")
        page = self.client.get(url)
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Global feature gate:")
        self.assertContains(page, "disabled")
        self.assertContains(page, "never replaces exact purpose-specific consent")

        response = self.client.post(
            url,
            {
                "recording_enabled": "on",
                "raw_media_retention_days": "14",
                "acknowledge_recording_boundaries": "on",
            },
        )

        self.assertRedirects(response, url)
        self.north.refresh_from_db()
        self.assertTrue(self.north.recording_enabled)
        self.assertEqual(self.north.raw_media_retention_days, 14)
        event = self.north.audit_events.get(action_code="recording.controls_updated")
        self.assertEqual(event.actor_uuid, self.privacy_admin.id)
        self.assertEqual(event.object_uuid, self.north.id)
        self.assertEqual(event.result_code, "SUCCESS")

    def test_owner_can_disable_gate_without_claiming_existing_data_was_deleted(self) -> None:
        self.north.recording_enabled = True
        self.north.save(update_fields=("recording_enabled",))
        self.activate_client(self.owner, self.north)
        url = reverse("governance:recording_controls")

        response = self.client.post(
            url,
            {
                "raw_media_retention_days": "7",
                "acknowledge_recording_boundaries": "on",
            },
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "New recording is blocked")
        self.assertContains(response, "existing data remains subject to retention")
        self.north.refresh_from_db()
        self.assertFalse(self.north.recording_enabled)
        self.assertEqual(
            self.north.audit_events.get(action_code="recording.controls_updated").result_code,
            "SUCCESS",
        )

    def test_missing_confirmation_or_out_of_range_retention_changes_nothing(self) -> None:
        self.activate_client(self.privacy_admin, self.north)
        url = reverse("governance:recording_controls")
        for payload in (
            {
                "recording_enabled": "on",
                "raw_media_retention_days": "14",
            },
            {
                "recording_enabled": "on",
                "raw_media_retention_days": "31",
                "acknowledge_recording_boundaries": "on",
            },
        ):
            with self.subTest(payload=payload):
                response = self.client.post(url, payload)
                self.assertEqual(response.status_code, 200)
                self.north.refresh_from_db()
                self.assertFalse(self.north.recording_enabled)
                self.assertEqual(self.north.raw_media_retention_days, 7)
        self.assertFalse(
            self.north.audit_events.filter(action_code="recording.controls_updated").exists()
        )

    def test_candidate_and_coordinator_cannot_see_or_use_recording_controls(self) -> None:
        url = reverse("governance:recording_controls")
        for user in (self.candidate, self.coordinator):
            with self.subTest(user=user.username):
                self.activate_client(user, self.north)
                self.assertEqual(self.client.get(url).status_code, 403)
                self.assertEqual(
                    self.client.post(
                        url,
                        {
                            "recording_enabled": "on",
                            "raw_media_retention_days": "7",
                            "acknowledge_recording_boundaries": "on",
                        },
                    ).status_code,
                    403,
                )
        self.activate_client(self.candidate, self.north)
        candidate_page = self.client.get(reverse("governance:candidate_privacy_requests"))
        self.assertEqual(candidate_page.status_code, 200)
        self.assertNotContains(candidate_page, url)
        self.north.refresh_from_db()
        self.assertFalse(self.north.recording_enabled)
