"""Run the complete Django suite in four isolated, coverage-aware subprocesses.

The coordinator performs Django's ordinary discovery once, assigns whole test
modules deterministically, and gives each worker an exact test-ID manifest to
revalidate before database setup. Worker output is drained without being kept
unbounded in memory. No shell is involved and every writable path is an
explicit private descendant of the verifier's repository-local work directory.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import signal
import stat

# Security: workers are fixed local Python commands and shell execution is never used.
import subprocess  # noqa: S404  # nosec B404
import sys
import threading
import time
import unittest
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from types import FrameType
from typing import BinaryIO, NoReturn

sys.dont_write_bytecode = True

REPOSITORY_ROOT = Path(__file__).absolute().parent.parent
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

SCRIPT_PATH = REPOSITORY_ROOT / "scripts" / "run_django_test_shards.py"
SHARD_COUNT = 4
# Two concurrent Django databases keep the verification bounded without the
# severe CPU and filesystem contention observed when all four integration
# partitions run at once. All four partitions still receive independent
# runtimes, manifests, receipts, and coverage files.
MAX_CONCURRENT_SHARDS = 2
# A shard remains strictly bounded, but coverage-instrumented seed, crypto, and
# privacy partitions can exceed twenty minutes on lower-power or contended Macs.
SHARD_TIMEOUT_SECONDS = 1_800
PROCESS_STOP_GRACE_SECONDS = 5
MAX_CAPTURE_BYTES = 64 * 1024
MAX_MANIFEST_BYTES = 4 * 1024 * 1024
MAX_RECEIPT_BYTES = 32 * 1024
MAX_COVERAGE_BYTES = 64 * 1024 * 1024
TIMEOUT_EXIT_CODE = 124
COMPLETION_RECEIPT_NAME = "complete.receipt"
SAFE_METRICS_PREFIX = "CARE4_SAFE_DJANGO_SHARDS_V1 "
MODULE_LABEL = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+$")
SHA256_HEX = re.compile(r"^[a-f0-9]{64}$")
# These modules intentionally rebuild the complete encrypted synthetic demo in
# each case.  Counting each such case like a small unit test placed both modules
# in one shard and could exhaust the bounded worker timeout under four-way
# coverage contention.  The hints affect scheduling only: every discovered test
# still runs under the same coverage command and timeout.
MODULE_COST_MULTIPLIERS = {
    "tests.test_demo_end_to_end": 40,
    "tests.test_synthetic_speech_privacy_lifecycle": 32,
}
PASSTHROUGH_ENVIRONMENT = frozenset(
    {
        "CARE4_NETWORK_DISABLED",
        "COLORTERM",
        "COMSPEC",
        "LANG",
        "LC_ALL",
        "LC_CTYPE",
        "NO_COLOR",
        "PATH",
        "PATHEXT",
        "PIP_DISABLE_PIP_VERSION_CHECK",
        "PIP_NO_CACHE_DIR",
        "PIP_NO_INDEX",
        "PIP_NO_INPUT",
        "PYTHONNOUSERSITE",
        "SYSTEMROOT",
        "TERM",
        "TZ",
        "WINDIR",
    }
)


class ShardRunnerError(RuntimeError):
    """A bounded, non-sensitive verification failure."""


class CoordinatorSignal(BaseException):
    """A direct coordinator signal that requires worker cleanup."""

    def __init__(self, signum: int):
        super().__init__(signum)
        self.signum = signum


@dataclass(frozen=True)
class TestModuleInventory:
    label: str
    test_ids: tuple[str, ...]

    @property
    def test_count(self) -> int:
        return len(self.test_ids)


@dataclass(frozen=True)
class ShardPlan:
    index: int
    modules: tuple[TestModuleInventory, ...]

    @property
    def test_ids(self) -> tuple[str, ...]:
        return tuple(test_id for module in self.modules for test_id in module.test_ids)

    @property
    def test_count(self) -> int:
        return sum(module.test_count for module in self.modules)


@dataclass(frozen=True)
class BoundedProcessResult:
    returncode: int
    timed_out: bool
    duration_seconds: float
    output_bytes: int
    output_digest: str
    retained_output: bytes


@dataclass(frozen=True)
class ShardExecutionReceipt:
    """Bounded non-sensitive evidence returned by one completed Django runner."""

    index: int
    planned_tests: int
    inventory_sha256: str
    tests_run: int
    skipped: int
    failures: int
    errors: int
    expected_failures: int
    unexpected_successes: int
    failing_test_ids: tuple[str, ...]
    failing_test_ids_truncated: bool


@dataclass
class _OutputCapture:
    digest: object
    retained: bytearray
    total_bytes: int = 0
    read_failed: bool = False


class _ProcessRegistry:
    """Coordinate cancellation and process-group cleanup across worker threads."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._stop_lock = threading.Lock()
        self._processes: dict[int, subprocess.Popen[bytes]] = {}
        self.cancelled = threading.Event()

    def register(self, process: subprocess.Popen[bytes]) -> bool:
        with self._lock:
            self._processes[process.pid] = process
            return not self.cancelled.is_set()

    def unregister(self, process: subprocess.Popen[bytes]) -> None:
        with self._lock:
            self._processes.pop(process.pid, None)

    def request_cancel(self) -> None:
        self.cancelled.set()

    def stop(self, process: subprocess.Popen[bytes]) -> None:
        with self._stop_lock:
            _stop_process_group(process)

    def cancel_and_stop_all(self) -> None:
        self.request_cancel()
        with self._lock:
            processes = tuple(self._processes.values())
        for process in processes:
            self.stop(process)


