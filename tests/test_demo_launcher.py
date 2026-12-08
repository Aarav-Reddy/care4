"""Focused offline tests for the supervised local interview-demo launcher."""

from __future__ import annotations

import argparse
import contextlib
import errno
import io
import json
import os
import stat
import subprocess
import types
from pathlib import Path
from unittest import mock

from tests.test_operator_cli import OperatorCliTestCase, operator, process


class DemoDataRootTests(OperatorCliTestCase):
    def test_interview_root_is_owned_isolated_and_preserves_ambiguous_data(self) -> None:
        target = operator.LEGACY_DATA_ROOT / "Interview Demo With Spaces"
        with mock.patch.dict(os.environ, {"CARE4_DATA_ROOT": str(target)}, clear=False):
            selected = operator._select_interview_data_root(allow_create=True)
        self.assertEqual(selected, target)
        self.assertEqual(
            operator._safe_read(operator.DEMO_RUNTIME_MARKER_PATH, maximum_bytes=512),
            operator.DEMO_RUNTIME_MARKER,
        )
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o700)
            self.assertEqual(
                stat.S_IMODE(operator.DEMO_RUNTIME_MARKER_PATH.stat().st_mode),
                0o600,
            )

        ambiguous = operator.LEGACY_DATA_ROOT / "ambiguous-demo"
        ambiguous.mkdir()
        evidence = ambiguous / "unknown.db"
        evidence.write_bytes(b"preserve me")
        with (
            mock.patch.dict(os.environ, {"CARE4_DATA_ROOT": str(ambiguous)}, clear=False),
            self.assertRaisesRegex(operator.OperatorError, "preserved unchanged"),
        ):
            operator._select_interview_data_root(allow_create=True)
        self.assertEqual(evidence.read_bytes(), b"preserve me")

    def test_data_root_rejects_outside_broad_traversal_and_shell_characters(self) -> None:
        cases = (
            "/private/care4-demo-outside",
            "../care4-demo",
            str(operator.REPOSITORY_ROOT / ".venv" / "demo-data"),
            str(operator.LEGACY_DATA_ROOT),
            str(operator.LEGACY_DATA_ROOT / "demo;touch-not-run"),
            str(operator.LEGACY_DATA_ROOT / "$(touch not-run)"),
        )
        for configured in cases:
            with (
                self.subTest(configured=configured),
                mock.patch.dict(os.environ, {"CARE4_DATA_ROOT": configured}, clear=False),
                self.assertRaises(operator.OperatorError),
            ):
                operator._select_interview_data_root(allow_create=True)

    def test_environment_data_root_updates_every_runtime_path_without_expansion(self) -> None:
        target = operator.LEGACY_DATA_ROOT / "configured interview"
        with mock.patch.dict(os.environ, {"CARE4_DATA_ROOT": str(target)}, clear=False):
            operator._configure_data_root_from_environment()
        self.assertEqual(operator.DATA_ROOT, target)
        self.assertEqual(operator.SECRETS_PATH, target / "secrets.env")
        self.assertEqual(operator.TMP_ROOT, target / "tmp")
        self.assertEqual(
            operator.VERIFICATION_REPORT_PATH,
            target / "reports" / "verification-latest.json",
        )

    def test_read_only_selection_never_creates_missing_runtime(self) -> None:
        target = operator.LEGACY_DATA_ROOT / "missing-demo"
        with (
            mock.patch.dict(os.environ, {"CARE4_DATA_ROOT": str(target)}, clear=False),
            self.assertRaisesRegex(operator.OperatorError, "not installed"),
        ):
            operator._select_interview_data_root(allow_create=False)
        self.assertFalse(target.exists())

    def test_bare_preflight_falls_back_to_legacy_runtime_without_mutation(self) -> None:
        self.create_tree()
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("CARE4_DATA_ROOT", None)
            root_class = operator._select_demo_ready_data_root()
        self.assertEqual(root_class, "LEGACY_READ_ONLY")
        self.assertEqual(operator.DATA_ROOT, operator.LEGACY_DATA_ROOT)
        self.assertFalse(operator.DEMO_RUNTIME_MARKER_PATH.exists())

    def test_runtime_probe_rejects_a_partial_virtual_environment(self) -> None:
        runtime = operator.VENV_ROOT / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        runtime.parent.mkdir(parents=True)
        runtime.write_bytes(b"partial")
        with self.assertRaisesRegex(operator.OperatorError, "incomplete"):
            operator._require_runtime_python()


