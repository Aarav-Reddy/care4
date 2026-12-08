from __future__ import annotations

from django.contrib.auth.models import AnonymousUser
from django.test import RequestFactory, override_settings
from django.urls import reverse

from apps.core.errors import bad_request, server_error
from apps.core.forms import SAFETY_NOTICE_DIGEST, SAFETY_NOTICE_VERSION
from apps.governance.models import AuditEvent
from tests.domain_support import Care4DomainTestCase


class CoreExperienceTests(Care4DomainTestCase):
    def test_safety_notice_acknowledgement_is_version_bound_audited_and_idempotent(self) -> None:
        self.activate_client(self.owner, self.north)
        url = reverse("safety_notice")
        response = self.client.get(url)
        self.assertContains(response, "Acknowledge current boundaries")
        stale = self.client.post(
            url,
            {
                "notice_version": SAFETY_NOTICE_VERSION,
                "notice_digest": "0" * 64,
                "acknowledge": "on",
            },
        )
        self.assertEqual(stale.status_code, 200)
        self.assertContains(stale, "The safety notice changed")
        self.assertContains(stale, "data-error-summary", html=False)

        payload = {
            "notice_version": SAFETY_NOTICE_VERSION,
            "notice_digest": SAFETY_NOTICE_DIGEST,
            "acknowledge": "on",
        }
        accepted = self.client.post(url, payload)
        self.assertRedirects(accepted, url)
        repeated = self.client.post(url, payload)
        self.assertRedirects(repeated, url)
        self.assertEqual(
            AuditEvent.objects.filter(
                organization=self.north,
                actor_uuid=self.owner.id,
                action_code="safety_notice.acknowledged",
            ).count(),
            1,
        )
        self.assertContains(self.client.get(url), "Current version acknowledged")

    @override_settings(DEBUG=False)
    def test_custom_error_pages_are_branded_and_offer_safe_recovery(self) -> None:
        missing = self.client.get("/synthetic-page-that-does-not-exist/")
        self.assertEqual(missing.status_code, 404)
        self.assertContains(missing, "Care4", status_code=404)
        self.assertContains(missing, "Return to sign in", status_code=404)

        request = RequestFactory().get("/synthetic-bad-request/")
        request.user = AnonymousUser()
        bad = bad_request(request, ValueError("synthetic hidden detail"))
        self.assertEqual(bad.status_code, 400)
        self.assertNotIn(b"synthetic hidden detail", bad.content)
        failed = server_error(request)
        self.assertEqual(failed.status_code, 500)
        self.assertNotIn(b"Traceback", failed.content)