@contextmanager
def _coordinator_interrupt_handlers(registry: _ProcessRegistry) -> Iterator[None]:
    """Turn direct SIGINT/SIGTERM into cleanup-aware interruption."""

    selected_signals = (signal.SIGINT, signal.SIGTERM)
    previous = {selected: signal.getsignal(selected) for selected in selected_signals}

    def interrupt(_signum: int, _frame: FrameType | None) -> NoReturn:
        registry.request_cancel()
        raise CoordinatorSignal(_signum)

    try:
        for selected in selected_signals:
            signal.signal(selected, interrupt)
        yield
    finally:
        for selected, handler in previous.items():
            signal.signal(selected, handler)


def _fail(message: str) -> NoReturn:
    raise ShardRunnerError(message)


def _repository_runtime_path(
    path: Path,
    *,
    purpose: str,
    allow_missing_final: bool,
) -> Path:
    """Validate a normalized, non-symlink path in the repository's .care4 tree."""

    if not path.is_absolute():
        _fail(f"{purpose} must be an absolute repository-local path")
    try:
        relative = path.relative_to(REPOSITORY_ROOT)
    except ValueError:
        _fail(f"{purpose} is outside the repository")
    if not relative.parts or relative.parts[0] != ".care4":
        _fail(f"{purpose} must remain below the ignored .care4 runtime directory")
    if any(part in {"", ".", ".."} for part in relative.parts):
        _fail(f"{purpose} is not normalized")
    cursor = REPOSITORY_ROOT
    for position, part in enumerate(relative.parts):
        cursor /= part
        try:
            metadata = cursor.lstat()
        except FileNotFoundError:
            if allow_missing_final and position == len(relative.parts) - 1:
                return path
            _fail(f"{purpose} has a missing parent")
        if stat.S_ISLNK(metadata.st_mode):
            _fail(f"{purpose} contains a symlink")
        if position < len(relative.parts) - 1 and not stat.S_ISDIR(metadata.st_mode):
            _fail(f"{purpose} has a non-directory parent")
    return path


def _make_private_directory(path: Path) -> None:
    _repository_runtime_path(path, purpose="test shard directory", allow_missing_final=True)
    try:
        path.mkdir(mode=0o700)
    except FileExistsError:
        _fail("test shard directory already exists; refusing ambiguous reusable state")
    if os.name != "nt":
        path.chmod(0o700)


def _flatten_suite(suite: unittest.TestSuite) -> list[unittest.TestCase]:
    flattened: list[unittest.TestCase] = []
    stack: list[unittest.TestSuite | unittest.TestCase] = [suite]
    while stack:
        item = stack.pop()
        if isinstance(item, unittest.TestSuite):
            stack.extend(reversed(list(item)))
        elif isinstance(item, unittest.TestCase):
            flattened.append(item)
        else:
            _fail("Django discovery returned an unsupported test object")
    return flattened


def _suite_test_ids(suite: unittest.TestSuite) -> tuple[str, ...]:
    identifiers = sorted(test.id() for test in _flatten_suite(suite))
    if not identifiers:
        _fail("Django test discovery returned no tests")
    if len(identifiers) != len(set(identifiers)):
        _fail("Django test discovery returned duplicate test identifiers")
    if any(
        not identifier
        or len(identifier) > 512
        or any(ord(character) < 0x20 for character in identifier)
        for identifier in identifiers
    ):
        _fail("Django test discovery returned an invalid test identifier")
    return tuple(identifiers)


def _discover_inventory(settings_module: str) -> tuple[TestModuleInventory, ...]:
    os.environ["DJANGO_SETTINGS_MODULE"] = settings_module
    import django
    from django.test.runner import DiscoverRunner

    django.setup()
    suite = DiscoverRunner(verbosity=0, interactive=False).build_suite([])
    by_module: dict[str, list[str]] = {}
    for test in _flatten_suite(suite):
        identifier = test.id()
        module = test.__class__.__module__
        if not MODULE_LABEL.fullmatch(module) or not identifier.startswith(f"{module}."):
            _fail("Django discovery returned a test outside a stable importable module")
        by_module.setdefault(module, []).append(identifier)
    inventory = tuple(
        TestModuleInventory(label=module, test_ids=tuple(sorted(test_ids)))
        for module, test_ids in sorted(by_module.items())
    )
    discovered_ids = tuple(sorted(test_id for module in inventory for test_id in module.test_ids))
    if discovered_ids != _suite_test_ids(suite):
        _fail("Django module inventory did not preserve the complete discovered suite")
    return inventory


def _partition_inventory(
    inventory: tuple[TestModuleInventory, ...],
    *,
    shard_count: int = SHARD_COUNT,
) -> tuple[ShardPlan, ...]:
    """Assign whole modules using deterministic estimated-cost balancing."""

    if shard_count != SHARD_COUNT:
        _fail(f"the verified runner requires exactly {SHARD_COUNT} shards")
    if len(inventory) < shard_count:
        _fail("the discovered module inventory is too small for four non-empty shards")
    discovered_ids = tuple(sorted(test_id for module in inventory for test_id in module.test_ids))
    if len(discovered_ids) != len(set(discovered_ids)):
        _fail("the module inventory contains duplicate test identifiers")
    allocations: list[list[TestModuleInventory]] = [[] for _index in range(shard_count)]
    totals = [0] * shard_count
    for module in sorted(
        inventory,
        key=lambda item: (-_estimated_module_cost(item), -item.test_count, item.label),
    ):
        selected = min(range(shard_count), key=lambda index: (totals[index], index))
        allocations[selected].append(module)
        totals[selected] += _estimated_module_cost(module)
    plans = tuple(
        ShardPlan(index=index + 1, modules=tuple(sorted(modules, key=lambda item: item.label)))
        for index, modules in enumerate(allocations)
    )
    assigned_ids = tuple(sorted(test_id for plan in plans for test_id in plan.test_ids))
    assigned_modules = [module.label for plan in plans for module in plan.modules]
    if assigned_ids != discovered_ids or len(assigned_modules) != len(set(assigned_modules)):
        _fail("the shard plan is not a disjoint, complete test inventory")
    if any(not plan.modules for plan in plans):
        _fail("the shard plan contains an empty worker")
    return plans


