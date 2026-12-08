"""Detect high-confidence secret literals and unsafe sensitive-data logging."""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from scripts._check_common import (
        REPO_ROOT,
        CheckInputError,
        Findings,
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
        iter_regular_files,
        read_text,
        relative_name,
        run,
    )

PRIVATE_KEY_MARKER = re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |ED25519 )?PRIVATE KEY-----")
AWS_ACCESS_KEY = re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b")
JWT_LITERAL = re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{8,}\b")
URL_CREDENTIALS = re.compile(r"https?://[^/\s:@]+:[^/\s@]+@")
EMAIL = re.compile(r"(?<![\w.+-])[\w.+-]+@([\w.-]+\.[A-Za-z]{2,})(?![\w.-])")
RESERVED_EMAIL_DOMAINS = {
    "example.com",
    "example.net",
    "example.org",
    "example.test",
    "example.invalid",
}

SECRET_IDENTIFIERS = {
    "access_token",
    "api_key",
    "csrf_token",
    "django_secret_key",
    "encryption_key",
    "master_key",
    "password",
    "passphrase",
    "private_key",
    "secret",
    "secret_key",
    "session_token",
    "token",
}
SENSITIVE_LOG_IDENTIFIERS = {
    "accommodation",
    "candidate_response",
    "care_detail",
    "consent_detail",
    "content",
    "email",
    "evidence",
    "exception",
    "exc",
    "file_content",
    "full_name",
    "media",
    "name",
    "passphrase",
    "password",
    "payload",
    "phone",
    "profile_text",
    "rationale",
    "raw_media",
    "recording",
    "request",
    "request_body",
    "response_text",
    "secret",
    "token",
    "transcript",
}
LOG_METHODS = {
    "critical",
    "debug",
    "error",
    "exception",
    "info",
    "log",
    "warning",
}
SAFE_EXTRA_FIELDS = {
    "action_code",
    "actor_uuid",
    "duration_bucket",
    "error_class",
    "error_code",
    "event",
    "object_uuid",
    "organization_uuid",
    "request_id",
    "result",
    "result_status",
    "route",
    "route_name",
    "safe_error_code",
}
TEXT_SUFFIXES = (
    ".cfg",
    ".css",
    ".env",
    ".html",
    ".ini",
    ".js",
    ".json",
    ".py",
    ".toml",
    ".yaml",
    ".yml",
)


def _dotted_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        prefix = _dotted_name(node.value)
        return f"{prefix}.{node.attr}" if prefix else node.attr
    return ""


def _identifier_parts(node: ast.AST) -> set[str]:
    identifiers: set[str] = set()
    for child in ast.walk(node):
        if isinstance(child, ast.Name):
            identifiers.add(child.id.casefold())
        elif isinstance(child, ast.Attribute):
            identifiers.add(child.attr.casefold())
    return identifiers


def _is_log_call(node: ast.Call) -> bool:
    dotted = _dotted_name(node.func).casefold()
    final = dotted.rsplit(".", maxsplit=1)[-1]
    if final not in LOG_METHODS:
        return False
    return (
        dotted.startswith("logging.")
        or dotted.startswith("logger.")
        or ".logger." in dotted
        or dotted.startswith("log.")
    )


def _has_sensitive_identifier(node: ast.AST) -> set[str]:
    return _identifier_parts(node) & SENSITIVE_LOG_IDENTIFIERS


def _check_extra_fields(path: Path, node: ast.Call, findings: Findings) -> None:
    for keyword in node.keywords:
        if keyword.arg != "extra":
            continue
        if not isinstance(keyword.value, ast.Dict):
            findings.error(
                f"{relative_name(path)}:{node.lineno} logging extra metadata is not a literal "
                "safe-field mapping"
            )
            continue
        for index, key in enumerate(keyword.value.keys):
            if not isinstance(key, ast.Constant) or not isinstance(key.value, str):
                findings.error(
                    f"{relative_name(path)}:{node.lineno} logging extra metadata has a "
                    "non-literal key"
                )
            elif key.value == "safe_metadata":
                metadata_value = keyword.value.values[index]
                if not isinstance(metadata_value, ast.Dict):
                    findings.error(
                        f"{relative_name(path)}:{node.lineno} safe_metadata is not a "
                        "literal mapping"
                    )
                    continue
                for inner_index, inner_key in enumerate(metadata_value.keys):
                    if (
                        not isinstance(inner_key, ast.Constant)
                        or not isinstance(inner_key.value, str)
                        or inner_key.value not in SAFE_EXTRA_FIELDS
                    ):
                        findings.error(
                            f"{relative_name(path)}:{node.lineno} safe_metadata contains "
                            "a non-approved field"
                        )
                        continue
                    unsafe = _has_sensitive_identifier(metadata_value.values[inner_index])
                    if unsafe:
                        findings.error(
                            f"{relative_name(path)}:{node.lineno} safe_metadata may contain "
                            "a sensitive value"
                        )
            elif key.value not in SAFE_EXTRA_FIELDS:
                findings.error(
                    f"{relative_name(path)}:{node.lineno} logs non-approved metadata field "
                    f"{key.value!r}"
                )


