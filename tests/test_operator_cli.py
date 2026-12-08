"""Focused offline tests for the standard-library-first Care4 operator CLI."""

from __future__ import annotations

import argparse
import base64
import contextlib
import importlib.util
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

REPOSITORY_ROOT = Path(__file__).absolute().parent.parent
MODULE_PATH = REPOSITORY_ROOT / "scripts" / "care4.py"
SPEC = importlib.util.spec_from_file_location("care4_operator_cli", MODULE_PATH)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError("Operator CLI test module cannot be loaded")
operator = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = operator
SPEC.loader.exec_module(operator)


def process(
    returncode: int = 0,
    stdout: bytes = b"",
    stderr: bytes = b"",
    *,
    timed_out: bool = False,
) -> object:
    return operator.ProcessResult(returncode, stdout, stderr, 0.01, timed_out)


class OperatorCliTestCase(unittest.TestCase):
    temporary: tempfile.TemporaryDirectory[str]
    root: Path
    patches: list[mock._patch]
    environment_patcher: mock._patch_dict[str, str]

    def setUp(self) -> None:
        shared_tmp = REPOSITORY_ROOT / ".care4" / "tmp"
        shared_tmp.mkdir(parents=True, exist_ok=True)
        self.temporary = tempfile.TemporaryDirectory(dir=shared_tmp)
        self.root = Path(self.temporary.name)
        data_root = self.root / ".care4"
        venv_root = self.root / ".venv"
        self.environment_patcher = mock.patch.dict(
            os.environ, {"CARE4_DATA_ROOT": str(data_root)}, clear=False
        )
        self.environment_patcher.start()
        replacements = {
            "DATA_ROOT": data_root,
            "LEGACY_DATA_ROOT": data_root,
            "DEFAULT_INTERVIEW_DATA_ROOT": data_root / "interview-demo",
            "SECRETS_PATH": data_root / "secrets.env",
            "MASTER_REWRAP_PENDING_PATH": data_root / "secrets.env.rewrap-pending",
            "CREDENTIALS_PATH": data_root / "bootstrap-credentials.txt",
            "VAULT_ROOT": data_root / "vault",
            "EXPORT_ROOT": data_root / "exports",
            "REPORT_ROOT": data_root / "reports",
            "TMP_ROOT": data_root / "tmp",
            "VERIFICATION_REPORT_PATH": data_root / "reports" / "verification-latest.json",
            "DEMO_RUNTIME_MARKER_PATH": data_root / "synthetic-interview-demo.json",
            "VENV_ROOT": venv_root,
        }
        self.patches = [
            mock.patch.object(operator, key, value) for key, value in replacements.items()
        ]
        for patcher in self.patches:
            patcher.start()

    def tearDown(self) -> None:
        for patcher in reversed(self.patches):
            patcher.stop()
        self.environment_patcher.stop()
        self.temporary.cleanup()

    def create_tree(self) -> None:
        operator._ensure_runtime_tree()

    def valid_values(self) -> dict[str, str]:
        return {
            "DJANGO_SECRET_KEY": "D" * 64,
            "CARE4_MASTER_KEY_V1": base64.urlsafe_b64encode(b"K" * 32).decode("ascii"),
            "CARE4_OPERATIONAL_MODE": "DEMO",
            "CARE4_DEBUG": "false",
            "CARE4_ROUTINE_RECORDING_ENABLED": "false",
            "CARE4_ALLOW_UNSAFE_BIND": "false",
        }

    def write_secrets(self, values: dict[str, str] | None = None) -> Path:
        self.create_tree()
        selected = values or self.valid_values()
        operator._write_exclusive_private(
            operator.SECRETS_PATH, operator._serialize_secrets(selected)
        )
        return operator.SECRETS_PATH


class ParserAndValidationTests(OperatorCliTestCase):
    def test_parser_exposes_every_required_command(self) -> None:
        parser = operator.build_parser()
        commands = {
            action.dest: action
            for action in parser._actions
            if isinstance(action, argparse._SubParsersAction)
        }
        choices = set(next(iter(commands.values())).choices)
        self.assertEqual(
            choices,
            {
                "bootstrap",
                "doctor",
                "voice-lab",
                "demo-ready",
                "interview-demo-ready",
                "customer-demo-ready",
                "demo-freeze-check",
                "demo",
                "interview-demo-now",
                "customer-demo",
                "run",
                "verify",
                "seed-demo",
                "reset-demo",
                "enforce-retention",
                "verify-audit",
                "verify-package",
                "rotate-tenant-key",
                "rewrap-tenant-keys",
                "export-assessment",
                "delete-demo-data",
            },
        )
        parsed = parser.parse_args(
            [
                "rotate-tenant-key",
                "--organization-id",
                "00000000-0000-4000-8000-000000000001",
                "--reason-code",
                "SCHEDULED_1",
            ]
        )
        self.assertEqual(parsed.organization_id, "00000000-0000-4000-8000-000000000001")
        self.assertTrue(parser.parse_args(["demo-freeze-check", "--write"]).write)
        self.assertTrue(parser.parse_args(["demo-freeze-check", "--check"]).check)

    def test_voice_lab_launch_has_no_organization_secrets_or_demo_setup(self) -> None:
        with (
            mock.patch.object(operator.shutil, "which", return_value="/local/node"),
            mock.patch.object(operator, "_execute_interactive", return_value=0) as launch,
            mock.patch.object(operator, "_configure_data_root_from_environment") as configure,
            mock.patch.dict(os.environ, {"DJANGO_SECRET_KEY": "synthetic-for-test"}),
        ):
            self.assertEqual(operator.main(["voice-lab"]), 0)
        configure.assert_not_called()
        self.assertEqual(
            launch.call_args.args[0],
            ["/local/node", str(REPOSITORY_ROOT / "scripts/voice_lab_server.mjs")],
        )
        self.assertNotIn("DJANGO_SECRET_KEY", launch.call_args.kwargs["env"])
        self.assertNotIn("CARE4_MASTER_KEY_V1", launch.call_args.kwargs["env"])

    def test_uuid_reason_and_port_validation(self) -> None:
        self.assertEqual(
            operator._uuid_argument("00000000000040008000000000000001"),
            "00000000-0000-4000-8000-000000000001",
        )
        self.assertEqual(operator._reason_argument("REVIEWED_1"), "REVIEWED_1")
        self.assertEqual(operator._port_argument("8000"), 8000)
        for invalid in ("not-a-uuid", ""):
            with self.subTest(invalid=invalid), self.assertRaises(argparse.ArgumentTypeError):
                operator._uuid_argument(invalid)
        for invalid in ("unsafe-code", "x" * 65, ""):
            with self.subTest(invalid=invalid), self.assertRaises(argparse.ArgumentTypeError):
                operator._reason_argument(invalid)
        for invalid in ("0", "65536", "word"):
            with self.subTest(invalid=invalid), self.assertRaises(argparse.ArgumentTypeError):
                operator._port_argument(invalid)

    def test_loopback_detection_has_no_dns_fallback(self) -> None:
        for value in ("127.0.0.1", "::1", "[::1]", "localhost"):
            self.assertTrue(operator._loopback_host(value))
        for value in (
            "0.0.0.0",  # noqa: S104 - explicitly verifying unsafe-bind refusal
            "192.0.2.1",
            "example.invalid",
            "bad host",
        ):
            self.assertFalse(operator._loopback_host(value))

    def test_env_parser_accepts_bounded_plain_assignments(self) -> None:
        self.create_tree()
        path = operator.DATA_ROOT / "sample.env"
        values = self.valid_values()
        path.write_text(
            "# comment\n\n" + operator._serialize_secrets(values).decode("utf-8"),
            encoding="utf-8",
        )
        self.assertEqual(operator.parse_env_file(path), values)

    def test_env_parser_rejects_duplicate_unknown_malformed_and_non_utf8(self) -> None:
        self.create_tree()
        cases = {
            "duplicate.env": b"CARE4_OPERATIONAL_MODE=DEMO\nCARE4_OPERATIONAL_MODE=SHADOW\n",
            "unknown.env": b"UNSAFE_COMMAND=value\n",
            "malformed.env": b"NO_EQUALS\n",
            "bad-key.env": b"lower=value\n",
            "empty.env": b"DJANGO_SECRET_KEY=\n",
            "utf8.env": b"\xff",
        }
        for filename, content in cases.items():
            with self.subTest(filename=filename):
                path = operator.DATA_ROOT / filename
                path.write_bytes(content)
                with self.assertRaises(operator.OperatorError):
                    operator.parse_env_file(path)

    def test_env_parser_rejects_symlink_and_oversize(self) -> None:
        self.create_tree()
        target = operator.DATA_ROOT / "target.env"
        target.write_text("CARE4_OPERATIONAL_MODE=DEMO", encoding="utf-8")
        link = operator.DATA_ROOT / "link.env"
        try:
            link.symlink_to(target.name)
        except OSError:
            self.skipTest("symlink creation unavailable")
        with self.assertRaises(operator.OperatorError):
            operator.parse_env_file(link)
        oversized = operator.DATA_ROOT / "large.env"
        oversized.write_bytes(b"A" * (operator.MAX_CONFIG_BYTES + 1))
        with self.assertRaises(operator.OperatorError):
            operator.parse_env_file(oversized)

    def test_master_key_and_secret_structure_validation(self) -> None:
        encoded = base64.urlsafe_b64encode(b"Z" * 32).decode("ascii")
        self.assertEqual(operator._decode_master_material(encoded), b"Z" * 32)
        for value in ("not-base64!", base64.urlsafe_b64encode(b"short").decode("ascii")):
            with self.subTest(value=value), self.assertRaises(operator.OperatorError):
                operator._decode_master_material(value)
        operator._validate_secrets(self.valid_values())
        mutations = (
            {"DJANGO_SECRET_KEY": "short"},
            {"CARE4_OPERATIONAL_MODE": "AUTO_REJECT"},
            {"CARE4_DEBUG": "perhaps"},
        )
        for mutation in mutations:
            values = {**self.valid_values(), **mutation}
            with self.subTest(mutation=mutation), self.assertRaises(operator.OperatorError):
                operator._validate_secrets(values)
        values = self.valid_values()
        del values["CARE4_MASTER_KEY_V1"]
        with self.assertRaises(operator.OperatorError):
            operator._validate_secrets(values)

    def test_passphrase_validation(self) -> None:
        self.assertEqual(operator._validate_passphrase("long-enough-pass"), "long-enough-pass")
        for value in ("short", "valid-length-but\nunsafe"):
            with self.subTest(value=value), self.assertRaises(operator.OperatorError):
                operator._validate_passphrase(value)