def _estimated_module_cost(module: TestModuleInventory) -> int:
    """Return deterministic relative work units without executing test code."""

    return module.test_count * MODULE_COST_MULTIPLIERS.get(module.label, 1)


def _inventory_digest(test_ids: tuple[str, ...]) -> str:
    encoded = "".join(f"{identifier}\n" for identifier in sorted(test_ids)).encode("utf-8")
    return hashlib.sha256(encoded, usedforsecurity=True).hexdigest()


def _completion_receipt(receipt: ShardExecutionReceipt) -> bytes:
    payload = {
        "errors": receipt.errors,
        "expected_failures": receipt.expected_failures,
        "failing_test_ids": list(receipt.failing_test_ids),
        "failing_test_ids_truncated": receipt.failing_test_ids_truncated,
        "failures": receipt.failures,
        "inventory_sha256": receipt.inventory_sha256,
        "planned_tests": receipt.planned_tests,
        "schema_version": "2.0",
        "shard_index": receipt.index,
        "skipped": receipt.skipped,
        "tests_run": receipt.tests_run,
        "unexpected_successes": receipt.unexpected_successes,
    }
    return (
        json.dumps(
            payload, allow_nan=False, ensure_ascii=True, sort_keys=True, separators=(",", ":")
        )
        + "\n"
    ).encode("ascii")


def _write_completion_receipt(path: Path, receipt: ShardExecutionReceipt) -> None:
    content = _completion_receipt(receipt)
    if len(content) > MAX_RECEIPT_BYTES:
        _fail("the test shard completion receipt exceeds the bounded size")
    _repository_runtime_path(
        path, purpose="test shard completion receipt", allow_missing_final=True
    )
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        descriptor = os.open(path, flags, 0o600)
        try:
            written = 0
            while written < len(content):
                count = os.write(descriptor, content[written:])
                if count <= 0:
                    _fail("the test shard completion receipt could not be written completely")
                written += count
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    except OSError as exc:
        raise ShardRunnerError("the test shard completion receipt could not be created") from exc


def _read_completion_receipt(path: Path, plan: ShardPlan) -> ShardExecutionReceipt | None:
    try:
        _repository_runtime_path(
            path, purpose="test shard completion receipt", allow_missing_final=False
        )
        metadata = path.lstat()
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > MAX_RECEIPT_BYTES:
            return None
        flags = os.O_RDONLY
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        descriptor = os.open(path, flags)
        try:
            opened = os.fstat(descriptor)
            if not stat.S_ISREG(opened.st_mode) or (
                opened.st_dev,
                opened.st_ino,
                opened.st_size,
            ) != (metadata.st_dev, metadata.st_ino, metadata.st_size):
                return None
            content = os.read(descriptor, MAX_RECEIPT_BYTES + 1)
        finally:
            os.close(descriptor)
    except (OSError, ShardRunnerError):
        return None
    if len(content) > MAX_RECEIPT_BYTES:
        return None
    try:
        payload = json.loads(content.decode("ascii"), object_pairs_hook=_strict_object)
    except (UnicodeDecodeError, json.JSONDecodeError, ShardRunnerError):
        return None
    expected_keys = {
        "errors",
        "expected_failures",
        "failing_test_ids",
        "failing_test_ids_truncated",
        "failures",
        "inventory_sha256",
        "planned_tests",
        "schema_version",
        "shard_index",
        "skipped",
        "tests_run",
        "unexpected_successes",
    }
    if not isinstance(payload, dict) or set(payload) != expected_keys:
        return None
    integer_fields = (
        "errors",
        "expected_failures",
        "failures",
        "planned_tests",
        "shard_index",
        "skipped",
        "tests_run",
        "unexpected_successes",
    )
    if any(type(payload[field]) is not int for field in integer_fields):
        return None
    if (
        payload["schema_version"] != "2.0"
        or payload["shard_index"] != plan.index
        or payload["planned_tests"] != plan.test_count
        or payload["inventory_sha256"] != _inventory_digest(plan.test_ids)
        or not 0 <= payload["tests_run"] <= plan.test_count
        or not 0 <= payload["skipped"] <= plan.test_count
        or any(
            not 0 <= payload[field] <= plan.test_count
            for field in (
                "errors",
                "expected_failures",
                "failures",
                "unexpected_successes",
            )
        )
        or type(payload["failing_test_ids_truncated"]) is not bool
    ):
        return None
    failing_test_ids = payload["failing_test_ids"]
    if (
        not isinstance(failing_test_ids, list)
        or len(failing_test_ids) > 16
        or any(not isinstance(test_id, str) for test_id in failing_test_ids)
        or failing_test_ids != sorted(set(failing_test_ids))
        or any(test_id not in plan.test_ids for test_id in failing_test_ids)
    ):
        return None
    return ShardExecutionReceipt(
        index=payload["shard_index"],
        planned_tests=payload["planned_tests"],
        inventory_sha256=payload["inventory_sha256"],
        tests_run=payload["tests_run"],
        skipped=payload["skipped"],
        failures=payload["failures"],
        errors=payload["errors"],
        expected_failures=payload["expected_failures"],
        unexpected_successes=payload["unexpected_successes"],
        failing_test_ids=tuple(failing_test_ids),
        failing_test_ids_truncated=payload["failing_test_ids_truncated"],
    )