class DemoReadyTests(OperatorCliTestCase):
    def test_release_evidence_distinguishes_missing_failed_stale_and_current(self) -> None:
        values = self.valid_values()
        runtime_python = Path("python")
        self.assertEqual(
            operator._release_evidence_status(runtime_python, values),
            (
                "UNAVAILABLE",
                "No aggregate verification report exists yet; run `care4 verify` before release",
                True,
            ),
        )

        operator.REPORT_ROOT.mkdir(parents=True)
        operator.VERIFICATION_REPORT_PATH.write_text(
            json.dumps({"schema_version": "1.3", "overall_result": "FAIL"}),
            encoding="utf-8",
        )
        with mock.patch.object(operator, "_validate_verification_report"):
            status, _detail, blocks = operator._release_evidence_status(runtime_python, values)
        self.assertEqual(status, "FAIL")
        self.assertTrue(blocks)

        operator.VERIFICATION_REPORT_PATH.write_text(
            json.dumps({"schema_version": "1.3", "overall_result": "PASS"}),
            encoding="utf-8",
        )
        with (
            mock.patch.object(operator, "_validate_verification_report"),
            mock.patch.object(operator, "_execute", return_value=process(1)),
        ):
            status, detail, blocks = operator._release_evidence_status(runtime_python, values)
        self.assertEqual(status, "FAIL")
        self.assertIn("stale", detail)
        self.assertTrue(blocks)

        with (
            mock.patch.object(operator, "_validate_verification_report"),
            mock.patch.object(operator, "_execute", return_value=process()),
        ):
            status, _detail, blocks = operator._release_evidence_status(runtime_python, values)
        self.assertEqual(status, "PASS")
        self.assertFalse(blocks)

    def test_demo_ready_reexecutes_only_inside_repository_venv(self) -> None:
        values = self.valid_values()
        with (
            mock.patch.object(
                operator,
                "_select_demo_ready_data_root",
                return_value="ISOLATED_MARKER_OWNED",
            ),
            mock.patch.object(operator, "_load_secrets", return_value=values),
            mock.patch.object(operator, "_require_runtime_python", return_value=Path("python")),
            mock.patch.object(operator, "_in_runtime_venv", return_value=False),
            mock.patch.object(
                operator,
                "_execute",
                return_value=process(stdout=b"PASS demo_ready"),
            ) as execute,
            contextlib.redirect_stdout(io.StringIO()) as output,
        ):
            self.assertEqual(operator.command_demo_ready(argparse.Namespace()), 0)
        self.assertIn("demo-ready", execute.call_args.args[0])
        self.assertNotIn("seed_demo", execute.call_args.args[0])
        self.assertIn("PASS demo_ready", output.getvalue())

    def test_focused_interview_gate_defers_release_without_falsifying_it(self) -> None:
        values = {**self.valid_values(), "CARE4_DEBUG": "true"}
        readiness = {
            code: {"status": "PASS", "detail": "Ready."}
            for code in (
                "data",
                "migrations",
                "scenario_graphs",
                "text_path",
                "audit",
                "packages",
                "shared_result",
            )
        }
        readiness["optional_speech"] = {"status": "OPTIONAL", "detail": "Text fallback."}
        with (
            mock.patch.object(
                operator,
                "_select_demo_ready_data_root",
                return_value="ISOLATED_MARKER_OWNED",
            ),
            mock.patch.object(operator, "_load_secrets", return_value=values),
            mock.patch.object(operator, "_require_runtime_python", return_value=Path("python")),
            mock.patch.object(operator, "_in_runtime_venv", return_value=True),
            mock.patch.object(operator, "_private_nonempty_file_ready", return_value=True),
            mock.patch.object(operator, "_private_directory_ready", return_value=True),
            mock.patch.object(operator, "_read_lock", return_value={}),
            mock.patch.object(operator, "_dependencies_ready", return_value=True),
            mock.patch("django.setup"),
            mock.patch("care4.diagnostics.doctor_report", return_value={"overall": "PASS"}),
            mock.patch("apps.core.presenter.demo_readiness_report", return_value=readiness),
            mock.patch.object(
                operator, "_release_evidence_status", return_value=("FAIL", "Unfinished.", True)
            ),
            mock.patch.object(operator.shutil, "which", return_value="node"),
            contextlib.redirect_stdout(io.StringIO()) as output,
        ):
            self.assertEqual(operator.command_interview_demo_ready(argparse.Namespace()), 0)
        rendered = output.getvalue()
        self.assertIn("FAIL release_evidence: Unfinished.", rendered)
        self.assertIn("RELEASE", rendered.upper())
        self.assertIn("PASS interview_demo_ready", rendered)

    def test_demo_ready_is_read_only_but_release_evidence_is_required(self) -> None:
        values = {**self.valid_values(), "CARE4_DEBUG": "true"}
        readiness = {
            "data": {"status": "PASS", "detail": "Synthetic data ready."},
            "migrations": {"status": "PASS", "detail": "Current."},
            "scenario_graphs": {"status": "PASS", "detail": "Bounded."},
            "text_path": {"status": "PASS", "detail": "Available."},
            "audit": {"status": "PASS", "detail": "Verified."},
            "packages": {"status": "PASS", "detail": "Available."},
            "optional_speech": {"status": "OPTIONAL", "detail": "Browser checked."},
        }
        with (
            mock.patch.dict(os.environ, {}, clear=False),
            mock.patch.object(
                operator,
                "_select_demo_ready_data_root",
                return_value="ISOLATED_MARKER_OWNED",
            ),
            mock.patch.object(operator, "_load_secrets", return_value=values),
            mock.patch.object(operator, "_require_runtime_python", return_value=Path("python")),
            mock.patch.object(operator, "_in_runtime_venv", return_value=True),
            mock.patch.object(operator, "_private_nonempty_file_ready", return_value=True),
            mock.patch.object(operator, "_private_directory_ready", return_value=True),
            mock.patch.object(
                operator,
                "_read_lock",
                return_value={"django": ("Django", "5.2.17")},
            ),
            mock.patch.object(operator, "_dependencies_ready", return_value=True),
            mock.patch("django.setup"),
            mock.patch("care4.diagnostics.doctor_report", return_value={"overall": "PASS"}),
            mock.patch("apps.core.presenter.demo_readiness_report", return_value=readiness),
            mock.patch.object(operator.shutil, "which", return_value=None),
            mock.patch.object(operator, "_invoke_management") as management,
            contextlib.redirect_stdout(io.StringIO()) as output,
        ):
            self.assertEqual(operator.command_demo_ready(argparse.Namespace()), 1)
        management.assert_not_called()
        rendered = output.getvalue()
        self.assertIn("UNAVAILABLE node_browser_verifier", rendered)
        self.assertIn("UNAVAILABLE release_evidence", rendered)
        self.assertIn("FAIL demo_ready", rendered)