class FilesystemAndBootstrapHelperTests(OperatorCliTestCase):
    def test_private_tree_and_exclusive_file_permissions(self) -> None:
        self.create_tree()
        for path in (
            operator.DATA_ROOT,
            operator.VAULT_ROOT,
            operator.EXPORT_ROOT,
            operator.REPORT_ROOT,
            operator.TMP_ROOT,
        ):
            self.assertTrue(path.is_dir())
            if os.name != "nt":
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o700)
        destination = operator.DATA_ROOT / "private.txt"
        operator._write_exclusive_private(destination, b"synthetic")
        self.assertEqual(operator._safe_read(destination, maximum_bytes=100), b"synthetic")
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(destination.stat().st_mode), 0o600)
        with self.assertRaises(operator.OperatorError):
            operator._write_exclusive_private(destination, b"replacement")

    def test_path_safety_rejects_outside_symlink_missing_and_wrong_type(self) -> None:
        self.create_tree()
        with self.assertRaises(operator.OperatorError):
            operator._assert_repo_path(Path("/private/care4-outside"), allow_missing=True)
        missing = operator.DATA_ROOT / "missing"
        with self.assertRaises(operator.OperatorError):
            operator._assert_repo_path(missing)
        ordinary = operator.DATA_ROOT / "ordinary"
        ordinary.write_text("value", encoding="utf-8")
        with self.assertRaises(operator.OperatorError):
            operator._private_directory(ordinary)
        link = operator.DATA_ROOT / "linked"
        try:
            link.symlink_to(ordinary.name)
        except OSError:
            return
        with self.assertRaises(operator.OperatorError):
            operator._assert_repo_path(link)

    def test_private_temp_is_bounded_to_runtime_tmp(self) -> None:
        self.create_tree()
        path = operator._write_private_temp(b"temporary", prefix="fixture-")
        try:
            self.assertEqual(path.parent, operator.TMP_ROOT)
            self.assertEqual(path.read_bytes(), b"temporary")
        finally:
            path.unlink()

    def test_runtime_tree_restricts_existing_database_and_rejects_symlink(self) -> None:
        self.create_tree()
        database = operator.DATA_ROOT / "db.sqlite3"
        database.write_bytes(b"synthetic SQLite fixture")
        if os.name != "nt":
            database.chmod(0o644)
        operator._ensure_runtime_tree()
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(database.stat().st_mode), 0o600)
        database.unlink()
        target = operator.DATA_ROOT / "synthetic-target"
        target.write_bytes(b"synthetic target")
        try:
            database.symlink_to(target.name)
        except OSError:
            return
        with self.assertRaises(operator.OperatorError):
            operator._ensure_runtime_tree()

    def test_runtime_state_detects_database_credentials_vault_and_exports(self) -> None:
        self.create_tree()
        self.assertFalse(operator._runtime_state_needs_existing_key())
        database = operator.DATA_ROOT / "db.sqlite3"
        database.write_bytes(b"x")
        self.assertTrue(operator._runtime_state_needs_existing_key())
        database.unlink()
        operator.CREDENTIALS_PATH.write_text("synthetic", encoding="utf-8")
        self.assertFalse(operator._runtime_state_needs_existing_key())
        operator.CREDENTIALS_PATH.unlink()
        for directory in (operator.VAULT_ROOT, operator.EXPORT_ROOT):
            marker = directory / "opaque"
            marker.write_bytes(b"x")
            self.assertTrue(operator._runtime_state_needs_existing_key())
            marker.unlink()

    def test_secret_creation_is_idempotent_and_refuses_key_loss(self) -> None:
        self.create_tree()
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            created = operator._load_or_create_secrets()
        operator._validate_secrets(created)
        self.assertNotIn(created["CARE4_MASTER_KEY_V1"], output.getvalue())
        first_bytes = operator.SECRETS_PATH.read_bytes()
        with contextlib.redirect_stdout(io.StringIO()):
            repeated = operator._load_or_create_secrets()
        self.assertEqual(created, repeated)
        self.assertEqual(operator.SECRETS_PATH.read_bytes(), first_bytes)
        operator.SECRETS_PATH.unlink()
        (operator.DATA_ROOT / "db.sqlite3").write_bytes(b"existing")
        with self.assertRaises(operator.OperatorError) as raised:
            operator._load_or_create_secrets()
        self.assertEqual(raised.exception.code, "CARE4-MASTER-KEY-RECOVERY")

    def test_lock_parser_accepts_exact_pins_and_rejects_bad_input(self) -> None:
        lock = self.root / "requirements.lock.txt"
        lock.write_text(
            f"# source {operator.APPROVED_INDEX}\nDjango==5.2.16\njsonschema==4.26.0\n",
            encoding="utf-8",
        )
        with mock.patch.object(operator, "LOCK_PATH", lock):
            self.assertEqual(len(operator._read_lock()), 2)
        for content in (
            f"# {operator.APPROVED_INDEX}\nDjango>=5\n",
            f"# {operator.APPROVED_INDEX}\nDjango==5\nDjango==5\n",
            "Django==5.2.16\n",
            f"# {operator.APPROVED_INDEX}\n",
        ):
            lock.write_text(content, encoding="utf-8")
            with (
                self.subTest(content=content),
                mock.patch.object(operator, "LOCK_PATH", lock),
                self.assertRaises(operator.OperatorError),
            ):
                operator._read_lock()

    def test_python_selection_and_existing_venv_validation(self) -> None:
        with mock.patch.object(operator, "_python_version", side_effect=[(3, 10, 1), (3, 12, 9)]):
            with mock.patch.object(operator.shutil, "which", return_value="/usr/bin/python3.12"):
                selected = operator._locate_bootstrap_python()
        self.assertEqual(selected, ["/usr/bin/python3.12"])
        with mock.patch.object(operator, "_python_version", return_value=(3, 10, 1)):
            with mock.patch.object(operator.shutil, "which", return_value=None):
                with self.assertRaises(operator.OperatorError):
                    operator._locate_bootstrap_python()

        runtime = operator.VENV_ROOT / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        runtime.parent.mkdir(parents=True)
        runtime.write_bytes(b"")
        (operator.VENV_ROOT / "pyvenv.cfg").write_text("home=synthetic", encoding="utf-8")
        with mock.patch.object(operator, "_python_version", return_value=(3, 13, 2)):
            self.assertEqual(operator._ensure_venv([sys.executable]), runtime)

    def test_python_minor_execution_probe_is_exact_and_local(self) -> None:
        with (
            mock.patch.object(operator.sys, "version_info", (3, 13, 0)),
            mock.patch.object(
                operator.shutil,
                "which",
                side_effect=lambda name: "/synthetic/python3.14" if name == "python3.14" else None,
            ),
            mock.patch.object(operator, "_python_version", return_value=(3, 14, 1)),
        ):
            self.assertTrue(operator._python_minor_execution_available(3, 14))
        with (
            mock.patch.object(operator.sys, "version_info", (3, 13, 0)),
            mock.patch.object(operator.shutil, "which", return_value=None),
            mock.patch.object(operator, "_python_version") as version_probe,
        ):
            self.assertFalse(operator._python_minor_execution_available(3, 14))
            version_probe.assert_not_called()

    def test_partial_and_new_venv_paths(self) -> None:
        operator.VENV_ROOT.mkdir()
        with self.assertRaises(operator.OperatorError):
            operator._ensure_venv([sys.executable])
        operator.VENV_ROOT.rmdir()

        def create_environment(*_args: object, **_kwargs: object) -> object:
            runtime = operator.VENV_ROOT / (
                "Scripts/python.exe" if os.name == "nt" else "bin/python"
            )
            runtime.parent.mkdir(parents=True)
            runtime.write_bytes(b"")
            (operator.VENV_ROOT / "pyvenv.cfg").write_text("home=x", encoding="utf-8")
            return process()

        with (
            mock.patch.object(operator, "_execute", side_effect=create_environment),
            mock.patch.object(operator, "_python_version", return_value=(3, 11, 9)),
        ):
            self.assertEqual(operator._ensure_venv([sys.executable]), operator._venv_python())

    def test_process_environments_are_local_and_offline_after_install(self) -> None:
        self.create_tree()
        with mock.patch.dict(
            os.environ,
            {"PYTHONHOME": "unsafe", "PIP_EXTRA_INDEX_URL": "https://outside.invalid"},
            clear=False,
        ):
            offline = operator._base_process_environment(offline=True)
            install = operator._base_process_environment(offline=False)
        self.assertNotIn("PYTHONHOME", offline)
        self.assertEqual(offline["PIP_NO_INDEX"], "1")
        self.assertEqual(offline["TMPDIR"], str(operator.TMP_ROOT))
        self.assertEqual(install["PIP_INDEX_URL"], operator.APPROVED_INDEX)
        self.assertNotIn("PIP_EXTRA_INDEX_URL", install)
        runtime = operator._runtime_environment(self.valid_values())
        self.assertEqual(runtime["CARE4_DATA_ROOT"], str(operator.DATA_ROOT))
        self.assertEqual(runtime["DJANGO_SETTINGS_MODULE"], "care4.settings.development")


