"""Provision the public logins in the marker-owned fictional interview runtime."""

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.core.interview_login import (
    CANDIDATE_ID,
    PUBLIC_PASSWORD,
    PUBLIC_USERNAME,
    STAFF_ID,
    STAFF_PASSWORD,
    STAFF_USERNAME,
    eligible_interview_user,
    interview_runtime,
)
from apps.organizations.models import User

from .bootstrap_admin import DEMO_CANDIDATE_USERNAME


class Command(BaseCommand):
    help = "Set the public candidate and walkthrough logins for the default isolated interview."

    @transaction.atomic
    def handle(self, *args: object, **options: object) -> None:
        if not interview_runtime():
            raise CommandError("The default marker-owned DEMO interview is required.")
        candidate = (
            User.objects.select_for_update().defer("password").filter(pk=CANDIDATE_ID).first()
        )
        if (
            candidate is None
            or candidate.username not in {DEMO_CANDIDATE_USERNAME, PUBLIC_USERNAME}
            or not eligible_interview_user(candidate)
            or User.objects.filter(username__iexact=PUBLIC_USERNAME)
            .exclude(pk=CANDIDATE_ID)
            .exists()
        ):
            raise CommandError("The fictional candidate identity or role does not match.")
        if candidate.username != PUBLIC_USERNAME or not candidate.check_password(PUBLIC_PASSWORD):
            candidate.username = PUBLIC_USERNAME
            candidate.set_password(PUBLIC_PASSWORD)
            candidate.save(update_fields=("username", "password"))
        if User.objects.filter(username__iexact=STAFF_USERNAME).exclude(pk=STAFF_ID).exists():
            raise CommandError("The fictional staff username is already in use.")
        staff, created = (
            User.objects.select_for_update()
            .defer("password")
            .get_or_create(
                pk=STAFF_ID,
                defaults={
                    "username": STAFF_USERNAME,
                    "display_label": "Fictional Staff Walkthrough",
                },
            )
        )
        if not eligible_interview_user(staff):
            raise CommandError("The fictional staff walkthrough identity or permissions changed.")
        if created or not staff.check_password(STAFF_PASSWORD):
            staff.set_password(STAFF_PASSWORD)
            staff.save(update_fields=("password",))
        self.stdout.write("Public fictional interview logins are ready.")
