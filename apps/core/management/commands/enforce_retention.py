from __future__ import annotations

import json

from django.core.management.base import BaseCommand, CommandError

from apps.care_profiles.services import enforce_media_retention
from apps.governance.exporting import enforce_export_retention
from apps.workforce.services import expire_due_readiness


class Command(BaseCommand):
    help = "Enforce bounded raw-media and generated-export retention."

    def handle(self, *args: object, **options: object) -> None:
        media_result = enforce_media_retention()
        export_result = enforce_export_retention()
        readiness_expired = expire_due_readiness()
        result = {
            "schema_version": "1.0",
            "media": media_result,
            "exports": export_result,
            "readiness": {"expired": readiness_expired},
        }
        self.stdout.write(json.dumps(result, sort_keys=True))
        if media_result["failures"] or export_result["failures"]:
            raise CommandError("One or more retention deletions failed and require retry")