class DemoServerTests(OperatorCliTestCase):
    def _command_context(
        self,
        *,
        bootstrap_needed: bool = False,
        ready_results: tuple[object, ...] = (process(),),
    ) -> tuple[contextlib.ExitStack, mock.Mock, mock.Mock, list[str]]:
        stack = contextlib.ExitStack()
        values = self.valid_values()
        child = mock.Mock()
        running = {"value": True}
        child.poll.side_effect = lambda: None if running["value"] else 0

        def stop_child() -> None:
            running["value"] = False

        def wait_for_child(*_args: object, **kwargs: object) -> int:
            if "timeout" not in kwargs:
                raise KeyboardInterrupt
            return 0

        child.terminate.side_effect = stop_child
        child.kill.side_effect = stop_child
        child.wait.side_effect = wait_for_child
        events: list[str] = []
        stack.enter_context(mock.patch.object(operator, "_select_interview_data_root"))
        stack.enter_context(
            mock.patch.object(
                operator,
                "_demo_installation_needs_bootstrap",
                return_value=bootstrap_needed,
            )
        )
        bootstrap = stack.enter_context(
            mock.patch.object(operator, "command_bootstrap", return_value=0)
        )
        stack.enter_context(mock.patch.object(operator, "_load_secrets", return_value=values))
        stack.enter_context(
            mock.patch.object(operator, "_require_runtime_python", return_value=Path("python"))
        )
        stack.enter_context(mock.patch.object(operator, "_execute", side_effect=ready_results))
        stack.enter_context(mock.patch.object(operator, "_choose_demo_port", return_value=8000))
        start = stack.enter_context(
            mock.patch.object(operator, "_start_demo_server", return_value=child)
        )
        stack.enter_context(
            mock.patch.object(
                operator,
                "_wait_for_demo_server",
                side_effect=lambda *_args, **_kwargs: events.append("health") or True,
            )
        )
        stack.enter_context(
            mock.patch.object(
                operator,
                "_demo_server_readiness",
                side_effect=lambda *_args, **_kwargs: (
                    events.append("post_open") or operator.DemoServerReadiness(True, "", "Ready.")
                ),
            )
        )
        stack.enter_context(
            mock.patch.object(
                operator,
                "_open_presenter_hub",
                side_effect=lambda *_args, **_kwargs: events.append("open") or True,
            )
        )
        stack.enter_context(mock.patch.object(operator.signal, "getsignal", return_value=None))
        stack.enter_context(mock.patch.object(operator.signal, "signal"))
        stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        return stack, bootstrap, start, events

    def test_demo_preserves_current_install_and_starts_exact_loopback_server(self) -> None:
        stack, bootstrap, start, events = self._command_context()
        arguments = argparse.Namespace(port=8000, open_browser=False)
        with stack:
            self.assertEqual(operator.command_demo(arguments), 0)
        bootstrap.assert_not_called()
        self.assertEqual(start.call_args.kwargs["port"], 8000)
        self.assertEqual(
            start.call_args.kwargs["environment"]["CARE4_LOOPBACK_PORT"],
            "8000",
        )
        self.assertNotIn("open", events)
        self.assertEqual(events, ["health"])

    def test_default_interview_provisions_candidate_before_start(self) -> None:
        stack, _bootstrap, start, _events = self._command_context()
        with (
            stack,
            mock.patch.object(operator, "DEFAULT_INTERVIEW_DATA_ROOT", operator.DATA_ROOT),
            mock.patch.object(operator, "_invoke_management", return_value=1) as provision,
            self.assertRaisesRegex(operator.OperatorError, "fictional interview login"),
        ):
            operator.command_demo(argparse.Namespace(port=8000, open_browser=False))
        provision.assert_called_once_with("provision_interview_login", timeout=60)
        start.assert_not_called()

    def test_demo_bootstraps_only_when_needed_and_repairs_once(self) -> None:
        stack, bootstrap, _start, _events = self._command_context(bootstrap_needed=True)
        with stack:
            self.assertEqual(
                operator.command_demo(argparse.Namespace(port=8000, open_browser=False)),
                0,
            )
        bootstrap.assert_called_once()

        stack, bootstrap, _start, _events = self._command_context(
            ready_results=(
                process(1, stdout=b"FAIL data: Synthetic fixtures missing\n"),
                process(),
            ),
        )
        repair = stack.enter_context(
            mock.patch.object(operator, "_invoke_management", return_value=0)
        )
        with stack:
            self.assertEqual(
                operator.command_demo(argparse.Namespace(port=8000, open_browser=False)),
                0,
            )
        bootstrap.assert_not_called()
        repair.assert_called_once_with("seed_demo", timeout=300)

    def test_release_evidence_failure_does_not_mutate_demo_fixtures(self) -> None:
        stack, _bootstrap, _start, _events = self._command_context(
            ready_results=(
                process(
                    1,
                    stdout=(
                        b"FAIL release_evidence: Aggregate verification did not pass\n"
                        b"FAIL demo_ready: Resolve the prerequisite\n"
                    ),
                ),
            ),
        )
        repair = stack.enter_context(mock.patch.object(operator, "_invoke_management"))
        with stack, self.assertRaisesRegex(operator.OperatorError, "readiness did not pass"):
            operator.command_demo(argparse.Namespace(port=8000, open_browser=False))
        repair.assert_not_called()

    def test_browser_open_happens_only_after_health_and_never_prints_secrets(self) -> None:
        stack, _bootstrap, _start, events = self._command_context()
        output = io.StringIO()
        stack.enter_context(contextlib.redirect_stdout(output))
        with stack:
            self.assertEqual(
                operator.command_demo(argparse.Namespace(port=8000, open_browser=True)),
                0,
            )
        self.assertEqual(events, ["health", "open", "post_open"])
        rendered = output.getvalue()
        self.assertNotIn(self.valid_values()["DJANGO_SECRET_KEY"], rendered)
        self.assertNotIn(self.valid_values()["CARE4_MASTER_KEY_V1"], rendered)
        self.assertIn("127.0.0.1:8000/presenter/", rendered)

    def test_occupied_default_port_uses_next_available_port(self) -> None:
        with mock.patch.object(
            operator,
            "_loopback_port_status",
            side_effect=lambda port: operator.DemoPortStatus(
                "AVAILABLE" if port == 8001 else "OCCUPIED",
                None,
            ),
        ):
            self.assertEqual(operator._choose_demo_port(8000), 8001)

    def test_customer_port_selection_never_adopts_interview_port(self) -> None:
        with self.assertRaisesRegex(operator.OperatorError, "reserved"):
            operator._choose_customer_demo_port(8000)
        with mock.patch.object(
            operator,
            "_loopback_port_status",
            side_effect=lambda port: operator.DemoPortStatus(
                "AVAILABLE" if port == 8011 else "OCCUPIED",
                None,
            ),
        ):
            self.assertEqual(operator._choose_customer_demo_port(8010), 8011)

    def test_loopback_port_probe_calls_listen_and_permission_denial_is_not_occupied(self) -> None:
        probe = mock.MagicMock()
        probe.__enter__.return_value = probe
        probe.listen.side_effect = PermissionError(errno.EPERM, "synthetic denied")
        with mock.patch.object(operator.socket, "socket", return_value=probe):
            status = operator._loopback_port_status(8000)
        probe.bind.assert_called_once_with(("127.0.0.1", 8000))
        probe.listen.assert_called_once_with(1)
        self.assertEqual(status.code, "PERMISSION_DENIED")
        with (
            mock.patch.object(operator, "_loopback_port_status", return_value=status),
            self.assertRaisesRegex(operator.OperatorError, "loopback-only listening socket"),
        ):
            operator._choose_demo_port(8000)

    def test_health_static_mime_and_presenter_route_are_required(self) -> None:
        with mock.patch.object(
            operator,
            "_loopback_probe",
            return_value=operator.LoopbackProbeResult(
                200,
                "application/json",
                b'{"status":"ok","mode":"DEMO"}',
                "",
            ),
        ):
            self.assertTrue(operator._health_is_ready(8000))
        with mock.patch.object(
            operator,
            "_loopback_probe",
            side_effect=[
                operator.LoopbackProbeResult(200, "text/css; charset=utf-8", b"body{}", ""),
                operator.LoopbackProbeResult(
                    302,
                    "text/html",
                    b"",
                    "/sign-in/?next=/presenter/",
                ),
                operator.LoopbackProbeResult(200, "text/html", b"sign in", ""),
            ],
        ):
            self.assertTrue(operator._demo_routes_are_ready(8000))

    def test_readiness_reports_the_exact_failing_endpoint(self) -> None:
        health = types.SimpleNamespace(
            status=200,
            content_type="application/json",
            body=b'{"status":"ok","mode":"DEMO"}',
            location="",
            error_code=None,
        )
        missing_css = types.SimpleNamespace(
            status=404,
            content_type="text/html",
            body=b"not found",
            location="",
            error_code=None,
        )
        with mock.patch.object(
            operator,
            "_loopback_probe",
            side_effect=[health, missing_css],
        ):
            state = operator._demo_server_readiness(8000)
        self.assertFalse(state.ready)
        self.assertEqual(state.failure_code, "CARE4-DEMO-STATIC-STATUS")
        self.assertIn("404", state.detail)

    def test_health_and_presenter_failures_remain_distinct(self) -> None:
        with mock.patch.object(
            operator,
            "_loopback_probe",
            return_value=operator.LoopbackProbeResult(
                200,
                "application/json",
                b"not-json",
                "",
            ),
        ):
            health = operator._demo_server_readiness(8000)
        self.assertEqual(health.failure_code, "CARE4-DEMO-HEALTH-JSON")

        healthy = operator.LoopbackProbeResult(
            200,
            "application/json",
            b'{"status":"ok","mode":"DEMO"}',
            "",
        )
        css = operator.LoopbackProbeResult(200, "text/css", b"body{}", "")
        wrong_presenter = operator.LoopbackProbeResult(403, "text/html", b"denied", "")
        with mock.patch.object(
            operator,
            "_loopback_probe",
            side_effect=[healthy, css, wrong_presenter],
        ):
            presenter = operator._demo_server_readiness(8000)
        self.assertEqual(presenter.failure_code, "CARE4-DEMO-PRESENTER-ROUTE")

    def test_parent_loopback_permission_denial_is_explicit(self) -> None:
        with mock.patch.object(
            operator,
            "_loopback_probe",
            return_value=operator.LoopbackProbeResult(
                0,
                "",
                b"",
                "",
                "PERMISSION_DENIED",
            ),
        ):
            state = operator._demo_server_readiness(8000)
        self.assertEqual(state.failure_code, "CARE4-DEMO-LOOPBACK-PERMISSION")

    def test_private_diagnostics_classify_startup_failure_without_raw_output(self) -> None:
        self.create_tree()
        diagnostic = operator.DemoLaunchDiagnostics.create()
        diagnostic.consume_output(
            io.BytesIO(
                b"secret-value-that-must-not-survive\nError: [Errno 1] Operation not permitted\n"
            )
        )
        raw = diagnostic.path.read_bytes()
        self.assertNotIn(b"secret-value-that-must-not-survive", raw)
        self.assertIn(b"SERVER_BIND_PERMISSION_DENIED", raw)
        self.assertLessEqual(len(raw), operator.MAX_DEMO_DIAGNOSTIC_BYTES)
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(diagnostic.path.stat().st_mode), 0o600)

    def test_early_child_exit_uses_sanitized_startup_classification(self) -> None:
        child = mock.Mock()
        child.poll.return_value = 1
        diagnostic = mock.Mock()
        diagnostic.latest_failure.return_value = (
            "CARE4-DEMO-LOOPBACK-PERMISSION",
            "The operating system denied a loopback-only listening socket.",
        )
        state = operator._wait_for_demo_server(
            child,
            port=8000,
            diagnostics=diagnostic,
            timeout_seconds=1,
        )
        self.assertFalse(state.ready)
        self.assertEqual(state.failure_code, "CARE4-DEMO-LOOPBACK-PERMISSION")

    def test_server_argv_handles_spaces_and_forces_loopback(self) -> None:
        runtime = self.root / "Care4 Runtime With Spaces" / "python"
        manage = self.root / "Care4 Repository With Spaces" / "manage.py"
        child = mock.Mock()
        with (
            mock.patch.object(operator, "MANAGE_PATH", manage),
            mock.patch.object(operator.subprocess, "Popen", return_value=child) as popen,
        ):
            self.assertIs(
                operator._start_demo_server(runtime, port=8123, environment={}),
                child,
            )
        command = popen.call_args.args[0]
        self.assertEqual(command[0], str(runtime))
        self.assertEqual(command[1], str(manage))
        self.assertIn("127.0.0.1:8123", command)
        self.assertNotIn("0.0.0.0:8123", command)

    def test_shutdown_escalates_from_terminate_to_kill(self) -> None:
        child = mock.Mock()
        child.poll.return_value = None
        child.wait.side_effect = [subprocess.TimeoutExpired(["server"], 5), 0]
        self.assertTrue(operator._terminate_demo_server(child))
        child.terminate.assert_called_once()
        child.kill.assert_called_once()

    def test_shutdown_failure_is_explicit_and_never_claims_stopped(self) -> None:
        child = mock.Mock()
        child.poll.return_value = None
        child.wait.side_effect = subprocess.TimeoutExpired(["server"], 5)
        self.assertFalse(operator._terminate_demo_server(child))

        stack, _bootstrap, start, _events = self._command_context()
        start.return_value.wait.side_effect = KeyboardInterrupt
        stop = stack.enter_context(
            mock.patch.object(operator, "_terminate_demo_server", return_value=False)
        )
        visible = io.StringIO()
        stack.enter_context(contextlib.redirect_stdout(visible))
        with stack, self.assertRaisesRegex(operator.OperatorError, "did not stop"):
            operator.command_demo(argparse.Namespace(port=8000, open_browser=False))
        self.assertNotIn("PASS local Care4 demo server stopped", visible.getvalue())
        self.assertGreaterEqual(stop.call_count, 1)

    def test_signal_style_interrupt_stops_before_success_message(self) -> None:
        stack, _bootstrap, start, _events = self._command_context()
        start.return_value.poll.side_effect = [None, 0]
        start.return_value.wait.side_effect = [KeyboardInterrupt, 0]
        visible = io.StringIO()
        stack.enter_context(contextlib.redirect_stdout(visible))
        with stack:
            self.assertEqual(
                operator.command_demo(argparse.Namespace(port=8000, open_browser=False)),
                0,
            )
        self.assertIn("PASS local Care4 demo server stopped", visible.getvalue())

    def test_health_failure_restores_signal_handlers_and_stops_child(self) -> None:
        stack, _bootstrap, start, _events = self._command_context()
        stack.enter_context(
            mock.patch.object(operator, "_wait_for_demo_server", return_value=False)
        )
        stop = stack.enter_context(mock.patch.object(operator, "_terminate_demo_server"))
        install_handler = stack.enter_context(mock.patch.object(operator.signal, "signal"))
        with stack, self.assertRaisesRegex(operator.OperatorError, "loopback server"):
            operator.command_demo(argparse.Namespace(port=8000, open_browser=False))
        stop.assert_called_once_with(start.return_value)
        self.assertEqual(install_handler.call_count, 4)

    def test_browser_open_failure_is_nonfatal_and_uses_fixed_mac_utility(self) -> None:
        with (
            mock.patch.object(operator.platform, "system", return_value="Darwin"),
            mock.patch.object(Path, "is_file", return_value=True),
            mock.patch.object(operator, "_execute", return_value=process(1)) as execute,
            contextlib.redirect_stdout(io.StringIO()) as output,
        ):
            self.assertFalse(operator._open_presenter_hub(8123, {}))
        self.assertEqual(execute.call_args.args[0][0], "/usr/bin/open")
        self.assertEqual(execute.call_args.args[0][1], "http://127.0.0.1:8123/presenter/")
        self.assertIn("FAIL browser_open", output.getvalue())

    def test_requested_browser_open_failure_never_claims_launch_success(self) -> None:
        stack, _bootstrap, _start, _events = self._command_context()
        stack.enter_context(mock.patch.object(operator, "_open_presenter_hub", return_value=False))
        with stack:
            self.assertEqual(
                operator.command_demo(argparse.Namespace(port=8000, open_browser=True)),
                1,
            )


