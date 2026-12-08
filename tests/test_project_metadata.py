from __future__ import annotations

import tempfile
from pathlib import Path
from unittest import TestCase, mock

from care4.runtime_support import (
    RuntimeSupportError,
    is_supported_python,
    load_runtime_support_policy,
    python_candidate_commands,
)
from scripts import check_project_metadata
from scripts._check_common import Findings


class ProjectMetadataTests(TestCase):
    def setUp(self) -> None:
        (check_project_metadata.REPO_ROOT / ".care4" / "tmp").mkdir(
            parents=True,
            exist_ok=True,
            mode=0o700,
        )
        self.temporary = tempfile.TemporaryDirectory(
            dir=check_project_metadata.REPO_ROOT / ".care4" / "tmp"
        )
        self.root = Path(self.temporary.name)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def write(self, name: str, content: str) -> Path:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def test_current_project_metadata_passes(self) -> None:
        findings = Findings()
        check_project_metadata.check_pyproject(
            check_project_metadata.PYPROJECT_PATH,
            findings,
        )
        self.assertEqual(findings.errors, [])

    def test_distribution_and_missing_tool_metadata_fail(self) -> None:
        path = self.write(
            "pyproject.toml",
            (
                '[build-system]\nbuild-backend="missing_backend"\n'
                '[project]\nname="unauthorized"\n'
                '[tool.ruff]\ntarget-version="py314"\n'
            ),
        )
        findings = Findings()
        check_project_metadata.check_pyproject(path, findings)
        self.assertGreaterEqual(len(findings.errors), 6)

    def test_runtime_policy_accepts_311_through_314_only(self) -> None:
        expected = {
            (3, 10, 99): False,
            (3, 11, 0): True,
            (3, 12, 1): True,
            (3, 13, 2): True,
            (3, 14, 0): True,
            (3, 15, 0): False,
        }
        for version, supported in expected.items():
            with self.subTest(version=version):
                self.assertEqual(is_supported_python(version), supported)
        self.assertFalse(is_supported_python((True, 14)))

    def test_runtime_policy_rejects_unknown_duplicate_and_inconsistent_fields(self) -> None:
        cases = {
            "unknown.json": (
                '{"schema_version":"1.0","minimum":[3,11],'
                '"schema_id":"https://care4.local/schemas/v1/runtime-support.schema.json",'
                '"maximum_exclusive":[3,15],"supported_minor_versions":'
                '["3.11","3.12","3.13","3.14"],"extra":true}'
            ),
            "duplicate.json": (
                '{"schema_version":"1.0","schema_version":"1.0","minimum":[3,11],'
                '"schema_id":"https://care4.local/schemas/v1/runtime-support.schema.json",'
                '"maximum_exclusive":[3,15],"supported_minor_versions":'
                '["3.11","3.12","3.13","3.14"]}'
            ),
            "inconsistent.json": (
                '{"schema_version":"1.0","minimum":[3,11],'
                '"schema_id":"https://care4.local/schemas/v1/runtime-support.schema.json",'
                '"maximum_exclusive":[3,15],"supported_minor_versions":["3.11"]}'
            ),
        }
        for name, content in cases.items():
            with self.subTest(name=name):
                path = self.write(name, content)
                with self.assertRaises(RuntimeSupportError):
                    load_runtime_support_policy(path)

    def test_operator_docs_reject_contradictory_runtime_support_claims(self) -> None:
        canonical = (
            "policies/runtime-support.v1.json\n"
            "Python 3.11, Python 3.12, Python 3.13, and Python 3.14.\n"
            "Python 3.10 and Python 3.15 are unsupported.\n"
        )
        for contradiction in (
            "Python 3.10 is supported.\n",
            "Python 3.12 is unsupported.\n",
            "Python 3.16 remains supported.\n",
        ):
            with self.subTest(contradiction=contradiction):
                path = self.write("operator.md", canonical + contradiction)
                findings = Findings()
                with mock.patch.object(
                    check_project_metadata,
                    "RUNTIME_DOCUMENTS",
                    (path,),
                ):
                    check_project_metadata.check_runtime_policy_and_docs(findings)
                self.assertTrue(any("contradicts policy" in error for error in findings.errors))

    def test_candidate_order_includes_current_versioned_and_windows_launcher(self) -> None:
        candidates = python_candidate_commands(
            current_executable="/synthetic/current",
            windows_launcher="/synthetic/py",
        )
        self.assertEqual(candidates[0], ("/synthetic/current",))
        self.assertEqual(
            candidates[1:5], tuple((f"python3.{minor}",) for minor in (14, 13, 12, 11))
        )
        self.assertIn(("/synthetic/py", "-3.14"), candidates)
        self.assertLess(
            candidates.index(("/synthetic/py", "-3.14")),
            candidates.index(("python3",)),
        )

    def test_dependencies_and_notice_fail_closed_when_sources_are_missing(self) -> None:
        runtime = self.write("requirements.in", "Django==5.2.16\n")
        development = self.write("requirements-dev.in", "-r wrong.in\nruff>=0.12,<1\n")
        missing_lock = self.root / "requirements.lock.txt"
        ledger = self.write("ledger.md", "Django runtime review\n")
        notice = self.write("NOTICE.md", "terms selected")
        findings = Findings()
        with (
            mock.patch.object(check_project_metadata, "REQUIREMENTS_PATH", runtime),
            mock.patch.object(
                check_project_metadata,
                "DEVELOPMENT_REQUIREMENTS_PATH",
                development,
            ),
            mock.patch.object(check_project_metadata, "LOCK_PATH", missing_lock),
            mock.patch.object(check_project_metadata, "LEDGER_PATH", ledger),
        ):
            check_project_metadata.check_dependency_sources(findings)
        with mock.patch.object(check_project_metadata, "NOTICE_PATH", notice):
            check_project_metadata.check_notice(findings)
        self.assertGreaterEqual(len(findings.errors), 5)
