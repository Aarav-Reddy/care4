from __future__ import annotations

import json

from django.core.management.base import BaseCommand

from apps.core.demo import delete_demo_data, seed_demo


class Command(BaseCommand):
    help = "Explicitly delete and reseed only Care4 synthetic demonstration data."

    def handle(self, *args: object, **options: object) -> None:
        result = {"deletion": delete_demo_data(), "seed": seed_demo()}
        self.stdout.write(json.dumps(result, sort_keys=True))
