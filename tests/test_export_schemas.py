"""Privacy-export records must validate against the schema they declare."""

from __future__ import annotations

import base64
import hashlib
import uuid
from pathlib import Path
from urllib.parse import urlparse

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, TestCase

from apps.core.demo import seed_demo
from apps.governance.exporting import _record, delete_export_file, read_privacy_export
from apps.governance.models import PrivacyExport
from apps.organizations.models import User
from care4.json_tools import (
    StrictJsonError,
    canonical_json_bytes,
    strict_json_loads,
    validate_schema,
)


def _schema_name(schema_id: str) -> str:
    filename = Path(urlparse(schema_id).path).name
    suffix = ".schema.json"
    if not filename.endswith(suffix):
        raise AssertionError("Export record declared a malformed schema identifier")
    return filename.removesuffix(suffix).replace("-", "_")


class InnerRecordValidationTests(SimpleTestCase):
    def test_record_rejects_value_that_does_not_match_declared_schema(self) -> None:
        with self.assertRaises(StrictJsonError):
            _record(
                "OUTCOME_OBSERVATION",
                uuid.uuid4(),
                "outcome-observation",
                {"schema_version": "1.0"},
            )

    def test_record_rejects_mislabeled_schema_and_identifier(self) -> None:
        record_id = uuid.uuid4()
        with self.assertRaises(ValidationError):
            _record("AUDIT_METADATA", record_id, "outcome-observation", {})
        document = {
            "version": "1.0",
            "organization_id": str(uuid.uuid4()),
            "event_id": str(uuid.uuid4()),
            "sequence": 1,
            "timestamp": "2026-07-26T00:00:00Z",
            "actor_pseudonymous_id": str(uuid.uuid4()),
            "action_code": "profile.item_added",
            "object_type": "profile_item",
            "object_pseudonymous_id": str(uuid.uuid4()),
            "policy_or_schema_version": "1.0",
            "prior_event_hash": "0" * 64,
            "current_event_hash": "1" * 64,
            "result_code": "SUCCESS",
        }
        with self.assertRaises(ValidationError):
            _record("AUDIT_METADATA", record_id, "audit-event", document)


class SeededPrivacyExportSchemaTests(TestCase):
    def test_every_seeded_inner_record_validates_offline(self) -> None:
        identifiers = seed_demo()
        export = PrivacyExport.objects.get(subject_uuid=uuid.UUID(identifiers["recipient_uuid"]))
        self.addCleanup(delete_export_file, export)

        raw_export = read_privacy_export(
            export,
            actor=User.objects.get(username="demo-privacy-north"),
        )
        payload = strict_json_loads(raw_export, max_bytes=8 * 1024 * 1024)
        self.assertIsInstance(payload, dict)
        validate_schema(payload, "privacy_export")
        self.assertFalse(payload["raw_media_included"])

        observed_types: set[str] = set()
        for wrapper in payload["records"]:
            encoded = base64.urlsafe_b64decode(wrapper["canonical_json_base64url"].encode("ascii"))
            decoded = strict_json_loads(encoded, max_bytes=2_097_152)
            self.assertEqual(encoded, canonical_json_bytes(decoded))
            self.assertEqual(wrapper["content_digest"], hashlib.sha256(encoded).hexdigest())
            validate_schema(decoded, _schema_name(wrapper["record_schema_id"]))
            observed_types.add(wrapper["record_type"])
            if wrapper["record_type"] == "ROUTINE_INTERACTION_METADATA":
                self.assertFalse(decoded["raw_media_included"])
        self.assertEqual(
            observed_types,
            {
                "CARE_RECIPIENT_PROFILE",
                "COMMUNICATION_STYLE_PROFILE",
                "PROFILE_SOURCE_ITEM",
                "ROUTINE_INTERACTION_ANNOTATION",
                "ROUTINE_INTERACTION_METADATA",
                "RECIPIENT_ASSESSMENT_PLAN",
                "SCENARIO_SET",
                "AUTHORIZED_REDACTED_RESULT",
                "SUBJECT_CONSENT",
            },
        )
