"""Configuration and strict machine-readable input boundary tests."""

from __future__ import annotations

import base64
import json
import os
import tempfile
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

from care4.config import (
    DEMO_RUNTIME_MARKER,
    ConfigurationError,
    decode_master_key,
    parse_bool,
    parse_env_file,
    safe_data_root,
    validate_django_secret,
    validate_mode,
)
from care4.json_tools import (
    StrictJsonError,
    canonical_json_bytes,
    strict_json_loads,
    utc_timestamp,
    validate_schema,
)


class RepositoryTemporaryFiles(SimpleTestCase):
    def setUp(self) -> None:
        super().setUp()
        temporary_root = Path(settings.DATA_ROOT) / "tmp"
        temporary_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.temporary = tempfile.TemporaryDirectory(prefix="config-tests-", dir=temporary_root)
        self.path = Path(self.temporary.name)

    def tearDown(self) -> None:
        self.temporary.cleanup()
        super().tearDown()


class ConfigurationBoundaryTests(RepositoryTemporaryFiles):
    def test_environment_file_is_data_not_shell_code(self) -> None:
        marker = self.path / "must-not-exist"
        env_file = self.path / "secrets.env"
        env_file.write_text(
            "\n".join(
                (
                    "# synthetic configuration",
                    "CARE4_OPERATIONAL_MODE=DEMO",
                    f"UNTRUSTED=$(touch {marker})",
                    "LITERAL_BACKTICKS=`false`",
                )
            ),
            encoding="utf-8",
        )

        values = parse_env_file(env_file)

        self.assertEqual(values["CARE4_OPERATIONAL_MODE"], "DEMO")
        self.assertEqual(values["UNTRUSTED"], f"$(touch {marker})")
        self.assertEqual(values["LITERAL_BACKTICKS"], "`false`")
        self.assertFalse(marker.exists())

    def test_environment_file_rejects_duplicate_malformed_oversized_and_invalid_utf8(
        self,
    ) -> None:
        cases = {
            "duplicate.env": b"KEY=one\nKEY=two\n",
            "missing-equals.env": b"KEY\n",
            "invalid-key.env": b"1KEY=value\n",
            "nul.env": b"KEY=before\x00after\n",
            "invalid-utf8.env": b"KEY=\xff\n",
            "oversized.env": b"A=" + (b"x" * 32_768),
        }
        for name, payload in cases.items():
            with self.subTest(name=name):
                path = self.path / name
                path.write_bytes(payload)
                with self.assertRaises(ConfigurationError):
                    parse_env_file(path)

    def test_environment_file_rejects_symlink(self) -> None:
        target = self.path / "target.env"
        target.write_text("KEY=value\n", encoding="utf-8")
        link = self.path / "link.env"
        try:
            os.symlink(target.name, link)
        except (NotImplementedError, OSError):
            self.skipTest("symlinks are unavailable on this platform")
        with self.assertRaises(ConfigurationError):
            parse_env_file(link)

    def test_mode_validation_is_closed_and_defaults_to_demo(self) -> None:
        self.assertEqual(validate_mode(None), "DEMO")
        self.assertEqual(validate_mode(" training "), "TRAINING")
        self.assertEqual(validate_mode("shadow"), "SHADOW")
        for prohibited in ("HIRING_DECISION", "AUTO_REJECT", "AUTO_ASSIGN", "CLINICAL"):
            with self.subTest(mode=prohibited):
                with self.assertRaisesRegex(ConfigurationError, "prohibited"):
                    validate_mode(prohibited)
        with self.assertRaisesRegex(ConfigurationError, "Unsupported"):
            validate_mode("PRODUCTION")

    def test_boolean_parser_rejects_ambiguous_values(self) -> None:
        for truthy in ("true", "YES", "1", "on"):
            self.assertTrue(parse_bool(truthy))
        for falsey in ("false", "NO", "0", "off"):
            self.assertFalse(parse_bool(falsey))
        with self.assertRaises(ConfigurationError):
            parse_bool("enabled")

    def test_master_key_requires_urlsafe_base64_for_exactly_32_bytes(self) -> None:
        raw = bytes(range(32))
        encoded = base64.urlsafe_b64encode(raw).decode("ascii")
        self.assertEqual(decode_master_key(encoded), raw)
        for invalid in (None, "", "not-base64***", base64.urlsafe_b64encode(b"x" * 31).decode()):
            with self.subTest(value=invalid):
                with self.assertRaises(ConfigurationError):
                    decode_master_key(invalid)

    def test_django_secret_rejects_short_whitespace_and_control_values(self) -> None:
        valid = "S" * 64
        self.assertEqual(validate_django_secret(valid), valid)
        for invalid in (None, "", "short", f" {valid}", f"{valid}\n", f"{valid}\x00"):
            with self.subTest(value=invalid):
                with self.assertRaises(ConfigurationError):
                    validate_django_secret(invalid)

    def test_data_root_is_confined_to_repository_and_rejects_symlink(self) -> None:
        repository = Path(settings.BASE_DIR)
        expected = repository / ".care4" / "synthetic-root"
        self.assertEqual(
            safe_data_root(repository, ".care4/synthetic-root"),
            expected,
        )
        with self.assertRaises(ConfigurationError):
            safe_data_root(repository, str(repository.parent / "outside-care4"))

        target = self.path / "target"
        target.mkdir()
        link = Path(settings.BASE_DIR) / ".care4" / "tmp" / "synthetic-root-link"
        try:
            os.symlink(target, link)
        except (NotImplementedError, OSError):
            self.skipTest("symlinks are unavailable on this platform")
        try:
            with self.assertRaises(ConfigurationError):
                safe_data_root(repository, str(link))
        finally:
            link.unlink(missing_ok=True)

    def test_default_data_root_prefers_only_marker_owned_interview_runtime(self) -> None:
        repository = self.path / "repository"
        interview = repository / ".care4" / "interview-demo"
        interview.mkdir(parents=True)
        marker = interview / "synthetic-interview-demo.json"
        marker.write_bytes(DEMO_RUNTIME_MARKER)
        self.assertEqual(safe_data_root(repository, None), interview)

        marker.write_bytes(b"invalid\n")
        with self.assertRaisesRegex(ConfigurationError, "ownership marker is invalid"):
            safe_data_root(repository, None)


