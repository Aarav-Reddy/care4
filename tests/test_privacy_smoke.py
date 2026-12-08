"""Offline smoke coverage for verified privacy deletion and retention."""

from __future__ import annotations

from apps.governance.models import PhysicalFileDeletion, VaultRecord
from scripts.privacy_smoke import run_smoke
from tests.domain_support import Care4DomainTestCase


class PrivacySmokeTests(Care4DomainTestCase):
    def test_disposable_artifacts_are_deleted_and_demo_is_preserved(self) -> None:
        result = run_smoke()

        self.assertEqual(result["status"], "PASS")
        self.assertTrue(result["approved_deletion_verified"])
        self.assertTrue(result["idempotent_retry_verified"])
        self.assertTrue(result["journal_recovery_verified"])
        self.assertTrue(result["retention_enforcement_verified"])
        self.assertFalse(
            VaultRecord.objects.filter(record_type__startswith="privacy_smoke_").exists()
        )
        self.assertFalse(PhysicalFileDeletion.objects.filter(state="STAGED").exists())
