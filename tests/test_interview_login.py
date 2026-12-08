from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from apps.core.demo import delete_demo_data
from apps.core.interview_login import (
    CANDIDATE_ID,
    NORTH_ID,
    PUBLIC_PASSWORD,
    PUBLIC_USERNAME,
    STAFF_ID,
    STAFF_PASSWORD,
    STAFF_USERNAME,
)
from apps.organizations.models import Membership, MembershipStatus, Organization, Role, User
from care4.config import DEMO_RUNTIME_MARKER, DEMO_RUNTIME_MARKER_NAME


class InterviewLoginTests(TestCase):
    def setUp(self) -> None:
        local_tmp = Path(settings.DATA_ROOT) / "tmp"
        local_tmp.mkdir(mode=0o700, parents=True, exist_ok=True)
        directory = TemporaryDirectory(dir=local_tmp)
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name)
        self.root = self.base / ".care4" / "interview-demo"
        self.root.mkdir(parents=True)
        self.marker = self.root / DEMO_RUNTIME_MARKER_NAME
        self.marker.write_bytes(DEMO_RUNTIME_MARKER)
        self.enterContext(
            override_settings(
                BASE_DIR=self.base,
                DATA_ROOT=self.root,
                CARE4_OPERATIONAL_MODE="DEMO",
                CARE4_LOOPBACK_INTERVIEW_LOGIN=True,
                ALLOWED_HOSTS=["localhost"],
            )
        )
        self.client.defaults["HTTP_HOST"] = "localhost"
        self.candidate = User.objects.create_user(pk=CANDIDATE_ID, username="demo-care-worker-c201")
        self.north = Organization.objects.create(pk=NORTH_ID, display_name="Fictional North")
        Membership.objects.create(
            user=self.candidate,
            organization=self.north,
            role=Role.CARE_WORKER,
            status=MembershipStatus.ACTIVE,
        )
        self.payload = {"username": PUBLIC_USERNAME, "password": PUBLIC_PASSWORD}
        self.staff_payload = {"username": STAFF_USERNAME, "password": STAFF_PASSWORD}

    def provision(self) -> None:
        call_command("provision_interview_login", stdout=StringIO())

    def test_normal_sign_in_and_idempotent_provision(self) -> None:
        self.provision()
        self.candidate.refresh_from_db()
        initial_password_hash = self.candidate.password
        self.provision()
        self.candidate.refresh_from_db()
        self.assertEqual(self.candidate.password, initial_password_hash)
        self.assertEqual(self.candidate.username, PUBLIC_USERNAME)
        self.assertContains(self.client.get("/sign-in/"), PUBLIC_PASSWORD)
        signed_in = self.client.post("/sign-in/?next=/presenter/", self.payload)
        self.assertRedirects(signed_in, "/simulations/sessions/", fetch_redirect_response=False)
        self.assertEqual(self.client.session["_auth_user_id"], str(CANDIDATE_ID))
        self.assertEqual(self.client.get("/").wsgi_request.user.pk, CANDIDATE_ID)

    def test_denies_wrong_password_remote_clients_and_elevated_session(self) -> None:
        self.provision()
        self.assertEqual(
            self.client.post("/sign-in/", {**self.payload, "password": "incorrect"}).status_code,
            200,
        )
        self.assertEqual(
            self.client.post("/sign-in/", self.payload, REMOTE_ADDR="192.0.2.10").status_code, 200
        )
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertEqual(self.client.post("/sign-in/", self.payload).status_code, 302)
        self.assertFalse(
            self.client.get("/", REMOTE_ADDR="192.0.2.10").wsgi_request.user.is_authenticated
        )
        self.assertEqual(self.client.post("/sign-in/", self.payload).status_code, 302)
        Membership.objects.create(user=self.candidate, organization=self.north, role=Role.AUDITOR)
        self.assertFalse(self.client.get("/").wsgi_request.user.is_authenticated)
        with self.assertRaises(CommandError):
            self.provision()
        self.client.logout()
        self.assertEqual(self.client.post("/sign-in/", self.payload).status_code, 200)

    def test_denies_other_runtime_and_missing_marker(self) -> None:
        self.provision()
        for changes in (
            {"CARE4_OPERATIONAL_MODE": "TRAINING"},
            {"CARE4_CUSTOMER_DEMO": True, "ROOT_URLCONF": "care4.customer_demo_urls"},
            {"DATA_ROOT": self.root.parent},
            {"CARE4_LOOPBACK_INTERVIEW_LOGIN": False},
        ):
            with self.subTest(changes=changes), override_settings(**changes):
                with self.assertRaises(CommandError):
                    self.provision()
                self.assertEqual(self.client.post("/sign-in/", self.payload).status_code, 200)
        self.marker.unlink()
        with self.assertRaises(CommandError):
            self.provision()
        self.assertEqual(self.client.post("/sign-in/", self.payload).status_code, 200)

    def test_preserves_conflicting_user_and_staff_candidate(self) -> None:
        other = User.objects.create_user(username="c101", password="OtherSyntheticPassword")
        with self.assertRaises(CommandError):
            self.provision()

        self.candidate.refresh_from_db()
        self.assertFalse(self.candidate.has_usable_password())
        other.refresh_from_db()
        self.assertTrue(other.check_password("OtherSyntheticPassword"))
        other.username = "fixture"
        other.save(update_fields=("username",))
        self.candidate.is_staff = True
        self.candidate.save(update_fields=("is_staff",))
        with self.assertRaises(CommandError):
            self.provision()

    def test_fixture_deletion_removes_public_candidate(self) -> None:
        self.provision()
        other = User.objects.create_user(username="unrelated")
        delete_demo_data()
        self.assertFalse(User.objects.filter(pk=CANDIDATE_ID).exists())
        self.assertFalse(User.objects.filter(pk=STAFF_ID).exists())
        self.assertTrue(User.objects.filter(pk=other.pk).exists())

    def test_front_page_publishes_both_and_staff_has_one_read_only_page(self) -> None:
        self.provision()
        landing = self.client.get("/", follow=True)
        for value in (PUBLIC_USERNAME, PUBLIC_PASSWORD, STAFF_USERNAME, STAFF_PASSWORD):
            self.assertContains(landing, value)
        entry = self.client.post("/sign-in/?next=/presenter/", self.staff_payload)
        self.assertRedirects(entry, "/interview/staff/")
        page = self.client.get("/interview/staff/")
        self.assertContains(page, "Fictional staff walkthrough")
        self.assertEqual(page.headers["Cache-Control"], "private, no-store")
        self.assertRedirects(self.client.get("/"), "/interview/staff/")
        for path in ("/presenter/", "/simulations/sessions/", "/care-profiles/", "/organizations/"):
            self.assertEqual(self.client.get(path).status_code, 403)
        self.assertEqual(
            self.client.post("/interview/staff/", {"outcome": "approve"}).status_code, 405
        )
        self.assertEqual(self.client.post("/organizations/switch/").status_code, 403)
        self.assertIn(self.client.post("/sign-out/").status_code, {200, 302})
        self.assertNotIn("_auth_user_id", self.client.session)
        self.client.post("/sign-in/", self.payload)
        self.assertEqual(self.client.get("/interview/staff/").status_code, 403)

    def test_staff_denied_after_role_change_and_outside_interview(self) -> None:
        self.provision()
        self.assertEqual(
            self.client.post("/sign-in/", self.staff_payload, REMOTE_ADDR="192.0.2.1").status_code,
            200,
        )
        with override_settings(CARE4_OPERATIONAL_MODE="TRAINING"):
            self.assertNotContains(self.client.get("/sign-in/"), STAFF_PASSWORD)
            self.assertEqual(self.client.post("/sign-in/", self.staff_payload).status_code, 200)
        self.assertEqual(self.client.post("/sign-in/", self.staff_payload).status_code, 302)
        staff = User.objects.get(pk=STAFF_ID)
        self.assertFalse(staff.is_superuser)
        self.assertFalse(staff.is_staff)
        self.assertFalse(staff.memberships.exists())
        Membership.objects.create(user=staff, organization=self.north, role=Role.AUDITOR)
        self.assertEqual(self.client.get("/interview/staff/").status_code, 403)
        with self.assertRaises(CommandError):
            self.provision()

    def test_staff_collision_preserves_other_account_and_rolls_back_candidate(self) -> None:
        other = User.objects.create_user(username=STAFF_USERNAME, password=STAFF_PASSWORD)
        with self.assertRaises(CommandError):
            self.provision()
        other.refresh_from_db()
        self.assertTrue(other.check_password(STAFF_PASSWORD))
        self.candidate.refresh_from_db()
        self.assertEqual(self.candidate.username, "demo-care-worker-c201")
        self.assertEqual(self.client.post("/sign-in/", self.staff_payload).status_code, 200)