class StrictJsonBoundaryTests(SimpleTestCase):
    def test_capability_schema_binds_local_speech_runtime_and_text_fallback(self) -> None:
        manifest_path = Path(settings.BASE_DIR) / "policies" / "capabilities.v1.json"
        manifest = strict_json_loads(manifest_path.read_bytes())
        validate_schema(manifest, "capability_manifest")
        speech = next(
            item
            for item in manifest["capabilities"]
            if item["code"] == "non_identifying_local_synthetic_speech"
        )
        self.assertEqual(speech["status"], "ACTIVE_LOCAL")
        self.assertEqual(speech["runtime_support"], "UNAVAILABLE_SERVER_SIDE")
        self.assertEqual(speech["fallback_capability"], "text_simulation")

        for field, invalid in (
            ("status", "FUTURE_REVIEW_REQUIRED"),
            ("runtime_support", "SERVER_TESTABLE"),
            ("fallback_capability", "local_speech_to_text"),
        ):
            with self.subTest(field=field):
                tampered = json.loads(json.dumps(manifest))
                candidate = next(
                    item
                    for item in tampered["capabilities"]
                    if item["code"] == "non_identifying_local_synthetic_speech"
                )
                candidate[field] = invalid
                with self.assertRaises(StrictJsonError):
                    validate_schema(tampered, "capability_manifest")

    def test_canonical_json_is_stable_multilingual_and_timezone_normalized(self) -> None:
        first = {
            "z": Decimal("2.500"),
            "a": "مرحبا — नमस्ते",
            "timestamp": datetime(2026, 7, 26, 5, 30, tzinfo=UTC),
        }
        second = {
            "timestamp": datetime(2026, 7, 26, 11, 0, tzinfo=UTC).astimezone(UTC),
            "a": "مرحبا — नमस्ते",
            "z": Decimal("2.500"),
        }
        first_bytes = canonical_json_bytes(first)
        self.assertEqual(first_bytes, canonical_json_bytes(first))
        self.assertTrue(first_bytes.startswith(b'{"a":'))
        self.assertEqual(
            utc_timestamp(datetime(2026, 7, 26, 5, 30, tzinfo=UTC)),
            "2026-07-26T05:30:00.000000Z",
        )
        self.assertNotEqual(first_bytes, canonical_json_bytes(second))
        with self.assertRaises(StrictJsonError):
            utc_timestamp(datetime(2026, 7, 26, 5, 30))

    def test_loader_rejects_duplicates_nonfinite_malformed_and_oversized_input(self) -> None:
        invalid_documents = (
            b'{"same": 1, "same": 2}',
            b'{"value": NaN}',
            b'{"value": Infinity}',
            b'{"value": -Infinity}',
            b"\xff",
            b'"\\ud800"',
            b'{"nul": "\\u0000"}',
        )
        for raw in invalid_documents:
            with self.subTest(raw=raw):
                with self.assertRaises(StrictJsonError):
                    strict_json_loads(raw)
        with self.assertRaises(StrictJsonError):
            strict_json_loads('"\ud800"')
        with self.assertRaises(StrictJsonError):
            strict_json_loads(b'{"value":"long"}', max_bytes=4)

    def test_loader_rejects_excessive_nesting(self) -> None:
        raw = ("[" * 34) + "0" + ("]" * 34)
        with self.assertRaisesRegex(StrictJsonError, "nesting"):
            strict_json_loads(raw)

    def test_loader_preserves_display_text_and_normalizes_identifier_keys(self) -> None:
        decomposed_key = "e\u0301"
        value = strict_json_loads(json.dumps({decomposed_key: "اسم"}))
        composed_key = "é"
        self.assertEqual(value[composed_key], "اسم")
        self.assertNotIn(decomposed_key, value)
        self.assertEqual(
            canonical_json_bytes({decomposed_key: "اسم"}),
            canonical_json_bytes({composed_key: "اسم"}),
        )
        with self.assertRaisesRegex(StrictJsonError, "normalization"):
            strict_json_loads(json.dumps({decomposed_key: 1, composed_key: 2}))

    def test_canonicalizer_rejects_nonfinite_and_naive_time(self) -> None:
        for value in (float("nan"), float("inf"), float("-inf")):
            with self.subTest(value=value):
                with self.assertRaises(StrictJsonError):
                    canonical_json_bytes({"value": value})
        with self.assertRaises(StrictJsonError):
            canonical_json_bytes({"time": datetime(2026, 7, 26)})

    def test_canonical_fractional_decimal_is_a_stable_json_number(self) -> None:
        fractional = {"rate": Decimal("0.850")}
        fractional_bytes = canonical_json_bytes(fractional)
        self.assertEqual(fractional_bytes, b'{"rate":0.85}')
        self.assertEqual(
            canonical_json_bytes(strict_json_loads(fractional_bytes)),
            fractional_bytes,
        )

        integral_float_bytes = canonical_json_bytes({"rate": 1.0})
        self.assertEqual(integral_float_bytes, b'{"rate":1}')
        self.assertEqual(
            canonical_json_bytes(strict_json_loads(integral_float_bytes)),
            integral_float_bytes,
        )

        for invalid in (
            Decimal("NaN"),
            Decimal("Infinity"),
            Decimal("-Infinity"),
            Decimal("0.123456789012345678901"),
        ):
            with self.subTest(value=str(invalid)):
                with self.assertRaises(StrictJsonError):
                    canonical_json_bytes({"rate": invalid})

    def test_closed_schema_rejects_unknown_field_unsupported_version_and_bool_count(
        self,
    ) -> None:
        organization_id = str(uuid.uuid4())
        study_id = str(uuid.uuid4())
        valid = {
            "schema_version": "1.0",
            "study_id": study_id,
            "organization_id": organization_id,
            "assessment_version": "1.0",
            "population_definition": "Synthetic aggregate population",
            "minimum_cell_size": 10,
            "groups": ["REFERENCE_GROUP", "COMPARISON_GROUP_1"],
            "metrics": ["SIMULATION_COMPLETED"],
            "cells": [
                {
                    "group_code": "REFERENCE_GROUP",
                    "metric_code": "SIMULATION_COMPLETED",
                    "total_count": 10,
                    "selected_count": 5,
                },
                {
                    "group_code": "COMPARISON_GROUP_1",
                    "metric_code": "SIMULATION_COMPLETED",
                    "total_count": 10,
                    "selected_count": 5,
                },
            ],
            "person_level_identifiers_included": False,
            "ordinary_candidate_linkage_permitted": False,
            "interpretation": (
                "DESCRIPTIVE_ONLY_NOT_PROOF_OF_LEGAL_COMPLIANCE_OR_ABSENCE_OF_DISCRIMINATION"
            ),
        }
        validate_schema(valid, "aggregate_fairness_input")

        mutations = (
            {**valid, "unknown": "rejected"},
            {**valid, "schema_version": "2.0"},
            {
                **valid,
                "cells": [
                    {**valid["cells"][0], "selected_count": True},
                    valid["cells"][1],
                ],
            },
        )
        for document in mutations:
            with self.subTest(document=document):
                with self.assertRaises(StrictJsonError):
                    validate_schema(document, "aggregate_fairness_input")
