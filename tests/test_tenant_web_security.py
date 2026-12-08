"""Server-side tenant isolation and browser security regression tests."""

from __future__ import annotations

import io
import logging
import re
import uuid
from datetime import date, timedelta

from django.conf import settings
from django.http import Http404, HttpResponse
from django.test import Client, RequestFactory, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.care_profiles.models import (
    ProfileDimension,
    RoutineCaptureMode,
    RoutineContext,
    RoutineInteraction,
    SourceLabel,
)
from apps.care_profiles.services import add_profile_item
from apps.governance.models import ConsentPurpose, PrivacyExport
from apps.organizations.models import (
    Membership,
    MembershipStatus,
    Role,
)
from apps.organizations.policies import (
    is_allowed,
    tenant_object_or_404,
)
from care4.logging import RedactionFilter, SafeJsonFormatter
from care4.middleware import SecurityHeadersMiddleware
from tests.domain_support import SYNTHETIC_PASSWORD, Care4DomainTestCase


class AuthorizationPolicyTests(Care4DomainTestCase):
    def test_role_matrix_is_explicit_and_unknown_actions_deny(self) -> None:
        memberships = {
            membership.role: membership
            for membership in Membership.objects.filter(organization=self.north).select_related(
                "organization", "user"
            )
        }
        self.assertTrue(is_allowed(memberships[Role.PRIVACY_ADMINISTRATOR], "privacy.export"))
        self.assertFalse(is_allowed(memberships[Role.CARE_WORKER], "privacy.export"))
        self.assertTrue(is_allowed(memberships[Role.CARE_WORKER], "simulation.participate"))
        self.assertTrue(is_allowed(memberships[Role.CARE_WORKER], "simulation.view"))
        self.assertFalse(is_allowed(memberships[Role.CARE_WORKER], "workforce.view"))
        self.assertFalse(is_allowed(memberships[Role.CARE_WORKER], "profile.view"))
        self.assertFalse(is_allowed(memberships[Role.CARE_WORKER], "scenario.view"))
        self.assertFalse(is_allowed(memberships[Role.ORGANIZATION_OWNER], "simulation.participate"))
        self.assertFalse(is_allowed(memberships[Role.ORGANIZATION_OWNER], "unknown.action"))
        self.assertFalse(is_allowed(None, "dashboard.view"))

    def test_inactive_suspended_deleted_and_inactive_organization_deny(self) -> None:
        membership = self.owner.memberships.get(
            organization=self.north, role=Role.ORGANIZATION_OWNER
        )
        for status in (MembershipStatus.INACTIVE, MembershipStatus.SUSPENDED):
            with self.subTest(status=status):
                membership.status = status
                membership.save(update_fields=("status",))
                self.assertFalse(is_allowed(membership, "dashboard.view"))
        membership.status = MembershipStatus.ACTIVE
        membership.save(update_fields=("status",))
        self.owner.deleted_at = timezone.now()
        self.owner.save(update_fields=("deleted_at",))
        self.assertFalse(is_allowed(membership, "dashboard.view"))
        self.owner.deleted_at = None
        self.owner.is_active = False
        self.owner.save(update_fields=("deleted_at", "is_active"))
        self.assertFalse(is_allowed(membership, "dashboard.view"))
        self.owner.is_active = True
        self.owner.save(update_fields=("is_active",))
        self.north.is_active = False
        self.north.save(update_fields=("is_active",))
        membership.organization.refresh_from_db()
        self.assertFalse(is_allowed(membership, "dashboard.view"))

    def test_tenant_lookup_returns_generic_not_found_for_foreign_and_invalid_ids(self) -> None:
        north_recipient = self.create_recipient()
        south_recipient = self.create_recipient(
            organization=self.south, code="Synthetic South Recipient"
        )
        self.assertEqual(
            tenant_object_or_404(
                type(north_recipient),
                organization=self.north,
                object_id=north_recipient.id,
            ),
            north_recipient,
        )
        for object_id in (south_recipient.id, uuid.uuid4(), "not-a-uuid"):
            with self.subTest(object_id=object_id):
                with self.assertRaises(Http404):
                    tenant_object_or_404(
                        type(north_recipient),
                        organization=self.north,
                        object_id=object_id,
                    )


