from __future__ import annotations

import os
import secrets
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import transaction

from apps.organizations.models import User
from care4.safe_files import (
    SafeFileError,
    SafeFileMissingError,
    read_bounded_regular_file,
)

from .bootstrap_admin import DEMO_CANDIDATE_USERNAME

MAX_CREDENTIAL_BYTES = 16_384


def _write_private_exclusive(path: Path, content: bytes) -> None:
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(content)
        handle.flush()
        os.fsync(handle.fileno())


class Command(BaseCommand):
    help = (
        "Explicitly rotate local bootstrap credentials during a demo reset without printing them."
    )

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--credentials-file", required=True)

    def handle(self, *args: object, **options: object) -> None:
        destination = Path(str(options["credentials_file"]))
        expected = Path(settings.DATA_ROOT) / "bootstrap-credentials.txt"
        if destination.absolute() != expected.absolute():
            raise CommandError("Credentials file must be the configured Care4 credentials path")
        if destination.exists() and destination.is_symlink():
            raise CommandError("Credentials path must not be a symlink")
        destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        prior_content: bytes | None = None
        try:
            prior_content = read_bounded_regular_file(
                trusted_root=destination.parent,
                relative_path=destination.name,
                maximum_bytes=MAX_CREDENTIAL_BYTES,
                purpose="Bootstrap credentials file",
            )
        except SafeFileMissingError:
            pass
        except SafeFileError as exc:
            raise CommandError("Existing credentials file is unreadable or unsafe") from exc

        password = secrets.token_urlsafe(24)
        candidate = User.objects.filter(
            username=DEMO_CANDIDATE_USERNAME,
            is_active=True,
        ).first()
        candidate_password = secrets.token_urlsafe(24) if candidate is not None else None
        content = bytearray(f"username=care4-admin\npassword={password}\n".encode())
        if candidate_password is not None:
            content.extend(
                (
                    f"demo_candidate_username={DEMO_CANDIDATE_USERNAME}\n"
                    f"demo_candidate_password={candidate_password}\n"
                ).encode()
            )
        temporary = destination.with_name(f".{destination.name}.{secrets.token_hex(8)}.tmp")
        replaced = False
        try:
            _write_private_exclusive(temporary, bytes(content))
            with transaction.atomic():
                administrator = User.objects.filter(
                    username="care4-admin",
                    is_superuser=True,
                ).first()
                if administrator is None:
                    User.objects.create_superuser(
                        username="care4-admin",
                        password=password,
                        display_label="Local Care4 Administrator",
                    )
                else:
                    administrator.set_password(password)
                    administrator.is_active = True
                    administrator.deleted_at = None
                    administrator.save(
                        update_fields=("password", "is_active", "deleted_at"),
                    )
                if candidate is not None and candidate_password is not None:
                    candidate.set_password(candidate_password)
                    candidate.save(update_fields=("password",))
                os.replace(temporary, destination)
                replaced = True
                if os.name != "nt":
                    destination.chmod(0o600)
        except Exception as exc:
            temporary.unlink(missing_ok=True)
            if replaced:
                try:
                    if prior_content is None:
                        destination.unlink(missing_ok=True)
                    else:
                        recovery = destination.with_name(
                            f".{destination.name}.{secrets.token_hex(8)}.recovery"
                        )
                        _write_private_exclusive(recovery, prior_content)
                        os.replace(recovery, destination)
                except OSError as recovery_error:
                    raise CommandError(
                        "Credential reset failed and the prior credential file could not "
                        "be restored; stop and perform local account recovery"
                    ) from recovery_error
            raise CommandError("Bootstrap credential reset failed") from exc
        finally:
            for index in range(len(content)):
                content[index] = 0
        self.stdout.write(
            "Local bootstrap credentials were explicitly rotated and written to the "
            "protected credential file."
        )
