"""Focused tests for the offline repository verification commands."""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from referencing import Registry

REPO_ROOT = Path(__file__).absolute().parent.parent
SCRIPTS_ROOT = REPO_ROOT / "scripts"
if str(SCRIPTS_ROOT) not in sys.path:
    # Keep the repository root ahead of ``scripts`` so the operator entry point
    # cannot shadow the ``care4`` package in spawned Django test workers.
    sys.path.append(str(SCRIPTS_ROOT))

import check_docs  # noqa: E402
import check_forbidden_capabilities  # noqa: E402
import check_licenses  # noqa: E402
import check_schemas  # noqa: E402
import check_sensitive_data_policy  # noqa: E402
import determinism_check  # noqa: E402
import update_build_manifest  # noqa: E402
from _check_common import (  # noqa: E402
    CheckInputError,
    Findings,
    assert_no_symlink,
    canonical_json_bytes,
    iter_regular_files,
    relative_name,
    require_list,
    require_mapping,
    run,
    sha256_hex,
    strict_json_load,
)


class RepositoryTemporaryDirectory(unittest.TestCase):
    temporary: tempfile.TemporaryDirectory[str]
    temporary_path: Path

    def setUp(self) -> None:
        temporary_root = REPO_ROOT / ".care4/tmp"
        temporary_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.temporary = tempfile.TemporaryDirectory(dir=temporary_root)
        self.temporary_path = Path(self.temporary.name)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def write_bytes(self, name: str, content: bytes) -> Path:
        path = self.temporary_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def write_text(self, name: str, content: str) -> Path:
        return self.write_bytes(name, content.encode("utf-8"))


class StrictJsonTests(RepositoryTemporaryDirectory):
    def test_canonical_json_is_stable_and_multilingual(self) -> None:
        path = self.write_text("valid.json", '{"b":2,"a":"مرحبا"}')
        loaded = strict_json_load(path)
        self.assertEqual(
            canonical_json_bytes(loaded),
            '{"a":"مرحبا","b":2}'.encode(),
        )

    def test_rejects_duplicate_nonfinite_malformed_deep_and_surrogate_json(self) -> None:
        cases = {
            "duplicate.json": (b'{"item":1,"item":2}', {}),
            "nonfinite.json": (b'{"item":NaN}', {}),
            "malformed-utf8.json": (b"\xff", {}),
            "deep.json": (b"[[[0]]]", {"maximum_depth": 1}),
            "surrogate.json": (b'"\\ud800"', {}),
            "control.json": (b'"\\u0001"', {}),
            "control-key.json": (b'{"\\u0001":1}', {}),
        }
        for name, (content, arguments) in cases.items():
            with self.subTest(name=name):
                path = self.write_bytes(name, content)
                with self.assertRaises(CheckInputError):
                    strict_json_load(path, **arguments)

    def test_rejects_oversized_and_symlink_inputs(self) -> None:
        oversized = self.write_bytes("oversized.json", b" " * 20)
        with self.assertRaises(CheckInputError):
            strict_json_load(oversized, maximum_bytes=10)
        target = self.write_text("target.json", "{}")
        link = self.temporary_path / "link.json"
        try:
            os.symlink(target.name, link)
        except (OSError, NotImplementedError):
            self.skipTest("symlink creation is unavailable")
        with self.assertRaises(CheckInputError):
            strict_json_load(link)

    def test_findings_are_bounded_and_return_failure(self) -> None:
        findings = Findings()
        for index in range(100):
            findings.error(f"synthetic error {index}")
            findings.warning(f"synthetic warning {index}")
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            result = findings.report("synthetic check")
        self.assertEqual(result, 1)
        self.assertIn("additional error(s) suppressed", output.getvalue())
        self.assertIn("additional warning(s) suppressed", output.getvalue())

    def test_node_count_key_surrogate_and_noncanonical_number_are_rejected(self) -> None:
        too_many = self.write_text("nodes.json", "[1,2]")
        with self.assertRaises(CheckInputError):
            strict_json_load(too_many, maximum_nodes=2)
        surrogate_key = self.write_bytes("key.json", b'{"\\ud800":1}')
        with self.assertRaises(CheckInputError):
            strict_json_load(surrogate_key)
        with self.assertRaises(CheckInputError):
            canonical_json_bytes({"unsafe": float("nan")})

    def test_repository_path_and_regular_file_helpers_fail_closed(self) -> None:
        self.assertEqual(relative_name(Path("/private/care4-outside")), "<outside-repository>")
        missing = self.temporary_path / "missing.json"
        self.assertEqual(assert_no_symlink(missing, allow_missing=True), missing)
        with self.assertRaises(CheckInputError):
            assert_no_symlink(missing)
        with self.assertRaises(CheckInputError):
            strict_json_load(self.temporary_path)
        nested = self.temporary_path / "nested"
        nested.mkdir()
        self.write_text("nested/b.json", "{}")
        self.write_text("nested/a.txt", "ignored")
        self.assertEqual(
            [path.name for path in iter_regular_files(nested, suffixes=(".json",))],
            ["b.json"],
        )
        self.assertEqual(len(sha256_hex(b"")), 64)

    def test_type_guards_and_command_wrapper_are_explicit(self) -> None:
        with self.assertRaises(CheckInputError):
            require_mapping([], context="fixture")
        with self.assertRaises(CheckInputError):
            require_list({}, context="fixture")
        with self.assertRaises(TypeError):
            run(object())

        def input_failure() -> int:
            raise CheckInputError("synthetic input failure")

        def internal_failure() -> int:
            raise RuntimeError("synthetic internal failure")

        def interrupted() -> int:
            raise KeyboardInterrupt

        cases = (
            (lambda: 0, 0),
            (lambda: "invalid", 1),
            (input_failure, 1),
            (internal_failure, 1),
            (interrupted, 130),
        )
        for command, expected in cases:
            with self.subTest(expected=expected):
                with contextlib.redirect_stdout(io.StringIO()):
                    with self.assertRaises(SystemExit) as raised:
                        run(command)
                self.assertEqual(raised.exception.code, expected)


