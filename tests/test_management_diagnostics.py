"""Offline operator-command and diagnostics integration tests."""

from __future__ import annotations

import base64
import io
import json
import os
from unittest import mock

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings
from django.utils import timezone

from apps.core.demo import demo_uuid, seed_demo
from apps.governance.exporting import enforce_export_retention
from apps.governance.models import AuditEvent, ConsentState, PrivacyExport
from apps.organizations.models import Organization, OrganizationDataKey, User
from apps.simulations.models import Assessment
from care4.adapters import (
    AGGREGATE_ANALYTICS,
    CARE_SYSTEM_INTEGRATION,
    LOCAL_SPEECH_TO_TEXT,
    LOCAL_TEXT_GENERATION,
    NON_IDENTIFYING_LOCAL_SYNTHETIC_SPEECH,
    SCENARIO_DRAFTING,
)
from care4.diagnostics import doctor_report
from scripts.demo_smoke import run_smoke
from tests.domain_support import Care4DomainTestCase


class DiagnosticsAndAdapterTests(Care4DomainTestCase):
    def test_doctor_reports_local_health_and_explicitly_unavailable_capabilities(
        self,
    ) -> None:
        report = doctor_report()
        by_code = {item["code"]: item for item in report["checks"]}
        self.assertEqual(report["schema_version"], "1.0")
        self.assertEqual(by_code["python"]["status"], "PASS")
        self.assertEqual(by_code["dependencies"]["status"], "PASS")
        self.assertEqual(by_code["database"]["status"], "PASS")
        self.assertEqual(by_code["migrations"]["status"], "PASS")
        self.assertEqual(by_code["master_key"]["status"], "PASS")
        self.assertEqual(by_code["network_adapters"]["status"], "PASS")
        self.assertEqual(by_code["schemas"]["status"], "PASS")
        self.assertIn("canonical artifacts validated", by_code["schemas"]["detail"])
        self.assertEqual(by_code["external_models"]["status"], "UNAVAILABLE")
        self.assertEqual(by_code["exact_voice_cloning"]["status"], "UNAVAILABLE")
        self.assertEqual(by_code["candidate_media_analysis"]["status"], "UNAVAILABLE")
        self.assertEqual(
            by_code["non_identifying_local_synthetic_speech"]["status"],
            "PASS",
        )
        self.assertIn(
            "ACTIVE_LOCAL",
            by_code["non_identifying_local_synthetic_speech"]["detail"],
        )
        self.assertEqual(
            by_code["local_synthetic_speech_runtime_support"]["status"],
            "UNAVAILABLE",
        )
        self.assertIn(
            "cannot be tested",
            by_code["local_synthetic_speech_runtime_support"]["detail"],
        )
        self.assertEqual(by_code["synthetic_speech_text_fallback"]["status"], "PASS")
        self.assertEqual(by_code["remote_text_to_speech"]["status"], "UNAVAILABLE")
        self.assertEqual(
            by_code["care_recipient_raw_audio_playback_to_candidate"]["status"],
            "UNAVAILABLE",
        )
        self.assertEqual(by_code["generated_voice_export"]["status"], "UNAVAILABLE")
        self.assertEqual(by_code["candidate_audio_capture"]["status"], "UNAVAILABLE")
        self.assertEqual(by_code["candidate_voice_analysis"]["status"], "UNAVAILABLE")

    def test_future_adapters_are_data_free_and_unavailable(self) -> None:
        adapters = (
            SCENARIO_DRAFTING,
            LOCAL_TEXT_GENERATION,
            LOCAL_SPEECH_TO_TEXT,
            CARE_SYSTEM_INTEGRATION,
            AGGREGATE_ANALYTICS,
        )
        for adapter in adapters:
            with self.subTest(capability=adapter.status().capability_code):
                self.assertEqual(adapter.execute(), adapter.status())
                self.assertEqual(adapter.status().status, "UNAVAILABLE")

    def test_browser_local_synthetic_speech_status_preserves_text_fallback(self) -> None:
        status = NON_IDENTIFYING_LOCAL_SYNTHETIC_SPEECH.status()
        runtime = NON_IDENTIFYING_LOCAL_SYNTHETIC_SPEECH.server_runtime_status()

        self.assertEqual(status.capability_code, "non_identifying_local_synthetic_speech")
        self.assertEqual(status.status, "ACTIVE_LOCAL")
        self.assertEqual(status.runtime_support, "UNAVAILABLE_SERVER_SIDE")
        self.assertEqual(status.fallback_capability, "text_simulation")
        self.assertEqual(runtime.status, "UNAVAILABLE")
        self.assertIn("cannot be tested server-side", runtime.detail)
        self.assertFalse(hasattr(NON_IDENTIFYING_LOCAL_SYNTHETIC_SPEECH, "execute"))

    def test_test_client_smoke_traverses_the_seeded_workflow(self) -> None:
        result = run_smoke()
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["scenario_instances"], 8)
        self.assertEqual(result["signed_packages_verified"], 1)
        self.assertEqual(result["network_sockets_opened"], 0)


