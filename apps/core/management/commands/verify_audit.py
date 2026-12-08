from __future__ import annotations

import json
import uuid

from django.core.management.base import BaseCommand, CommandError, CommandParser

from apps.governance.audit import verify_chain
from apps.organizations.models import Organization


class Command(BaseCommand):
    help = "Verify one or all tenant-local audit hash chains."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--organization")

    def handle(self, *args: object, **options: object) -> None:
        organizations = Organization.objects.order_by("id")
        raw_organization = options.get("organization")
        if raw_organization:
            try:
                organization_id = uuid.UUID(str(raw_organization))
            except ValueError as exc:
                raise CommandError("Organization must be a UUID") from exc
            organizations = organizations.filter(id=organization_id)
            if not organizations.exists():
                raise CommandError("Organization not found")
        results = [verify_chain(item) for item in organizations]
        self.stdout.write(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "valid": all(item["valid"] for item in results),
                    "organizations": results,
                },
                sort_keys=True,
            )
        )
        if not all(item["valid"] for item in results):
            raise CommandError("Audit-chain verification failed")