class LicenseCheckTests(RepositoryTemporaryDirectory):
    def test_package_names_and_license_families_are_normalized(self) -> None:
        self.assertEqual(check_licenses.canonical_name("django_stubs.ext"), "django-stubs-ext")
        self.assertEqual(
            check_licenses._license_families("Apache-2.0 OR BSD-3-Clause"),
            {"apache-2.0", "bsd"},
        )

    def test_lock_parser_rejects_unpinned_duplicate_and_external_source(self) -> None:
        lock = self.write_text(
            "requirements.lock.txt",
            "\n".join(
                (
                    "# Source: https://unapproved.invalid/simple",
                    "Example_Package==1.2.3",
                    "example-package==1.2.3",
                    "not-pinned>=2",
                )
            ),
        )
        findings = Findings()
        with mock.patch.object(check_licenses, "LOCK_PATH", lock):
            parsed = check_licenses.parse_lock(findings)
        self.assertEqual(set(parsed), {"example-package"})
        self.assertGreaterEqual(len(findings.errors), 3)

    def test_ledger_comparison_preserves_version_dots_and_detects_license_mismatch(
        self,
    ) -> None:
        ledger = self.write_text(
            "ledger.md",
            (
                "# Ledger\n"
                "| example-package | 1.2.3 | Runtime transitive | MIT expression | "
                "No network | No data | review |\n"
                "pypi.org; this scan is not a legal opinion.\n"
                "development version license\n"
            ),
        )
        findings = Findings()
        with mock.patch.object(check_licenses, "LEDGER_PATH", ledger):
            check_licenses.check_ledger(
                {"example-package": ("example-package", "1.2.3")},
                {"example-package": "BSD-3-Clause"},
                findings,
            )
        self.assertEqual(len(findings.errors), 1)
        self.assertIn("differs", findings.errors[0])


class SchemaCheckTests(unittest.TestCase):
    def test_schema_shape_requires_closed_unknown_fields(self) -> None:
        base_schema = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://care4.invalid/example.schema.json",
            "title": "Synthetic",
            "type": "object",
            "required": ["schema_version"],
            "properties": {"schema_version": {"const": "1.0"}},
        }
        findings = Findings()
        check_schemas._check_schema_shape(
            Path("schemas/v1/example.schema.json"), base_schema, findings
        )
        self.assertTrue(any("does not close unknown fields" in item for item in findings.errors))
        base_schema["additionalProperties"] = False
        findings = Findings()
        check_schemas._check_schema_shape(
            Path("schemas/v1/example.schema.json"), base_schema, findings
        )
        self.assertFalse(findings.errors)

    def test_instance_validation_enforces_format_and_unknown_fields(self) -> None:
        schema = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://care4.invalid/format.schema.json",
            "title": "Synthetic format",
            "type": "object",
            "additionalProperties": False,
            "required": ["schema_version", "id"],
            "properties": {
                "schema_version": {"const": "1.0"},
                "id": {"type": "string", "format": "uuid"},
            },
        }
        findings = Findings()
        check_schemas._validate_instance(
            {"schema_version": "1.0", "id": "not-a-uuid", "unknown": True},
            schema,
            Registry(),
            context="synthetic instance",
            findings=findings,
        )
        self.assertEqual(len(findings.errors), 2)

    def test_unique_code_check_supports_all_catalog_identifiers(self) -> None:
        findings = Findings()
        check_schemas._check_unique_codes(
            [
                {"template_id": "template_a"},
                {"criterion_code": "criterion_a"},
                {"module_code": "module_a"},
                {"code": "capability_a"},
            ],
            context="synthetic catalog",
            findings=findings,
        )
        self.assertFalse(findings.errors)

    def test_schema_metadata_and_duplicate_catalog_failures_are_reported(self) -> None:
        findings = Findings()
        check_schemas._check_schema_shape(
            Path("schemas/v1/broken.schema.json"),
            {
                "type": "object",
                "additionalProperties": False,
                "properties": {},
                "required": [],
            },
            findings,
        )
        check_schemas._check_unique_codes(
            [{"code": "same"}, {"code": "same"}, "invalid"],
            context="synthetic catalog",
            findings=findings,
        )
        self.assertGreaterEqual(len(findings.errors), 6)

    def test_validation_reports_unresolved_reference_and_bounds_error_output(self) -> None:
        unresolved = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://care4.invalid/unresolved.schema.json",
            "$ref": "https://care4.invalid/missing.schema.json",
        }
        findings = Findings()
        check_schemas._validate_instance(
            {},
            unresolved,
            Registry(),
            context="unresolved fixture",
            findings=findings,
        )
        self.assertTrue(any("unresolved" in item for item in findings.errors))

        bounded = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://care4.invalid/bounded.schema.json",
            "type": "array",
            "items": {"type": "integer"},
        }
        findings = Findings()
        check_schemas._validate_instance(
            ["invalid"] * 25,
            bounded,
            Registry(),
            context="bounded fixture",
            findings=findings,
        )
        self.assertEqual(len(findings.errors), 21)
        self.assertIn("additional", findings.errors[-1])

    def test_build_manifest_freshness_detects_stale_digests(self) -> None:
        current = Findings()
        check_schemas._check_build_manifest_freshness(current)
        self.assertFalse(current.errors)

        stale = Findings()
        with mock.patch.object(check_schemas, "_artifact_digest", return_value="0" * 64):
            check_schemas._check_build_manifest_freshness(stale)
        self.assertGreaterEqual(len(stale.errors), 5)


