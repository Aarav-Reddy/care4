"""Focused coverage for the isolated localhost-only synthetic customer demo."""

from __future__ import annotations

from datetime import timedelta

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.care_profiles.models import InteractionState, ProfileDimension, ProfileItem
from apps.care_profiles.services import profile_item_payload, routine_media_bytes
from apps.core.customer_demo import (
    CUSTOMER_DEMO_CREDENTIALS_FILENAME,
    CUSTOMER_DEMO_ORGANIZATION_ID,
    CUSTOMER_DEMO_USER_ID,
    CUSTOMER_DEMO_USERNAME,
    customer_demo_readiness,
    parse_customer_credentials,
    provision_customer_credentials,
    seed_customer_demo,
)
from apps.governance.models import ConsentState, VaultRecord
from tests.domain_support import SYNTHETIC_PASSWORD, Care4DomainTestCase

CUSTOMER_SETTINGS = {
    "ALLOWED_HOSTS": ["127.0.0.1", "localhost"],
    "CARE4_CUSTOMER_DEMO": True,
    "CARE4_OPERATIONAL_MODE": "DEMO",
    "CSRF_COOKIE_NAME": "care4_customer_demo_csrf",
    "CSRF_COOKIE_SECURE": False,
    "CSRF_TRUSTED_ORIGINS": [
        "http://127.0.0.1:8010",
        "http://localhost:8010",
    ],
    "ROOT_URLCONF": "care4.customer_demo_urls",
    "ROUTINE_RECORDING_ENABLED": True,
    "SECURE_REFERRER_POLICY": "same-origin",
    "SESSION_COOKIE_NAME": "care4_customer_demo_session",
    "SESSION_COOKIE_SECURE": False,
}


