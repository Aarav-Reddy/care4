from __future__ import annotations

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from apps.core.customer_demo import provision_customer_credentials, seed_customer_demo


class Command(BaseCommand):
    help = "Provision the isolated localhost-only synthetic customer demonstration."

    def handle(self, *args: object, **options: object) -> None:
        try:
            fixtures = seed_customer_demo()
            created = provision_customer_credentials(fixtures.owner)
        except ValidationError as exc:
            raise CommandError(str(exc)) from exc
        state = "created" if created else "preserved and validated"
        self.stdout.write(
            "Synthetic customer sandbox is ready; protected customer credentials were "
            f"{state} without displaying them."
        )
