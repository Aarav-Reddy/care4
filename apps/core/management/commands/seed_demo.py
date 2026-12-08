from __future__ import annotations

import json

from django.core.management.base import BaseCommand

from apps.core.demo import seed_demo


class Command(BaseCommand):
    help = "Idempotently seed the complete synthetic Care4 demonstration."

    def handle(self, *args: object, **options: object) -> None:
        self.stdout.write(json.dumps(seed_demo(), sort_keys=True))