@override_settings(**CUSTOMER_SETTINGS)
class CustomerDemoTests(Care4DomainTestCase):
    def setUp(self) -> None:
        super().setUp()
        self._data_root_override = override_settings(DATA_ROOT=self.runtime_root)
        self._data_root_override.enable()
        self.fixtures = seed_customer_demo()
        provision_customer_credentials(self.fixtures.owner)
        self.client = Client(HTTP_HOST="127.0.0.1:8010")

    def tearDown(self) -> None:
        self._data_root_override.disable()
        super().tearDown()

    def activate_customer(self, client: Client | None = None) -> Client:
        selected = client or self.client
        _username, password = parse_customer_credentials(
            self.runtime_root / CUSTOMER_DEMO_CREDENTIALS_FILENAME
        )
        self.assertTrue(selected.login(username=CUSTOMER_DEMO_USERNAME, password=password))
        session = selected.session
        session["active_organization_uuid"] = str(self.fixtures.organization.id)
        session.save()
        return selected

    @staticmethod
    def audio_file(
        *, payload: bytes | None = None, content_type: str = "audio/ogg", name: str = "sample.ogg"
    ) -> SimpleUploadedFile:
        return SimpleUploadedFile(
            name,
            payload if payload is not None else b"OggS" + (b"SYNTHETIC" * 8),
            content_type=content_type,
        )

    def upload_data(self, media: SimpleUploadedFile, *, duration: int = 12) -> dict[str, object]:
        return {
            "media": media,
            "declared_duration_seconds": duration,
            "disclosure_visible": "on",
            "subject_willing": "on",
            "context_appropriate": "on",
            "third_parties_authorized": "on",
            "no_provocation": "on",
        }

    def test_customer_hub_is_stable_tenant_scoped_and_has_three_workflows(self) -> None:
        self.activate_customer()
        response = self.client.get(reverse("customer_demo_hub"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "DEMO • FICTIONAL DATA ONLY")
        self.assertContains(response, "Sample intake survey")
        self.assertContains(response, "Demo audio recording/upload")
        self.assertContains(response, "Demo payment preview")
        self.assertContains(response, "Demo Customer Sandbox")
        self.assertNotContains(response, "Synthetic Tenant North")
        self.assertEqual(CUSTOMER_DEMO_ORGANIZATION_ID, self.fixtures.organization.id)

        self.client.logout()
        self.assertTrue(
            self.client.login(username=self.owner.username, password=SYNTHETIC_PASSWORD)
        )
        session = self.client.session
        session["active_organization_uuid"] = str(self.north.id)
        session.save()
        self.assertEqual(self.client.get(reverse("customer_demo_hub")).status_code, 404)

    def test_customer_login_logout_and_relogin_use_exact_loopback_csrf_origin(self) -> None:
        credentials_path = self.runtime_root / CUSTOMER_DEMO_CREDENTIALS_FILENAME
        username, password = parse_customer_credentials(credentials_path)
        client = Client(enforce_csrf_checks=True, HTTP_HOST="127.0.0.1:8010")
        login_url = reverse("login")
        page = client.get(f"{login_url}?next=/customer-demo/")
        self.assertEqual(page.status_code, 200)
        csrf_cookie = client.cookies.get("care4_customer_demo_csrf")
        self.assertIsNotNone(csrf_cookie)
        assert csrf_cookie is not None
        logged_in = client.post(
            login_url,
            {
                "username": username,
                "password": password,
                "csrfmiddlewaretoken": csrf_cookie.value,
                "next": "/customer-demo/",
            },
            HTTP_ORIGIN="http://127.0.0.1:8010",
        )
        self.assertRedirects(logged_in, "/customer-demo/", fetch_redirect_response=False)
        self.assertIn("care4_customer_demo_session", client.cookies)

        rotated = client.cookies["care4_customer_demo_csrf"].value
        signed_out = client.post(
            reverse("logout"),
            {"csrfmiddlewaretoken": rotated},
            HTTP_ORIGIN="http://127.0.0.1:8010",
        )
        self.assertEqual(signed_out.status_code, 302)
        self.assertEqual(client.get(login_url).status_code, 200)
        fresh = client.cookies["care4_customer_demo_csrf"].value
        relogin = client.post(
            login_url,
            {
                "username": username,
                "password": password,
                "csrfmiddlewaretoken": fresh,
            },
            HTTP_ORIGIN="http://127.0.0.1:8010",
        )
        self.assertEqual(relogin.status_code, 302)

    def test_customer_cookie_names_do_not_collide_with_interview_defaults(self) -> None:
        self.assertEqual(settings.SESSION_COOKIE_NAME, "care4_customer_demo_session")
        self.assertEqual(settings.CSRF_COOKIE_NAME, "care4_customer_demo_csrf")
        self.assertNotEqual(settings.SESSION_COOKIE_NAME, "sessionid")
        self.assertNotEqual(settings.CSRF_COOKIE_NAME, "csrftoken")

    def test_stable_intake_saves_an_encrypted_unverified_synthetic_report(self) -> None:
        self.activate_customer()
        url = reverse("customer_demo_intake")
        page = self.client.get(url)
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Fictional D-101 usually starts the morning")
        self.assertNotIn(str(self.fixtures.profile.id), url)
        content = "Synthetic survey response: prefers a quiet transition before lunch."
        response = self.client.post(
            url,
            {
                "dimension": ProfileDimension.ROUTINE_CHANGE,
                "source_label": "RECIPIENT_REPORTED",
                "source_date": "2026-09-01",
                "review_by": "2027-03-01",
                "content": content,
                "source_reference": "Fictional customer-demo survey response",
                "applicable_context": "Synthetic survey only",
                "conflict_group": "",
                "may_use_for_scenarios": "on",
                "verification_status": "UNVERIFIED",
            },
        )
        self.assertRedirects(response, url, fetch_redirect_response=False)
        item = ProfileItem.objects.get(
            profile_version=self.fixtures.profile,
            dimension=ProfileDimension.ROUTINE_CHANGE,
        )
        self.assertEqual(profile_item_payload(item)["content"], content)
        self.assertNotIn(content.encode(), bytes(item.content_record.ciphertext))
        self.assertGreaterEqual(customer_demo_readiness()["sample_intake_items"], 9)

    def test_audio_upload_is_encrypted_audio_only_and_expires_after_one_day(self) -> None:
        self.activate_customer()
        url = reverse("customer_demo_audio")
        page = self.client.get(url)
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Synthetic/non-personal demonstration audio only")
        payload = b"OggS" + (b"SYNTHETIC-AUDIO" * 4)
        response = self.client.post(url, self.upload_data(self.audio_file(payload=payload)))
        self.assertRedirects(response, url, fetch_redirect_response=False)
        self.fixtures.interaction.refresh_from_db()
        stored = self.fixtures.interaction
        self.assertEqual(stored.state, InteractionState.MEDIA_RETAINED)
        self.assertEqual(routine_media_bytes(stored), payload)
        self.assertNotIn(payload, bytes(stored.media_record.ciphertext))
        self.assertGreater(stored.media_expires_at, timezone.now() + timedelta(hours=23))
        self.assertLess(stored.media_expires_at, timezone.now() + timedelta(hours=25))
        self.assertEqual(stored.organization.raw_media_retention_days, 1)

    def test_audio_requires_consent_and_invalid_or_duplicate_uploads_fail_safely(self) -> None:
        self.activate_customer()
        url = reverse("customer_demo_audio")
        self.fixtures.recording_consent.status = ConsentState.REVOKED
        self.fixtures.recording_consent.save(update_fields=("status",))
        denied = self.client.get(url)
        self.assertEqual(denied.status_code, 200)
        self.assertContains(denied, "Recording unavailable")
        self.fixtures.recording_consent.status = ConsentState.ACTIVE
        self.fixtures.recording_consent.save(update_fields=("status",))

        invalid_cases = (
            self.upload_data(self.audio_file(payload=b"not-an-audio-container")),
            self.upload_data(self.audio_file(), duration=121),
            self.upload_data(
                self.audio_file(
                    payload=b"\x1a\x45\xdf\xa3" + (b"VIDEO" * 8),
                    content_type="video/webm",
                    name="sample.webm",
                )
            ),
        )
        for data in invalid_cases:
            with self.subTest(data=data):
                response = self.client.post(url, data)
                self.assertEqual(response.status_code, 200)
                self.fixtures.interaction.refresh_from_db()
                self.assertIsNone(self.fixtures.interaction.media_record_id)
        with override_settings(MAX_ROUTINE_UPLOAD_BYTES=8):
            oversized = self.client.post(url, self.upload_data(self.audio_file()))
        self.assertEqual(oversized.status_code, 200)
        self.fixtures.interaction.refresh_from_db()
        self.assertIsNone(self.fixtures.interaction.media_record_id)

        first = self.client.post(url, self.upload_data(self.audio_file()))
        self.assertEqual(first.status_code, 302)
        record_count = VaultRecord.objects.filter(record_type="routine_media").count()
        duplicate = self.client.post(url, self.upload_data(self.audio_file()))
        self.assertEqual(duplicate.status_code, 200)
        self.assertEqual(
            VaultRecord.objects.filter(record_type="routine_media").count(), record_count
        )

    def test_delete_sample_now_removes_the_known_encrypted_media_idempotently(self) -> None:
        self.activate_customer()
        audio_url = reverse("customer_demo_audio")
        self.client.post(audio_url, self.upload_data(self.audio_file()))
        response = self.client.post(reverse("customer_demo_audio_delete"))
        self.assertRedirects(response, audio_url, fetch_redirect_response=False)
        self.fixtures.interaction.refresh_from_db()
        self.assertIsNone(self.fixtures.interaction.media_record_id)
        self.assertEqual(self.fixtures.interaction.state, InteractionState.MEDIA_DELETED)
        repeated = self.client.post(reverse("customer_demo_audio_delete"))
        self.assertEqual(repeated.status_code, 302)

    def test_expired_audio_is_removed_when_the_customer_demo_is_opened(self) -> None:
        self.activate_customer()
        audio_url = reverse("customer_demo_audio")
        self.client.post(audio_url, self.upload_data(self.audio_file()))
        self.fixtures.interaction.refresh_from_db()
        self.fixtures.interaction.media_expires_at = timezone.now() - timedelta(seconds=1)
        self.fixtures.interaction.save(update_fields=("media_expires_at",))
        response = self.client.get(reverse("customer_demo_hub"))
        self.assertEqual(response.status_code, 200)
        self.fixtures.interaction.refresh_from_db()
        self.assertIsNone(self.fixtures.interaction.media_record_id)
        self.assertEqual(self.fixtures.interaction.state, InteractionState.MEDIA_DELETED)

    def test_payment_is_session_only_no_charge_and_has_no_processor_surface(self) -> None:
        self.activate_customer()
        url = reverse("customer_demo_payment")
        before_tables = set(connection.introspection.table_names())
        before_audit = self.fixtures.organization.audit_events.count()
        page = self.client.get(url)
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "LOCAL DEMO — NO PAYMENT WILL BE PROCESSED")
        html = page.content.decode("utf-8").casefold()
        self.assertNotIn('type="number"', html)
        self.assertNotIn("stripe", html)
        self.assertNotIn("paypal", html)
        self.assertNotIn("https://", html)
        response = self.client.post(url, {"confirm_no_charge": "on"}, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            "Demo plan selected. No charge, payment transaction, subscription, or invoice "
            "was created.",
        )
        self.assertEqual(
            self.client.session["customer_demo_plan_selected"], "sample-pilot-no-charge"
        )
        self.assertEqual(before_tables, set(connection.introspection.table_names()))
        self.assertFalse(any("payment" in name or "subscription" in name for name in before_tables))
        self.assertEqual(before_audit, self.fixtures.organization.audit_events.count())

    def test_customer_credentials_and_seed_are_idempotent(self) -> None:
        second = seed_customer_demo()
        self.assertEqual(second.organization.id, self.fixtures.organization.id)
        self.assertEqual(second.owner.id, CUSTOMER_DEMO_USER_ID)
        self.assertFalse(provision_customer_credentials(second.owner))
        self.assertEqual(second.profile.items.count(), 8)
        self.assertEqual(
            second.organization.routine_interactions.filter(
                recipient=second.recipient,
                capture_mode="AUDIO_RECORDING",
            ).count(),
            1,
        )
