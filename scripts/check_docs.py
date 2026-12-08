"""Check the required documentation set and its repository-internal links."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import unquote, urlsplit

if TYPE_CHECKING:
    from scripts._check_common import (
        REPO_ROOT,
        CheckInputError,
        Findings,
        assert_no_symlink,
        iter_regular_files,
        read_text,
        relative_name,
        run,
    )
else:
    from _check_common import (
        REPO_ROOT,
        CheckInputError,
        Findings,
        assert_no_symlink,
        iter_regular_files,
        read_text,
        relative_name,
        run,
    )

REQUIRED_DOCUMENTS = {
    "README.md",
    "NOTICE.md",
    "docs/accessibility/accessibility-target.md",
    "docs/accessibility/manual-test-checklist.md",
    "docs/architecture/data-flow.md",
    "docs/architecture/migration-and-postgresql-path.md",
    "docs/architecture/model-and-integration-boundaries.md",
    "docs/architecture/source-of-truth.md",
    "docs/architecture/system-overview.md",
    "docs/business/expansion-strategy.md",
    "docs/business/kill-criteria.md",
    "docs/business/market-model.md",
    "docs/business/moats-and-competition.md",
    "docs/business/pilot-metrics.md",
    "docs/business/pricing-and-go-to-market.md",
    "docs/business/validation-plan.md",
    "docs/clinical/profile-source-taxonomy.md",
    "docs/clinical/rubric-governance.md",
    "docs/clinical/scenario-governance.md",
    "docs/decisions/0001-local-first-django-monolith.md",
    "docs/decisions/0002-deterministic-rule-engine.md",
    "docs/decisions/0003-no-automated-employment-decision.md",
    "docs/decisions/0004-no-exact-voice-cloning.md",
    "docs/decisions/0005-encrypted-customer-controlled-vault.md",
    "docs/decisions/0006-browser-local-non-identifying-synthetic-speech.md",
    "docs/legal/deployment-review-gate.md",
    "docs/legal/regulatory-risk-register.md",
    "docs/operations/incident-response.md",
    "docs/operations/key-loss-and-recovery.md",
    "docs/operations/local-runbook.md",
    "docs/operations/retention-and-deletion-runbook.md",
    "docs/privacy/consent-retention-export-deletion.md",
    "docs/privacy/data-inventory.md",
    "docs/privacy/max-privacy-architecture.md",
    "docs/privacy/recording-boundaries.md",
    "docs/product/limitations.md",
    "docs/product/operational-modes.md",
    "docs/product/product-thesis.md",
    "docs/product/research-and-validation-roadmap.md",
    "docs/product/user-workflows.md",
    "docs/release/dependency-and-license-ledger.md",
    "docs/release/readiness-gates.md",
    "docs/security/cryptography-and-key-management.md",
    "docs/security/filesystem-and-upload-safety.md",
    "docs/security/logging-policy.md",
    "docs/security/threat-model.md",
    "docs/source/operator-vc-verdict-requirements.md",
}

FENCED_CODE = re.compile(r"```.*?```|~~~.*?~~~", flags=re.DOTALL)
INLINE_CODE = re.compile(r"`[^`\n]*`")
INLINE_LINK = re.compile(r"!?\[[^\]\n]*\]\(\s*(<[^>\n]+>|[^)\s]+)")
REFERENCE_LINK = re.compile(r"^\s*\[[^\]]+\]:\s*(<[^>]+>|\S+)", flags=re.MULTILINE)
HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$", flags=re.MULTILINE)
HTML_TAG = re.compile(r"<[^>]+>")
AFFIRMATIVE_PROHIBITED_CLAIM = re.compile(
    r"\bcare4\s+(?:is|is fully|has been)\s+"
    r"(?:hipaa compliant|production[- ]ready|clinically validated|psychometrically validated|"
    r"bias[- ]free|legally compliant)",
    flags=re.IGNORECASE,
)


def _without_code(markdown: str) -> str:
    return INLINE_CODE.sub("", FENCED_CODE.sub("", markdown))


def _heading_anchors(markdown: str) -> set[str]:
    anchors: set[str] = set()
    counts: dict[str, int] = {}
    for match in HEADING.finditer(_without_code(markdown)):
        heading = HTML_TAG.sub("", match.group(1)).strip().casefold()
        heading = re.sub(r"[^\w\- ]", "", heading, flags=re.UNICODE)
        base = re.sub(r"[\s]+", "-", heading).strip("-")
        if not base:
            continue
        occurrence = counts.get(base, 0)
        counts[base] = occurrence + 1
        anchors.add(base if occurrence == 0 else f"{base}-{occurrence}")
    return anchors


def _link_targets(markdown: str) -> list[str]:
    content = _without_code(markdown)
    targets = [match.group(1) for match in INLINE_LINK.finditer(content)]
    targets.extend(match.group(1) for match in REFERENCE_LINK.finditer(content))
    return targets


def _normalize_local_target(source: Path, raw_target: str) -> tuple[Path, str] | None:
    target = raw_target.strip()
    if target.startswith("<") and target.endswith(">"):
        target = target[1:-1]
    target = unquote(target)
    parsed = urlsplit(target)
    if parsed.scheme or parsed.netloc:
        return None
    if parsed.path.startswith("/"):
        return None
    if "\\" in parsed.path or "\x00" in parsed.path:
        raise CheckInputError(f"{relative_name(source)} has an unsafe internal link path")
    local_path = source if not parsed.path else source.parent / parsed.path
    normalized = Path(os.path.normpath(local_path))
    try:
        normalized.relative_to(REPO_ROOT)
    except ValueError as exc:
        raise CheckInputError(
            f"{relative_name(source)} has an internal link outside the repository"
        ) from exc
    return normalized, parsed.fragment.casefold()


def _check_link(
    source: Path,
    raw_target: str,
    headings: dict[Path, set[str]],
    findings: Findings,
) -> None:
    try:
        normalized = _normalize_local_target(source, raw_target)
    except CheckInputError as exc:
        findings.error(str(exc))
        return
    if normalized is None:
        return
    target_path, anchor = normalized
    try:
        assert_no_symlink(target_path)
    except CheckInputError:
        findings.error(
            f"{relative_name(source)} links to missing or unsafe path {relative_name(target_path)}"
        )
        return
    if not target_path.is_file():
        findings.error(f"{relative_name(source)} links to non-file {relative_name(target_path)}")
        return
    if anchor and target_path.suffix.casefold() == ".md":
        target_anchors = headings.get(target_path)
        if target_anchors is None:
            try:
                target_text = read_text(target_path, maximum_bytes=2 * 1024 * 1024)
            except CheckInputError as exc:
                findings.error(str(exc))
                return
            target_anchors = _heading_anchors(target_text)
            headings[target_path] = target_anchors
        if anchor not in target_anchors:
            findings.error(
                f"{relative_name(source)} links to missing anchor #{anchor} in "
                f"{relative_name(target_path)}"
            )


def _check_required_content(documents: dict[Path, str], findings: Findings) -> None:
    for relative in sorted(REQUIRED_DOCUMENTS):
        path = REPO_ROOT / relative
        content = documents.get(path)
        if content is None:
            findings.error(f"{relative} is missing")
            continue
        if len(content.strip()) < 120:
            findings.error(f"{relative} is not substantively populated")
        if relative != "NOTICE.md" and not HEADING.search(content):
            findings.error(f"{relative} has no Markdown heading")
    readme = documents.get(REPO_ROOT / "README.md", "").casefold()
    for required_phrase in (
        "bootstrap",
        "demo recipient a-104",
        "assignment discussion support",
        "signed assessment",
        "privacy export",
    ):
        if required_phrase not in readme:
            findings.error(f"README.md walkthrough omits {required_phrase!r}")
    notice = documents.get(REPO_ROOT / "NOTICE.md", "").casefold()
    if (
        "distribution" not in notice
        or "licensing terms" not in notice
        or "legal" not in notice
        or "commercial" not in notice
    ):
        findings.error("NOTICE.md does not state the required distribution restrictions")
    legal_register = documents.get(REPO_ROOT / "docs/legal/regulatory-risk-register.md", "")
    if "2026-07-26" not in legal_register:
        findings.error("regulatory risk register does not record build date 2026-07-26")


def main() -> int:
    findings = Findings()
    try:
        markdown_files = iter_regular_files(REPO_ROOT / "docs", suffixes=(".md",))
    except CheckInputError as exc:
        findings.error(str(exc))
        markdown_files = []
    for top_level in ("README.md", "NOTICE.md"):
        path = REPO_ROOT / top_level
        if path.exists():
            markdown_files.append(path)
    documents: dict[Path, str] = {}
    for path in sorted(set(markdown_files), key=relative_name):
        try:
            content = read_text(path, maximum_bytes=2 * 1024 * 1024)
        except CheckInputError as exc:
            findings.error(str(exc))
            continue
        documents[path] = content
        for line_number, line in enumerate(content.splitlines(), start=1):
            if AFFIRMATIVE_PROHIBITED_CLAIM.search(line) and not re.search(
                r"\b(?:not|never|no claim|cannot claim)\b", line, flags=re.IGNORECASE
            ):
                findings.error(
                    f"{relative_name(path)}:{line_number} makes an unsupported assurance"
                )
    _check_required_content(documents, findings)
    headings = {path: _heading_anchors(content) for path, content in documents.items()}
    for path, content in documents.items():
        for target in _link_targets(content):
            _check_link(path, target, headings, findings)
    return findings.report(
        "documentation completeness and internal links",
        passed_detail=f"{len(documents)} Markdown files checked",
    )


if __name__ == "__main__":
    run(main)
