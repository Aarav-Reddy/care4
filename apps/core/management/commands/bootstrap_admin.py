from __future__ import annotations

import os
import secrets
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import transaction

from apps.organizations.models import User
from care4.safe_files import SafeFileError, read_bounded_regular_file

DEMO_CANDIDATE_USERNAME = "demo-care-worker-c201"


class Command(BaseCommand):
    help = "Create the local administrator and write one-time credentials without printing them."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--credentials-file", required=True)

    def handle(self, *args: object, **options: object) -> None:
        destination = Path(str(options["credentials_file"]))
        expected = Path(settings.DATA_ROOT) / "bootstrap-credentials.txt"
        if destination.absolute() != expected.absolute():
            raise CommandError("Credentials file must be the configured Care4 credentials path")
        if destination.exists() and destination.is_symlink():
            raise CommandError("Credentials path must not be a symlink")
        user = User.objects.filter(username="care4-admin", is_superuser=True).first()
        if user and destination.is_file():
            self._validate_demo_candidate_credential(destination)
            self.stdout.write("Administrator and one-time credentials already exist.")
            return
        if user or destination.exists():
            raise CommandError(
                "Partial administrator bootstrap detected; refusing to overwrite. "
                "Recover or explicitly reset the local demo."
            )
        destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        password = secrets.token_urlsafe(24)
        candidate = User.objects.filter(username=DEMO_CANDIDATE_USERNAME, is_active=True).first()
        candidate_password = secrets.token_urlsafe(24) if candidate is not None else None
        temporary = destination.with_name(f".{destination.name}.{secrets.token_hex(8)}.tmp")
        try:
            descriptor = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                handle.write("username=care4-admin\n")
                handle.write(f"password={password}\n")
                if candidate_password is not None:
                    handle.write(f"demo_candidate_username={DEMO_CANDIDATE_USERNAME}\n")
                    handle.write(f"demo_candidate_password={candidate_password}\n")
                handle.flush()
                os.fsync(handle.fileno())
            with transaction.atomic():
                User.objects.create_superuser(
                    username="care4-admin",
                    password=password,
                    display_label="Local Care4 Administrator",
                )
                if candidate is not None and candidate_password is not None:
                    candidate.set_password(candidate_password)
                    candidate.save(update_fields=("password",))
                os.replace(temporary, destination)
                try:
                    destination.chmod(0o600)
                except OSError:
                    pass
        except Exception:
            temporary.unlink(missing_ok=True)
            if (
                destination.exists()
                and not User.objects.filter(username="care4-admin", is_superuser=True).exists()
            ):
                destination.unlink(missing_ok=True)
            raise
        self.stdout.write(
            "Administrator created; one-time credentials were written to the protected file."
        )

    def _validate_demo_candidate_credential(self, destination: Path) -> None:
        """Validate existing demo credentials without ever changing the file or account."""
        candidate = User.objects.filter(username=DEMO_CANDIDATE_USERNAME, is_active=True).first()
        if candidate is None:
            return
        try:
            original = read_bounded_regular_file(
                trusted_root=destination.parent,
                relative_path=destination.name,
                maximum_bytes=16_384,
                purpose="Bootstrap credentials file",
                allow_empty=False,
            ).decode("utf-8", errors="strict")
        except (SafeFileError, UnicodeError) as exc:
            raise CommandError("Existing credentials file is unreadable or unsafe") from exc
        candidate_values: dict[str, str] = {}
        candidate_keys = {"demo_candidate_username", "demo_candidate_password"}
        for line in original.splitlines():
            key, separator, value = line.partition("=")
            if key not in candidate_keys:
                continue
            if not separator or key in candidate_values:
                raise CommandError(
                    "Malformed demonstration-candidate credentials detected; "
                    "refusing to overwrite them"
                )
            candidate_values[key] = value
        if candidate_values:
            candidate_password = candidate_values.get("demo_candidate_password", "")
            if (
                candidate_values.get("demo_candidate_username") != DEMO_CANDIDATE_USERNAME
                or not candidate_password
                or not candidate.has_usable_password()
                or not candidate.check_password(candidate_password)
            ):
                raise CommandError(
                    "Partial or mismatched demonstration-candidate credential state detected; "
                    "refusing to overwrite it"
                )
            return
        if candidate.has_usable_password():
            raise CommandError(
                "Demonstration candidate already has an undisclosed credential; "
                "refusing to replace it"
            )
        raise CommandError(
            "Existing credentials omit the demonstration-candidate credential; "
            "refusing to modify the file without an explicit demo reset"
        )