class AuthenticationAndTenantWebTests(Care4DomainTestCase):
    def test_multi_role_candidate_gets_staff_session_scope_consistently(self) -> None:
        other_candidate = self.make_user(
            "synthetic-other-candidate",
            self.north,
            Role.CARE_WORKER,
        )
        own_session, _turn = self.create_session(candidate=self.candidate)
        other_session, _turn = self.create_session(candidate=other_candidate)
        Membership.objects.create(
            organization=self.north,
            user=self.candidate,
            role=Role.SCENARIO_REVIEWER,
        )
        self.activate_client(self.candidate, self.north)

        response = self.client.get(reverse("simulations:sessions"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, str(own_session.recipient.display_code))
        self.assertContains(response, str(other_session.recipient.display_code))
        self.assertNotContains(response, "Continue my attempt")

    def test_sign_in_success_failure_inactive_user_and_no_public_registration(self) -> None:
        self.assertFalse(
            self.client.login(username=self.owner.username, password="wrong-synthetic-password")
        )
        self.assertTrue(
            self.client.login(username=self.owner.username, password=SYNTHETIC_PASSWORD)
        )
        self.client.logout()
        self.owner.is_active = False
        self.owner.save(update_fields=("is_active",))
        self.assertFalse(
            self.client.login(username=self.owner.username, password=SYNTHETIC_PASSWORD)
        )
        self.assertEqual(self.client.get("/register/").status_code, 404)
        self.assertEqual(self.client.get("/admin/").status_code, 404)

    def test_unauthenticated_requests_are_denied_and_wrong_role_is_forbidden(self) -> None:
        dashboard_response = self.client.get(reverse("dashboard"))
        self.assertEqual(dashboard_response.status_code, 302)
        self.assertIn(reverse("login"), dashboard_response.url)

        recipient_url = reverse("care_profiles:recipients")
        response = self.client.get(recipient_url)
        self.assertEqual(response.status_code, 403)

        self.activate_client(self.candidate, self.north)
        response = self.client.get(reverse("governance:privacy_center"))
        self.assertEqual(response.status_code, 403)
        response = self.client.get(reverse("governance:audit_status"))
        self.assertEqual(response.status_code, 403)
        for route in (
            "care_profiles:recipients",
            "simulations:ontology",
            "workforce:index",
            "workforce:assignments",
            "workforce:outcomes",
        ):
            with self.subTest(route=route):
                self.assertEqual(self.client.get(reverse(route)).status_code, 403)
        self.assertEqual(self.client.get(reverse("workforce:training")).status_code, 200)
        self.assertEqual(self.client.get(reverse("simulations:sessions")).status_code, 200)
        candidate_dashboard = self.client.get(reverse("dashboard"))
        self.assertEqual(candidate_dashboard.status_code, 200)
        self.assertNotContains(candidate_dashboard, "Care profiles")
        self.assertNotContains(candidate_dashboard, "Human assessments")

    def test_suspended_membership_and_stale_session_cannot_select_foreign_tenant(self) -> None:
        membership = self.owner.memberships.get(organization=self.north)
        membership.status = MembershipStatus.SUSPENDED
        membership.save(update_fields=("status",))
        self.activate_client(self.owner, self.north)
        self.assertEqual(self.client.get(reverse("dashboard")).status_code, 403)

        membership.status = MembershipStatus.ACTIVE
        membership.save(update_fields=("status",))
        session = self.client.session
        session["active_organization_uuid"] = str(self.south.id)
        session.save()
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.north.display_name)
        self.assertNotContains(response, self.south.display_name)
        self.assertEqual(self.client.session["active_organization_uuid"], str(self.north.id))

    def test_cross_tenant_reads_random_ids_and_direct_urls_are_indistinguishable(self) -> None:
        north_recipient = self.create_recipient()
        south_recipient = self.create_recipient(
            organization=self.south, code="Synthetic South Recipient W-2"
        )
        self.activate_client(self.owner, self.north)
        self.assertEqual(
            self.client.get(
                reverse(
                    "care_profiles:recipient_detail",
                    kwargs={"recipient_id": north_recipient.id},
                )
            ).status_code,
            200,
        )
        for object_id in (south_recipient.id, uuid.uuid4()):
            with self.subTest(object_id=object_id):
                self.assertEqual(
                    self.client.get(
                        reverse(
                            "care_profiles:recipient_detail",
                            kwargs={"recipient_id": object_id},
                        )
                    ).status_code,
                    404,
                )

    def test_cross_tenant_media_export_assessment_and_audit_access_are_denied(self) -> None:
        south_recipient = self.create_recipient(
            organization=self.south, code="Synthetic South Recipient W-3"
        )
        interaction = RoutineInteraction.objects.create(
            organization=self.south,
            recipient=south_recipient,
            context=RoutineContext.MORNING_GREETING,
            created_by=self.south_owner,
        )
        export = PrivacyExport.objects.create(
            organization=self.south,
            subject_uuid=south_recipient.id,
            requested_by=self.south_owner,
            expires_at=timezone.now() + timedelta(hours=1),
            status="READY",
        )
        assessment, _ = self.create_draft_assessment()

        self.activate_client(self.privacy_admin, self.north)
        self.assertEqual(
            self.client.get(
                reverse(
                    "care_profiles:media_download",
                    kwargs={"interaction_id": interaction.id},
                )
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(
                reverse(
                    "governance:export_download",
                    kwargs={"export_id": export.id},
                )
            ).status_code,
            404,
        )

        self.activate_client(self.reviewer, self.north)
        self.assertEqual(
            self.client.get(
                reverse(
                    "simulations:assessment_review",
                    kwargs={"assessment_id": uuid.uuid4()},
                )
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(
                reverse(
                    "simulations:assessment_review",
                    kwargs={"assessment_id": assessment.id},
                )
            ).status_code,
            200,
        )

        self.activate_client(self.auditor, self.north)
        self.assertEqual(
            self.client.get(reverse("governance:audit_status")).status_code,
            200,
        )

    def test_forged_organization_fields_do_not_reassign_created_objects(self) -> None:
        self.activate_client(self.owner, self.north)
        response = self.client.post(
            reverse("care_profiles:recipient_create"),
            {
                "display_code": "Synthetic Forged Tenant Attempt",
                "organization": str(self.south.id),
                "organization_id": str(self.south.id),
            },
        )
        self.assertEqual(response.status_code, 302)
        recipient = self.north.care_recipients.get(display_code="Synthetic Forged Tenant Attempt")
        self.assertEqual(recipient.organization, self.north)
        self.assertFalse(self.south.care_recipients.filter(id=recipient.id).exists())

    def test_switch_tenant_rejects_nonmembership_and_external_redirect(self) -> None:
        self.activate_client(self.owner, self.north)
        response = self.client.post(
            reverse("organizations:switch"),
            {
                "organization_id": str(self.south.id),
                "next": "https://outside.invalid/collect",
            },
        )
        self.assertRedirects(response, reverse("dashboard"))
        self.assertEqual(self.client.session["active_organization_uuid"], str(self.north.id))
        response = self.client.post(
            reverse("organizations:switch"),
            {
                "organization_id": str(self.north.id),
                "next": "https://outside.invalid/collect",
            },
        )
        self.assertRedirects(response, reverse("dashboard"))
        self.assertNotIn("outside.invalid", response.url)

    def test_mutation_requires_post_and_csrf(self) -> None:
        self.activate_client(self.owner, self.north)
        self.assertEqual(self.client.get(reverse("organizations:switch")).status_code, 405)
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.owner)
        session = csrf_client.session
        session["active_organization_uuid"] = str(self.north.id)
        session.save()
        response = csrf_client.post(
            reverse("care_profiles:recipient_create"),
            {"display_code": "Synthetic CSRF Attempt"},
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(
            self.north.care_recipients.filter(display_code="Synthetic CSRF Attempt").exists()
        )


class BrowserSecurityAndAccessibilityTests(Care4DomainTestCase):
    def test_security_headers_are_strict_on_public_and_authenticated_pages(self) -> None:
        urls = [reverse("legal_notices"), reverse("login")]
        self.activate_client(self.owner, self.north)
        urls.append(reverse("dashboard"))
        for url in urls:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                csp = response.headers["Content-Security-Policy"]
                self.assertIn("default-src 'self'", csp)
                self.assertIn("object-src 'none'", csp)
                self.assertIn("frame-ancestors 'none'", csp)
                self.assertIn("base-uri 'self'", csp)
                self.assertIn("form-action 'self'", csp)
                self.assertNotIn("'unsafe-inline'", csp)
                self.assertEqual(response.headers["Referrer-Policy"], "no-referrer")
                self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
                self.assertEqual(response.headers["Cross-Origin-Opener-Policy"], "same-origin")
                self.assertEqual(response.headers["X-Frame-Options"], "DENY")
                self.assertEqual(
                    response.headers["Permissions-Policy"],
                    "camera=(), microphone=(), geolocation=()",
                )

    def test_capture_permissions_are_enabled_only_for_explicit_capture_route(self) -> None:
        recipient = self.create_recipient()
        interaction = RoutineInteraction.objects.create(
            organization=self.north,
            recipient=recipient,
            context=RoutineContext.MORNING_GREETING,
            created_by=self.privacy_admin,
        )
        self.activate_client(self.privacy_admin, self.north)
        url = reverse("care_profiles:capture", kwargs={"interaction_id": interaction.id})
        self.assertEqual(
            self.client.get(url).headers["Permissions-Policy"],
            "camera=(), microphone=(), geolocation=()",
        )
        with override_settings(ROUTINE_RECORDING_ENABLED=True):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                response.headers["Permissions-Policy"],
                "camera=(), microphone=(), geolocation=()",
            )
            self.north.recording_enabled = True
            self.north.save(update_fields=("recording_enabled",))
            interaction.consent_grant = self.create_active_consent(
                subject_uuid=recipient.id,
                purpose=ConsentPurpose.ROUTINE_RECORDING,
                actor=self.privacy_admin,
            )
            interaction.capture_mode = RoutineCaptureMode.AUDIO_RECORDING
            interaction.save(update_fields=("capture_mode", "consent_grant"))
            response = self.client.get(url)
            self.assertEqual(
                response.headers["Permissions-Policy"],
                "camera=(self), microphone=(self), geolocation=()",
            )
            self.assertEqual(
                self.client.get(reverse("dashboard")).headers["Permissions-Policy"],
                "camera=(), microphone=(), geolocation=()",
            )

    def test_capture_script_discards_on_cancel_background_and_navigation(self) -> None:
        controller = (settings.BASE_DIR / "static/js/routine-capture.js").read_text(
            encoding="utf-8"
        )
        core = (settings.BASE_DIR / "static/js/routine-capture-core.js").read_text(encoding="utf-8")
        self.assertIn('fileInput.value = "";', controller)
        self.assertIn('"visibilitychange"', controller)
        self.assertIn('"pagehide"', controller)
        self.assertIn("120_000", core)
        self.assertIn("15 * 1024 * 1024", core)
        self.assertIn("stopRecorder(oldRecorder)", core)
        self.assertIn("operation !== generation", core)

    def test_host_header_is_closed_and_no_wildcard_host_is_configured(self) -> None:
        self.assertNotIn("*", settings.ALLOWED_HOSTS)
        response = self.client.get(reverse("legal_notices"), HTTP_HOST="outside.invalid")
        self.assertEqual(response.status_code, 400)

    def test_profile_and_error_content_is_autoescaped(self) -> None:
        recipient = self.create_recipient()
        profile = self.create_profile(recipient)
        payload = '<script>alert("synthetic-xss")</script><img src=x onerror=alert(1)>'
        add_profile_item(
            profile,
            actor=self.owner,
            dimension=ProfileDimension.COMMUNICATION,
            source_label=SourceLabel.OBSERVED,
            source_date=date(2026, 7, 26),
            content=payload,
            source_reference="Synthetic XSS regression source",
        )
        self.activate_client(self.owner, self.north)
        response = self.client.get(
            reverse(
                "care_profiles:profile_intake",
                kwargs={"profile_id": profile.id},
            )
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, '<script>alert("synthetic-xss")</script>')
        self.assertContains(
            response, "&lt;script&gt;alert(&quot;synthetic-xss&quot;)&lt;/script&gt;"
        )
        self.assertNotContains(response, "onerror=alert(1)>")

    def test_rendered_pages_use_local_resources_and_accessible_landmarks(self) -> None:
        self.activate_client(self.owner, self.north)
        response = self.client.get(reverse("dashboard"))
        body = response.content.decode("utf-8")
        self.assertIn('<html lang="en">', body)
        self.assertEqual(body.count("<title>"), 1)
        self.assertIn('class="skip-link" href="#main-content"', body)
        self.assertIn('<main id="main-content" tabindex="-1">', body)
        self.assertIn('role="status"', body)
        external_assets = re.findall(r"""(?:src|href)=["'](?:https?:)?//[^"']+["']""", body, re.I)
        self.assertEqual(external_assets, [])
        self.assertNotIn("<iframe", body.lower())
        self.assertNotIn("<object", body.lower())

    def test_candidate_screen_discloses_exclusions_and_requires_no_camera_or_timer(
        self,
    ) -> None:
        session, _ = self.create_session()
        self.activate_client(self.candidate, self.north)
        response = self.client.get(
            reverse(
                "simulations:candidate_notice",
                kwargs={"session_id": session.id},
            )
        )
        self.assertEqual(response.status_code, 200)
        text = response.content.decode("utf-8").lower()
        for phrase in (
            "representative",
            "not an exact prediction",
            "human review",
            "accommodation",
            "appeal",
            "facial",
            "vocal emotion",
            "accent",
            "personality",
        ):
            self.assertIn(phrase, text)
        self.assertNotIn("<video", text)
        self.assertNotIn("<audio", text)
        self.assertNotIn('type="file"', text)


class SafeLoggingTests(Care4DomainTestCase):
    def test_redaction_filter_discards_message_and_sensitive_attributes(self) -> None:
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        handler.addFilter(RedactionFilter())
        handler.setFormatter(SafeJsonFormatter())
        marker = "SYNTHETIC-SENSITIVE-PROFILE-TEXT-58fd"
        record = logging.LogRecord(
            name=f"care4.synthetic.{uuid.uuid4()}",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="unsafe %s",
            args=(marker,),
            exc_info=None,
        )
        record.__dict__.update(
            {
                "safe_event_code": "profile.operation_denied",
                "profile": marker,
                "safe_metadata": {
                    "route": "profile_review",
                    "result": "DENIED",
                    "email": "synthetic@example.invalid",
                },
            },
        )
        handler.handle(record)
        rendered = stream.getvalue()
        self.assertIn("profile.operation_denied", rendered)
        self.assertIn("profile_review", rendered)
        self.assertNotIn(marker, rendered)
        self.assertNotIn("synthetic@example.invalid", rendered)

    def test_security_middleware_overwrites_unsafe_downstream_headers(self) -> None:
        request = RequestFactory().get("/synthetic/")

        def downstream(_: object) -> HttpResponse:
            response = HttpResponse("synthetic")
            response.headers["Referrer-Policy"] = "unsafe-url"
            response.headers["Permissions-Policy"] = "camera=*"
            return response

        response = SecurityHeadersMiddleware(downstream)(request)
        self.assertEqual(response.headers["Referrer-Policy"], "no-referrer")
        self.assertEqual(
            response.headers["Permissions-Policy"],
            "camera=(), microphone=(), geolocation=()",
        )