def _manifest_payload(plan: ShardPlan) -> bytes:
    payload = {
        "schema_version": "1.0",
        "shard_index": plan.index,
        "modules": [module.label for module in plan.modules],
        "test_ids": sorted(plan.test_ids),
        "test_count": plan.test_count,
        "inventory_sha256": _inventory_digest(plan.test_ids),
    }
    return (
        json.dumps(payload, allow_nan=False, ensure_ascii=True, sort_keys=True, indent=2).encode(
            "utf-8"
        )
        + b"\n"
    )


def _write_manifest(path: Path, plan: ShardPlan) -> None:
    content = _manifest_payload(plan)
    if len(content) > MAX_MANIFEST_BYTES:
        _fail("the shard manifest exceeds the bounded size")
    _repository_runtime_path(path, purpose="test shard manifest", allow_missing_final=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        descriptor = os.open(path, flags, 0o600)
    except OSError:
        _fail("the shard manifest could not be created safely")
    try:
        written = 0
        while written < len(content):
            count = os.write(descriptor, content[written:])
            if count <= 0:
                _fail("the shard manifest could not be written completely")
            written += count
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _strict_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            _fail("the shard manifest contains a duplicate JSON key")
        result[key] = value
    return result


def _read_manifest(path: Path) -> tuple[int, tuple[str, ...], tuple[str, ...]]:
    _repository_runtime_path(path, purpose="test shard manifest", allow_missing_final=False)
    metadata = path.lstat()
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > MAX_MANIFEST_BYTES:
        _fail("the shard manifest is not a bounded regular file")
    flags = os.O_RDONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    descriptor = os.open(path, flags)
    try:
        opened = os.fstat(descriptor)
        if not stat.S_ISREG(opened.st_mode) or (opened.st_dev, opened.st_ino, opened.st_size) != (
            metadata.st_dev,
            metadata.st_ino,
            metadata.st_size,
        ):
            _fail("the shard manifest changed identity before it could be read")
        chunks: list[bytes] = []
        remaining = MAX_MANIFEST_BYTES + 1
        while remaining:
            chunk = os.read(descriptor, min(remaining, 64 * 1024))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        content = b"".join(chunks)
    finally:
        os.close(descriptor)
    if len(content) > MAX_MANIFEST_BYTES:
        _fail("the shard manifest exceeds the bounded size")
    try:
        payload = json.loads(content.decode("utf-8"), object_pairs_hook=_strict_object)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ShardRunnerError("the shard manifest is malformed") from exc
    if not isinstance(payload, dict) or set(payload) != {
        "inventory_sha256",
        "modules",
        "schema_version",
        "shard_index",
        "test_count",
        "test_ids",
    }:
        _fail("the shard manifest has an unsupported shape")
    shard_index = payload.get("shard_index")
    modules = payload.get("modules")
    test_ids = payload.get("test_ids")
    test_count = payload.get("test_count")
    digest = payload.get("inventory_sha256")
    if payload.get("schema_version") != "1.0":
        _fail("the shard manifest uses an unsupported schema version")
    if type(shard_index) is not int or not 1 <= shard_index <= SHARD_COUNT:
        _fail("the shard manifest has an invalid shard index")
    if (
        not isinstance(modules, list)
        or not modules
        or any(
            not isinstance(module, str) or not MODULE_LABEL.fullmatch(module) for module in modules
        )
        or modules != sorted(set(modules))
    ):
        _fail("the shard manifest has an invalid module inventory")
    if (
        not isinstance(test_ids, list)
        or not test_ids
        or any(
            not isinstance(test_id, str)
            or len(test_id) > 512
            or any(ord(character) < 0x20 for character in test_id)
            for test_id in test_ids
        )
        or test_ids != sorted(set(test_ids))
    ):
        _fail("the shard manifest has an invalid test inventory")
    if type(test_count) is not int or test_count != len(test_ids):
        _fail("the shard manifest test count does not match its inventory")
    if not isinstance(digest, str) or not SHA256_HEX.fullmatch(digest):
        _fail("the shard manifest has an invalid inventory digest")
    selected_ids = tuple(test_ids)
    if digest != _inventory_digest(selected_ids):
        _fail("the shard manifest inventory digest does not match")
    if any(
        not any(test_id.startswith(f"{module}.") for module in modules) for test_id in selected_ids
    ):
        _fail("the shard manifest contains a test outside its module inventory")
    return shard_index, tuple(modules), selected_ids


def _drain_output(stream: BinaryIO, capture: _OutputCapture) -> None:
    try:
        while True:
            chunk = stream.read(8192)
            if not chunk:
                break
            capture.total_bytes += len(chunk)
            capture.digest.update(chunk)  # type: ignore[attr-defined]
            remaining = MAX_CAPTURE_BYTES - len(capture.retained)
            if remaining > 0:
                capture.retained.extend(chunk[:remaining])
    except (OSError, ValueError):
        capture.read_failed = True


def _stop_process_group(process: subprocess.Popen[bytes]) -> None:
    """Stop the worker's dedicated process group and its non-detached descendants."""

    if os.name == "nt":
        if process.poll() is None:
            try:
                process.send_signal(signal.CTRL_BREAK_EVENT)  # type: ignore[attr-defined]
                process.wait(timeout=PROCESS_STOP_GRACE_SECONDS)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    process.terminate()
                    process.wait(timeout=PROCESS_STOP_GRACE_SECONDS)
                except (OSError, subprocess.TimeoutExpired):
                    try:
                        process.kill()
                        process.wait(timeout=PROCESS_STOP_GRACE_SECONDS)
                    except (OSError, subprocess.TimeoutExpired):
                        return
        return
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except OSError:
        pass
    if process.poll() is None:
        try:
            process.wait(timeout=PROCESS_STOP_GRACE_SECONDS)
        except (OSError, subprocess.TimeoutExpired):
            pass
    # The leader can exit before a non-detached descendant. A final group kill
    # closes inherited output pipes for every process that remains in the group.
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except OSError:
        pass
    if process.poll() is None:
        try:
            process.wait(timeout=PROCESS_STOP_GRACE_SECONDS)
        except (OSError, subprocess.TimeoutExpired):
            return


def _run_bounded_process(
    command: list[str],
    *,
    environment: dict[str, str],
    timeout: float,
    registry: _ProcessRegistry | None = None,
) -> BoundedProcessResult:
    started = time.monotonic()
    selected_registry = registry or _ProcessRegistry()
    capture = _OutputCapture(hashlib.sha256(usedforsecurity=True), bytearray())
    try:
        process = subprocess.Popen(  # noqa: S603  # nosec B603
            command,
            cwd=REPOSITORY_ROOT,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            creationflags=(
                int(getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)) if os.name == "nt" else 0
            ),
            start_new_session=os.name != "nt",
        )
    except OSError:
        return BoundedProcessResult(
            returncode=1,
            timed_out=False,
            duration_seconds=time.monotonic() - started,
            output_bytes=0,
            output_digest=hashlib.sha256(b"", usedforsecurity=True).hexdigest(),
            retained_output=b"",
        )
    if process.stdout is None:
        _stop_process_group(process)
        _fail("the shard subprocess output pipe was unavailable")
    reader: threading.Thread | None = None
    registered = False
    timed_out = False
    try:
        registered_before_cancel = selected_registry.register(process)
        registered = True
        reader = threading.Thread(target=_drain_output, args=(process.stdout, capture), daemon=True)
        reader.start()
        if registered_before_cancel:
            try:
                process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                timed_out = True
    finally:
        # Even a successful test worker can leave a background child whose
        # output was redirected. Always close the dedicated process group.
        selected_registry.stop(process)
        if reader is not None:
            reader.join(timeout=PROCESS_STOP_GRACE_SECONDS)
        if registered:
            selected_registry.unregister(process)
    if reader is None or reader.is_alive() or capture.read_failed:
        returncode = 1
    else:
        returncode = process.returncode if process.returncode is not None else 1
    return BoundedProcessResult(
        returncode=returncode,
        timed_out=timed_out,
        duration_seconds=time.monotonic() - started,
        output_bytes=capture.total_bytes,
        output_digest=capture.digest.hexdigest(),  # type: ignore[attr-defined]
        retained_output=bytes(capture.retained),
    )


