from __future__ import annotations

import base64
import binascii
import os

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.governance.crypto import rewrap_tenant_keys
from apps.organizations.models import Organization


def _read_key(variable: str) -> bytes:
    raw = os.environ.get(variable, "")
    if not raw or len(raw) > 256:
        raise CommandError(f"{variable} is missing or malformed")
    try:
        key = base64.b64decode(raw.encode("ascii"), altchars=b"-_", validate=True)
    except (binascii.Error, ValueError, UnicodeEncodeError) as exc:
        raise CommandError("Key material is not valid URL-safe base64") from exc
    if len(key) != 32:
        raise CommandError("Key material must decode to exactly 32 bytes")
    return key


class Command(BaseCommand):
    help = "Rewrap tenant keys for local master-key rotation without record decryption."

    @transaction.atomic
    def handle(self, *args: object, **options: object) -> None:
        old_key = _read_key("CARE4_OLD_MASTER_KEY")
        new_key = _read_key("CARE4_NEW_MASTER_KEY")
        count = 0
        for organization in Organization.objects.select_for_update().order_by("id"):
            count += rewrap_tenant_keys(
                organization, old_master_key=old_key, new_master_key=new_key
            )
        self.stdout.write(
            f"Rewrapped {count} organization key version(s). "
            "Update the protected secrets file before the next application process starts."
        )
