"""Tests for the standard-library-only browser JavaScript verifier."""

from __future__ import annotations

import contextlib
import io
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import TestCase, mock

SCRIPTS_ROOT = Path(__file__).absolute().parent.parent / "scripts"
if str(SCRIPTS_ROOT) not in sys.path:
    # Preserve the repository package precedence for spawned test workers.
    sys.path.append(str(SCRIPTS_ROOT))

import check_browser_js  # noqa: E402


class BrowserJavascriptCheckerTests(TestCase):
    def _fixture_root(self) -> tempfile.TemporaryDirectory[str]:
        temporary_root = check_browser_js.REPO_ROOT / ".care4" / "tmp"
        temporary_root.mkdir(parents=True, exist_ok=True)
        fixture = tempfile.TemporaryDirectory(dir=temporary_root)
        root = Path(fixture.name)
        (root / "static/js").mkdir(parents=True)
        (root / "tests/js").mkdir(parents=True)
        (root / "static/js/app.js").write_text(
            '"use strict";\n',
            encoding="utf-8",
        )
        (root / "tests/js/app.test.js").write_text(
            '"use strict";\n',
            encoding="utf-8",
        )
        return fixture

    def test_absent_node_is_explicitly_unavailable(self) -> None:
        output = io.StringIO()
        with (
            mock.patch.object(check_browser_js.shutil, "which", return_value=None),
            contextlib.redirect_stdout(output),
        ):
            result = check_browser_js.check_browser_javascript()
        self.assertEqual(result, check_browser_js.NODE_UNAVAILABLE_EXIT)
        self.assertIn("UNAVAILABLE", output.getvalue())

    def test_checker_uses_argument_arrays_for_every_syntax_and_behavior_command(
        self,
    ) -> None:
        fixture = self._fixture_root()
        self.addCleanup(fixture.cleanup)
        calls: list[list[str]] = []
        environments: list[dict[str, str]] = []

        def passing_runner(
            command: list[str], **kwargs: object
        ) -> subprocess.CompletedProcess[bytes]:
            calls.append(command)
            environment = kwargs["env"]
            self.assertIsInstance(environment, dict)
            environments.append(environment)  # type: ignore[arg-type]
            return subprocess.CompletedProcess(command, 0, b"", b"")

        with mock.patch.dict(
            check_browser_js.os.environ,
            {"CARE4_SYNTHETIC_SECRET": "must-not-pass"},
            clear=False,
        ):
            result = check_browser_js.check_browser_javascript(
                repository_root=Path(fixture.name),
                node_path="/synthetic/node",
                runner=passing_runner,
            )

        self.assertEqual(result, 0)
        self.assertEqual(calls[0][0:2], ["/synthetic/node", "--check"])
        self.assertEqual(calls[1][0:2], ["/synthetic/node", "--test"])
        self.assertTrue(all(isinstance(command, list) for command in calls))
        self.assertNotIn("npm", repr(calls))
        self.assertTrue(environments)
        self.assertTrue(all("CARE4_SYNTHETIC_SECRET" not in item for item in environments))
        self.assertTrue(all(item["CI"] == "1" for item in environments))

    def test_nonzero_node_result_fails_the_checker(self) -> None:
        fixture = self._fixture_root()
        self.addCleanup(fixture.cleanup)

        def failing_runner(
            command: list[str], **_kwargs: object
        ) -> subprocess.CompletedProcess[bytes]:
            return subprocess.CompletedProcess(command, 1, b"", b"synthetic failure")

        with contextlib.redirect_stdout(io.StringIO()):
            result = check_browser_js.check_browser_javascript(
                repository_root=Path(fixture.name),
                node_path="/synthetic/node",
                runner=failing_runner,
            )
        self.assertEqual(result, 1)

    def test_timeout_fails_the_checker(self) -> None:
        fixture = self._fixture_root()
        self.addCleanup(fixture.cleanup)

        def timeout_runner(
            command: list[str], **_kwargs: object
        ) -> subprocess.CompletedProcess[bytes]:
            raise subprocess.TimeoutExpired(command, timeout=1)

        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            result = check_browser_js.check_browser_javascript(
                repository_root=Path(fixture.name),
                node_path="/synthetic/node",
                runner=timeout_runner,
            )
        self.assertEqual(result, 1)
        self.assertIn("TIMED OUT", output.getvalue())

    def test_symlink_in_javascript_inventory_fails_closed(self) -> None:
        fixture = self._fixture_root()
        self.addCleanup(fixture.cleanup)
        root = Path(fixture.name)
        target = root / "target"
        target.mkdir()
        link = root / "static/js/linked-directory"
        try:
            os.symlink(target, link)
        except (NotImplementedError, OSError):
            self.skipTest("symlink creation is unavailable")
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            result = check_browser_js.check_browser_javascript(
                repository_root=root,
                node_path="/synthetic/node",
            )
        self.assertEqual(result, 1)
        self.assertIn("must not be a symlink", output.getvalue())

    def test_repository_javascript_syntax_and_behavior_pass(self) -> None:
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            result = check_browser_js.check_browser_javascript()
        self.assertEqual(result, 0, output.getvalue())
        self.assertIn("behavioral suite", output.getvalue())