def _worker_environment(
    *,
    settings_module: str,
    shard_root: Path,
    coverage_path: Path,
) -> dict[str, str]:
    environment = {
        key: value for key, value in os.environ.items() if key in PASSTHROUGH_ENVIRONMENT
    }
    environment.update(
        {
            "CARE4_ALLOW_UNSAFE_BIND": "false",
            "CARE4_BUILD_ID": "care4-local-verification-shard",
            "CARE4_DATA_ROOT": str(shard_root / "data"),
            "CARE4_DEBUG": "false",
            "CARE4_NETWORK_DISABLED": "1",
            "CARE4_OPERATIONAL_MODE": "DEMO",
            "CARE4_ROUTINE_RECORDING_ENABLED": "false",
            "COVERAGE_FILE": str(coverage_path),
            "DJANGO_SETTINGS_MODULE": settings_module,
            "NO_COLOR": "1",
            "PIP_NO_INDEX": "1",
            "PYTHONHASHSEED": "0",
            "PYTHONNOUSERSITE": "1",
            "PYTHONPYCACHEPREFIX": str(shard_root / "pycache"),
            "TEMP": str(shard_root / "tmp"),
            "TMP": str(shard_root / "tmp"),
            "TMPDIR": str(shard_root / "tmp"),
        }
    )
    return environment


def _run_shard(
    plan: ShardPlan,
    *,
    settings_module: str,
    shard_root: Path,
    coverage_path: Path,
    registry: _ProcessRegistry,
) -> BoundedProcessResult:
    manifest_path = shard_root / "inventory.json"
    command = [
        sys.executable,
        "-m",
        "coverage",
        "run",
        str(SCRIPT_PATH),
        "--worker-manifest",
        str(manifest_path),
        f"--settings={settings_module}",
    ]
    return _run_bounded_process(
        command,
        environment=_worker_environment(
            settings_module=settings_module,
            shard_root=shard_root,
            coverage_path=coverage_path,
        ),
        timeout=SHARD_TIMEOUT_SECONDS,
        registry=registry,
    )


