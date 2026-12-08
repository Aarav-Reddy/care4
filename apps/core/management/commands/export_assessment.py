from __future__ import annotations

import os
import uuid

from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management.base import BaseCommand, CommandError, CommandParser

from apps.governance.crypto import VaultError
from apps.organizations.models import User
from apps.simulations.models import Assessment, SignedAssessmentPackage
from apps.simulations.services import (
    AssessmentReviewError,
    create_signed_package,
    persist_signed_package_export,
)


class Command(BaseCommand):
    help = "Export a verified signed assessment package under the local exports root."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--assessment-id", required=True)
        parser.add_argument("--format", choices=("plaintext", "encrypted"), default="plaintext")

    def handle(self, *args: object, **options: object) -> None:
        try:
            assessment = Assessment.objects.get(id=uuid.UUID(str(options["assessment_id"])))
        except (ValueError, Assessment.DoesNotExist) as exc:
            raise CommandError("Assessment not found") from exc
        actor = User.objects.filter(
            username="care4-admin",
            is_superuser=True,
            is_active=True,
            deleted_at__isnull=True,
        ).first()
        if actor is None:
            raise CommandError("The active local care4-admin account is required")
        if options["format"] == "encrypted":
            passphrase = os.environ.get("CARE4_EXPORT_PASSPHRASE", "")
            if not passphrase:
                raise CommandError("CARE4_EXPORT_PASSPHRASE is required for encrypted export")
            export_format = "passphrase"
        else:
            passphrase = None
            export_format = "plaintext"
        try:
            package = SignedAssessmentPackage.objects.filter(assessment=assessment).order_by(
                "-created_at"
            ).first() or create_signed_package(assessment, actor=actor)
            if passphrase is None:
                artifact = persist_signed_package_export(
                    package,
                    actor=actor,
                    export_format=export_format,
                )
            else:
                artifact = persist_signed_package_export(
                    package,
                    actor=actor,
                    export_format=export_format,
                    passphrase=passphrase,
                )
        except (
            AssessmentReviewError,
            OSError,
            PermissionDenied,
            ValidationError,
            VaultError,
        ) as exc:
            raise CommandError("Assessment export is not authorized or available") from exc
        self.stdout.write(
            "Sensitive assessment export staged under bounded application retention; "
            "a copied or delivered file leaves application-controlled protections: "
            f"{artifact.storage_name}"
        )
