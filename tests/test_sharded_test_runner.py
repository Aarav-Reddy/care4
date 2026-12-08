"""Focused tests for the bounded, repository-local Django shard runner."""

from __future__ import annotations

import importlib.util
import io
import json
import os
import signal
import sys
import tempfile
import time
from contextlib import redirect_stdout
from pathlib import Path
from unittest import TestCase, mock, skipIf

from coverage import CoverageData

REPOSITORY_ROOT = Path(__file__).absolute().parent.parent
MODULE_PATH = REPOSITORY_ROOT / "scripts" / "run_django_test_shards.py"
SPEC = importlib.util.spec_from_file_location("care4_sharded_test_runner", MODULE_PATH)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError("Sharded Django test runner module cannot be loaded")
runner = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = runner
SPEC.loader.exec_module(runner)


def _module(label: str, count: int) -> object:
    return runner.TestModuleInventory(
        label=label,
        test_ids=tuple(f"{label}.Case.test_{index:03d}" for index in range(count)),
    )


def _receipt(
    plan: object,
    *,
    tests_run: int | None = None,
    skipped: int = 0,
    failures: int = 0,
    errors: int = 0,
    failing_test_ids: tuple[str, ...] = (),
) -> object:
    selected_tests_run = plan.test_count if tests_run is None else tests_run
    return runner.ShardExecutionReceipt(
        index=plan.index,
        planned_tests=plan.test_count,
        inventory_sha256=runner._inventory_digest(plan.test_ids),
        tests_run=selected_tests_run,
        skipped=skipped,
        failures=failures,
        errors=errors,
        expected_failures=0,
        unexpected_successes=0,
        failing_test_ids=failing_test_ids,
        failing_test_ids_truncated=False,
    )