def _secure_coverage_snapshot(source: Path, destination: Path) -> None:
    """Copy one coverage database through no-follow descriptors into private state."""

    _repository_runtime_path(source, purpose="shard coverage data", allow_missing_final=False)
    source_metadata = source.lstat()
    if (
        not stat.S_ISREG(source_metadata.st_mode)
        or source_metadata.st_size <= 0
        or source_metadata.st_size > MAX_COVERAGE_BYTES
    ):
        _fail("a shard coverage result is missing, unsafe, empty, or oversized")
    _repository_runtime_path(
        destination, purpose="private coverage snapshot", allow_missing_final=True
    )
    if destination.exists():
        _fail("a private coverage snapshot unexpectedly exists")
    source_flags = os.O_RDONLY
    destination_flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        source_flags |= os.O_NOFOLLOW
        destination_flags |= os.O_NOFOLLOW
    source_descriptor: int | None = None
    destination_descriptor: int | None = None
    try:
        source_descriptor = os.open(source, source_flags)
        opened = os.fstat(source_descriptor)
        identity = (opened.st_dev, opened.st_ino, opened.st_size)
        expected_identity = (
            source_metadata.st_dev,
            source_metadata.st_ino,
            source_metadata.st_size,
        )
        if not stat.S_ISREG(opened.st_mode) or identity != expected_identity:
            _fail("a shard coverage result changed identity before secure copying")
        destination_descriptor = os.open(destination, destination_flags, 0o600)
        copied = 0
        while copied < source_metadata.st_size:
            chunk = os.read(
                source_descriptor,
                min(64 * 1024, source_metadata.st_size - copied),
            )
            if not chunk:
                _fail("a shard coverage result ended before its validated size")
            written = 0
            while written < len(chunk):
                count = os.write(destination_descriptor, chunk[written:])
                if count <= 0:
                    _fail("a private coverage snapshot could not be written completely")
                written += count
            copied += len(chunk)
        if os.read(source_descriptor, 1):
            _fail("a shard coverage result grew during secure copying")
        after = os.fstat(source_descriptor)
        if (
            (after.st_dev, after.st_ino, after.st_size) != expected_identity
            or after.st_mtime_ns != opened.st_mtime_ns
            or after.st_ctime_ns != opened.st_ctime_ns
        ):
            _fail("a shard coverage result changed during secure copying")
        os.fsync(destination_descriptor)
    except OSError as exc:
        raise ShardRunnerError("coverage data could not be copied safely") from exc
    finally:
        if source_descriptor is not None:
            os.close(source_descriptor)
        if destination_descriptor is not None:
            os.close(destination_descriptor)
    snapshot_metadata = destination.lstat()
    if (
        not stat.S_ISREG(snapshot_metadata.st_mode)
        or snapshot_metadata.st_size != source_metadata.st_size
    ):
        try:
            destination.unlink()
        except OSError:
            pass
        _fail("a private coverage snapshot failed its final integrity check")


def _combine_coverage(coverage_base: Path, shard_paths: tuple[Path, ...]) -> None:
    from coverage import CoverageData
    from coverage.exceptions import CoverageException

    if coverage_base.exists():
        _fail("combined coverage output unexpectedly exists before shard combination")
    temporary = coverage_base.with_name(f"{coverage_base.name}.combining")
    _repository_runtime_path(
        temporary, purpose="temporary combined coverage data", allow_missing_final=True
    )
    if temporary.exists():
        _fail("temporary combined coverage output unexpectedly exists")
    snapshots = tuple(
        coverage_base.with_name(f"{coverage_base.name}.snapshot-{index:02d}")
        for index, _path in enumerate(shard_paths, start=1)
    )
    combined: CoverageData | None = None
    try:
        try:
            for source, snapshot in zip(shard_paths, snapshots, strict=True):
                _secure_coverage_snapshot(source, snapshot)
            combined = CoverageData(basename=str(temporary))
            for snapshot in snapshots:
                shard = CoverageData(basename=str(snapshot))
                try:
                    shard.read()
                    if not shard.measured_files():
                        _fail("a shard coverage result contains no measured source files")
                    combined.update(shard)
                finally:
                    shard.close()
            combined.write()
            combined.close()
            combined = None
            temporary_metadata = temporary.lstat()
            if (
                not stat.S_ISREG(temporary_metadata.st_mode)
                or temporary_metadata.st_size > MAX_COVERAGE_BYTES
            ):
                _fail("temporary combined coverage data is missing, unsafe, or oversized")
            os.replace(temporary, coverage_base)
        except (CoverageException, OSError) as exc:
            raise ShardRunnerError("coverage data could not be combined safely") from exc
    finally:
        if combined is not None:
            combined.close()
        if temporary.exists():
            try:
                temporary.unlink()
            except OSError:
                pass
        for snapshot in snapshots:
            if snapshot.exists():
                try:
                    snapshot.unlink()
                except OSError:
                    pass
    _repository_runtime_path(
        coverage_base, purpose="combined coverage data", allow_missing_final=False
    )
    metadata = coverage_base.lstat()
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > MAX_COVERAGE_BYTES:
        _fail("combined coverage data is missing, unsafe, or oversized")
    if os.name != "nt":
        coverage_base.chmod(0o600)


