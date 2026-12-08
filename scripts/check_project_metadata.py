"""Validate repository-run metadata without claiming a Python distribution package."""

from __future__ import annotations

import re
import sys
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING, Any

_REPOSITORY_IMPORT_ROOT = Path(__file__).absolute().parent.parent
if str(_REPOSITORY_IMPORT_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPOSITORY_IMPORT_ROOT))

from care4.runtime_support import (  # noqa: E402
    RuntimeSupportError,
    load_runtime_support_policy,
)

if TYPE_CHECKING or __package__:
    from scripts._check_common import REPO_ROOT, Findings, read_text, run
else:
    from _check_common import REPO_ROOT, Findings, read_text, run

PYPROJECT_PATH = REPO_ROOT / "pyproject.toml"
RUNTIME_POLICY_PATH = REPO_ROOT / "policies" / "runtime-support.v1.json"
RUNTIME_DOCUMENTS = (
    REPO_ROOT / "README.md",
    REPO_ROOT / "docs" / "operations" / "local-runbook.md",
)
REQUIREMENTS_PATH = REPO_ROOT / "requirements.in"
DEVELOPMENT_REQUIREMENTS_PATH = REPO_ROOT / "requirements-dev.in"
LOCK_PATH = REPO_ROOT / "requirements.lock.txt"
LEDGER_PATH = REPO_ROOT / "docs" / "release" / "dependency-and-license-ledger.md"
NOTICE_PATH = REPO_ROOT / "NOTICE.md"
REQUIREMENT = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[A-Za-z0-9_,.-]+\])?[<>=!~].+$")
PYTHON_SUPPORT_CLAIM = re.compile(
    r"\bPython\s+(?P<version>[0-9]+\.[0-9]+)\s+"
    r"(?:is|are|remains)\s+(?P<status>supported|unsupported)\b",
    flags=re.IGNORECASE,
)


def _mapping(value: object, *, context: str, findings: Findings) -> dict[str, Any]:
    if not isinstance(value, dict):
        findings.error(f"{context} must be a TOML table")
        return {}
    return value


def check_pyproject(path: Path, findings: Findings) -> None:
    """Reject distribution claims and validate only the repository tool configuration."""

    try:
        content = read_text(path, maximum_bytes=256 * 1024)
        parsed = tomllib.loads(content)
    except (ValueError, tomllib.TOMLDecodeError) as exc:
        findings.error(f"pyproject.toml is unavailable or malformed ({type(exc).__name__})")
        return
    if "build-system" in parsed:
        findings.error("pyproject.toml must not declare a package build backend")
    if "project" in parsed:
        findings.error("pyproject.toml must not declare unauthorized distribution metadata")
    unknown = set(parsed) - {"tool"}
    if unknown:
        findings.error("pyproject.toml contains an unauthorized top-level table")
    tool = _mapping(parsed.get("tool"), context="pyproject.toml [tool]", findings=findings)
    required_tools = {"ruff", "mypy", "django-stubs", "coverage"}
    missing = required_tools - set(tool)
    if missing:
        findings.error("pyproject.toml is missing required tool configuration")
    ruff = _mapping(tool.get("ruff"), context="[tool.ruff]", findings=findings)
    if ruff.get("target-version") != "py311":
        findings.error("Ruff syntax-analysis target must remain Python 3.11")
    line_length = ruff.get("line-length")
    if (
        isinstance(line_length, bool)
        or not isinstance(line_length, int)
        or not 80 <= line_length <= 120
    ):
        findings.error("Ruff line-length must be an integer from 80 through 120")
    ruff_lint = _mapping(ruff.get("lint"), context="[tool.ruff.lint]", findings=findings)
    if not isinstance(ruff_lint.get("select"), list) or not all(
        isinstance(value, str) and value for value in ruff_lint.get("select", [])
    ):
        findings.error("Ruff lint select must be a non-empty string array")
    mypy = _mapping(tool.get("mypy"), context="[tool.mypy]", findings=findings)
    if mypy.get("python_version") != "3.11":
        findings.error("mypy syntax-analysis target must remain Python 3.11")
    if mypy.get("strict") is not True or not isinstance(mypy.get("plugins"), list):
        findings.error("mypy must retain strict mode and an explicit plugin array")
    django_stubs = _mapping(
        tool.get("django-stubs"),
        context="[tool.django-stubs]",
        findings=findings,
    )
    if django_stubs.get("django_settings_module") != "care4.settings.test":
        findings.error("django-stubs must use the isolated test settings")
    coverage = _mapping(tool.get("coverage"), context="[tool.coverage]", findings=findings)
    coverage_run = _mapping(
        coverage.get("run"),
        context="[tool.coverage.run]",
        findings=findings,
    )
    if coverage_run.get("branch") is not True or coverage_run.get("source") != [
        "care4",
        "apps",
        "scripts",
    ]:
        findings.error("coverage run must retain branch coverage for care4, apps, and scripts")
    report = _mapping(
        coverage.get("report"),
        context="[tool.coverage.report]",
        findings=findings,
    )
    threshold = report.get("fail_under")
    if isinstance(threshold, bool) or not isinstance(threshold, int) or threshold < 80:
        findings.error("coverage fail_under must remain at least 80")


