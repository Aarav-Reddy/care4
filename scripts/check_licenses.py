"""Compare the exact lock with installed metadata and the dependency ledger."""

from __future__ import annotations

import re
from importlib import metadata
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from scripts._check_common import REPO_ROOT, Findings, read_text, run
else:
    from _check_common import REPO_ROOT, Findings, read_text, run

LOCK_PATH = REPO_ROOT / "requirements.lock.txt"
LEDGER_PATH = REPO_ROOT / "docs/release/dependency-and-license-ledger.md"
LOCK_LINE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==([^;\s]+)$")
URL = re.compile(r"https?://[^\s)>\]]+")

PROHIBITED_LICENSE_MARKERS = (
    "agpl",
    "gnu general public license",
    "gpl-",
    "sspl",
    "server side public license",
    "commons clause",
    "non-commercial",
    "noncommercial",
    "research-only",
    "research only",
    "proprietary",
)
PROHIBITED_LICENSE_EXPRESSION = re.compile(
    r"(?<![a-z])(?:agpl|gpl|sspl)(?:-|[^a-z]|$)", flags=re.IGNORECASE
)
ACCEPTABLE_LICENSE_MARKERS = (
    "mit",
    "bsd",
    "apache-2.0",
    "apache software license",
    "isc",
    "mpl-2.0",
    "mozilla public license 2.0",
    "psf-2.0",
    "python software foundation license",
    "unlicense",
    "0bsd",
)
REQUIRED_LEDGER_CONCEPTS = (
    "license",
    "version",
    "runtime",
    "development",
    "transitive",
    "network",
    "data",
    "review",
    "pypi.org",
)
LICENSE_FAMILY_MARKERS = {
    "apache-2.0": ("apache-2.0", "apache software license"),
    "bsd": ("bsd-2-clause", "bsd-3-clause", "bsd license", "bsd classifier"),
    "isc": ("isc",),
    "mit": ("mit-0", "mit license", "mit expression", "mit classifier", " mit "),
    "mpl-2.0": ("mpl-2.0", "mozilla public license 2.0"),
    "psf-2.0": ("psf-2.0", "python software foundation license"),
    "unlicense": ("unlicense", "0bsd"),
}