def _worker_main(manifest_path: Path, settings_module: str) -> int:
    _index, modules, expected_ids = _read_manifest(manifest_path)
    os.environ["DJANGO_SETTINGS_MODULE"] = settings_module
    import django
    from django.test.runner import DiscoverRunner

    django.setup()

    class InventoryValidatingRunner(DiscoverRunner):
        captured_result: unittest.TestResult | None = None

        def build_suite(  # type: ignore[no-untyped-def]
            self,
            test_labels=None,
            **kwargs,  # noqa: ANN001
        ) -> unittest.TestSuite:
            suite = super().build_suite(test_labels, **kwargs)
            if _suite_test_ids(suite) != expected_ids:
                _fail("worker discovery no longer matches its signed-off shard inventory")
            return suite

        def run_suite(self, suite, **kwargs):  # type: ignore[no-untyped-def]
            result = super().run_suite(suite, **kwargs)
            self.captured_result = result
            return result

    runner = InventoryValidatingRunner(
        verbosity=1,
        interactive=False,
        buffer=True,
        failfast=False,
    )
    failures = runner.run_tests(list(modules))
    result = runner.captured_result
    if result is None:
        _fail("the Django runner returned without auditable execution evidence")
    failing_cases = [case for case, _traceback in (*result.failures, *result.errors)]
    failing_cases.extend(result.unexpectedSuccesses)
    all_failing_ids = sorted({case.id() for case in failing_cases})
    if any(test_id not in expected_ids for test_id in all_failing_ids):
        _fail("the Django runner reported a failure outside its shard inventory")
    retained_failing_ids = tuple(all_failing_ids[:16])
    receipt = ShardExecutionReceipt(
        index=_index,
        planned_tests=len(expected_ids),
        inventory_sha256=_inventory_digest(expected_ids),
        tests_run=result.testsRun,
        skipped=len(result.skipped),
        failures=len(result.failures),
        errors=len(result.errors),
        expected_failures=len(result.expectedFailures),
        unexpected_successes=len(result.unexpectedSuccesses),
        failing_test_ids=retained_failing_ids,
        failing_test_ids_truncated=len(retained_failing_ids) != len(all_failing_ids),
    )
    _write_completion_receipt(manifest_path.with_name(COMPLETION_RECEIPT_NAME), receipt)
    return 1 if failures else 0


def _bounded_retry_modules(plan: ShardPlan) -> tuple[list[str], bool]:
    selected: list[str] = []
    rendered_length = 0
    for module in plan.modules:
        additional = len(module.label) + (1 if selected else 0)
        if len(selected) >= 16 or rendered_length + additional > 1_200:
            return selected, True
        selected.append(module.label)
        rendered_length += additional
    return selected, False


def _emit_safe_metrics(
    *,
    inventory: tuple[TestModuleInventory, ...],
    plans: tuple[ShardPlan, ...],
    statuses: dict[int, str],
    receipts: dict[int, ShardExecutionReceipt | None],
) -> None:
    all_ids = tuple(sorted(test_id for module in inventory for test_id in module.test_ids))
    shard_metrics: list[dict[str, object]] = []
    for plan in plans:
        receipt = receipts[plan.index]
        retry_modules: list[str] = []
        retry_modules_truncated = False
        if statuses[plan.index] in {"FAIL", "TIMED_OUT"}:
            retry_modules, retry_modules_truncated = _bounded_retry_modules(plan)
        failing_test_ids = list(receipt.failing_test_ids[:4]) if receipt is not None else []
        shard_metrics.append(
            {
                "errors": receipt.errors if receipt is not None else None,
                "failing_test_ids": failing_test_ids,
                "failing_test_ids_truncated": (
                    (
                        receipt.failing_test_ids_truncated
                        or len(receipt.failing_test_ids) > len(failing_test_ids)
                    )
                    if receipt is not None
                    else False
                ),
                "failures": receipt.failures if receipt is not None else None,
                "index": plan.index,
                "planned_tests": plan.test_count,
                "retry_modules": retry_modules,
                "retry_modules_truncated": retry_modules_truncated,
                "skipped": receipt.skipped if receipt is not None else None,
                "status": statuses[plan.index],
                "tests_run": receipt.tests_run if receipt is not None else None,
                "unexpected_successes": (
                    receipt.unexpected_successes if receipt is not None else None
                ),
            }
        )
    payload = {
        "discovered_modules": len(inventory),
        "discovered_tests": len(all_ids),
        "inventory_sha256": _inventory_digest(all_ids),
        "receipt_count": sum(receipt is not None for receipt in receipts.values()),
        "schema_version": "1.0",
        "shards": shard_metrics,
        "skipped": sum(receipt.skipped for receipt in receipts.values() if receipt is not None),
        "tests_run": sum(receipt.tests_run for receipt in receipts.values() if receipt is not None),
    }
    rendered = json.dumps(
        payload,
        allow_nan=False,
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    )
    print(f"{SAFE_METRICS_PREFIX}{rendered}")


