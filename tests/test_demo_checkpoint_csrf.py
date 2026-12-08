"""CSRF-backed regression for the candidate actions used in the interview route."""

from __future__ import annotations

import re
import uuid
from pathlib import Path

from django.test import Client, override_settings
from django.urls import reverse

from apps.simulations.models import Assessment, SessionState, SimulationSession
from apps.simulations.services import NOTICE_DIGEST, NOTICE_VERSION
from tests.domain_support import Care4DomainTestCase


class DemoCheckpointCsrfTests(Care4DomainTestCase):
    def _candidate_client(self) -> Client:
        client = Client(enforce_csrf_checks=True, HTTP_HOST="127.0.0.1")
        client.force_login(self.candidate)
        session = client.session
        session["active_organization_uuid"] = str(self.north.id)
        session.save()
        return client

    def _without_notice(self) -> SimulationSession:
        session, _turn = self.create_session()
        SimulationSession.objects.filter(id=session.id).update(notice_acceptance=None)
        session.refresh_from_db()
        return session

    @staticmethod
    def _csrf_token(client: Client) -> str:
        cookie = client.cookies.get("csrftoken")
        if cookie is None:
            raise AssertionError("Expected the rendered form to issue a CSRF cookie")
        return cookie.value

    def test_notice_start_turn_completion_and_duplicate_use_csrf_backed_views(self) -> None:
        session = self._without_notice()
        client = self._candidate_client()
        notice_url = reverse("simulations:candidate_notice", args=(session.id,))
        self.assertEqual(client.get(notice_url).status_code, 200)
        notice_data = {
            "action": "accept",
            "understood": "on",
            "notice_version": NOTICE_VERSION,
            "disclosure_digest": NOTICE_DIGEST,
        }
        self.assertEqual(client.post(notice_url, notice_data).status_code, 403)
        csrf_token = self._csrf_token(client)
        accepted = client.post(
            notice_url,
            {**notice_data, "csrfmiddlewaretoken": csrf_token},
            HTTP_X_CSRFTOKEN=csrf_token,
        )
        self.assertEqual(accepted.status_code, 302)

        session.refresh_from_db()
        self.assertIsNotNone(session.notice_acceptance_id)
        session_url = reverse("simulations:session", args=(session.id,))
        start_data = {
            "action": "start",
            "start-expected_revision": session.revision,
            "start-request_token": uuid.uuid4(),
            "csrfmiddlewaretoken": csrf_token,
        }
        self.assertEqual(
            client.post(session_url, start_data, HTTP_X_CSRFTOKEN=csrf_token).status_code,
            302,
        )
        session.refresh_from_db()
        self.assertEqual(session.state, SessionState.IN_PROGRESS)

        turn_data = {
            "action": "turn",
            "action_codes": "ACKNOWLEDGE_CONCERN",
            "question_code": "",
            "rationale": "Synthetic optional rationale; never automatically scored.",
            "expected_revision": session.revision,
            "request_token": uuid.uuid4(),
            "csrfmiddlewaretoken": csrf_token,
        }
        completed = client.post(
            session_url,
            turn_data,
            follow=True,
            HTTP_X_CSRFTOKEN=csrf_token,
        )
        self.assertEqual(completed.status_code, 200)
        self.assertContains(completed, "Simulation complete")
        session.refresh_from_db()
        self.assertEqual(session.state, SessionState.COMPLETED)
        self.assertEqual(session.turns.count(), 1)
        self.assertTrue(Assessment.objects.filter(session=session).exists())

        replayed = client.post(
            session_url,
            turn_data,
            follow=True,
            HTTP_X_CSRFTOKEN=csrf_token,
        )
        self.assertEqual(replayed.status_code, 200)
        self.assertEqual(session.turns.count(), 1)

    def test_notice_decline_is_csrf_backed_and_creates_no_result(self) -> None:
        session = self._without_notice()
        client = self._candidate_client()
        notice_url = reverse("simulations:candidate_notice", args=(session.id,))
        self.assertEqual(client.get(notice_url).status_code, 200)
        csrf_token = self._csrf_token(client)
        declined = client.post(
            notice_url,
            {"action": "decline", "csrfmiddlewaretoken": csrf_token},
            follow=True,
            HTTP_X_CSRFTOKEN=csrf_token,
        )
        self.assertEqual(declined.status_code, 200)
        self.assertContains(declined, "declined this optional simulation")
        session.refresh_from_db()
        self.assertEqual(session.state, SessionState.ABANDONED)
        self.assertEqual(session.turns.count(), 0)
        self.assertFalse(Assessment.objects.filter(session=session).exists())

    @override_settings(
        ALLOWED_HOSTS=["127.0.0.1", "localhost"],
        CSRF_TRUSTED_ORIGINS=[
            "http://127.0.0.1:8000",
            "http://localhost:8000",
        ],
        CSRF_COOKIE_SECURE=False,
        SESSION_COOKIE_SECURE=False,
        SECURE_REFERRER_POLICY="same-origin",
    )
    def test_login_requires_and_accepts_the_exact_loopback_origin(self) -> None:
        self.owner.set_password("Synthetic-local-login-password-42!")
        self.owner.save(update_fields=("password",))
        login_url = reverse("login")

        client = Client(enforce_csrf_checks=True, HTTP_HOST="127.0.0.1:8000")
        login_page = client.get(login_url)
        self.assertEqual(login_page.status_code, 200)
        self.assertEqual(login_page.headers["Referrer-Policy"], "same-origin")
        csrf_cookie = client.cookies.get("csrftoken")
        self.assertIsNotNone(csrf_cookie)
        assert csrf_cookie is not None
        accepted = client.post(
            login_url,
            {
                "username": self.owner.username,
                "password": "Synthetic-local-login-password-42!",
                "csrfmiddlewaretoken": csrf_cookie.value,
            },
            HTTP_ORIGIN="http://127.0.0.1:8000",
        )
        self.assertEqual(accepted.status_code, 302)

        opaque_client = Client(enforce_csrf_checks=True, HTTP_HOST="127.0.0.1:8000")
        self.assertEqual(opaque_client.get(login_url).status_code, 200)
        opaque_cookie = opaque_client.cookies.get("csrftoken")
        self.assertIsNotNone(opaque_cookie)
        assert opaque_cookie is not None
        rejected = opaque_client.post(
            login_url,
            {
                "username": self.owner.username,
                "password": "Synthetic-local-login-password-42!",
                "csrfmiddlewaretoken": opaque_cookie.value,
            },
            HTTP_ORIGIN="null",
        )
        self.assertEqual(rejected.status_code, 403)

    def test_every_internal_post_form_renders_a_csrf_token(self) -> None:
        template_root = Path(__file__).resolve().parents[1] / "templates"
        post_form = re.compile(
            r"<form\b(?=[^>]*\bmethod=[\"']post[\"'])[^>]*>(.*?)</form>",
            re.IGNORECASE | re.DOTALL,
        )
        checked = 0
        for path in sorted(template_root.rglob("*.html")):
            source = path.read_text(encoding="utf-8")
            for body in post_form.findall(source):
                checked += 1
                self.assertIn("{% csrf_token %}", body, str(path))
        self.assertGreater(checked, 30)