def _assigned_names(node: ast.Assign | ast.AnnAssign) -> list[str]:
    targets = node.targets if isinstance(node, ast.Assign) else [node.target]
    names: list[str] = []
    for target in targets:
        if isinstance(target, ast.Name):
            names.append(target.id.casefold())
        elif isinstance(target, ast.Attribute):
            names.append(target.attr.casefold())
    return names


def _check_python(path: Path, content: str, findings: Findings) -> bool:
    try:
        tree = ast.parse(content, filename=relative_name(path))
    except SyntaxError:
        findings.error(f"{relative_name(path)} cannot be parsed for log-policy checks")
        return False
    has_redaction_filter = False
    is_test_path = "tests" in path.parts or path.name.startswith("test_")
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            base_names = {_dotted_name(base).casefold() for base in node.bases}
            if "redact" in node.name.casefold() and any(
                name == "logging.filter" or name.endswith(".filter") for name in base_names
            ):
                has_redaction_filter = True
        elif isinstance(node, ast.Call) and _is_log_call(node):
            _check_extra_fields(path, node, findings)
            arguments = list(node.args[1:])
            arguments.extend(keyword.value for keyword in node.keywords if keyword.arg != "extra")
            if node.args and not (
                isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)
            ):
                arguments.append(node.args[0])
            for argument in arguments:
                unsafe = _has_sensitive_identifier(argument)
                if unsafe:
                    findings.error(
                        f"{relative_name(path)}:{node.lineno} may log sensitive value(s): "
                        f"{', '.join(sorted(unsafe))}"
                    )
        elif isinstance(node, ast.Call) and _dotted_name(node.func) == "print":
            for argument in node.args:
                unsafe = _has_sensitive_identifier(argument) & SECRET_IDENTIFIERS
                if unsafe:
                    findings.error(f"{relative_name(path)}:{node.lineno} may print secret material")
        elif isinstance(node, (ast.Assign, ast.AnnAssign)) and not is_test_path:
            value = node.value
            if not isinstance(value, ast.Constant) or not isinstance(value.value, str):
                continue
            assigned = set(_assigned_names(node)) & SECRET_IDENTIFIERS
            if assigned and value.value:
                findings.error(
                    f"{relative_name(path)}:{node.lineno} hard-codes a secret-like value"
                )
        elif isinstance(node, ast.Call):
            called = _dotted_name(node.func)
            if called in {"mark_safe", "django.utils.safestring.mark_safe"}:
                findings.error(
                    f"{relative_name(path)}:{node.lineno} bypasses template escaping with mark_safe"
                )
    return has_redaction_filter


def _check_text_literals(path: Path, content: str, findings: Findings) -> None:
    checks = (
        (PRIVATE_KEY_MARKER, "contains private-key material"),
        (AWS_ACCESS_KEY, "contains an access-key-shaped literal"),
        (JWT_LITERAL, "contains a token-shaped literal"),
        (URL_CREDENTIALS, "contains credentials embedded in a URL"),
    )
    for pattern, description in checks:
        if pattern.search(content):
            findings.error(f"{relative_name(path)} {description}")
    if path.suffix in {".py", ".json", ".yaml", ".yml"}:
        for match in EMAIL.finditer(content):
            domain = match.group(1).casefold().rstrip(".")
            if domain not in RESERVED_EMAIL_DOMAINS:
                findings.error(
                    f"{relative_name(path)} contains a non-reserved email-domain literal"
                )
                break
    if path.suffix == ".html":
        if re.search(r"\|\s*safe\b", content) or "{% autoescape off %}" in content:
            findings.error(f"{relative_name(path)} disables normal template autoescaping")


def _source_files(findings: Findings) -> list[Path]:
    files: list[Path] = []
    for root_name in (
        "care4",
        "apps",
        "scripts",
        "tests",
        "templates",
        "static",
        "ontology",
        "policies",
    ):
        root = REPO_ROOT / root_name
        if not root.exists():
            continue
        try:
            candidates = iter_regular_files(root, suffixes=TEXT_SUFFIXES)
        except CheckInputError as exc:
            findings.error(str(exc))
            continue
        for candidate in candidates:
            if candidate.name.startswith("check_") or candidate.name == "_check_common.py":
                continue
            files.append(candidate)
    for filename in ("manage.py", "pyproject.toml"):
        candidate = REPO_ROOT / filename
        if candidate.exists():
            files.append(candidate)
    return sorted(set(files), key=relative_name)


def main() -> int:
    findings = Findings()
    files = _source_files(findings)
    redaction_filter_found = False
    for path in files:
        try:
            content = read_text(path, maximum_bytes=2 * 1024 * 1024)
        except CheckInputError as exc:
            findings.error(str(exc))
            continue
        _check_text_literals(path, content, findings)
        if path.suffix == ".py":
            redaction_filter_found = (
                _check_python(path, content, findings) or redaction_filter_found
            )
    if not redaction_filter_found:
        findings.error("active Python code does not define a logging redaction filter")
    settings_path = REPO_ROOT / "care4/settings/base.py"
    try:
        settings_content = read_text(settings_path, maximum_bytes=512 * 1024)
    except CheckInputError as exc:
        findings.error(str(exc))
    else:
        if "care4.logging.RedactionFilter" not in settings_content:
            findings.error("Django logging configuration does not wire the redaction filter")
    return findings.report(
        "sensitive-literal and logging policy",
        passed_detail=f"{len(files)} active/source artifact files scanned",
    )


if __name__ == "__main__":
    run(main)
