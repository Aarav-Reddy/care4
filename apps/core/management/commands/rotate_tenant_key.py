from __future__ import annotations

import json
import uuid

from django.core.management.base import BaseCommand, CommandError, CommandParser

from apps.governance.audit import append_event
from apps.governance.crypto import rotate_tenant_key
from apps.organizations.models import Organization, User


class Command(BaseCommand):
    help = "Rotate an organization data key; old key versions remain readable."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--organization-id", required=True)
        parser.add_argument("--reason-code", required=True)

    def handle(self, *args: object, **options: object) -> None:
        try:
            organization_id = uuid.UUID(str(options["organization_id"]))
            organization = Organization.objects.get(id=organization_id)
        except (ValueError, Organization.DoesNotExist) as exc:
            raise CommandError("Organization not found") from exc
        actor = User.objects.filter(is_superuser=True, is_active=True).order_by("id").first()
        if actor is None:
            raise CommandError("An active local system administrator is required")
        reason_code = str(options["reason_code"])
        if not 1 <= len(reason_code) <= 64 or not reason_code.replace("_", "").isalnum():
            raise CommandError("Reason code must contain 1 to 64 letters, numbers, or underscores")
        key = rotate_tenant_key(organization, reason=reason_code)
        append_event(
            organization=organization,
            actor_uuid=actor.id,
            action_code="key.tenant_rotated",
            object_type="organization_key",
            object_uuid=key.id,
            result_code="SUCCESS",
        )
        self.stdout.write(
            json.dumps(
                {
                    "organization_uuid": str(organization.id),
                    "active_key_version": key.key_version,
                },
                sort_keys=True,
            )
        )