class ManagementCommandTests(Care4DomainTestCase):
    def test_seed_verify_package_audit_and_retention_commands(self) -> None:
        output = io.StringIO()
        call_command("seed_demo", stdout=output)
        seeded = json.loads(output.getvalue())

        output = io.StringIO()
        call_command("verify_audit", stdout=output)
        self.assertTrue(json.loads(output.getvalue())["valid"])
        output = io.StringIO()
        call_command(
            "verify_audit",
            organization=str(demo_uuid("organization:north")),
            stdout=output,
        )
        self.assertEqual(len(json.loads(output.getvalue())["organizations"]), 1)

        output = io.StringIO()
        call_command("verify_package", stdout=output)
        package_result = json.loads(output.getvalue())
        self.assertTrue(package_result["valid"])
        self.assertGreaterEqual(package_result["package_count"], 1)
        output = io.StringIO()
        call_command(
            "verify_package",
            package_id=seeded["signed_package_uuid"],
            stdout=output,
        )
        self.assertEqual(json.loads(output.getvalue())["package_count"], 1)

        output = io.StringIO()
        call_command("enforce_retention", stdout=output)
        retention = json.loads(output.getvalue())
        self.assertEqual(retention["media"]["failures"], 0)
        self.assertEqual(retention["exports"]["failures"], 0)

    def test_management_commands_reject_malformed_or_missing_targets(self) -> None:
        with self.assertRaises(CommandError):
            call_command("verify_audit", organization="not-a-uuid")
        with self.assertRaises(CommandError):
            call_command("verify_audit", organization="00000000-0000-4000-8000-000000000099")
        with self.assertRaises(CommandError):
            call_command("verify_package", package_id="not-a-uuid")
        with self.assertRaises(CommandError):
            call_command(
                "verify_package",
                package_id="00000000-0000-4000-8000-000000000099",
            )
        with self.assertRaises(CommandError):
            call_command(
                "rotate_tenant_key",
                organization_id="not-a-uuid",
                reason_code="SYNTHETIC_ROTATION",
            )

    def test_tenant_key_rotation_command_retains_old_keys(self) -> None:
        administrator = User.objects.create_superuser(
            username="synthetic-system-administrator",
            password="Synthetic-only-admin-password-42!",
        )
        self.assertTrue(administrator.is_superuser)
        prior = OrganizationDataKey.objects.get(organization=self.north, active=True)
        output = io.StringIO()
        call_command(
            "rotate_tenant_key",
            organization_id=str(self.north.id),
            reason_code="SYNTHETIC_ROTATION",
            stdout=output,
        )
        result = json.loads(output.getvalue())
        prior.refresh_from_db()
        current = OrganizationDataKey.objects.get(organization=self.north, active=True)
        self.assertFalse(prior.active)
        self.assertEqual(current.key_version, prior.key_version + 1)
        self.assertEqual(result["active_key_version"], current.key_version)

    def test_rewrap_command_uses_only_explicit_hidden_environment_material(self) -> None:
        old_encoded = base64.urlsafe_b64encode(b"T" * 32).decode("ascii")
        new_encoded = base64.urlsafe_b64encode(b"R" * 32).decode("ascii")
        before = list(
            OrganizationDataKey.objects.order_by("organization_id").values_list(
                "master_key_version", flat=True
            )
        )
        output = io.StringIO()
        with mock.patch.dict(
            os.environ,
            {
                "CARE4_OLD_MASTER_KEY": old_encoded,
                "CARE4_NEW_MASTER_KEY": new_encoded,
            },
            clear=False,
        ):
            call_command("rewrap_tenant_keys", stdout=output)
        after = list(
            OrganizationDataKey.objects.order_by("organization_id").values_list(
                "master_key_version", flat=True
            )
        )
        self.assertTrue(all(new == old + 1 for old, new in zip(before, after, strict=True)))
        self.assertIn("Rewrapped", output.getvalue())
        self.assertNotIn(old_encoded, output.getvalue())
        self.assertNotIn(new_encoded, output.getvalue())

    def test_assessment_export_commands_create_plaintext_and_encrypted_files(self) -> None:
        User.objects.create_superuser(
            username="care4-admin",
            password="Synthetic-only-admin-password-42!",
        )
        seeded = seed_demo()
        # The flagship assessment intentionally has a pending appeal and must not
        # be exportable.  Exercise successful delivery with the current finalized
        # retest result instead.
        assessment = Assessment.objects.get(id=seeded["retest_assessment_uuid"])
        export_root = self.runtime_root / "assessment-exports"
        with override_settings(EXPORT_ROOT=export_root):
            output = io.StringIO()
            call_command(
                "export_assessment",
                assessment_id=str(assessment.id),
                format="plaintext",
                stdout=output,
            )
            plaintext_artifact = PrivacyExport.objects.get(
                source_object_uuid=assessment.signed_packages.get().id,
                export_format=PrivacyExport.ExportFormat.SIGNED_PLAINTEXT,
            )
            plaintext_file = (
                export_root / str(assessment.organization_id) / plaintext_artifact.storage_name
            )
            self.assertTrue(plaintext_file.is_file())
            self.assertIn(b"sensitivity_warning", plaintext_file.read_bytes())

            with mock.patch.dict(
                os.environ,
                {"CARE4_EXPORT_PASSPHRASE": "Synthetic-passphrase-only-42!"},
                clear=False,
            ):
                call_command(
                    "export_assessment",
                    assessment_id=str(assessment.id),
                    format="encrypted",
                    stdout=io.StringIO(),
                )
            encrypted_artifact = PrivacyExport.objects.get(
                source_object_uuid=assessment.signed_packages.get().id,
                export_format=PrivacyExport.ExportFormat.PASSPHRASE_ENCRYPTED,
            )
            encrypted_file = (
                export_root / str(assessment.organization_id) / encrypted_artifact.storage_name
            )
            self.assertTrue(encrypted_file.is_file())
            self.assertNotIn(
                b"candidate_structured_responses",
                encrypted_file.read_bytes(),
            )
            self.assertNotIn(
                "Synthetic-passphrase-only-42!",
                repr(encrypted_artifact.__dict__),
            )
            consent = encrypted_artifact.consent_grant
            assert consent is not None
            consent.status = ConsentState.REVOKED
            consent.revoked_at = timezone.now()
            consent.save(update_fields=("status", "revoked_at"))
            retention = enforce_export_retention()
            self.assertEqual(retention, {"deleted": 2, "failures": 0})
            plaintext_artifact.refresh_from_db()
            encrypted_artifact.refresh_from_db()
            self.assertEqual(plaintext_artifact.status, "DELETED")
            self.assertEqual(encrypted_artifact.status, "DELETED")
            self.assertFalse(plaintext_file.exists())
            self.assertFalse(encrypted_file.exists())
        self.assertEqual(
            AuditEvent.objects.filter(
                organization=assessment.organization,
                action_code="assessment.package_exported",
                object_uuid=assessment.signed_packages.get().id,
            ).count(),
            2,
        )

    def test_assessment_export_requires_the_local_accountability_actor(self) -> None:
        seeded = seed_demo()
        with self.assertRaisesRegex(CommandError, "care4-admin"):
            call_command(
                "export_assessment",
                assessment_id=seeded["assessment_uuid"],
                format="plaintext",
            )

    def test_assessment_export_failure_is_cleaned_and_not_audited_as_delivered(self) -> None:
        User.objects.create_superuser(
            username="care4-admin",
            password="Synthetic-only-admin-password-42!",
        )
        seeded = seed_demo()
        assessment = Assessment.objects.get(id=seeded["retest_assessment_uuid"])
        package = assessment.signed_packages.get()
        export_root = self.runtime_root / "failed-assessment-export"
        prior_delivery_events = AuditEvent.objects.filter(
            organization=assessment.organization,
            action_code="assessment.package_exported",
            object_uuid=package.id,
        ).count()

        with (
            override_settings(EXPORT_ROOT=export_root),
            mock.patch(
                "apps.simulations.services.os.replace",
                side_effect=OSError("synthetic atomic rename failure"),
            ),
            self.assertRaises(CommandError),
        ):
            call_command(
                "export_assessment",
                assessment_id=str(assessment.id),
                format="plaintext",
            )

        artifact = PrivacyExport.objects.get(
            source_object_uuid=package.id,
            export_format=PrivacyExport.ExportFormat.SIGNED_PLAINTEXT,
        )
        self.assertEqual(artifact.status, "FAILED")
        self.assertEqual(artifact.storage_name, "")
        self.assertEqual(
            AuditEvent.objects.filter(
                organization=assessment.organization,
                action_code="assessment.package_exported",
                object_uuid=package.id,
            ).count(),
            prior_delivery_events,
        )
        self.assertFalse(any(path.is_file() for path in export_root.rglob("*")))

    def test_assessment_export_rejects_missing_assessment_or_passphrase(self) -> None:
        with self.assertRaises(CommandError):
            call_command(
                "export_assessment",
                assessment_id="00000000-0000-4000-8000-000000000099",
                format="plaintext",
            )
        seeded = seed_demo()
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(CommandError):
                call_command(
                    "export_assessment",
                    assessment_id=seeded["assessment_uuid"],
                    format="encrypted",
                )

    def test_bootstrap_admin_is_exclusive_idempotent_and_repository_local(self) -> None:
        data_root = self.runtime_root / "bootstrap-runtime"
        data_root.mkdir(mode=0o700)
        credentials = data_root / "bootstrap-credentials.txt"
        candidate = User.objects.create_user(
            username="demo-care-worker-c201",
            password=None,
            display_label="Synthetic candidate",
        )
        with override_settings(DATA_ROOT=data_root):
            output = io.StringIO()
            call_command(
                "bootstrap_admin",
                credentials_file=str(credentials),
                stdout=output,
            )
            self.assertTrue(credentials.is_file())
            self.assertNotIn("password=", output.getvalue())
            self.assertTrue(User.objects.filter(username="care4-admin", is_superuser=True).exists())
            candidate.refresh_from_db()
            self.assertTrue(candidate.has_usable_password())
            credential_text = credentials.read_text(encoding="utf-8")
            self.assertIn("demo_candidate_username=demo-care-worker-c201", credential_text)
            self.assertIn("demo_candidate_password=", credential_text)
            credential_bytes = credentials.read_bytes()
            repeat = io.StringIO()
            call_command(
                "bootstrap_admin",
                credentials_file=str(credentials),
                stdout=repeat,
            )
            self.assertIn("already exist", repeat.getvalue())
            self.assertEqual(credentials.read_bytes(), credential_bytes)
            with self.assertRaises(CommandError):
                call_command(
                    "bootstrap_admin",
                    credentials_file=str(data_root / "different.txt"),
                )

    def test_bootstrap_admin_refuses_to_modify_legacy_credentials(self) -> None:
        data_root = self.runtime_root / "legacy-bootstrap-runtime"
        data_root.mkdir(mode=0o700)
        credentials = data_root / "bootstrap-credentials.txt"
        credentials.write_text(
            "username=care4-admin\npassword=synthetic-existing-admin-secret\n",
            encoding="utf-8",
        )
        User.objects.create_superuser(
            username="care4-admin",
            password="synthetic-existing-admin-secret",
        )
        candidate = User.objects.create_user(username="demo-care-worker-c201", password=None)
        original = credentials.read_bytes()

        with override_settings(DATA_ROOT=data_root):
            with self.assertRaisesRegex(CommandError, "refusing to modify"):
                call_command(
                    "bootstrap_admin",
                    credentials_file=str(credentials),
                    stdout=io.StringIO(),
                )

        candidate.refresh_from_db()
        self.assertEqual(credentials.read_bytes(), original)
        self.assertFalse(candidate.has_usable_password())

        administrator = User.objects.get(username="care4-admin")
        original_password_hash = administrator.password
        with (
            override_settings(DATA_ROOT=data_root),
            mock.patch(
                "apps.core.management.commands.reset_bootstrap_credentials.os.replace",
                side_effect=OSError("synthetic credential promotion failure"),
            ),
            self.assertRaises(CommandError),
        ):
            call_command(
                "reset_bootstrap_credentials",
                credentials_file=str(credentials),
                stdout=io.StringIO(),
            )
        administrator.refresh_from_db()
        candidate.refresh_from_db()
        self.assertEqual(administrator.password, original_password_hash)
        self.assertFalse(candidate.has_usable_password())
        self.assertEqual(credentials.read_bytes(), original)

        with override_settings(DATA_ROOT=data_root):
            reset_output = io.StringIO()
            call_command(
                "reset_bootstrap_credentials",
                credentials_file=str(credentials),
                stdout=reset_output,
            )
            replacement = credentials.read_bytes()
            self.assertNotEqual(replacement, original)
            self.assertNotIn("password=", reset_output.getvalue())
            call_command(
                "bootstrap_admin",
                credentials_file=str(credentials),
                stdout=io.StringIO(),
            )
            self.assertEqual(credentials.read_bytes(), replacement)
        candidate.refresh_from_db()
        administrator.refresh_from_db()
        self.assertTrue(candidate.has_usable_password())
        self.assertFalse(administrator.check_password("synthetic-existing-admin-secret"))

    def test_seed_delete_and_reset_management_wrappers(self) -> None:
        call_command("seed_demo", stdout=io.StringIO())
        call_command("delete_demo_data", stdout=io.StringIO())
        self.assertFalse(Organization.objects.get(id=demo_uuid("organization:north")).is_active)
        call_command("reset_demo", stdout=io.StringIO())
        self.assertTrue(Organization.objects.get(id=demo_uuid("organization:north")).is_active)
