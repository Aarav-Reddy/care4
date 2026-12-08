"""Execute syntax and behavior checks for active repository JavaScript.

This checker uses only Python's standard library and Node's built-in syntax
checker/test runner. It never invokes npm and provides no network input.
"""

from __future__ import annotations

import os
import shlex
import shutil
import stat

# Security: only the located local Node executable is invoked with fixed argument arrays,
# a minimal environment, bounded inputs, and explicit timeouts.
import subprocess  # noqa: S404  # nosec B404
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

REPO_ROOT = Path(__file__).absolute().parent.parent
STATIC_JS_ROOT = REPO_ROOT / "static" / "js"
NODE_TEST_ROOT = REPO_ROOT / "tests" / "js"
SYNTAX_TIMEOUT_SECONDS = 30
BEHAVIOR_TIMEOUT_SECONDS = 180
MAX_FAILURE_OUTPUT_BYTES = 32_000
NODE_UNAVAILABLE_EXIT = 2

Runner = Callable[..., subprocess.CompletedProcess[bytes]]
ALLOWED_ENVIRONMENT_KEYS = (
    "COMSPEC",
    "LANG",
    "LC_ALL",
    "PATH",
    "PATHEXT",
    "SYSTEMROOT",
    "TEMP",
    "TMP",
    "TMPDIR",
    "TZ",
    "WINDIR",
)


def _display(command: Sequence[str], *, repository_root: Path) -> str:
    rendered: list[str] = []
    for argument in command:
        try:
            rendered.append(Path(argument).relative_to(repository_root).as_posix())
        except (ValueError, OSError):
            rendered.append(argument)
    return shlex.join(rendered)


def _node_environment() -> dict[str, str]:
    environment = {key: os.environ[key] for key in ALLOWED_ENVIRONMENT_KEYS if key in os.environ}
    environment.update(
        {
            "CI": "1",
            "NO_COLOR": "1",
            "NODE_NO_WARNINGS": "1",
        }
    )
    return environment


def _regular_files(root: Path, pattern: str) -> list[Path]:
    inventory_root = root.parent.parent
    root_label = root.relative_to(inventory_root).as_posix()
    if root.is_symlink() or not root.is_dir():
        raise ValueError(f"{root_label} must be a non-symlink directory")
    files: list[Path] = []
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise ValueError(f"{path.relative_to(inventory_root).as_posix()} must not be a symlink")
        metadata = path.stat()
        if stat.S_ISREG(metadata.st_mode) and path.match(pattern):
            files.append(path)
    return files


def _run(
    command: list[str],
    *,
    repository_root: Path,
    timeout: int,
    runner: Runner,
) -> bool:
    display = _display(command, repository_root=repository_root)
    print(f"RUN {display}")
    try:
        result = runner(
            command,
            cwd=repository_root,
            env=_node_environment(),
            capture_output=True,
            check=False,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        print(f"TIMED OUT {display}")
        return False
    except OSError as exc:
        print(f"FAIL {display}: {type(exc).__name__}")
        return False
    if result.returncode == 0:
        print(f"PASS {display}")
        return True
    print(f"FAIL {display}: exit {result.returncode}")
    failure_output = (result.stdout + result.stderr)[:MAX_FAILURE_OUTPUT_BYTES]
    if failure_output:
        print(failure_output.decode("utf-8", errors="replace").rstrip())
    return False


def check_browser_javascript(
    *,
    repository_root: Path = REPO_ROOT,
    node_path: str | None = None,
    runner: Runner = subprocess.run,
) -> int:
    """Return 0 on pass, 1 on failure, or 2 when Node is unavailable."""

    selected_node = node_path or shutil.which("node")
    if selected_node is None:
        print("UNAVAILABLE browser JavaScript verification: Node was not found")
        return NODE_UNAVAILABLE_EXIT
    try:
        javascript = _regular_files(repository_root / "static" / "js", "*.js")
        test_directory = repository_root / "tests" / "js"
        tests = _regular_files(test_directory, "*.test.js") + _regular_files(
            test_directory, "*.test.mjs"
        )
    except (OSError, ValueError) as exc:
        print(f"FAIL browser JavaScript inventory: {exc}")
        return 1
    if not javascript:
        print("FAIL browser JavaScript inventory: no active JavaScript files")
        return 1
    if not tests:
        print("FAIL browser JavaScript inventory: no Node behavioral tests")
        return 1

    passed = True
    for path in javascript:
        passed = (
            _run(
                [selected_node, "--check", str(path)],
                repository_root=repository_root,
                timeout=SYNTAX_TIMEOUT_SECONDS,
                runner=runner,
            )
            and passed
        )
    passed = (
        _run(
            [selected_node, "--test", *(str(path) for path in tests)],
            repository_root=repository_root,
            timeout=BEHAVIOR_TIMEOUT_SECONDS,
            runner=runner,
        )
        and passed
    )
    if passed:
        print(
            "PASS browser JavaScript verification: "
            f"{len(javascript)} syntax check(s), {len(tests)} behavioral suite(s)"
        )
        return 0
    print("FAIL browser JavaScript verification")
    return 1


if __name__ == "__main__":
    sys.exit(check_browser_javascript())