class BuildManifestUpdateTests(RepositoryTemporaryDirectory):
    def test_refresh_uses_repository_digests_migrations_and_verification(self) -> None:
        refreshed = update_build_manifest.refresh_manifest()
        self.assertEqual(refreshed["schema_version"], "1.1")
        self.assertEqual(refreshed["build_date"], "2026-07-26")
        self.assertEqual(refreshed["last_remediation_date"], "2026-09-04")
        self.assertIn("Original source archive", refreshed["build_date_basis"])
        self.assertIn("local MVP checkout", refreshed["last_remediation_date_basis"])
        self.assertEqual(
            refreshed["initial_dirty_state"],
            [
                "?? .editorconfig",
                "?? .gitignore",
                '?? "Care4 Initialisation.md"',
                "?? NOTICE.md",
                "?? README.md",
                "?? apps/",
                "?? care4.zip",
                "?? care4/",
                "?? docs/",
                "?? manage.py",
                "?? ontology/",
                "?? policies/",
                "?? pyproject.toml",
                "?? requirements-dev.in",
                "?? requirements.in",
                "?? requirements.lock.txt",
                "?? schemas/",
                "?? scripts/",
                "?? static/",
                "?? templates/",
                "?? tests/",
            ],
        )
        self.assertEqual(
            refreshed["dependency_lock_sha256"],
            sha256_hex((REPO_ROOT / "requirements.lock.txt").read_bytes()),
        )
        self.assertIn(
            "care_profiles.0003_alter_profileitem_verification_status",
            refreshed["migrations"],
        )
        self.assertIn(
            "governance.0003_consentgrant_audit_event_uuid_consentgrant_notice_id",
            refreshed["migrations"],
        )
        self.assertTrue(refreshed["schema_digests"])
        self.assertEqual(
            refreshed["runtime_support_policy_sha256"],
            sha256_hex((REPO_ROOT / "policies/runtime-support.v1.json").read_bytes()),
        )
        self.assertEqual(
            refreshed["speech_presentation_catalog_sha256"],
            sha256_hex((REPO_ROOT / "ontology/v1/speech_presentation_variants.json").read_bytes()),
        )
        self.assertEqual(
            refreshed["speech_presentation_safety_policy_sha256"],
            sha256_hex((REPO_ROOT / "policies/speech-presentation-safety.v1.json").read_bytes()),
        )
        self.assertTrue(refreshed["verification_results"])
        self.assertFalse(
            any(
                str(item["command"]).endswith("scripts/check_schemas.py")
                for item in refreshed["verification_results"]
            )
        )
        self.assertEqual(
            refreshed["root_agents_sha256"],
            sha256_hex((REPO_ROOT / "AGENTS.md").read_bytes()),
        )
        source_fingerprint = refreshed["source_tree_fingerprint"]
        self.assertEqual(
            source_fingerprint["algorithm"],
            "CARE4_SOURCE_TREE_SHA256_V1",
        )
        self.assertEqual(
            source_fingerprint["excluded_paths"],
            ["policies/build_manifest.v1.json"],
        )
        self.assertGreater(source_fingerprint["file_count"], 1)
        self.assertGreater(source_fingerprint["uncompressed_bytes"], 1)

        schema = strict_json_load(REPO_ROOT / "schemas/v1/build-manifest.schema.json")
        properties = schema["properties"]
        self.assertEqual(properties["build_date"], {"type": "string", "format": "date"})
        self.assertEqual(
            properties["last_remediation_date"],
            {"type": "string", "format": "date"},
        )

    def test_source_tree_digest_excludes_manifest_but_detects_template_edits(self) -> None:
        source_member = update_build_manifest.SourceArchiveMember(
            name="templates/core/home.html",
            content=b"before\n",
            source_mode=0o644,
        )
        changed_source_member = update_build_manifest.SourceArchiveMember(
            name=source_member.name,
            content=b"after\n",
            source_mode=source_member.source_mode,
        )
        manifest_member = update_build_manifest.SourceArchiveMember(
            name="policies/build_manifest.v1.json",
            content=b'{"revision":1}\n',
            source_mode=0o644,
        )
        changed_manifest_member = update_build_manifest.SourceArchiveMember(
            name=manifest_member.name,
            content=b'{"revision":2}\n',
            source_mode=manifest_member.source_mode,
        )

        inventories = (
            (source_member, manifest_member),
            (source_member, changed_manifest_member),
            (changed_source_member, manifest_member),
        )
        with mock.patch.object(
            update_build_manifest,
            "_source_tree_members",
            side_effect=inventories,
        ):
            baseline = update_build_manifest._source_tree_fingerprint()
            manifest_changed = update_build_manifest._source_tree_fingerprint()
            template_changed = update_build_manifest._source_tree_fingerprint()

        self.assertEqual(baseline["file_count"], 1)
        self.assertEqual(baseline["uncompressed_bytes"], len(source_member.content))
        self.assertEqual(baseline["sha256"], manifest_changed["sha256"])
        self.assertNotEqual(baseline["sha256"], template_changed["sha256"])

    def test_source_tree_inventory_skips_runtime_cache_directories(self) -> None:
        source_root = self.temporary_path / "fingerprint-repository"
        self.write_text("fingerprint-repository/README.md", "source\n")
        self.write_text(
            "fingerprint-repository/policies/build_manifest.v1.json",
            "{}\n",
        )
        self.write_text("fingerprint-repository/templates/page.html", "<main>safe</main>\n")
        self.write_bytes(
            "fingerprint-repository/templates/__pycache__/page.pyc",
            b"runtime-cache",
        )

        with (
            mock.patch.object(update_build_manifest, "REPO_ROOT", source_root),
            mock.patch.object(
                update_build_manifest,
                "SOURCE_DIRECTORIES",
                frozenset({"policies", "templates"}),
            ),
            mock.patch.object(
                update_build_manifest,
                "SOURCE_ROOT_FILES",
                frozenset({"README.md"}),
            ),
        ):
            names = {member.name for member in update_build_manifest._source_tree_members()}

        self.assertEqual(
            names,
            {
                "README.md",
                "policies/build_manifest.v1.json",
                "templates/page.html",
            },
        )

    def test_checker_detects_agents_and_latest_verification_tampering(self) -> None:
        current = update_build_manifest.refresh_manifest()
        report = {
            "commands": [
                {
                    "command": value["command"],
                    "status": value["status"],
                }
                for value in current["verification_results"]
            ]
        }
        report_path = self.write_text("verification-latest.json", json.dumps(report))

        agents_tampered = json.loads(json.dumps(current))
        agents_tampered["root_agents_sha256"] = "0" * 64
        manifest_path = self.write_text(
            "agents-tampered.json",
            json.dumps(agents_tampered),
        )
        with (
            mock.patch.object(check_schemas, "BUILD_MANIFEST_PATH", manifest_path),
            mock.patch.object(check_schemas, "VERIFICATION_REPORT_PATH", report_path),
        ):
            findings = Findings()
            check_schemas._check_build_manifest_freshness(findings)
        self.assertTrue(any("root_agents_sha256 is stale" in error for error in findings.errors))

        results_tampered = json.loads(json.dumps(current))
        first_result = results_tampered["verification_results"][0]
        first_result["status"] = "FAIL" if first_result["status"] == "PASS" else "PASS"
        manifest_path = self.write_text(
            "results-tampered.json",
            json.dumps(results_tampered),
        )
        with (
            mock.patch.object(check_schemas, "BUILD_MANIFEST_PATH", manifest_path),
            mock.patch.object(check_schemas, "VERIFICATION_REPORT_PATH", report_path),
        ):
            findings = Findings()
            check_schemas._check_build_manifest_freshness(findings)
        self.assertTrue(any("latest verification report" in error for error in findings.errors))

    def test_manifest_refresh_refuses_changed_root_contract(self) -> None:
        manifest = json.loads(
            (REPO_ROOT / "policies/build_manifest.v1.json").read_text(encoding="utf-8")
        )
        manifest["root_agents_sha256"] = "0" * 64
        manifest_path = self.write_text("manifest.json", json.dumps(manifest))
        with (
            mock.patch.object(update_build_manifest, "MANIFEST_PATH", manifest_path),
            self.assertRaisesRegex(CheckInputError, "AGENTS.md differs"),
        ):
            update_build_manifest.refresh_manifest()

    def test_manifest_refresh_rejects_tampered_verification_status(self) -> None:
        report_path = self.write_text(
            "verification-latest.json",
            json.dumps({"commands": [{"command": "synthetic-check", "status": "UNKNOWN"}]}),
        )
        with (
            mock.patch.object(update_build_manifest, "REPORT_PATH", report_path),
            self.assertRaisesRegex(CheckInputError, "invalid status"),
        ):
            update_build_manifest.refresh_manifest()

    def test_atomic_write_and_main_failure_are_explicit(self) -> None:
        destination = self.temporary_path / "manifest.json"
        temp_root = self.temporary_path / "tmp"
        with (
            mock.patch.object(update_build_manifest, "MANIFEST_PATH", destination),
            mock.patch.object(update_build_manifest, "TEMP_ROOT", temp_root),
        ):
            update_build_manifest._atomic_write({"schema_version": "1.0"})
        self.assertEqual(
            json.loads(destination.read_text(encoding="utf-8")),
            {"schema_version": "1.0"},
        )
        self.assertEqual(list(temp_root.iterdir()), [])

        output = io.StringIO()
        with (
            mock.patch.object(
                update_build_manifest,
                "refresh_manifest",
                side_effect=CheckInputError("synthetic failure"),
            ),
            contextlib.redirect_stdout(output),
        ):
            self.assertEqual(update_build_manifest.main(), 1)
        self.assertIn("FAIL", output.getvalue())

    def test_manifest_check_mode_is_read_only_and_detects_staleness(self) -> None:
        manifest_path = self.write_text("manifest.json", json.dumps({"current": True}))
        temp_root = self.temporary_path / "must-not-be-created"
        output = io.StringIO()
        with (
            mock.patch.object(update_build_manifest, "MANIFEST_PATH", manifest_path),
            mock.patch.object(update_build_manifest, "TEMP_ROOT", temp_root),
            mock.patch.object(
                update_build_manifest,
                "refresh_manifest",
                return_value={"current": True},
            ),
            contextlib.redirect_stdout(output),
        ):
            self.assertEqual(update_build_manifest.main(("--check",)), 0)
        self.assertFalse(temp_root.exists())
        self.assertIn("no files were written", output.getvalue())

        with (
            mock.patch.object(update_build_manifest, "MANIFEST_PATH", manifest_path),
            mock.patch.object(
                update_build_manifest,
                "refresh_manifest",
                return_value={"current": False},
            ),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(update_build_manifest.main(("--check",)), 1)

    def test_manifest_check_detects_source_fingerprint_change_without_writing(self) -> None:
        current = update_build_manifest.refresh_manifest()
        stale = json.loads(json.dumps(current))
        stale["source_tree_fingerprint"]["sha256"] = "0" * 64
        manifest_path = self.write_text("stale-manifest.json", json.dumps(stale))
        original = manifest_path.read_bytes()
        temp_root = self.temporary_path / "must-not-be-created-for-source-check"

        with (
            mock.patch.object(update_build_manifest, "MANIFEST_PATH", manifest_path),
            mock.patch.object(update_build_manifest, "TEMP_ROOT", temp_root),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(update_build_manifest.main(("--check",)), 1)

        self.assertEqual(manifest_path.read_bytes(), original)
        self.assertFalse(temp_root.exists())


class ForbiddenCapabilityCheckTests(RepositoryTemporaryDirectory):
    def test_python_scan_rejects_network_imports_and_prohibited_definitions(self) -> None:
        path = self.write_text(
            "unsafe.py",
            (
                "import requests\n\n"
                "def auto_reject(value: object) -> object:\n"
                "    return value\n\n"
                "def candidate_voice_analysis(value: object) -> object:\n"
                "    return value\n"
            ),
        )
        findings = Findings()
        check_forbidden_capabilities._check_python(path, findings)
        self.assertEqual(len(findings.errors), 3)

    def test_python_scan_accepts_local_computation(self) -> None:
        path = self.write_text(
            "local.py", "def total(values: list[int]) -> int:\n    return sum(values)\n"
        )
        findings = Findings()
        check_forbidden_capabilities._check_python(path, findings)
        self.assertFalse(findings.errors)

    def test_python_scan_rejects_from_import_call_and_unsafe_binding(self) -> None:
        path = self.write_text(
            "unsafe-more.py",
            (
                "from urllib import request\n"
                "import subprocess\n"
                'bind_host = "0.0.0.0"\n'
                "def invoke() -> None:\n"
                "    emotion_score()\n"
                '    subprocess.run(["pip", "install", "unapproved"])\n'
            ),
        )
        findings = Findings()
        check_forbidden_capabilities._check_python(path, findings)
        self.assertEqual(len(findings.errors), 4)

    def test_python_scan_reports_syntax_error(self) -> None:
        path = self.write_text("syntax.py", "def invalid(:\n")
        findings = Findings()
        check_forbidden_capabilities._check_python(path, findings)
        self.assertEqual(len(findings.errors), 1)

    def test_browser_patterns_distinguish_external_requests(self) -> None:
        self.assertIsNotNone(
            check_forbidden_capabilities.JS_EXTERNAL_REQUEST.search(
                'fetch("https://remote.invalid/data")'
            )
        )
        self.assertIsNone(
            check_forbidden_capabilities.JS_EXTERNAL_REQUEST.search('fetch("/local/data")')
        )

    def test_manifest_fails_when_a_prohibited_capability_is_active(self) -> None:
        capabilities = [
            {
                "code": code,
                "status": "PROHIBITED",
                "active": False,
                "description": "Synthetic disabled capability.",
                "data_flow": "NO_DATA_FLOW",
                "governance_note": "Human review required.",
            }
            for code in sorted(check_forbidden_capabilities.REQUIRED_NON_ACTIVE)
        ]
        capabilities[0]["status"] = "ACTIVE_LOCAL"
        capabilities[0]["active"] = True
        manifest = {
            "schema_version": "1.0",
            "manifest_version": "1.6",
            "default_operational_mode": "DEMO",
            "supported_operational_modes": ["DEMO", "TRAINING", "SHADOW"],
            "capabilities": capabilities,
        }
        path = self.write_text("capabilities.json", json.dumps(manifest))
        findings = Findings()
        with mock.patch.object(check_forbidden_capabilities, "MANIFEST_PATH", path):
            check_forbidden_capabilities._manifest_capabilities(findings)
        self.assertTrue(any("is active" in item for item in findings.errors))

    def test_manifest_requires_local_speech_boundary_and_exact_prohibitions(self) -> None:
        capabilities = json.loads(
            (REPO_ROOT / "policies/capabilities.v1.json").read_text(encoding="utf-8")
        )
        path = self.write_text("capabilities.json", json.dumps(capabilities))
        findings = Findings()
        with mock.patch.object(check_forbidden_capabilities, "MANIFEST_PATH", path):
            result = check_forbidden_capabilities._manifest_capabilities(findings)
        self.assertFalse(findings.errors)
        self.assertEqual(
            result["non_identifying_local_synthetic_speech"]["status"],
            "ACTIVE_LOCAL",
        )
        for code in ("candidate_microphone_capture", "local_speech_to_text"):
            self.assertEqual(result[code]["status"], "ACTIVE_LOCAL")
            self.assertEqual(result[code]["fallback_capability"], "text_simulation")
        for code in (
            "remote_text_to_speech",
            "care_recipient_raw_audio_playback_to_candidate",
            "generated_voice_export",
            "candidate_audio_capture",
            "candidate_voice_analysis",
            "voiceprint_creation",
        ):
            with self.subTest(code=code):
                self.assertEqual(result[code]["status"], "PROHIBITED")
        self.assertEqual(result["exact_voice_cloning"]["status"], "FUTURE_REVIEW_REQUIRED")
        for code in (
            "self_voice_pronunciation_analysis",
            "self_voice_synthesis",
            "self_voice_extended_enrollment",
        ):
            self.assertEqual(result[code]["status"], "ACTIVE_LOCAL")
            self.assertEqual(result[code]["data_flow"], "LOCAL_ONLY")

    def test_manifest_rejects_modes_duplicates_invalid_fields_and_missing_codes(self) -> None:
        manifest = {
            "schema_version": "2.0",
            "default_operational_mode": "AUTO_REJECT",
            "supported_operational_modes": ["DEMO", "AUTO_REJECT"],
            "capabilities": [
                {
                    "code": "Invalid Code",
                    "status": "UNKNOWN",
                    "active": "yes",
                    "description": "",
                    "data_flow": "",
                    "governance_note": "",
                },
                {
                    "code": "telemetry",
                    "status": "DISABLED",
                    "active": False,
                    "description": "Disabled.",
                    "data_flow": "NO_DATA_FLOW",
                    "governance_note": "Review.",
                },
                {
                    "code": "telemetry",
                    "status": "DISABLED",
                    "active": False,
                    "description": "Duplicate.",
                    "data_flow": "NO_DATA_FLOW",
                    "governance_note": "Review.",
                },
            ],
        }
        path = self.write_text("invalid-capabilities.json", json.dumps(manifest))
        findings = Findings()
        with mock.patch.object(check_forbidden_capabilities, "MANIFEST_PATH", path):
            capabilities = check_forbidden_capabilities._manifest_capabilities(findings)
        self.assertEqual(set(capabilities), {"telemetry"})
        self.assertGreater(len(findings.errors), 20)

    def test_browser_asset_scan_rejects_remote_and_misplaced_capture(self) -> None:
        templates = self.temporary_path / "templates"
        static = self.temporary_path / "static"
        templates.mkdir()
        static.mkdir()
        (templates / "unsafe.html").write_text(
            '<script src="https://remote.invalid/script.js"></script>', encoding="utf-8"
        )
        (static / "candidate.js").write_text(
            (
                'fetch("https://remote.invalid/data");\n'
                "navigator.sendBeacon('/events');\n"
                "const capture = new MediaRecorder(stream);\n"
            ),
            encoding="utf-8",
        )
        findings = Findings()
        with mock.patch.object(check_forbidden_capabilities, "REPO_ROOT", self.temporary_path):
            count = check_forbidden_capabilities._check_browser_assets(findings)
        self.assertEqual(count, 2)
        self.assertGreaterEqual(len(findings.errors), 4)

    def test_dictation_rejects_uploads_recorders_and_other_pages(self) -> None:
        self.write_text(
            "static/js/candidate-push-to-talk.js",
            'win.fetch("/local-asr/ready", {method: "POST", body: samples});\n'
            "new MediaRecorder(stream);\nlocalStorage.setItem('words', text);",
        )
        self.write_text("templates/other.html", "{% static 'js/candidate-push-to-talk.js' %}")
        findings = Findings()
        with mock.patch.object(check_forbidden_capabilities, "REPO_ROOT", self.temporary_path):
            check_forbidden_capabilities._check_browser_assets(findings)
        messages = "\n".join(findings.errors)
        for boundary in (
            "server or remote speech request",
            "candidate audio capture",
            "speech data persistence",
            "loads C-201 dictation outside the session page",
        ):
            self.assertIn(boundary, messages)

    def test_browser_asset_scan_rejects_fuzzy_capture_name_and_wrong_template(self) -> None:
        self.write_text(
            "static/js/routine-capture-candidate.js",
            (
                "const stream = await navigator.mediaDevices.getUserMedia"
                "({audio: true});\n"
                "const recorder = new MediaRecorder(stream);\n"
            ),
        )
        self.write_text(
            "templates/simulations/session.html",
            "{% static 'js/routine-capture.js' %}\n",
        )
        findings = Findings()
        with mock.patch.object(check_forbidden_capabilities, "REPO_ROOT", self.temporary_path):
            check_forbidden_capabilities._check_browser_assets(findings)
        joined = "\n".join(findings.errors)
        self.assertIn("exact routine-recording asset allowlist", joined)
        self.assertIn(
            "references routine-recording JavaScript outside templates/care_profiles/capture.html",
            joined,
        )

    def test_private_voice_capture_is_limited_to_its_own_page_and_device(self) -> None:
        self.write_text("templates/simulations/session.html", "{% static 'js/private-voice.js' %}")
        self.write_text(
            "static/js/private-voice.js",
            "navigator.mediaDevices.getUserMedia({video:true});"
            " fetch('/other/'); localStorage.clear();",
        )
        findings = Findings()
        with mock.patch.object(check_forbidden_capabilities, "REPO_ROOT", self.temporary_path):
            check_forbidden_capabilities._check_browser_assets(findings)
        errors = "\n".join(findings.errors)
        for phrase in (
            "outside its enrollment page",
            "media capture",
            "speech request",
            "persistence",
        ):
            self.assertIn(phrase, errors)

    def test_browser_asset_scan_allows_only_bounded_local_synthetic_speech(self) -> None:
        self.write_text(
            "static/js/local-synthetic-speech.js",
            (
                '"use strict";\n'
                "const utterance = new SpeechSynthesisUtterance('Synthetic dialogue');\n"
                "window.speechSynthesis.speak(utterance);\n"
            ),
        )
        self.write_text(
            "static/js/synthetic-speech-core.js",
            (
                '"use strict";\n'
                "const localVoices = voices"
                ".filter((voice) => voice.localService === true);\n"
            ),
        )
        self.write_text(
            "templates/simulations/session.html",
            "<main data-synthetic-speech-controller><p>Visible text fallback</p></main>",
        )
        findings = Findings()
        with mock.patch.object(check_forbidden_capabilities, "REPO_ROOT", self.temporary_path):
            check_forbidden_capabilities._check_browser_assets(findings)
        self.assertFalse(findings.errors)

    def test_browser_asset_scan_rejects_speech_outside_boundary_and_export(self) -> None:
        self.write_text(
            "static/js/local-synthetic-speech.js",
            (
                "const utterance = new SpeechSynthesisUtterance('Synthetic');\n"
                "fetch('/speech');\n"
                "const reusable = new Blob([]);\n"
            ),
        )
        self.write_text(
            "static/js/synthetic-speech-core.js",
            (
                "const voices = speechSynthesis.getVoices().filter"
                "((voice) => voice.localService === true);\n"
            ),
        )
        self.write_text(
            "static/js/other.js",
            "const utterance = new SpeechSynthesisUtterance('Wrong boundary');\n",
        )
        self.write_text(
            "templates/simulations/session.html",
            (
                "<main data-synthetic-speech-controller><audio controls></audio>"
                '<a download="generated.wav">Export</a></main>'
            ),
        )
        findings = Findings()
        with mock.patch.object(check_forbidden_capabilities, "REPO_ROOT", self.temporary_path):
            check_forbidden_capabilities._check_browser_assets(findings)
        joined = "\n".join(findings.errors)
        self.assertIn("server or remote speech request", joined)
        self.assertIn("generated audio persistence or export", joined)
        self.assertIn("outside static/js/local-synthetic-speech.js", joined)
        self.assertIn("raw or reusable audio", joined)
        self.assertIn("generated voice download", joined)

    def test_local_model_output_and_worker_reject_export_and_dialogue_requests(self) -> None:
        self.write_text(
            "static/js/open-voice-playback.js",
            "const sound = new window.AudioContext(); const file = new Blob([]);",
        )
        self.write_text("static/js/kitten-worker.js", "fetch('/example');")
        findings = Findings()
        with mock.patch.object(check_forbidden_capabilities, "REPO_ROOT", self.temporary_path):
            check_forbidden_capabilities._check_browser_assets(findings)
        errors = "\n".join(findings.errors)
        self.assertIn("generated audio persistence or export", errors)
        self.assertIn("server or remote speech request", errors)
        self.assertNotIn("audio processing or capture", errors)


class SensitiveDataPolicyCheckTests(RepositoryTemporaryDirectory):
    def test_logging_scan_rejects_direct_and_interpolated_sensitive_values(self) -> None:
        direct = self.write_text(
            "direct.py", 'logger.info(candidate_response)\nlogger.info("name=%s", full_name)\n'
        )
        findings = Findings()
        check_sensitive_data_policy._check_python(
            direct, direct.read_text(encoding="utf-8"), findings
        )
        self.assertEqual(len(findings.errors), 2)

    def test_logging_scan_accepts_filter_and_safe_metadata(self) -> None:
        safe = self.write_text(
            "safe.py",
            (
                "import logging\n"
                "class RedactionFilter(logging.Filter):\n"
                "    def filter(self, record: logging.LogRecord) -> bool:\n"
                "        return True\n"
                'logger.info("event", extra={"safe_metadata": '
                '{"request_id": request_id, "result": "PASS"}})\n'
            ),
        )
        findings = Findings()
        recognized = check_sensitive_data_policy._check_python(
            safe, safe.read_text(encoding="utf-8"), findings
        )
        self.assertTrue(recognized)
        self.assertFalse(findings.errors)

    def test_literal_scan_rejects_non_reserved_email_and_unsafe_template_filter(
        self,
    ) -> None:
        synthetic_address = "synthetic-user" + "@" + "care4-fixture.local"
        source = self.write_text("fixture.py", f'CONTACT = "{synthetic_address}"\n')
        template = self.write_text("fixture.html", "{{ value|safe }}")
        findings = Findings()
        check_sensitive_data_policy._check_text_literals(
            source, source.read_text(encoding="utf-8"), findings
        )
        check_sensitive_data_policy._check_text_literals(
            template, template.read_text(encoding="utf-8"), findings
        )
        self.assertEqual(len(findings.errors), 2)

    def test_python_scan_rejects_invalid_safe_metadata_secret_and_escape_bypass(
        self,
    ) -> None:
        path = self.write_text(
            "care4.py",
            (
                "import logging\n"
                'secret_key = "hard-coded"\n'
                'logger.info("event", extra={"safe_metadata": '
                '{"request_id": candidate_response, "unknown": "x"}})\n'
                "print(password)\n"
                "mark_safe(profile_text)\n"
            ),
        )
        findings = Findings()
        check_sensitive_data_policy._check_python(path, path.read_text(encoding="utf-8"), findings)
        self.assertGreaterEqual(len(findings.errors), 5)

    def test_python_scan_reports_syntax_and_nonliteral_extra(self) -> None:
        syntax = self.write_text("syntax.py", "def broken(:\n")
        findings = Findings()
        check_sensitive_data_policy._check_python(
            syntax, syntax.read_text(encoding="utf-8"), findings
        )
        dynamic = self.write_text("dynamic.py", 'logger.info("event", extra=dynamic_metadata)\n')
        check_sensitive_data_policy._check_python(
            dynamic, dynamic.read_text(encoding="utf-8"), findings
        )
        self.assertEqual(len(findings.errors), 2)

    def test_literal_scan_rejects_key_token_and_credential_shapes(self) -> None:
        private_key_marker = "-----BEGIN " + "PRIVATE KEY-----"
        access_key_shape = "AKIA" + "ABCDEFGHIJKLMNOP"
        token_shape = "eyJabcdefghijk" + ".abcdefghijk" + ".abcdefgh"
        credential_url = "https://user:" + "password" + "@service.invalid/path"
        path = self.write_text(
            "secrets.py",
            "\n".join((private_key_marker, access_key_shape, token_shape, credential_url)),
        )
        findings = Findings()
        check_sensitive_data_policy._check_text_literals(
            path, path.read_text(encoding="utf-8"), findings
        )
        self.assertEqual(len(findings.errors), 5)


class DocumentationCheckTests(RepositoryTemporaryDirectory):
    def test_heading_anchors_and_code_fence_link_exclusion(self) -> None:
        markdown = "# A heading\n\n```\n[ignored](missing.md)\n```\n"
        self.assertEqual(check_docs._heading_anchors(markdown), {"a-heading"})
        self.assertFalse(check_docs._link_targets(markdown))

    def test_internal_link_validation_accepts_existing_anchor(self) -> None:
        target = self.write_text("target.md", "# Target section\n")
        source = self.write_text("source.md", "[target](target.md#target-section)\n")
        findings = Findings()
        check_docs._check_link(
            source,
            "target.md#target-section",
            {target: {"target-section"}},
            findings,
        )
        self.assertFalse(findings.errors)

    def test_internal_link_normalization_rejects_escape(self) -> None:
        source = self.write_text("source.md", "# Source\n")
        with self.assertRaises(CheckInputError):
            check_docs._normalize_local_target(source, "../../../../outside.md")

    def test_link_validation_reports_missing_nonfile_and_anchor(self) -> None:
        source = self.write_text("source.md", "# Source\n")
        target = self.write_text("target.md", "# Existing\n")
        directory = self.temporary_path / "directory"
        directory.mkdir()
        findings = Findings()
        headings = {target: {"existing"}}
        check_docs._check_link(source, "missing.md", headings, findings)
        check_docs._check_link(source, "directory", headings, findings)
        check_docs._check_link(source, "target.md#missing", headings, findings)
        self.assertEqual(len(findings.errors), 3)

    def test_link_normalization_ignores_external_and_site_absolute_links(self) -> None:
        source = self.write_text("source.md", "# Source\n")
        self.assertIsNone(check_docs._normalize_local_target(source, "https://docs.invalid/page"))
        self.assertIsNone(check_docs._normalize_local_target(source, "/application/route"))
        with self.assertRaises(CheckInputError):
            check_docs._normalize_local_target(source, r"unsafe\\path.md")


class DeterminismCheckTests(unittest.TestCase):
    def test_result_shape_rejects_missing_fields_count_and_duplicate_ids(self) -> None:
        findings = Findings()
        instances = [{"id": "duplicate"}] * 5
        returned = determinism_check._check_result_shape(
            {
                "schema_version": 1,
                "operational_mode": "AUTO_REJECT",
                "seed": 0,
                "instances": instances,
            },
            findings,
        )
        self.assertEqual(returned, instances)
        self.assertGreaterEqual(len(findings.errors), 6)

    def test_result_shape_rejects_nonobjects_and_missing_instance_array(self) -> None:
        findings = Findings()
        self.assertEqual(determinism_check._check_result_shape([], findings), [])
        self.assertEqual(
            determinism_check._check_result_shape(
                {
                    "schema_version": "1.0",
                    "operational_mode": "DEMO",
                    "seed": determinism_check.FIXED_SEED,
                },
                findings,
            ),
            [],
        )
        self.assertEqual(len(findings.errors), 2)

    def test_compile_rejects_nonobject_result_and_identifier_variants(self) -> None:
        with mock.patch.object(
            determinism_check, "_compiler", return_value=lambda *args, **kwargs: None
        ):
            with self.assertRaises(CheckInputError):
                determinism_check._compile([], [], seed=determinism_check.FIXED_SEED)
        self.assertEqual(
            determinism_check._instance_identifier({"scenario_id": "scenario-a"}),
            "scenario-a",
        )
        self.assertEqual(
            determinism_check._instance_identifier({"instance_id": "instance-a"}),
            "instance-a",
        )
        self.assertIsNone(determinism_check._instance_identifier("invalid"))


class IntegratedRepositoryPolicyTests(unittest.TestCase):
    def assert_check_passes(self, check: object) -> None:
        self.assertTrue(callable(check))
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            result = check()
        self.assertEqual(result, 0, output.getvalue())
        self.assertIn("PASS", output.getvalue())

    def test_integrated_non_manifest_checks_pass(self) -> None:
        for check in (
            check_docs.main,
            check_forbidden_capabilities.main,
            check_licenses.main,
            check_sensitive_data_policy.main,
            determinism_check.main,
        ):
            with self.subTest(check=check.__module__):
                self.assert_check_passes(check)

    def test_integrated_schema_check_passes_when_build_manifest_exists(self) -> None:
        if not (REPO_ROOT / "policies/build_manifest.v1.json").is_file():
            self.skipTest("build manifest is populated after the initial verification run")
        self.assert_check_passes(check_schemas.main)
