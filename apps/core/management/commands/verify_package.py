from __future__ import annotations

import json
import uuid

from django.core.management.base import BaseCommand, CommandError, CommandParser

from apps.simulations.models import SignedAssessmentPackage
from apps.simulations.services import verify_signed_package


class Command(BaseCommand):
    help = "Verify an encrypted signed assessment package before use."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--package-id")

    def handle(self, *args: object, **options: object) -> None:
        packages = SignedAssessmentPackage.objects.order_by("id")
        raw_package_id = options.get("package_id")
        if raw_package_id:
            try:
                package_id = uuid.UUID(str(raw_package_id))
            except ValueError as exc:
                raise CommandError("Package ID must be a UUID") from exc
            packages = packages.filter(id=package_id)
            if not packages.exists():
                raise CommandError("Package not found")
        results = []
        for package in packages:
            payload = verify_signed_package(package)
            results.append(
                {
                    "valid": True,
                    "package_uuid": str(package.id),
                    "content_digest": payload["content_digest"],
                    "signature_algorithm": payload["signature_algorithm"],
                    "signing_key_version": payload["signing_key_version"],
                }
            )
        self.stdout.write(
            json.dumps(
                {
                    "valid": True,
                    "package_count": len(results),
                    "packages": results,
                },
                sort_keys=True,
            )
        )
