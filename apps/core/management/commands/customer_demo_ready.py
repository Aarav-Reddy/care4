from __future__ import annotations

import json

from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.core.management.base import BaseCommand, CommandError

from apps.core.customer_demo import customer_demo_readiness
from apps.governance.crypto import VaultError


class Command(BaseCommand):
    help = "Run read-only readiness checks for the isolated synthetic customer demo."

    def handle(self, *args: object, **options: object) -> None:
        try:
            result = customer_demo_readiness()
        except (ObjectDoesNotExist, OSError, ValidationError, VaultError) as exc:
            raise CommandError("Customer demo is unavailable or inconsistent") from exc
        self.stdout.write(json.dumps(result, sort_keys=True))