def _direct_requirement_names(path: Path, findings: Findings) -> set[str]:
    try:
        content = read_text(path, maximum_bytes=64 * 1024)
    except ValueError as exc:
        findings.error(str(exc))
        return set()
    names: set[str] = set()
    for line_number, raw in enumerate(content.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("-r "):
            if path != DEVELOPMENT_REQUIREMENTS_PATH or line != "-r requirements.in":
                findings.error(f"{path.name}:{line_number} has an unauthorized include")
            continue
        match = REQUIREMENT.fullmatch(line)
        if match is None:
            findings.error(f"{path.name}:{line_number} is not a bounded direct requirement")
            continue
        normalized = re.sub(r"[-_.]+", "-", match.group(1)).casefold()
        if normalized in names:
            findings.error(f"{path.name} repeats direct requirement {normalized}")
        names.add(normalized)
    if not names:
        findings.error(f"{path.name} contains no direct requirements")
    return names


def check_dependency_sources(findings: Findings) -> None:
    runtime = _direct_requirement_names(REQUIREMENTS_PATH, findings)
    development = _direct_requirement_names(DEVELOPMENT_REQUIREMENTS_PATH, findings)
    for required_path in (LOCK_PATH, LEDGER_PATH):
        if required_path.is_symlink() or not required_path.is_file():
            findings.error(f"{required_path.relative_to(REPO_ROOT).as_posix()} is missing")
    try:
        ledger = read_text(LEDGER_PATH, maximum_bytes=512 * 1024).casefold()
    except ValueError as exc:
        findings.error(str(exc))
        return
    for name in sorted(runtime | development):
        pattern = re.escape(name).replace(r"\-", r"[-_.]+")
        if re.search(rf"(?<![a-z0-9]){pattern}(?![a-z0-9])", ledger) is None:
            findings.error(f"dependency ledger omits direct requirement {name}")
    if (
        "requirements.in" not in ledger
        or "requirements-dev.in" not in ledger
        or "repository-run" not in ledger
    ):
        findings.error("dependency ledger does not identify canonical repository-run sources")


def check_runtime_policy_and_docs(findings: Findings) -> None:
    try:
        policy = load_runtime_support_policy(RUNTIME_POLICY_PATH)
    except RuntimeSupportError as exc:
        findings.error(f"runtime-support policy is invalid: {exc}")
        return
    expected_versions = policy.supported_minor_versions
    supported_names = [f"Python {version}" for version in expected_versions]
    supported_statements = (
        {supported_names[0]}
        if len(supported_names) == 1
        else {
            f"{', '.join(supported_names[:-1])}, and {supported_names[-1]}",
            f"{', '.join(supported_names[:-1])}, or {supported_names[-1]}",
        }
    )
    lower_boundary = (
        f"{policy.minimum[0]}.{policy.minimum[1] - 1}" if policy.minimum[1] > 0 else None
    )
    upper_boundary = ".".join(str(item) for item in policy.maximum_exclusive)
    unsupported_statement = (
        f"Python {lower_boundary} and Python {upper_boundary} are unsupported"
        if lower_boundary is not None
        else f"Python {upper_boundary} is unsupported"
    )
    allowed = frozenset(expected_versions)
    for path in RUNTIME_DOCUMENTS:
        try:
            content = read_text(path, maximum_bytes=512 * 1024)
        except ValueError as exc:
            findings.error(str(exc))
            continue
        normalized = re.sub(r"\s+", " ", content)
        if "policies/runtime-support.v1.json" not in content:
            findings.error(f"{path.relative_to(REPO_ROOT)} omits the canonical runtime policy")
        for version in expected_versions:
            if f"Python {version}" not in content:
                findings.error(f"{path.relative_to(REPO_ROOT)} omits supported Python {version}")
        if not any(statement in normalized for statement in supported_statements):
            findings.error(
                f"{path.relative_to(REPO_ROOT)} does not state the canonical supported range"
            )
        if unsupported_statement not in normalized:
            findings.error(
                f"{path.relative_to(REPO_ROOT)} does not state the reviewed unsupported boundaries"
            )
        for claim in PYTHON_SUPPORT_CLAIM.finditer(normalized):
            version = claim.group("version")
            status = claim.group("status").casefold()
            if status == "supported" and version not in allowed:
                findings.error(
                    f"{path.relative_to(REPO_ROOT)} contradicts policy by supporting "
                    f"Python {version}"
                )
            if status == "unsupported" and version in allowed:
                findings.error(
                    f"{path.relative_to(REPO_ROOT)} contradicts policy by rejecting "
                    f"Python {version}"
                )


def check_notice(findings: Findings) -> None:
    try:
        notice = read_text(NOTICE_PATH, maximum_bytes=256 * 1024).casefold()
    except ValueError as exc:
        findings.error(str(exc))
        return
    required = (
        "distribution and licensing terms",
        "have not been selected",
        "do not redistribute",
    )
    if any(phrase not in notice for phrase in required):
        findings.error("NOTICE.md no longer states that distribution terms remain unselected")


def main() -> int:
    findings = Findings()
    check_pyproject(PYPROJECT_PATH, findings)
    check_dependency_sources(findings)
    check_runtime_policy_and_docs(findings)
    check_notice(findings)
    return findings.report(
        "project metadata",
        passed_detail=(
            "repository-run configuration has no package build claim; "
            "runtime and dependency sources agree"
        ),
    )


if __name__ == "__main__":
    run(main)