def canonical_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def parse_lock(findings: Findings) -> dict[str, tuple[str, str]]:
    try:
        content = read_text(LOCK_PATH, maximum_bytes=256 * 1024)
    except ValueError as exc:
        findings.error(str(exc))
        return {}
    locked: dict[str, tuple[str, str]] = {}
    for line_number, raw_line in enumerate(content.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        match = LOCK_LINE.fullmatch(line)
        if match is None:
            findings.error(f"requirements.lock.txt:{line_number} is not an exact name==version pin")
            continue
        display_name, version = match.groups()
        normalized = canonical_name(display_name)
        if normalized in locked:
            findings.error(
                f"requirements.lock.txt contains duplicate normalized package {normalized}"
            )
            continue
        locked[normalized] = (display_name, version)
    for found_url in URL.findall(content):
        normalized_url = found_url.rstrip(".,")
        if normalized_url != "https://pypi.org/simple":
            findings.error("requirements.lock.txt names a non-approved package index")
    if "https://pypi.org/simple" not in content:
        findings.error("requirements.lock.txt does not record the approved PyPI source index")
    if not locked:
        findings.error("requirements.lock.txt contains no exact package pins")
    return locked


def license_evidence(distribution: metadata.Distribution) -> str:
    def metadata_value(key: str) -> str:
        normalized_key = key.casefold().replace("-", "_")
        value = distribution.metadata.json.get(normalized_key, "")
        return value if isinstance(value, str) else ""

    values = [
        metadata_value("License-Expression"),
        metadata_value("License"),
    ]
    values.extend(
        classifier
        for classifier in distribution.metadata.get_all("Classifier", [])
        if classifier.startswith("License ::")
    )
    return " | ".join(value.strip() for value in values if value.strip())


def check_installed(locked: dict[str, tuple[str, str]], findings: Findings) -> dict[str, str]:
    evidence_by_package: dict[str, str] = {}
    for normalized, (display_name, expected_version) in sorted(locked.items()):
        try:
            distribution = metadata.distribution(display_name)
        except metadata.PackageNotFoundError:
            findings.error(f"locked package {display_name} is not installed")
            continue
        if distribution.version != expected_version:
            findings.error(f"installed {display_name} version does not match requirements.lock.txt")
        try:
            installed_name = distribution.metadata["Name"] or display_name
        except KeyError:
            installed_name = display_name
        if canonical_name(installed_name) != normalized:
            findings.error(f"installed metadata name does not match locked package {display_name}")
        evidence = license_evidence(distribution)
        evidence_by_package[normalized] = evidence
        lowered = evidence.casefold()
        if any(
            marker in lowered for marker in PROHIBITED_LICENSE_MARKERS
        ) or PROHIBITED_LICENSE_EXPRESSION.search(lowered):
            findings.error(f"{display_name} metadata reports a prohibited license marker")
        elif not evidence:
            findings.warning(f"{display_name} has no declared license metadata")
        elif not any(marker in lowered for marker in ACCEPTABLE_LICENSE_MARKERS):
            findings.warning(f"{display_name} license metadata requires manual review")
    installed_names = {
        canonical_name(name)
        for distribution in metadata.distributions()
        if isinstance((name := distribution.metadata.json.get("name")), str)
    }
    for package_name in sorted(installed_names - set(locked) - {"pip"}):
        findings.error(f"installed package {package_name} is absent from requirements.lock.txt")
    return evidence_by_package


def _ledger_lines(content: str) -> list[str]:
    return [line.casefold() for line in content.splitlines() if line.strip()]


def _license_families(evidence: str) -> set[str]:
    padded = f" {evidence.casefold()} "
    return {
        family
        for family, markers in LICENSE_FAMILY_MARKERS.items()
        if any(marker in padded for marker in markers)
    }


def check_ledger(
    locked: dict[str, tuple[str, str]],
    license_by_package: dict[str, str],
    findings: Findings,
) -> None:
    try:
        content = read_text(LEDGER_PATH, maximum_bytes=512 * 1024)
    except ValueError as exc:
        findings.error(str(exc))
        return
    lowered = content.casefold()
    for concept in REQUIRED_LEDGER_CONCEPTS:
        if concept not in lowered:
            findings.error(f"dependency ledger does not address {concept!r}")
    ledger_lines = _ledger_lines(content)
    for normalized, (display_name, version) in sorted(locked.items()):
        package_pattern = re.escape(normalized).replace(r"\-", r"[-_.]+")
        matching_lines = [
            line
            for line in ledger_lines
            if re.search(rf"(?<![a-z0-9]){package_pattern}(?![a-z0-9])", line)
            and version.casefold() in line
        ]
        if not matching_lines:
            findings.error(
                f"dependency ledger omits exact resolved entry {display_name}=={version}"
            )
            continue
        evidence = license_by_package.get(normalized, "")
        if evidence:
            metadata_families = _license_families(evidence)
            ledger_families = _license_families(" ".join(matching_lines))
            if metadata_families and not metadata_families & ledger_families:
                findings.error(
                    f"dependency ledger license for {display_name} differs from installed metadata"
                )
    if "not legal advice" not in lowered and "not a legal opinion" not in lowered:
        findings.error("dependency ledger must state that its scan is not legal advice")


def main() -> int:
    findings = Findings()
    locked = parse_lock(findings)
    license_by_package = check_installed(locked, findings)
    check_ledger(locked, license_by_package, findings)
    return findings.report(
        "dependency and license policy",
        passed_detail=f"{len(locked)} exact package pins checked",
    )


if __name__ == "__main__":
    run(main)