class ProcessAndCommandTests(OperatorCliTestCase):
    def test_execute_success_and_timeout(self) -> None:
        completed = subprocess.CompletedProcess(["local"], 0, b"out", b"err")
        with mock.patch.object(operator.subprocess, "run", return_value=completed):
            result = operator._execute(["local"], timeout=1)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, b"out", b"err"))
        timeout = subprocess.TimeoutExpired(["local"], 1, output=b"partial", stderr=b"late")
        with mock.patch.object(operator.subprocess, "run", side_effect=timeout):
            result = operator._execute(["local"], timeout=1)
        self.assertTrue(result.timed_out)
        self.assertEqual(result.returncode, 124)

    def test_verification_maps_declared_worker_timeout_exit_truthfully(self) -> None:
        with mock.patch.object(operator, "_execute", return_value=process(124)):
            result = operator._verification_command(
                ["local-sharded-tests"],
                environment={},
                timed_out_exit_codes=frozenset({124}),
            )
        self.assertEqual(result.record["status"], "TIMED_OUT")
        self.assertIsNone(result.record["exit_code"])

    @unittest.skipIf(os.name == "nt", "POSIX signal-aware descendant assertion")
    def test_graceful_verifier_timeout_allows_coordinator_to_stop_worker_group(self) -> None:
        program = "\n".join(
            (
                "import os,signal,subprocess,sys,time",
                "child=subprocess.Popen([sys.executable,'-c','import time;time.sleep(30)'], "
                "start_new_session=True)",
                "print(child.pid,flush=True)",
                "def stop(signum,frame):",
                "    os.killpg(child.pid,signal.SIGTERM)",
                "    child.wait(timeout=5)",
                "    raise SystemExit(143)",
                "signal.signal(signal.SIGTERM,stop)",
                "while True: time.sleep(0.1)",
            )
        )

        result = operator._execute_with_graceful_timeout(
            [sys.executable, "-c", program],
            env={"PYTHONDONTWRITEBYTECODE": "1"},
            timeout=0.25,
        )

        self.assertTrue(result.timed_out)
        self.assertEqual(result.returncode, 124)
        worker_pid = int(result.stdout.decode("ascii").splitlines()[0])
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            try:
                os.killpg(worker_pid, 0)
            except ProcessLookupError:
                break
            time.sleep(0.02)
        else:
            self.fail("gracefully timed-out coordinator left its worker process group alive")

    def test_operator_disables_bytecode_before_repository_imports(self) -> None:
        self.assertTrue(operator.sys.dont_write_bytecode)
        source = MODULE_PATH.read_text(encoding="utf-8")
        self.assertLess(
            source.index("sys.dont_write_bytecode = True"),
            source.index("from care4.config import"),
        )

    def test_dependency_probe_and_install_paths(self) -> None:
        locked = {"django": ("Django", "5.2.16")}
        with mock.patch.object(operator, "_execute", return_value=process()):
            self.assertTrue(operator._dependencies_ready(Path("python"), locked))
        with mock.patch.object(operator, "_execute", return_value=process(1)):
            self.assertFalse(operator._dependencies_ready(Path("python"), locked))
        with mock.patch.object(operator, "_dependencies_ready", return_value=True):
            operator._install_locked_dependencies(Path("python"), locked)
        with (
            mock.patch.object(operator, "_dependencies_ready", side_effect=[False, True]),
            mock.patch.object(operator, "_execute", return_value=process()),
        ):
            operator._install_locked_dependencies(Path("python"), locked)
        with (
            mock.patch.object(operator, "_dependencies_ready", return_value=False),
            mock.patch.object(operator, "_execute", return_value=process(1)),
            self.assertRaises(operator.OperatorError),
        ):
            operator._install_locked_dependencies(Path("python"), locked)

    def test_safe_output_redacts_and_bounds(self) -> None:
        rendered = operator._safe_output(
            b"password=unsafe-value\nmaster_key:unsafe-value\n" + b"x" * 10_000,
            limit=100,
        )
        self.assertNotIn("unsafe-value", rendered)
        self.assertIn("redacted", rendered)
        self.assertIn("truncated", rendered)
        traceback = operator._safe_output(
            b"Traceback (most recent call last):\nfixture\nValueError: hidden record"
        )
        self.assertNotIn("hidden record", traceback)
        self.assertIn("ValueError", traceback)
        summary, digest = operator._output_summary(b"synthetic output")
        self.assertNotIn("synthetic output", summary)
        self.assertEqual(len(digest), 64)
        empty, _ = operator._output_summary(b"")
        self.assertEqual(empty, "No output captured.")

    def test_management_invocation_uses_array_and_safe_environment(self) -> None:
        self.create_tree()
        captured: list[object] = []

        def execute(command: object, **kwargs: object) -> object:
            captured.extend([command, kwargs])
            return process(stdout=b"PASS safe")

        with (
            mock.patch.object(operator, "_load_secrets", return_value=self.valid_values()),
            mock.patch.object(operator, "_require_runtime_python", return_value=Path("python")),
            mock.patch.object(operator, "_execute", side_effect=execute),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            result = operator._invoke_management(
                "verify_package",
                ["--package-id", "00000000-0000-4000-8000-000000000001"],
            )
        self.assertEqual(result, 0)
        self.assertIn("verify_package", captured[0])
        self.assertIsInstance(captured[0], list)

    def test_management_wrappers_map_to_expected_commands(self) -> None:
        namespace = argparse.Namespace(
            package_id="00000000-0000-4000-8000-000000000001",
            organization_id="00000000-0000-4000-8000-000000000002",
            reason_code="ROTATION_1",
        )
        with mock.patch.object(operator, "_invoke_management", return_value=0) as invoke:
            self.assertEqual(operator.command_seed_demo(namespace), 0)
            self.assertEqual(operator.command_reset_demo(namespace), 0)
            self.assertEqual(operator.command_enforce_retention(namespace), 0)
            self.assertEqual(operator.command_verify_audit(namespace), 0)
            self.assertEqual(operator.command_verify_package(namespace), 0)
            self.assertEqual(operator.command_rotate_tenant_key(namespace), 0)
            self.assertEqual(operator.command_delete_demo_data(namespace), 0)
        commands = [call.args[0] for call in invoke.call_args_list]
        self.assertEqual(
            commands,
            [
                "seed_demo",
                "reset_demo",
                "reset_bootstrap_credentials",
                "seed_demo",
                "enforce_retention",
                "verify_audit",
                "verify_package",
                "rotate_tenant_key",
                "delete_demo_data",
            ],
        )

    def test_doctor_reexec_and_configuration_failure(self) -> None:
        with (
            mock.patch.object(operator, "_load_secrets", return_value=self.valid_values()),
            mock.patch.object(operator, "_in_runtime_venv", return_value=False),
            mock.patch.object(operator, "_require_runtime_python", return_value=Path("python")),
            mock.patch.object(operator, "_execute", return_value=process(stdout=b"PASS doctor")),
            contextlib.redirect_stdout(io.StringIO()) as output,
        ):
            self.assertEqual(operator.command_doctor(argparse.Namespace()), 0)
        self.assertIn("PASS doctor", output.getvalue())
        with (
            mock.patch.object(
                operator,
                "_load_secrets",
                side_effect=operator.OperatorError("CODE", "malformed"),
            ),
            contextlib.redirect_stdout(io.StringIO()) as output,
            contextlib.redirect_stderr(io.StringIO()) as errors,
        ):
            self.assertEqual(operator.command_doctor(argparse.Namespace()), 1)
        self.assertIn("UNAVAILABLE", output.getvalue())
        self.assertIn("local_synthetic_speech_runtime_support", output.getvalue())
        self.assertIn("candidate_audio_capture", output.getvalue())
        self.assertIn("candidate_voice_analysis", output.getvalue())
        self.assertIn("FAIL configuration", errors.getvalue())

    def test_run_refuses_non_loopback_without_both_gates(self) -> None:
        arguments = argparse.Namespace(
            host="0.0.0.0",  # noqa: S104 - explicitly verifying the two refusal gates
            port=8000,
            allow_unsafe_host=False,
        )
        with mock.patch.object(operator, "_load_secrets", return_value=self.valid_values()):
            with self.assertRaises(operator.OperatorError):
                operator.command_run(arguments)
        enabled = {**self.valid_values(), "CARE4_ALLOW_UNSAFE_BIND": "true"}
        arguments.allow_unsafe_host = True
        with (
            mock.patch.object(operator, "_load_secrets", return_value=enabled),
            mock.patch.object(operator, "_require_runtime_python", return_value=Path("python")),
            mock.patch.object(operator, "_execute_interactive", return_value=0) as execute,
            contextlib.redirect_stdout(io.StringIO()) as output,
        ):
            self.assertEqual(operator.command_run(arguments), 0)
        self.assertIn("WARNING", output.getvalue())
        self.assertIn("runserver", execute.call_args.args[0])

    def test_run_uses_exact_default_loopback(self) -> None:
        arguments = argparse.Namespace(host="127.0.0.1", port=8000, allow_unsafe_host=False)
        with (
            mock.patch.object(operator, "_load_secrets", return_value=self.valid_values()),
            mock.patch.object(operator, "_require_runtime_python", return_value=Path("python")),
            mock.patch.object(operator, "_execute_interactive", return_value=0) as execute,
            contextlib.redirect_stdout(io.StringIO()) as output,
        ):
            self.assertEqual(operator.command_run(arguments), 0)
        self.assertIn("127.0.0.1:8000", execute.call_args.args[0])
        self.assertIn("operational mode: DEMO", output.getvalue())
        self.assertEqual(execute.call_args.kwargs["env"]["CARE4_LOOPBACK_PORT"], "8000")

    def test_voice_trial_requires_explicit_local_run(self) -> None:
        values = {**self.valid_values(), "CARE4_ALLOW_UNSAFE_BIND": "true"}
        for host, flag, expected in (
            ("127.0.0.1", "1", "1"),
            ("::1", "1", "1"),
            ("127.0.0.1", "", "0"),
            ("127.0.0.1", "yes", "0"),
            ("192.0.2.1", "1", "0"),
        ):
            args = argparse.Namespace(host=host, port=8000, allow_unsafe_host=True)
            with (
                self.subTest(host=host, flag=flag),
                mock.patch.dict(os.environ, {"CARE4_VOICE_MODEL_TRIAL": flag}),
                mock.patch.object(operator, "_load_secrets", return_value=values),
                mock.patch.object(operator, "_require_runtime_python", return_value=Path("python")),
                mock.patch.object(operator, "_execute_interactive", return_value=0) as execute,
                contextlib.redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(operator.command_run(args), 0)
                self.assertEqual(
                    execute.call_args.kwargs["env"]["CARE4_VOICE_MODEL_TRIAL"], expected
                )
                self.assertNotIn(
                    "CARE4_VOICE_MODEL_TRIAL", operator._base_process_environment(offline=True)
                )


class SensitiveOperationsAndVerificationTests(OperatorCliTestCase):
    def test_secret_input_from_environment_and_failure(self) -> None:
        with mock.patch.dict(os.environ, {"SYNTHETIC_INPUT": "value"}, clear=False):
            self.assertEqual(
                operator._secret_input("hidden", "SYNTHETIC_INPUT"),
                "value",
            )
        for env_name in ("lower", "MISSING_INPUT"):
            with self.subTest(env_name=env_name), self.assertRaises(operator.OperatorError):
                operator._secret_input("hidden", env_name)

    def test_export_plaintext_warning_and_encrypted_secret_delivery(self) -> None:
        arguments = argparse.Namespace(
            assessment_id="00000000-0000-4000-8000-000000000001",
            export_format="plaintext",
            passphrase_environment=None,
        )
        with (
            mock.patch.object(operator, "_invoke_management", return_value=0) as invoke,
            contextlib.redirect_stdout(io.StringIO()) as output,
        ):
            self.assertEqual(operator.command_export_assessment(arguments), 0)
        self.assertIn("WARNING", output.getvalue())
        self.assertIsNone(invoke.call_args.kwargs["extra_environment"])

        arguments.export_format = "encrypted"
        arguments.passphrase_environment = "SYNTHETIC_PASSPHRASE"
        with (
            mock.patch.dict(
                os.environ,
                {"SYNTHETIC_PASSPHRASE": "synthetic-long-passphrase"},
                clear=False,
            ),
            mock.patch.object(operator, "_invoke_management", return_value=0) as invoke,
        ):
            self.assertEqual(operator.command_export_assessment(arguments), 0)
        delivered = invoke.call_args.kwargs["extra_environment"]
        self.assertEqual(delivered["CARE4_EXPORT_PASSPHRASE"], "synthetic-long-passphrase")

    def test_export_interactive_confirmation_must_match(self) -> None:
        arguments = argparse.Namespace(
            assessment_id="00000000-0000-4000-8000-000000000001",
            export_format="encrypted",
            passphrase_environment=None,
        )
        with (
            mock.patch.object(operator, "_secret_input", side_effect=["first-long-value", "other"]),
            self.assertRaises(operator.OperatorError),
        ):
            operator.command_export_assessment(arguments)

    def test_rewrap_updates_secrets_only_after_management_success(self) -> None:
        values = self.valid_values()
        self.write_secrets(values)
        new_encoded = base64.urlsafe_b64encode(b"N" * 32).decode("ascii")
        arguments = argparse.Namespace(
            old_key_environment="OLD_INPUT",
            new_key_environment="NEW_INPUT",
        )
        with (
            mock.patch.dict(
                os.environ,
                {
                    "OLD_INPUT": values["CARE4_MASTER_KEY_V1"],
                    "NEW_INPUT": new_encoded,
                },
                clear=False,
            ),
            mock.patch.object(operator, "_invoke_management", return_value=0),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(operator.command_rewrap_tenant_keys(arguments), 0)
        self.assertEqual(
            operator.parse_env_file(operator.SECRETS_PATH)["CARE4_MASTER_KEY_V1"],
            new_encoded,
        )
        self.assertFalse(operator.MASTER_REWRAP_PENDING_PATH.exists())

    def test_rewrap_rejects_wrong_same_and_failed_rotation(self) -> None:
        values = self.valid_values()
        self.write_secrets(values)
        other = base64.urlsafe_b64encode(b"O" * 32).decode("ascii")
        arguments = argparse.Namespace(
            old_key_environment="OLD_INPUT",
            new_key_environment="NEW_INPUT",
        )
        cases = (
            (other, values["CARE4_MASTER_KEY_V1"], None),
            (
                values["CARE4_MASTER_KEY_V1"],
                values["CARE4_MASTER_KEY_V1"],
                None,
            ),
            (values["CARE4_MASTER_KEY_V1"], other, 1),
        )
        original = operator.SECRETS_PATH.read_bytes()
        for old_value, new_value, result in cases:
            with (
                self.subTest(result=result),
                mock.patch.dict(
                    os.environ,
                    {"OLD_INPUT": old_value, "NEW_INPUT": new_value},
                    clear=False,
                ),
                mock.patch.object(operator, "_invoke_management", return_value=result or 0),
                self.assertRaises(operator.OperatorError),
            ):
                if result is None and old_value == values["CARE4_MASTER_KEY_V1"]:
                    # Same-key validation raises before invocation.
                    operator.command_rewrap_tenant_keys(arguments)
                elif result is None:
                    operator.command_rewrap_tenant_keys(arguments)
                else:
                    operator.command_rewrap_tenant_keys(arguments)
            self.assertEqual(operator.SECRETS_PATH.read_bytes(), original)

    def test_rewrap_promotion_failure_preserves_recoverable_state(self) -> None:
        values = self.valid_values()
        self.write_secrets(values)
        new_encoded = base64.urlsafe_b64encode(b"N" * 32).decode("ascii")
        arguments = argparse.Namespace(
            old_key_environment="OLD_INPUT",
            new_key_environment="NEW_INPUT",
        )
        real_replace = os.replace
        with (
            mock.patch.dict(
                os.environ,
                {
                    "OLD_INPUT": values["CARE4_MASTER_KEY_V1"],
                    "NEW_INPUT": new_encoded,
                },
                clear=False,
            ),
            mock.patch.object(operator, "_invoke_management", return_value=0),
            mock.patch.object(operator.os, "replace", side_effect=OSError("synthetic failure")),
            self.assertRaises(operator.OperatorError),
        ):
            operator.command_rewrap_tenant_keys(arguments)
        self.assertTrue(operator.MASTER_REWRAP_PENDING_PATH.is_file())
        self.assertEqual(
            operator.parse_env_file(operator.SECRETS_PATH)["CARE4_MASTER_KEY_V1"],
            values["CARE4_MASTER_KEY_V1"],
        )

        with (
            mock.patch.dict(
                os.environ,
                {
                    "OLD_INPUT": values["CARE4_MASTER_KEY_V1"],
                    "NEW_INPUT": new_encoded,
                },
                clear=False,
            ),
            mock.patch.object(operator, "_invoke_management", return_value=0),
            mock.patch.object(operator.os, "replace", side_effect=real_replace),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(operator.command_rewrap_tenant_keys(arguments), 0)
        self.assertFalse(operator.MASTER_REWRAP_PENDING_PATH.exists())
        self.assertEqual(
            operator.parse_env_file(operator.SECRETS_PATH)["CARE4_MASTER_KEY_V1"],
            new_encoded,
        )

    def test_verification_command_records_hash_not_text(self) -> None:
        with mock.patch.object(
            operator,
            "_execute",
            return_value=process(stdout=b"candidate fixture content", stderr=b""),
        ):
            result = operator._verification_command(
                ["python", "-m", "compileall"],
                environment={},
            )
        self.assertEqual(result.record["status"], "PASS")
        self.assertNotIn("candidate fixture", str(result.record))
        with mock.patch.object(operator, "_execute", return_value=process(124, timed_out=True)):
            result = operator._verification_command(["local"], environment={})
        self.assertEqual(result.record["status"], "TIMED_OUT")
        self.assertIsNone(result.record["exit_code"])
        with mock.patch.object(operator, "_execute", return_value=process(2)):
            result = operator._verification_command(
                ["local"],
                environment={},
                unavailable_exit_codes=frozenset({2}),
            )
        self.assertEqual(result.record["status"], "UNAVAILABLE")
        with mock.patch.object(operator, "_execute", return_value=process(-9)):
            result = operator._verification_command(["local"], environment={})
        self.assertEqual(result.record["status"], "FAIL")
        self.assertEqual(result.record["exit_code"], 137)

    def test_verification_records_validated_shard_and_coverage_metrics(self) -> None:
        digest = "a" * 64
        shards = []
        for index in range(1, 5):
            shards.append(
                {
                    "errors": 0,
                    "failing_test_ids": [],
                    "failing_test_ids_truncated": False,
                    "failures": 0,
                    "index": index,
                    "planned_tests": 10,
                    "retry_modules": [],
                    "retry_modules_truncated": False,
                    "skipped": 1 if index == 1 else 0,
                    "status": "SKIPPED" if index == 1 else "PASS",
                    "tests_run": 10,
                    "unexpected_successes": 0,
                }
            )
        metrics = {
            "discovered_modules": 8,
            "discovered_tests": 40,
            "inventory_sha256": digest,
            "receipt_count": 4,
            "schema_version": "1.0",
            "shards": shards,
            "skipped": 1,
            "tests_run": 40,
        }
        stdout = (
            f"{operator.SAFE_SHARD_METRICS_PREFIX}"
            f"{json.dumps(metrics, sort_keys=True, separators=(',', ':'))}\n"
        ).encode("ascii")
        with mock.patch.object(operator, "_execute", return_value=process(stdout=stdout)):
            result = operator._verification_command(
                ["local"], environment={}, safe_stdout_kind="django_shards"
            )
        self.assertEqual(result.record["status"], "PASS")
        self.assertIn("40 test(s)", result.record["stdout_summary"])
        self.assertIn("skip events: 1", result.record["stdout_summary"])
        self.assertNotIn("candidate fixture", str(result.record))

        coverage = b"Name Stmts Miss Branch BrPart Cover Missing\nTOTAL 100 10 20 2 89.50%\n"
        with mock.patch.object(operator, "_execute", return_value=process(stdout=coverage)):
            result = operator._verification_command(
                ["local"], environment={}, safe_stdout_kind="coverage_total"
            )
        self.assertEqual(result.record["status"], "PASS")
        self.assertEqual(
            result.record["stdout_summary"],
            "Coverage total: 89.50% (statements=100, missing=10, branches=20, partial=2).",
        )

    def test_verification_fails_closed_on_malformed_safe_metrics(self) -> None:
        unsafe = b'CARE4_SAFE_DJANGO_SHARDS_V1 {"secret":"must-not-surface"}\n'
        with mock.patch.object(operator, "_execute", return_value=process(stdout=unsafe)):
            result = operator._verification_command(
                ["local"], environment={}, safe_stdout_kind="django_shards"
            )

        self.assertEqual(result.record["status"], "FAIL")
        self.assertNotIn("must-not-surface", str(result.record))
        self.assertIn("absent or malformed", result.record["stdout_summary"])

    def test_dependency_version_metadata_success_and_failure(self) -> None:
        locked = {"django": ("Django", "5.2.16")}
        payload = json.dumps([{"name": "Django", "version": "5.2.16"}]).encode()
        with mock.patch.object(operator, "_execute", return_value=process(stdout=payload)):
            versions, limitations = operator._dependency_versions(Path("python"), locked)
        self.assertEqual(versions[0]["version"], "5.2.16")
        self.assertFalse(limitations)
        for result in (process(1), process(stdout=b"not-json")):
            with mock.patch.object(operator, "_execute", return_value=result):
                versions, limitations = operator._dependency_versions(Path("python"), locked)
            self.assertFalse(versions)
            self.assertTrue(limitations)

    def test_git_metadata_and_display_are_bounded(self) -> None:
        outcomes = [
            process(stdout=b"true\n"),
            process(stdout=b"a" * 40 + b"\n"),
            process(stdout=b"?? scripts/care4.py\n"),
        ]
        with mock.patch.object(operator, "_execute", side_effect=outcomes):
            metadata = operator._git_metadata()
        self.assertTrue(metadata["dirty"])
        self.assertEqual(metadata["availability"], "PASS")
        self.assertEqual(metadata["changed_path_count"], 1)
        rendered = operator._display_command([str(operator.SCRIPT_PATH), "doctor"], ("MODE=DEMO",))
        self.assertIn("scripts/care4.py", rendered)
        self.assertIn("MODE=DEMO", rendered)

    def test_git_metadata_is_explicitly_unavailable_for_archive_checkout(self) -> None:
        with mock.patch.object(operator, "_execute", return_value=process(128)):
            metadata = operator._git_metadata()
        self.assertEqual(metadata["availability"], "UNAVAILABLE")
        self.assertEqual(metadata["commit"], "UNAVAILABLE")
        self.assertIsNone(metadata["dirty"])
        self.assertIsNone(metadata["changed_path_count"])

    def test_atomic_report_write(self) -> None:
        self.create_tree()
        operator._atomic_write_report({"schema_version": "1.0", "safe": True})
        loaded = json.loads(operator.VERIFICATION_REPORT_PATH.read_text(encoding="utf-8"))
        self.assertTrue(loaded["safe"])
        if os.name != "nt":
            self.assertEqual(
                stat.S_IMODE(operator.VERIFICATION_REPORT_PATH.stat().st_mode),
                0o600,
            )

    def test_verify_reexecs_into_runtime_venv(self) -> None:
        with (
            mock.patch.object(operator, "_ensure_runtime_tree"),
            mock.patch.object(operator, "_load_secrets", return_value=self.valid_values()),
            mock.patch.object(operator, "_require_runtime_python", return_value=Path("python")),
            mock.patch.object(operator, "_in_runtime_venv", return_value=False),
            mock.patch.object(
                operator, "_execute", return_value=process(stdout=b"PASS verify")
            ) as execute,
            contextlib.redirect_stdout(io.StringIO()) as output,
        ):
            self.assertEqual(operator.command_verify(argparse.Namespace()), 0)
        self.assertIn("PASS verify", output.getvalue())
        self.assertEqual(
            execute.call_args.kwargs["timeout"], operator.VERIFY_REEXEC_TIMEOUT_SECONDS
        )
        self.assertGreater(
            operator.VERIFY_REEXEC_TIMEOUT_SECONDS, operator.SHARDED_SUITE_TIMEOUT_SECONDS
        )

    def test_verify_internal_orchestration_records_every_command(self) -> None:
        self.create_tree()
        verification = operator.VerificationResult(
            {
                "command": "synthetic",
                "status": "PASS",
                "exit_code": 0,
                "duration_seconds": 0.1,
                "stdout_summary": "No output captured.",
                "stderr_summary": "No output captured.",
            },
            "a" * 64,
            "b" * 64,
        )
        with (
            mock.patch.object(operator, "_in_runtime_venv", return_value=True),
            mock.patch.object(operator, "_load_secrets", return_value=self.valid_values()),
            mock.patch.object(operator, "_require_runtime_python", return_value=Path("python")),
            mock.patch.object(
                operator,
                "_read_lock",
                return_value={"django": ("Django", "5.2.16")},
            ),
            mock.patch.object(
                operator,
                "_verification_command",
                return_value=verification,
            ) as verify_command,
            mock.patch.object(
                operator,
                "_dependency_versions",
                return_value=([{"name": "Django", "version": "5.2.16"}], []),
            ),
            mock.patch.object(
                operator,
                "_git_metadata",
                return_value={
                    "availability": "PASS",
                    "reason": "Synthetic Git evidence.",
                    "commit": "UNBORN",
                    "dirty": True,
                    "changed_path_count": 1,
                },
            ),
            mock.patch.object(operator, "_validate_verification_report"),
            mock.patch.object(operator, "_atomic_write_report") as write_report,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(operator.command_verify(argparse.Namespace()), 0)
        report = write_report.call_args.args[0]
        self.assertEqual(report["overall_result"], "PASS")
        self.assertEqual(len(report["commands"]), 31)
        self.assertEqual(
            report["required_checker_commands"],
            [
                "scripts/check_project_metadata.py",
                "scripts/check_browser_js.py",
                "scripts/check_source_hygiene.py",
                "scripts/check_source_archive.py",
            ],
        )
        privacy_smoke_call = next(
            call
            for call in verify_command.call_args_list
            if isinstance(call.kwargs["display"], str)
            and "scripts/privacy_smoke.py" in call.kwargs["display"]
        )
        privacy_data_root = Path(privacy_smoke_call.kwargs["environment"]["CARE4_DATA_ROOT"])
        self.assertEqual(privacy_data_root.name, "fresh-data")
        self.assertNotEqual(privacy_data_root, operator.DATA_ROOT)
        self.assertIn("scripts/privacy_smoke.py", privacy_smoke_call.args[0])
        self.assertIn(
            "CARE4_DATA_ROOT=<isolated-private-temp>",
            privacy_smoke_call.kwargs["display"],
        )
        invoked_commands = [call.args[0] for call in verify_command.call_args_list]
        sharded_test_calls = [
            call
            for call in verify_command.call_args_list
            if "scripts/run_django_test_shards.py" in call.args[0]
        ]
        self.assertEqual(len(sharded_test_calls), 1)
        self.assertEqual(
            sharded_test_calls[0].kwargs["timed_out_exit_codes"],
            frozenset({operator.SHARDED_SUITE_TIMED_OUT_EXIT}),
        )
        self.assertTrue(sharded_test_calls[0].kwargs["graceful_timeout"])
        self.assertEqual(sharded_test_calls[0].kwargs["safe_stdout_kind"], "django_shards")
        self.assertIn("--shards=4", sharded_test_calls[0].args[0])
        self.assertIn("--settings=care4.settings.test", sharded_test_calls[0].args[0])
        shard_environment = sharded_test_calls[0].kwargs["environment"]
        self.assertNotIn("CARE4_MASTER_KEY_V1", shard_environment)
        self.assertNotIn("DJANGO_SECRET_KEY", shard_environment)
        self.assertEqual(shard_environment["CARE4_OPERATIONAL_MODE"], "DEMO")
        self.assertFalse(
            any(
                command[:4] == ["python", "-m", "coverage", "run"] and "manage.py" in command
                for command in invoked_commands
            )
        )
        coverage_report_call = next(
            call
            for call in verify_command.call_args_list
            if call.args[0][:4] == ["python", "-m", "coverage", "report"]
        )
        self.assertIn("--precision=2", coverage_report_call.args[0])
        self.assertEqual(coverage_report_call.kwargs["safe_stdout_kind"], "coverage_total")
        self.assertFalse(coverage_report_call.kwargs["graceful_timeout"])
        source_hygiene_index = next(
            index
            for index, command in enumerate(invoked_commands)
            if "scripts/check_source_hygiene.py" in command
        )
        source_archive_index = next(
            index
            for index, command in enumerate(invoked_commands)
            if "scripts/check_source_archive.py" in command
        )
        self.assertLess(source_hygiene_index, source_archive_index)
        self.assertEqual(invoked_commands[source_archive_index][-1], "check")
        privacy_smoke_index = next(
            index
            for index, command in enumerate(invoked_commands)
            if "scripts/privacy_smoke.py" in command
        )
        for prerequisite in ("scripts/demo_smoke.py", "verify_audit", "verify_package"):
            prerequisite_index = next(
                index for index, command in enumerate(invoked_commands) if prerequisite in command
            )
            self.assertLess(prerequisite_index, privacy_smoke_index)
        retention_index = next(
            index
            for index, command in enumerate(invoked_commands)
            if "enforce_retention" in command
        )
        self.assertLess(privacy_smoke_index, retention_index)
        production_call = next(
            call
            for call in verify_command.call_args_list
            if isinstance(call.kwargs["display"], str)
            and "--settings=care4.settings.production" in call.kwargs["display"]
        )
        self.assertIn("--deploy", production_call.args[0])
        self.assertEqual(
            production_call.kwargs["environment"]["CARE4_ALLOWED_HOST"],
            "care4.local",
        )
        self.assertEqual(
            production_call.kwargs["environment"]["CARE4_DEBUG"],
            "false",
        )
        self.assertFalse(report["sensitive_content_included"])


class DemoFreezeCheckpointTests(OperatorCliTestCase):
    def test_checkpoint_allowlist_matches_source_hygiene_contract(self) -> None:
        from scripts import check_source_hygiene

        self.assertEqual(
            operator.DEMO_FREEZE_SOURCE_DIRECTORIES,
            check_source_hygiene.SOURCE_DIRECTORIES,
        )
        self.assertEqual(
            operator.DEMO_FREEZE_SOURCE_ROOT_FILES,
            check_source_hygiene.SOURCE_ROOT_FILES,
        )
        self.assertEqual(
            operator.DEMO_FREEZE_SOURCE_SUFFIXES,
            check_source_hygiene.TEXT_SUFFIXES,
        )
        self.assertEqual(
            operator.DEMO_FREEZE_SOURCE_TEXT_NAMES,
            check_source_hygiene.TEXT_NAMES,
        )
        self.assertEqual(
            operator.DEMO_FREEZE_EXCLUDED_DIRECTORY_NAMES,
            check_source_hygiene.EXCLUDED_CACHE_NAMES,
        )

    def fingerprints(self, *, source_sha256: str = "a" * 64) -> dict[str, object]:
        return {
            "source": {
                "allowlist_version": operator.DEMO_FREEZE_SOURCE_ALLOWLIST_VERSION,
                "directories": sorted(operator.DEMO_FREEZE_SOURCE_DIRECTORIES),
                "root_files": sorted(operator.DEMO_FREEZE_SOURCE_ROOT_FILES),
                "file_count": 20,
                "uncompressed_bytes": 2_000,
                "sha256": source_sha256,
            },
            "migration_state": {
                "file_count": 5,
                "uncompressed_bytes": 500,
                "sha256": "b" * 64,
            },
            "schema_state": {
                "file_count": 4,
                "uncompressed_bytes": 400,
                "sha256": "c" * 64,
            },
            "synthetic_seed": {
                "version": operator.DEMO_FREEZE_SYNTHETIC_SEED_VERSION,
                "source_path": "apps/core/demo.py",
                "source_sha256": "d" * 64,
            },
        }

    def checks(self, *, failing: str | None = None) -> list[dict[str, object]]:
        records: list[dict[str, object]] = []
        for name in operator.DEMO_FREEZE_REQUIRED_CHECKS:
            failed = name == failing
            records.append(
                {
                    "name": name,
                    "command": f"python synthetic-{name}",
                    "status": "FAIL" if failed else "PASS",
                    "exit_code": 1 if failed else 0,
                    "timed_out": False,
                    "duration_seconds": 0.01,
                    "stdout_bytes": 0,
                    "stdout_sha256": "e" * 64,
                    "stderr_bytes": 0,
                    "stderr_sha256": "f" * 64,
                }
            )
        return records

    def checkpoint(
        self,
        *,
        fingerprints: dict[str, object] | None = None,
        checks: list[dict[str, object]] | None = None,
    ) -> dict[str, object]:
        with (
            mock.patch.object(
                operator,
                "_release_evidence_status",
                return_value=("PASS", "Current aggregate verification passed.", False),
            ),
            mock.patch.object(
                operator,
                "_git_metadata",
                return_value={
                    "availability": "PASS",
                    "reason": "Synthetic Git evidence.",
                    "commit": "1" * 40,
                    "dirty": True,
                    "changed_path_count": 1,
                },
            ),
            mock.patch.object(operator.shutil, "which", return_value=None),
        ):
            return operator._demo_freeze_checkpoint(
                values=self.valid_values(),
                runtime_python=Path("python"),
                fingerprints=fingerprints or self.fingerprints(),
                checks=checks or self.checks(),
            )

    def test_source_fingerprint_is_deterministic_bounded_and_rejects_links(self) -> None:
        source_root = self.root / "source"
        (source_root / "apps" / "core" / "migrations").mkdir(parents=True)
        (source_root / "schemas" / "v1").mkdir(parents=True)
        (source_root / "apps" / "__pycache__").mkdir()
        (source_root / "manage.py").write_text("print('local')\n", encoding="utf-8")
        seed = source_root / "apps" / "core" / "demo.py"
        seed.write_text("SEED = 'synthetic'\n", encoding="utf-8")
        (source_root / "apps" / "core" / "migrations" / "0001_initial.py").write_text(
            "MIGRATION = 1\n", encoding="utf-8"
        )
        (source_root / "schemas" / "v1" / "sample.schema.json").write_text("{}\n", encoding="utf-8")
        (source_root / "apps" / "__pycache__" / "ignored.pyc").write_bytes(b"cache")
        patches = (
            mock.patch.object(operator, "REPOSITORY_ROOT", source_root),
            mock.patch.object(
                operator, "DEMO_FREEZE_SOURCE_DIRECTORIES", frozenset({"apps", "schemas"})
            ),
            mock.patch.object(operator, "DEMO_FREEZE_SOURCE_ROOT_FILES", frozenset({"manage.py"})),
        )
        with contextlib.ExitStack() as stack:
            for patcher in patches:
                stack.enter_context(patcher)
            first = operator._demo_freeze_fingerprints()
            second = operator._demo_freeze_fingerprints()
            self.assertEqual(first, second)
            self.assertEqual(first["source"]["file_count"], 4)
            seed.write_text("SEED = 'changed synthetic'\n", encoding="utf-8")
            changed = operator._demo_freeze_fingerprints()
            self.assertNotEqual(first["source"]["sha256"], changed["source"]["sha256"])
            self.assertNotEqual(
                first["synthetic_seed"]["source_sha256"],
                changed["synthetic_seed"]["source_sha256"],
            )
            link = source_root / "apps" / "linked.py"
            try:
                link.symlink_to(seed)
            except OSError:
                return
            with self.assertRaises(operator.OperatorError):
                operator._demo_freeze_source_members()

    def test_release_evidence_blocks_until_current_aggregate_pass(self) -> None:
        self.create_tree()
        status, _detail, blocks = operator._release_evidence_status(
            Path("python"), self.valid_values()
        )
        self.assertEqual(status, "UNAVAILABLE")
        self.assertTrue(blocks)

        operator.VERIFICATION_REPORT_PATH.write_text("not-json\n", encoding="utf-8")
        status, _detail, blocks = operator._release_evidence_status(
            Path("python"), self.valid_values()
        )
        self.assertEqual(status, "UNAVAILABLE")
        self.assertTrue(blocks)

        operator.VERIFICATION_REPORT_PATH.write_text(
            '{"overall_result":"FAIL"}\n', encoding="utf-8"
        )
        with mock.patch.object(operator, "_validate_verification_report"):
            status, _detail, blocks = operator._release_evidence_status(
                Path("python"), self.valid_values()
            )
        self.assertEqual(status, "FAIL")
        self.assertTrue(blocks)

        operator.VERIFICATION_REPORT_PATH.write_text(
            '{"overall_result":"PASS"}\n', encoding="utf-8"
        )
        with (
            mock.patch.object(operator, "_validate_verification_report"),
            mock.patch.object(operator, "_execute", return_value=process(1)),
        ):
            status, _detail, blocks = operator._release_evidence_status(
                Path("python"), self.valid_values()
            )
        self.assertEqual(status, "FAIL")
        self.assertTrue(blocks)
        with (
            mock.patch.object(operator, "_validate_verification_report"),
            mock.patch.object(operator, "_execute", return_value=process()),
        ):
            status, _detail, blocks = operator._release_evidence_status(
                Path("python"), self.valid_values()
            )
        self.assertEqual(status, "PASS")
        self.assertFalse(blocks)

    def test_checkpoint_write_is_private_non_sensitive_and_check_mode_is_read_only(self) -> None:
        self.create_tree()
        fingerprints = self.fingerprints()
        checks = self.checks()
        common = (
            mock.patch.object(operator, "_select_interview_data_root"),
            mock.patch.object(operator, "_load_secrets", return_value=self.valid_values()),
            mock.patch.object(operator, "_require_runtime_python", return_value=Path("python")),
            mock.patch.object(operator, "_in_runtime_venv", return_value=True),
            mock.patch.object(operator, "_demo_freeze_fingerprints", return_value=fingerprints),
            mock.patch.object(operator, "_run_demo_freeze_checks", return_value=checks),
            mock.patch.object(
                operator,
                "_release_evidence_status",
                return_value=("PASS", "Current aggregate verification passed.", False),
            ),
            mock.patch.object(
                operator,
                "_git_metadata",
                return_value={
                    "availability": "PASS",
                    "reason": "Synthetic Git evidence.",
                    "commit": "1" * 40,
                    "dirty": True,
                    "changed_path_count": 1,
                },
            ),
            mock.patch.object(operator.shutil, "which", return_value=None),
        )
        with contextlib.ExitStack() as stack:
            for patcher in common:
                stack.enter_context(patcher)
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(
                    operator.command_demo_freeze_check(argparse.Namespace(write=True, check=False)),
                    0,
                )
            checkpoint_path = operator._demo_freeze_checkpoint_path()
            raw = checkpoint_path.read_bytes()
            self.assertNotIn(self.valid_values()["DJANGO_SECRET_KEY"].encode(), raw)
            self.assertNotIn(self.valid_values()["CARE4_MASTER_KEY_V1"].encode(), raw)
            loaded = json.loads(raw)
            self.assertFalse(loaded["sensitive_content_included"])
            self.assertEqual(loaded["aggregate_verification"]["status"], "PASS")
            if os.name != "nt":
                self.assertEqual(stat.S_IMODE(checkpoint_path.stat().st_mode), 0o600)
            before = {
                path.relative_to(operator.DATA_ROOT): (path.stat().st_mtime_ns, path.stat().st_size)
                for path in operator.DATA_ROOT.rglob("*")
                if path.is_file()
            }
            with (
                mock.patch.object(
                    operator,
                    "_atomic_write_demo_freeze_checkpoint",
                    side_effect=AssertionError("read-only check attempted a write"),
                ),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(
                    operator.command_demo_freeze_check(argparse.Namespace(write=False, check=True)),
                    0,
                )
            after = {
                path.relative_to(operator.DATA_ROOT): (path.stat().st_mtime_ns, path.stat().st_size)
                for path in operator.DATA_ROOT.rglob("*")
                if path.is_file()
            }
            self.assertEqual(before, after)

    def test_checkpoint_check_detects_source_change_and_failed_readiness_never_writes(self) -> None:
        self.create_tree()
        recorded = self.checkpoint()
        operator._atomic_write_demo_freeze_checkpoint(recorded)
        changed = self.fingerprints(source_sha256="0" * 64)
        common = (
            mock.patch.object(operator, "_select_interview_data_root"),
            mock.patch.object(operator, "_load_secrets", return_value=self.valid_values()),
            mock.patch.object(operator, "_require_runtime_python", return_value=Path("python")),
            mock.patch.object(operator, "_in_runtime_venv", return_value=True),
            mock.patch.object(operator, "_demo_freeze_fingerprints", return_value=changed),
            mock.patch.object(operator, "_run_demo_freeze_checks", return_value=self.checks()),
            mock.patch.object(
                operator,
                "_release_evidence_status",
                return_value=("PASS", "Current aggregate verification passed.", False),
            ),
            mock.patch.object(
                operator,
                "_git_metadata",
                return_value={
                    "availability": "PASS",
                    "reason": "Synthetic Git evidence.",
                    "commit": "1" * 40,
                    "dirty": True,
                    "changed_path_count": 1,
                },
            ),
            mock.patch.object(operator.shutil, "which", return_value=None),
        )
        with contextlib.ExitStack() as stack:
            for patcher in common:
                stack.enter_context(patcher)
            with (
                contextlib.redirect_stdout(io.StringIO()),
                contextlib.redirect_stderr(io.StringIO()) as errors,
            ):
                self.assertEqual(
                    operator.command_demo_freeze_check(argparse.Namespace(write=False, check=True)),
                    1,
                )
            self.assertIn("source", errors.getvalue())

        failed_checks = self.checks(failing="demo_readiness")
        with (
            mock.patch.object(operator, "_select_interview_data_root"),
            mock.patch.object(operator, "_load_secrets", return_value=self.valid_values()),
            mock.patch.object(operator, "_require_runtime_python", return_value=Path("python")),
            mock.patch.object(operator, "_in_runtime_venv", return_value=True),
            mock.patch.object(
                operator, "_demo_freeze_fingerprints", return_value=self.fingerprints()
            ),
            mock.patch.object(operator, "_run_demo_freeze_checks", return_value=failed_checks),
            mock.patch.object(
                operator,
                "_release_evidence_status",
                return_value=("PASS", "Current aggregate verification passed.", False),
            ),
            mock.patch.object(
                operator,
                "_git_metadata",
                return_value={
                    "availability": "PASS",
                    "reason": "Synthetic Git evidence.",
                    "commit": "1" * 40,
                    "dirty": True,
                    "changed_path_count": 1,
                },
            ),
            mock.patch.object(operator.shutil, "which", return_value=None),
            mock.patch.object(operator, "_atomic_write_demo_freeze_checkpoint") as writer,
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(
                operator.command_demo_freeze_check(argparse.Namespace(write=True, check=False)),
                1,
            )
        writer.assert_not_called()

    def test_checkpoint_never_writes_without_aggregate_pass(self) -> None:
        self.create_tree()
        with (
            mock.patch.object(operator, "_select_interview_data_root"),
            mock.patch.object(operator, "_load_secrets", return_value=self.valid_values()),
            mock.patch.object(operator, "_require_runtime_python", return_value=Path("python")),
            mock.patch.object(operator, "_in_runtime_venv", return_value=True),
            mock.patch.object(
                operator,
                "_demo_freeze_fingerprints",
                return_value=self.fingerprints(),
            ),
            mock.patch.object(operator, "_run_demo_freeze_checks", return_value=self.checks()),
            mock.patch.object(
                operator,
                "_release_evidence_status",
                return_value=("FAIL", "Aggregate verification failed.", True),
            ),
            mock.patch.object(
                operator,
                "_git_metadata",
                return_value={
                    "availability": "PASS",
                    "reason": "Synthetic Git evidence.",
                    "commit": "1" * 40,
                    "dirty": True,
                    "changed_path_count": 1,
                },
            ),
            mock.patch.object(operator.shutil, "which", return_value=None),
            mock.patch.object(operator, "_atomic_write_demo_freeze_checkpoint") as writer,
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(
                operator.command_demo_freeze_check(argparse.Namespace(write=True, check=False)),
                1,
            )
        writer.assert_not_called()

    def test_checkpoint_reexec_preserves_write_mode(self) -> None:
        with (
            mock.patch.object(operator, "_select_interview_data_root"),
            mock.patch.object(operator, "_load_secrets", return_value=self.valid_values()),
            mock.patch.object(operator, "_require_runtime_python", return_value=Path("python")),
            mock.patch.object(operator, "_in_runtime_venv", return_value=False),
            mock.patch.object(operator, "_execute", return_value=process()) as execute,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(
                operator.command_demo_freeze_check(argparse.Namespace(write=True, check=False)),
                0,
            )
        self.assertEqual(execute.call_args.args[0][-1], "--write")
        self.assertEqual(execute.call_args.kwargs["timeout"], 900)

    def test_checkpoint_check_reports_missing_artifact_without_creating_it(self) -> None:
        self.create_tree()
        checkpoint_path = operator._demo_freeze_checkpoint_path()
        self.assertFalse(checkpoint_path.exists())
        with self.assertRaises(operator.OperatorError) as error:
            operator._read_demo_freeze_checkpoint()
        self.assertEqual(error.exception.code, "CARE4-DEMO-FREEZE-MISSING")
        self.assertIn("--write", str(error.exception))
        self.assertFalse(checkpoint_path.exists())

        with (
            mock.patch.object(operator, "_select_interview_data_root"),
            mock.patch.object(operator, "_load_secrets", return_value=self.valid_values()),
            mock.patch.object(operator, "_require_runtime_python", return_value=Path("python")),
            mock.patch.object(operator, "_in_runtime_venv", return_value=True),
            mock.patch.object(operator, "_demo_freeze_fingerprints") as fingerprints,
            mock.patch.object(operator, "_run_demo_freeze_checks") as checks,
        ):
            with self.assertRaises(operator.OperatorError) as command_error:
                operator.command_demo_freeze_check(argparse.Namespace(write=False, check=True))
        self.assertEqual(command_error.exception.code, "CARE4-DEMO-FREEZE-MISSING")
        fingerprints.assert_not_called()
        checks.assert_not_called()


class BootstrapAndMainTests(OperatorCliTestCase):
    def test_bootstrap_new_credentials_and_idempotent_existing_path(self) -> None:
        self.create_tree()
        runtime = Path("python")
        calls: list[list[str]] = []

        def execute(command: object, **_kwargs: object) -> object:
            command_list = list(command)
            calls.append(command_list)
            if "bootstrap_admin" in command_list and not operator.CREDENTIALS_PATH.exists():
                operator.CREDENTIALS_PATH.write_text(
                    "username=care4-admin\npassword=synthetic-generated\n",
                    encoding="utf-8",
                )
            return process(stdout=b"PASS")

        with (
            mock.patch.object(
                operator,
                "_assert_repo_path",
                side_effect=lambda path, **_kwargs: path,
            ),
            mock.patch.object(
                operator,
                "_read_lock",
                return_value={"django": ("Django", "5.2.16")},
            ),
            mock.patch.object(operator, "_locate_bootstrap_python", return_value=[sys.executable]),
            mock.patch.object(operator, "_ensure_venv", return_value=runtime),
            mock.patch.object(operator, "_install_locked_dependencies"),
            mock.patch.object(
                operator, "_load_or_create_secrets", return_value=self.valid_values()
            ),
            mock.patch.object(operator, "_check_installed_licenses"),
            mock.patch.object(operator, "_execute", side_effect=execute),
            contextlib.redirect_stdout(io.StringIO()) as output,
        ):
            self.assertEqual(operator.command_bootstrap(argparse.Namespace()), 0)
        self.assertEqual(sum("seed_demo" in command for command in calls), 2)
        self.assertEqual(sum("bootstrap_admin" in command for command in calls), 1)
        bootstrap_admin_command = next(command for command in calls if "bootstrap_admin" in command)
        self.assertEqual(
            bootstrap_admin_command[:2],
            [str(runtime), str(operator.MANAGE_PATH)],
        )
        self.assertNotIn("synthetic-generated", output.getvalue())

        calls.clear()
        with (
            mock.patch.object(
                operator,
                "_assert_repo_path",
                side_effect=lambda path, **_kwargs: path,
            ),
            mock.patch.object(
                operator,
                "_read_lock",
                return_value={"django": ("Django", "5.2.16")},
            ),
            mock.patch.object(operator, "_locate_bootstrap_python", return_value=[sys.executable]),
            mock.patch.object(operator, "_ensure_venv", return_value=runtime),
            mock.patch.object(operator, "_install_locked_dependencies"),
            mock.patch.object(
                operator, "_load_or_create_secrets", return_value=self.valid_values()
            ),
            mock.patch.object(operator, "_check_installed_licenses"),
            mock.patch.object(operator, "_execute", side_effect=execute),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(operator.command_bootstrap(argparse.Namespace()), 0)
        self.assertEqual(sum("bootstrap_admin" in command for command in calls), 1)

    def test_bootstrap_stops_after_migration_or_seed_failure(self) -> None:
        common = (
            mock.patch.object(
                operator,
                "_assert_repo_path",
                side_effect=lambda path, **_kwargs: path,
            ),
            mock.patch.object(
                operator,
                "_read_lock",
                return_value={"django": ("Django", "5.2.16")},
            ),
            mock.patch.object(operator, "_ensure_runtime_tree"),
            mock.patch.object(operator, "_locate_bootstrap_python", return_value=[sys.executable]),
            mock.patch.object(operator, "_ensure_venv", return_value=Path("python")),
            mock.patch.object(operator, "_install_locked_dependencies"),
            mock.patch.object(
                operator, "_load_or_create_secrets", return_value=self.valid_values()
            ),
            mock.patch.object(operator, "_check_installed_licenses"),
        )
        for sequence in ([process(1)], [process(), process(1)]):
            with self.subTest(sequence=len(sequence)):
                with contextlib.ExitStack() as stack:
                    for patcher in common:
                        stack.enter_context(patcher)
                    stack.enter_context(
                        mock.patch.object(operator, "_execute", side_effect=sequence)
                    )
                    with self.assertRaises(operator.OperatorError):
                        operator.command_bootstrap(argparse.Namespace())

    def test_main_reports_controlled_and_unexpected_failures(self) -> None:
        namespace = argparse.Namespace()
        cases = (
            (
                mock.Mock(side_effect=operator.OperatorError("SAFE-CODE", "safe failure")),
                1,
                "SAFE-CODE",
            ),
            (mock.Mock(side_effect=KeyboardInterrupt), 130, "INTERRUPTED"),
            (mock.Mock(side_effect=RuntimeError("unsafe detail")), 1, "UNEXPECTED"),
            (mock.Mock(return_value="bad"), 1, "RESULT"),
            (mock.Mock(return_value=0), 0, ""),
        )
        for handler, expected, marker in cases:
            namespace.handler = handler
            with (
                self.subTest(expected=expected),
                mock.patch.object(operator, "build_parser") as parser,
                contextlib.redirect_stderr(io.StringIO()) as errors,
            ):
                parser.return_value.parse_args.return_value = namespace
                self.assertEqual(operator.main([]), expected)
                self.assertIn(marker, errors.getvalue())

    def test_main_bare_bootstrap_selects_marker_owned_interview_runtime(self) -> None:
        namespace = argparse.Namespace(command="bootstrap", handler=mock.Mock(return_value=0))
        with (
            mock.patch.object(operator, "build_parser") as parser,
            mock.patch.object(operator, "_select_interview_data_root") as select_runtime,
            mock.patch.dict(os.environ, {}, clear=False),
        ):
            os.environ.pop("CARE4_DATA_ROOT", None)
            parser.return_value.parse_args.return_value = namespace
            self.assertEqual(operator.main(["bootstrap"]), 0)
        select_runtime.assert_called_once_with(allow_create=True)

    def test_main_bare_runtime_command_reuses_installed_interview_runtime(self) -> None:
        namespace = argparse.Namespace(command="verify", handler=mock.Mock(return_value=0))
        operator.DEFAULT_INTERVIEW_DATA_ROOT.mkdir(parents=True)
        with (
            mock.patch.object(operator, "build_parser") as parser,
            mock.patch.object(operator, "_select_interview_data_root") as select_runtime,
            mock.patch.dict(os.environ, {}, clear=False),
        ):
            os.environ.pop("CARE4_DATA_ROOT", None)
            parser.return_value.parse_args.return_value = namespace
            self.assertEqual(operator.main(["verify"]), 0)
        select_runtime.assert_called_once_with(allow_create=False)


if __name__ == "__main__":
    unittest.main()