class MacLauncherContractTests(OperatorCliTestCase):
    def test_command_launcher_is_executable_quoted_and_has_no_shell_evaluation(self) -> None:
        launcher = operator.REPOSITORY_ROOT / "Start Care4 Demo.command"
        content = launcher.read_text(encoding="utf-8")
        self.assertTrue(stat.S_IMODE(launcher.stat().st_mode) & 0o111)
        self.assertIn('SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)', content)
        self.assertIn('CARE4_DATA_ROOT="$SCRIPT_DIR/.care4/interview-demo"', content)
        self.assertIn('[ -x "$SCRIPT_DIR/.venv/bin/python" ]', content)
        self.assertIn("command -v python3", content)
        self.assertIn("Python 3.11–3.14", content)
        self.assertIn('"$SCRIPT_DIR/scripts/care4.py" demo --open-browser', content)
        self.assertNotIn("eval", content)

    def test_emergency_interview_launcher_is_scoped_and_repository_local(self) -> None:
        launcher = operator.REPOSITORY_ROOT / "Start Care4 Interview Demo NOW.command"
        content = launcher.read_text(encoding="utf-8")
        self.assertTrue(stat.S_IMODE(launcher.stat().st_mode) & 0o111)
        self.assertIn('CARE4_PYTHON="$SCRIPT_DIR/.venv/bin/python"', content)
        self.assertIn('CARE4_DATA_ROOT="$SCRIPT_DIR/.care4/interview-demo"', content)
        self.assertIn("interview-demo-now --open-browser", content)
        self.assertIn("no release claim", content)
        self.assertNotIn("eval", content)

    def test_customer_launcher_is_isolated_quoted_and_executable(self) -> None:
        launcher = operator.REPOSITORY_ROOT / "Start Care4 Customer Demo.command"
        content = launcher.read_text(encoding="utf-8")
        self.assertTrue(stat.S_IMODE(launcher.stat().st_mode) & 0o111)
        self.assertIn('SCRIPT_DIR=${0:A:h}', content)
        self.assertIn('CARE4_DATA_ROOT="$SCRIPT_DIR/.care4/customer-demo"', content)
        self.assertIn('"$SCRIPT_DIR/.venv/bin/python"', content)
        self.assertIn("customer-demo --port 8010 --open-browser", content)
        self.assertNotIn("eval", content)
        self.assertNotIn("interview-demo-now", content)
