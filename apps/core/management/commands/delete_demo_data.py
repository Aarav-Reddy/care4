from __future__ import annotations

import json

from django.core.management.base import BaseCommand

from apps.core.demo import delete_demo_data


class Command(BaseCommand):
    help = "Delete synthetic demonstration content and retain minimal audit tombstones."

    def handle(self, *args: object, **options: object) -> None:
        self.stdout.write(json.dumps(delete_demo_data(), sort_keys=True))