def run_sharded_suite(*, settings_module: str, shard_count: int) -> int:
    work_value = os.environ.get("CARE4_TEST_SHARD_ROOT")
    coverage_value = os.environ.get("COVERAGE_FILE")
    if not work_value or not coverage_value:
        _fail("the verifier did not provide private shard and coverage paths")
    work_root = _repository_runtime_path(
        Path(work_value), purpose="test shard root", allow_missing_final=True
    )
    coverage_base = _repository_runtime_path(
        Path(coverage_value), purpose="combined coverage data", allow_missing_final=True
    )
    if work_root.parent != coverage_base.parent:
        _fail("test shard and coverage outputs must share one verifier-owned parent")
    _make_private_directory(work_root)
    inventory_root = work_root / "inventory-data"
    _make_private_directory(inventory_root)
    if Path(os.environ.get("CARE4_DATA_ROOT", "")) != inventory_root:
        _fail("the coordinator inventory root does not match the verifier-owned path")
    os.environ["DJANGO_SETTINGS_MODULE"] = settings_module
    inventory = _discover_inventory(settings_module)
    plans = _partition_inventory(inventory, shard_count=shard_count)
    all_ids = tuple(sorted(test_id for module in inventory for test_id in module.test_ids))
    print(
        "PASS deterministic Django inventory: "
        f"{len(inventory)} module(s), {len(all_ids)} test(s), "
        f"SHA-256 {_inventory_digest(all_ids)}"
    )
    shard_roots: list[Path] = []
    coverage_paths: list[Path] = []
    for plan in plans:
        shard_root = work_root / f"shard-{plan.index:02d}"
        _make_private_directory(shard_root)
        _make_private_directory(shard_root / "data")
        _make_private_directory(shard_root / "data" / "test-runtime")
        _make_private_directory(shard_root / "tmp")
        coverage_path = coverage_base.with_name(f"{coverage_base.name}.shard-{plan.index:02d}")
        _repository_runtime_path(
            coverage_path, purpose="shard coverage data", allow_missing_final=True
        )
        if coverage_path.exists():
            _fail("shard coverage output already exists; refusing ambiguous reusable state")
        _write_manifest(shard_root / "inventory.json", plan)
        shard_roots.append(shard_root)
        coverage_paths.append(coverage_path)
    results: dict[int, BoundedProcessResult] = {}
    registry = _ProcessRegistry()
    futures = {}
    executor: ThreadPoolExecutor | None = None
    try:
        with _coordinator_interrupt_handlers(registry):
            executor = ThreadPoolExecutor(
                max_workers=min(MAX_CONCURRENT_SHARDS, shard_count),
                thread_name_prefix="care4-tests",
            )
            futures = {
                executor.submit(
                    _run_shard,
                    plan,
                    settings_module=settings_module,
                    shard_root=shard_roots[plan.index - 1],
                    coverage_path=coverage_paths[plan.index - 1],
                    registry=registry,
                ): plan
                for plan in plans
            }
            for future in as_completed(futures):
                plan = futures[future]
                try:
                    results[plan.index] = future.result()
                except Exception:
                    results[plan.index] = BoundedProcessResult(
                        returncode=1,
                        timed_out=False,
                        duration_seconds=0.0,
                        output_bytes=0,
                        output_digest=hashlib.sha256(b"", usedforsecurity=True).hexdigest(),
                        retained_output=b"",
                    )
    except BaseException:
        registry.cancel_and_stop_all()
        for future in futures:
            future.cancel()
        if executor is not None:
            executor.shutdown(wait=True, cancel_futures=True)
        raise
    else:
        if executor is not None:
            executor.shutdown(wait=True)
    timed_out = False
    failed = False
    statuses: dict[int, str] = {}
    receipts: dict[int, ShardExecutionReceipt | None] = {}
    for plan in plans:
        result = results[plan.index]
        receipt = _read_completion_receipt(
            shard_roots[plan.index - 1] / COMPLETION_RECEIPT_NAME, plan
        )
        receipts[plan.index] = receipt
        if result.timed_out:
            status = "TIMED_OUT"
            timed_out = True
        elif (
            result.returncode != 0
            or receipt is None
            or receipt.failures
            or receipt.errors
            or receipt.unexpected_successes
            or (receipt.tests_run < plan.test_count and not receipt.skipped)
        ):
            status = "FAIL"
            failed = True
        elif receipt.skipped or receipt.tests_run < plan.test_count:
            status = "SKIPPED"
        else:
            status = "PASS"
        statuses[plan.index] = status
        print(
            f"{status} Django shard {plan.index}/{SHARD_COUNT}: "
            f"{len(plan.modules)} module(s), {plan.test_count} test(s), "
            f"{result.duration_seconds:.3f}s, {result.output_bytes} output byte(s), "
            f"SHA-256 {result.output_digest}"
        )
    if timed_out:
        _emit_safe_metrics(
            inventory=inventory,
            plans=plans,
            statuses=statuses,
            receipts=receipts,
        )
        print("TIMED_OUT complete sharded Django suite; combined coverage was not published")
        return TIMEOUT_EXIT_CODE
    if failed:
        _emit_safe_metrics(
            inventory=inventory,
            plans=plans,
            statuses=statuses,
            receipts=receipts,
        )
        print("FAIL complete sharded Django suite; combined coverage was not published")
        return 1
    _combine_coverage(coverage_base, tuple(coverage_paths))
    _emit_safe_metrics(
        inventory=inventory,
        plans=plans,
        statuses=statuses,
        receipts=receipts,
    )
    skipped = sum(receipt.skipped for receipt in receipts.values() if receipt is not None)
    print(
        f"PASS complete sharded Django suite: {len(all_ids)} test(s) across "
        f"{len(inventory)} module(s) and {SHARD_COUNT} isolated worker(s); "
        f"{skipped} skip event(s) recorded"
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shards", type=int, choices=(SHARD_COUNT,), default=SHARD_COUNT)
    parser.add_argument(
        "--settings", choices=("care4.settings.test",), default="care4.settings.test"
    )
    parser.add_argument("--worker-manifest", type=Path, help=argparse.SUPPRESS)
    return parser


def main(argv: list[str] | None = None) -> int:
    arguments = build_parser().parse_args(argv)
    try:
        if arguments.worker_manifest is not None:
            return _worker_main(arguments.worker_manifest, arguments.settings)
        previous_umask = os.umask(0o077)
        try:
            return run_sharded_suite(
                settings_module=arguments.settings,
                shard_count=arguments.shards,
            )
        finally:
            os.umask(previous_umask)
    except ShardRunnerError as exc:
        print(f"FAIL sharded Django suite: {exc}", file=sys.stderr)
        return 1
    except CoordinatorSignal as exc:
        print(
            "FAIL sharded Django suite: terminated by operator signal; "
            "workers were stopped and no completion is claimed",
            file=sys.stderr,
        )
        return min(128 + exc.signum, 255)
    except KeyboardInterrupt:
        print("FAIL sharded Django suite: interrupted; no completion is claimed", file=sys.stderr)
        return 130
    except SystemExit:
        print(
            "FAIL sharded Django suite: unexpected early exit; no completion is claimed",
            file=sys.stderr,
        )
        return 1
    except Exception as exc:
        print(
            "FAIL sharded Django suite: safe bounded failure "
            f"({type(exc).__name__}); no completion is claimed",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