class ShardedTestRunnerTests(TestCase):
    temporary: tempfile.TemporaryDirectory[str]
    root: Path

    def setUp(self) -> None:
        runtime_tmp = REPOSITORY_ROOT / ".care4" / "tmp"
        runtime_tmp.mkdir(parents=True, exist_ok=True)
        self.temporary = tempfile.TemporaryDirectory(dir=runtime_tmp)
        self.root = Path(self.temporary.name)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_partition_is_deterministic_disjoint_complete_and_nonempty(self) -> None:
        inventory = tuple(
            _module(f"tests.test_module_{index:02d}", count)
            for index, count in enumerate((17, 13, 11, 9, 7, 5, 3, 1), start=1)
        )

        first = runner._partition_inventory(inventory)
        second = runner._partition_inventory(tuple(reversed(inventory)))

        self.assertEqual(first, second)
        self.assertEqual(len(first), 4)
        self.assertTrue(all(plan.modules for plan in first))
        expected_ids = sorted(test_id for module in inventory for test_id in module.test_ids)
        actual_ids = sorted(test_id for plan in first for test_id in plan.test_ids)
        self.assertEqual(actual_ids, expected_ids)
        labels = [module.label for plan in first for module in plan.modules]
        self.assertEqual(len(labels), len(set(labels)))

    def test_partition_refuses_wrong_shard_count_and_duplicate_tests(self) -> None:
        inventory = tuple(_module(f"tests.test_{index}", 1) for index in range(4))
        with self.assertRaises(runner.ShardRunnerError):
            runner._partition_inventory(inventory, shard_count=3)
        duplicate = runner.TestModuleInventory(
            label="tests.test_duplicate", test_ids=inventory[0].test_ids
        )
        with self.assertRaises(runner.ShardRunnerError):
            runner._partition_inventory((*inventory, duplicate))

    def test_partition_separates_full_seed_modules_without_removing_tests(self) -> None:
        inventory = (
            _module("tests.test_demo_end_to_end", 7),
            _module("tests.test_synthetic_speech_privacy_lifecycle", 7),
            _module("tests.test_ordinary_a", 100),
            _module("tests.test_ordinary_b", 100),
        )

        plans = runner._partition_inventory(inventory)

        locations = {module.label: plan.index for plan in plans for module in plan.modules}
        self.assertNotEqual(
            locations["tests.test_demo_end_to_end"],
            locations["tests.test_synthetic_speech_privacy_lifecycle"],
        )
        self.assertEqual(
            sorted(test_id for plan in plans for test_id in plan.test_ids),
            sorted(test_id for module in inventory for test_id in module.test_ids),
        )
        self.assertEqual(
            runner._estimated_module_cost(inventory[0]),
            7 * runner.MODULE_COST_MULTIPLIERS["tests.test_demo_end_to_end"],
        )

    def test_manifest_round_trip_and_tamper_rejection(self) -> None:
        plan = runner.ShardPlan(
            index=1,
            modules=(
                runner.TestModuleInventory(
                    label="tests.test_alpha",
                    test_ids=("tests.test_alpha.Case.test_one",),
                ),
            ),
        )
        manifest = self.root / "inventory.json"
        runner._write_manifest(manifest, plan)
        index, modules, test_ids = runner._read_manifest(manifest)
        self.assertEqual((index, modules, test_ids), (1, ("tests.test_alpha",), plan.test_ids))

        tampered = json.loads(manifest.read_text(encoding="utf-8"))
        tampered["test_ids"] = ["tests.test_alpha.Case.test_changed"]
        manifest.write_text(json.dumps(tampered), encoding="utf-8")
        with self.assertRaises(runner.ShardRunnerError):
            runner._read_manifest(manifest)

    def test_manifest_rejects_duplicate_keys_and_outside_runtime(self) -> None:
        duplicate = self.root / "duplicate.json"
        duplicate.write_text('{"schema_version":"1.0","schema_version":"1.0"}', encoding="utf-8")
        with self.assertRaises(runner.ShardRunnerError):
            runner._read_manifest(duplicate)
        with self.assertRaises(runner.ShardRunnerError):
            runner._repository_runtime_path(
                Path("/outside-care4"),
                purpose="synthetic test",
                allow_missing_final=True,
            )

    def test_execution_receipt_round_trip_preserves_skip_evidence(self) -> None:
        plan = runner.ShardPlan(index=1, modules=(_module("tests.test_alpha", 3),))
        receipt = _receipt(plan, tests_run=3, skipped=1)
        path = self.root / runner.COMPLETION_RECEIPT_NAME

        runner._write_completion_receipt(path, receipt)

        self.assertEqual(runner._read_completion_receipt(path, plan), receipt)

    def test_execution_receipt_rejects_tampering(self) -> None:
        plan = runner.ShardPlan(index=1, modules=(_module("tests.test_alpha", 3),))
        path = self.root / runner.COMPLETION_RECEIPT_NAME
        runner._write_completion_receipt(path, _receipt(plan))
        payload = json.loads(path.read_text(encoding="ascii"))
        payload["inventory_sha256"] = "0" * 64
        path.write_text(json.dumps(payload), encoding="ascii")

        self.assertIsNone(runner._read_completion_receipt(path, plan))

    def test_bounded_process_caps_retained_output(self) -> None:
        expected = (b"x" * (runner.MAX_CAPTURE_BYTES + 4096)) + b"\n"
        environment = {
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONPYCACHEPREFIX": str(self.root / "pycache"),
        }
        result = runner._run_bounded_process(
            [
                sys.executable,
                "-c",
                f"print('x' * {runner.MAX_CAPTURE_BYTES + 4096})",
            ],
            environment=environment,
            timeout=5,
        )
        self.assertEqual(result.returncode, 0)
        self.assertFalse(result.timed_out)
        self.assertEqual(result.output_bytes, len(expected))
        self.assertEqual(len(result.retained_output), runner.MAX_CAPTURE_BYTES)

    def test_bounded_process_reports_timeout(self) -> None:
        result = runner._run_bounded_process(
            [sys.executable, "-c", "import time; time.sleep(2)"],
            environment={"PYTHONDONTWRITEBYTECODE": "1"},
            timeout=0.05,
        )
        self.assertTrue(result.timed_out)
        self.assertNotEqual(result.returncode, 0)

    @skipIf(os.name == "nt", "POSIX process-group assertion")
    def test_timeout_kills_descendants_and_does_not_wait_on_inherited_output(self) -> None:
        program = (
            "import os,subprocess,sys,time;"
            "subprocess.Popen([sys.executable,'-c','import time;time.sleep(30)']);"
            "print(os.getpid(),flush=True);time.sleep(30)"
        )
        started = time.monotonic()
        result = runner._run_bounded_process(
            [sys.executable, "-c", program],
            environment={"PYTHONDONTWRITEBYTECODE": "1"},
            timeout=0.1,
        )
        self.assertTrue(result.timed_out)
        self.assertLess(time.monotonic() - started, 5)
        process_group = int(result.retained_output.decode("ascii").strip())
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            try:
                os.killpg(process_group, 0)
            except ProcessLookupError:
                break
            time.sleep(0.02)
        else:
            self.fail("timed-out test process group remained alive")

    @skipIf(os.name == "nt", "POSIX process-group assertion")
    def test_successful_leader_cannot_leave_redirected_descendant(self) -> None:
        survival_marker = self.root / "unexpected-surviving-descendant.txt"
        child_program = (
            "import pathlib,sys,time;time.sleep(0.4);"
            "pathlib.Path(sys.argv[1]).write_text('survived',encoding='utf-8')"
        )
        program = (
            "import subprocess,sys;"
            "subprocess.Popen([sys.executable,'-c',sys.argv[1],sys.argv[2]],"
            "stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL);"
            "print('leader-exited',flush=True)"
        )
        result = runner._run_bounded_process(
            [sys.executable, "-c", program, child_program, str(survival_marker)],
            environment={"PYTHONDONTWRITEBYTECODE": "1"},
            timeout=5,
        )
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.retained_output.decode("ascii").strip(), "leader-exited")
        time.sleep(0.8)
        self.assertFalse(survival_marker.exists())

    def test_direct_termination_signal_requests_coordinator_cleanup(self) -> None:
        registry = runner._ProcessRegistry()
        with runner._coordinator_interrupt_handlers(registry):
            with self.assertRaises(runner.CoordinatorSignal) as raised:
                os.kill(os.getpid(), signal.SIGTERM)
        self.assertTrue(registry.cancelled.is_set())
        self.assertEqual(raised.exception.signum, signal.SIGTERM)

    def test_coverage_combination_uses_only_explicit_shard_files(self) -> None:
        base = self.root / "coverage-data"
        shard_paths = tuple(self.root / f"coverage-data.shard-{index:02d}" for index in (1, 2))
        for index, path in enumerate(shard_paths, start=1):
            data = CoverageData(basename=str(path))
            data.add_lines({str(MODULE_PATH): {index}})
            data.write()

        runner._combine_coverage(base, shard_paths)

        combined = CoverageData(basename=str(base))
        combined.read()
        self.assertEqual(combined.lines(str(MODULE_PATH)), [1, 2])
        self.assertTrue(all(path.exists() for path in shard_paths))
        self.assertFalse(any(self.root.glob("coverage-data.snapshot-*")))

    def test_coverage_combination_rejects_one_corrupt_shard_atomically(self) -> None:
        base = self.root / "coverage-data"
        shard_paths = tuple(self.root / f"coverage-data.shard-{index:02d}" for index in range(4))
        for index, path in enumerate(shard_paths[:3], start=1):
            data = CoverageData(basename=str(path))
            data.add_lines({str(MODULE_PATH): {index}})
            data.write()
        shard_paths[3].write_bytes(b"not-a-coverage-database")

        with self.assertRaises(runner.ShardRunnerError):
            runner._combine_coverage(base, shard_paths)
        self.assertFalse(base.exists())
        self.assertFalse(any(self.root.glob("coverage-data.snapshot-*")))

    def test_coverage_combination_rejects_symlink_input(self) -> None:
        target = self.root / "coverage-target"
        data = CoverageData(basename=str(target))
        data.add_lines({str(MODULE_PATH): {1}})
        data.write()
        linked = self.root / "coverage-data.shard-01"
        try:
            linked.symlink_to(target.name)
        except OSError:
            self.skipTest("symlink creation is unavailable")

        with self.assertRaises(runner.ShardRunnerError):
            runner._combine_coverage(self.root / "coverage-data", (linked,))

        self.assertFalse((self.root / "coverage-data").exists())

    def test_worker_environment_is_allowlisted_and_isolated(self) -> None:
        shard_root = self.root / "shard-01"
        with mock.patch.dict(
            os.environ,
            {
                "CARE4_MASTER_KEY_V1": "do-not-pass-live-key",
                "DJANGO_SECRET_KEY": "do-not-pass-live-secret",
                "UNRELATED_SECRET": "do-not-pass",
            },
            clear=False,
        ):
            environment = runner._worker_environment(
                settings_module="care4.settings.test",
                shard_root=shard_root,
                coverage_path=self.root / "coverage-data.shard-01",
            )
        self.assertNotIn("UNRELATED_SECRET", environment)
        self.assertNotIn("CARE4_MASTER_KEY_V1", environment)
        self.assertNotIn("DJANGO_SECRET_KEY", environment)
        self.assertEqual(environment["CARE4_DATA_ROOT"], str(shard_root / "data"))
        self.assertEqual(environment["CARE4_NETWORK_DISABLED"], "1")
        self.assertEqual(environment["DJANGO_SETTINGS_MODULE"], "care4.settings.test")

    def test_coordinator_runs_four_workers_and_combines_only_complete_coverage(self) -> None:
        inventory = tuple(_module(f"tests.test_{index}", index + 1) for index in range(4))
        empty_digest = runner.hashlib.sha256(b"", usedforsecurity=True).hexdigest()

        def passed(plan: object, **kwargs: object) -> object:
            runner._write_completion_receipt(
                kwargs["shard_root"] / runner.COMPLETION_RECEIPT_NAME,
                _receipt(plan),
            )
            return runner.BoundedProcessResult(0, False, 0.01, 0, empty_digest, b"")

        work_root = self.root / "work"
        coverage_base = self.root / "coverage-data"
        environment = {
            "CARE4_DATA_ROOT": str(work_root / "inventory-data"),
            "CARE4_TEST_SHARD_ROOT": str(work_root),
            "COVERAGE_FILE": str(coverage_base),
        }
        with (
            mock.patch.dict(os.environ, environment, clear=False),
            mock.patch.object(runner, "_discover_inventory", return_value=inventory),
            mock.patch.object(runner, "_run_shard", side_effect=passed) as run_shard,
            mock.patch.object(runner, "_combine_coverage") as combine,
            redirect_stdout(io.StringIO()),
        ):
            result = runner.run_sharded_suite(settings_module="care4.settings.test", shard_count=4)
        self.assertEqual(result, 0)
        self.assertEqual(run_shard.call_count, 4)
        combine.assert_called_once()

    def test_coordinator_preserves_timed_out_status_and_withholds_partial_coverage(self) -> None:
        inventory = tuple(_module(f"tests.test_{index}", index + 1) for index in range(4))
        empty_digest = runner.hashlib.sha256(b"", usedforsecurity=True).hexdigest()

        def result_for(plan: object, **_kwargs: object) -> object:
            return runner.BoundedProcessResult(
                1 if plan.index == 2 else 0,
                plan.index == 2,
                0.01,
                0,
                empty_digest,
                b"",
            )

        work_root = self.root / "work"
        environment = {
            "CARE4_DATA_ROOT": str(work_root / "inventory-data"),
            "CARE4_TEST_SHARD_ROOT": str(work_root),
            "COVERAGE_FILE": str(self.root / "coverage-data"),
        }
        with (
            mock.patch.dict(os.environ, environment, clear=False),
            mock.patch.object(runner, "_discover_inventory", return_value=inventory),
            mock.patch.object(runner, "_run_shard", side_effect=result_for),
            mock.patch.object(runner, "_combine_coverage") as combine,
            redirect_stdout(io.StringIO()) as output,
        ):
            result = runner.run_sharded_suite(settings_module="care4.settings.test", shard_count=4)
        self.assertEqual(result, runner.TIMEOUT_EXIT_CODE)
        self.assertIn("TIMED_OUT Django shard 2/4", output.getvalue())
        combine.assert_not_called()

    def test_coordinator_reports_skips_without_claiming_full_shard_pass(self) -> None:
        inventory = tuple(_module(f"tests.test_{index}", index + 1) for index in range(4))
        empty_digest = runner.hashlib.sha256(b"", usedforsecurity=True).hexdigest()

        def passed_with_one_skipped_shard(plan: object, **kwargs: object) -> object:
            receipt = _receipt(
                plan,
                tests_run=0 if plan.index == 1 else plan.test_count,
                skipped=1 if plan.index == 1 else 0,
            )
            runner._write_completion_receipt(
                kwargs["shard_root"] / runner.COMPLETION_RECEIPT_NAME,
                receipt,
            )
            return runner.BoundedProcessResult(0, False, 0.01, 0, empty_digest, b"")

        work_root = self.root / "work"
        environment = {
            "CARE4_DATA_ROOT": str(work_root / "inventory-data"),
            "CARE4_TEST_SHARD_ROOT": str(work_root),
            "COVERAGE_FILE": str(self.root / "coverage-data"),
        }
        with (
            mock.patch.dict(os.environ, environment, clear=False),
            mock.patch.object(runner, "_discover_inventory", return_value=inventory),
            mock.patch.object(runner, "_run_shard", side_effect=passed_with_one_skipped_shard),
            mock.patch.object(runner, "_combine_coverage"),
            redirect_stdout(io.StringIO()) as output,
        ):
            result = runner.run_sharded_suite(settings_module="care4.settings.test", shard_count=4)

        rendered = output.getvalue()
        self.assertEqual(result, 0)
        self.assertIn("SKIPPED Django shard 1/4", rendered)
        self.assertIn(runner.SAFE_METRICS_PREFIX, rendered)
        self.assertIn('"skipped":1', rendered)
        self.assertIn("1 skip event(s) recorded", rendered)

    def test_coordinator_failure_metrics_expose_only_safe_retry_identifiers(self) -> None:
        inventory = tuple(_module(f"tests.test_{index}", index + 1) for index in range(4))
        plans = runner._partition_inventory(inventory)
        empty_digest = runner.hashlib.sha256(b"", usedforsecurity=True).hexdigest()

        def result_for(plan: object, **kwargs: object) -> object:
            receipt = _receipt(
                plan,
                failures=1 if plan.index == 2 else 0,
                failing_test_ids=(plan.test_ids[0],) if plan.index == 2 else (),
            )
            runner._write_completion_receipt(
                kwargs["shard_root"] / runner.COMPLETION_RECEIPT_NAME,
                receipt,
            )
            return runner.BoundedProcessResult(
                1 if plan.index == 2 else 0,
                False,
                0.01,
                0,
                empty_digest,
                b"secret failure detail must not be emitted",
            )

        work_root = self.root / "work"
        environment = {
            "CARE4_DATA_ROOT": str(work_root / "inventory-data"),
            "CARE4_TEST_SHARD_ROOT": str(work_root),
            "COVERAGE_FILE": str(self.root / "coverage-data"),
        }
        with (
            mock.patch.dict(os.environ, environment, clear=False),
            mock.patch.object(runner, "_discover_inventory", return_value=inventory),
            mock.patch.object(runner, "_run_shard", side_effect=result_for),
            mock.patch.object(runner, "_combine_coverage") as combine,
            redirect_stdout(io.StringIO()) as output,
        ):
            result = runner.run_sharded_suite(settings_module="care4.settings.test", shard_count=4)

        rendered = output.getvalue()
        self.assertEqual(result, 1)
        self.assertIn(plan_test_id := plans[1].test_ids[0], rendered)
        self.assertIn(plans[1].modules[0].label, rendered)
        self.assertNotIn("secret failure detail", rendered)
        self.assertTrue(plan_test_id.startswith("tests."))
        combine.assert_not_called()
