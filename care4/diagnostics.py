"""Shared, non-secret operational diagnostics for CLI and UI."""

from __future__ import annotations

import importlib.metadata
import os
import platform
import stat
import sys
from pathlib import Path
from typing import Any

from django.conf import settings
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from care4.config import ConfigurationError, decode_master_key
from care4.json_tools import strict_json_loads, validate_repository_schema_health
from care4.runtime_support import RUNTIME_SUPPORT_POLICY, is_supported_python
from care4.safe_files import SafeFileError, read_bounded_regular_file

LOCAL_SYNTHETIC_SPEECH_ASSET = Path("static/js/local-synthetic-speech.js")
LOCAL_SYNTHETIC_SPEECH_CORE_ASSET = Path("static/js/synthetic-speech-core.js")
LOCAL_SYNTHETIC_SPEECH_TEMPLATE = Path("templates/simulations/session.html")
LOCAL_SYNTHETIC_SPEECH_CONTROLLER = "data-synthetic-speech-controller"


def _entry(code: str, status: str, detail: str) -> dict[str, str]:
    return {"code": code, "status": status, "detail": detail[:240]}


def _bounded_repository_text(relative_path: Path, *, maximum_bytes: int = 256 * 1024) -> str | None:
    try:
        return read_bounded_regular_file(
            trusted_root=Path(settings.BASE_DIR),
            relative_path=relative_path,
            maximum_bytes=maximum_bytes,
            purpose="Doctor repository asset",
        ).decode("utf-8", errors="strict")
    except (SafeFileError, UnicodeError):
        return None


def doctor_report() -> dict[str, Any]:
    checks: list[dict[str, str]] = []
    version = sys.version_info[:3]
    checks.append(
        _entry(
            "python",
            "PASS" if is_supported_python(version) else "FAIL",
            (
                f"{platform.python_version()}; canonical supported range "
                f"{RUNTIME_SUPPORT_POLICY.range_label}"
            ),
        )
    )
    dependencies = ("Django", "cryptography", "jsonschema", "argon2-cffi")
    missing: list[str] = []
    versions: list[str] = []
    for name in dependencies:
        try:
            versions.append(f"{name} {importlib.metadata.version(name)}")
        except importlib.metadata.PackageNotFoundError:
            missing.append(name)
    checks.append(
        _entry(
            "dependencies",
            "FAIL" if missing else "PASS",
            f"missing: {', '.join(missing)}" if missing else ", ".join(versions),
        )
    )
    settings_module = os.environ.get("DJANGO_SETTINGS_MODULE", "unknown")
    checks.append(_entry("configuration", "PASS", settings_module))
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
        checks.append(_entry("database", "PASS", "SQLite database is available"))
        executor = MigrationExecutor(connection)
        pending = executor.migration_plan(executor.loader.graph.leaf_nodes())
        checks.append(
            _entry(
                "migrations",
                "FAIL" if pending else "PASS",
                f"{len(pending)} pending migration(s)" if pending else "No pending migrations",
            )
        )
    except Exception as exc:  # safe class-only diagnostic
        checks.append(_entry("database", "FAIL", f"Database unavailable ({type(exc).__name__})"))
        checks.append(_entry("migrations", "FAIL", "Migration state unavailable"))
    data_root = Path(settings.DATA_ROOT)
    if data_root.exists() and not data_root.is_symlink():
        mode = stat.S_IMODE(data_root.stat().st_mode)
        secure = os.name == "nt" or mode & 0o077 == 0
        checks.append(
            _entry(
                "data_root_permissions",
                "PASS" if secure else "WARNING",
                f"mode {mode:04o}; restrictive permissions are platform-dependent",
            )
        )
    else:
        checks.append(_entry("data_root_permissions", "FAIL", "Data root missing or is a symlink"))
    try:
        decode_master_key(settings.CARE4_MASTER_KEY_V1)
        checks.append(_entry("master_key", "PASS", "Version 1 key is structurally valid"))
    except ConfigurationError as exc:
        checks.append(_entry("master_key", "FAIL", str(exc)))
    vault = Path(getattr(settings, "VAULT_ROOT", data_root / "vault"))
    checks.append(
        _entry(
            "vault",
            "PASS" if vault.is_dir() and not vault.is_symlink() else "FAIL",
            "Encrypted local vault is available" if vault.is_dir() else "Vault directory missing",
        )
    )
    checks.append(_entry("operational_mode", "PASS", settings.CARE4_OPERATIONAL_MODE))
    capabilities_by_code: dict[str, dict[str, Any]] = {}
    try:
        capabilities = strict_json_loads(
            read_bounded_regular_file(
                trusted_root=Path(settings.BASE_DIR),
                relative_path="policies/capabilities.v1.json",
                maximum_bytes=256 * 1024,
                purpose="Capability manifest",
                allow_empty=False,
            )
        )
        if not isinstance(capabilities, dict) or not isinstance(
            capabilities.get("capabilities"), list
        ):
            raise ValueError("invalid capability manifest")
        capabilities_by_code = {
            str(item["code"]): item
            for item in capabilities["capabilities"]
            if isinstance(item, dict) and isinstance(item.get("code"), str)
        }
        network_capability_codes = {
            "analytics",
            "external_http_clients",
            "remote_api_endpoints",
            "telemetry",
        }
        active_network = [
            item["code"]
            for item in capabilities["capabilities"]
            if isinstance(item, dict)
            and item.get("code") in network_capability_codes
            and item.get("status") == "ACTIVE_LOCAL"
        ]
        checks.append(
            _entry(
                "network_adapters",
                "FAIL" if active_network else "PASS",
                "No active network adapters",
            )
        )
    except Exception:
        checks.append(_entry("network_adapters", "FAIL", "Capability manifest unavailable"))

    speech_capability = capabilities_by_code.get("non_identifying_local_synthetic_speech", {})
    speech_asset = _bounded_repository_text(LOCAL_SYNTHETIC_SPEECH_ASSET)
    speech_core_asset = _bounded_repository_text(LOCAL_SYNTHETIC_SPEECH_CORE_ASSET)
    session_template = _bounded_repository_text(LOCAL_SYNTHETIC_SPEECH_TEMPLATE)
    speech_implementation_present = (
        speech_capability.get("status") == "ACTIVE_LOCAL"
        and speech_capability.get("active") is True
        and speech_capability.get("runtime_support") == "UNAVAILABLE_SERVER_SIDE"
        and speech_capability.get("fallback_capability") == "text_simulation"
        and speech_asset is not None
        and "speechSynthesis" in speech_asset
        and "SpeechSynthesisUtterance" in speech_asset
        and speech_core_asset is not None
        and "Care4SyntheticSpeechCore" in speech_core_asset
        and "Number.isSafeInteger" in speech_core_asset
        and "localService === true" in speech_core_asset
        and session_template is not None
        and LOCAL_SYNTHETIC_SPEECH_CONTROLLER in session_template
    )
    checks.append(
        _entry(
            "non_identifying_local_synthetic_speech",
            "PASS" if speech_implementation_present else "FAIL",
            (
                "ACTIVE_LOCAL opt-in browser core and controller implementation is present"
                if speech_implementation_present
                else "Canonical declaration, local asset, or controller marker is missing"
            ),
        )
    )
    checks.append(
        _entry(
            "local_synthetic_speech_runtime_support",
            "UNAVAILABLE",
            (
                "Browser speech support and installed local-only voice availability cannot "
                "be tested by this server-side doctor"
            ),
        )
    )
    text_fallback = capabilities_by_code.get("text_simulation", {})
    checks.append(
        _entry(
            "synthetic_speech_text_fallback",
            (
                "PASS"
                if text_fallback.get("status") == "ACTIVE_LOCAL"
                and text_fallback.get("active") is True
                else "FAIL"
            ),
            "ACTIVE_LOCAL text_simulation remains the complete visible interaction and fallback",
        )
    )

    prohibited_speech_capabilities = (
        "remote_text_to_speech",
        "care_recipient_raw_audio_playback_to_candidate",
        "generated_voice_export",
        "candidate_audio_capture",
        "candidate_voice_analysis",
    )
    for capability_code in prohibited_speech_capabilities:
        capability = capabilities_by_code.get(capability_code, {})
        prohibited = capability.get("status") == "PROHIBITED" and capability.get("active") is False
        checks.append(
            _entry(
                capability_code,
                "UNAVAILABLE" if prohibited else "FAIL",
                (
                    "PROHIBITED by canonical policy"
                    if prohibited
                    else "Canonical prohibited capability declaration is missing or invalid"
                ),
            )
        )
    exact_voice = capabilities_by_code.get("exact_voice_cloning", {})
    exact_voice_unverified = (
        exact_voice.get("status") == "FUTURE_REVIEW_REQUIRED" and exact_voice.get("active") is False
    )
    for code in ("candidate_microphone_capture", "local_speech_to_text"):
        capability = capabilities_by_code.get(code, {})
        active = (
            capability.get("status") == "ACTIVE_LOCAL"
            and capability.get("active") is True
            and capability.get("fallback_capability") == "text_simulation"
        )
        checks.append(
            _entry(
                code,
                "PASS" if active else "FAIL",
                "Opt-in C-201 loopback practice with a text fallback",
            )
        )
    candidate_media_codes = (
        "candidate_camera_capture",
        "candidate_audio_capture",
        "candidate_voice_analysis",
        "facial_analysis",
        "emotion_recognition",
        "accent_scoring",
        "voiceprint_creation",
    )
    candidate_media_prohibited = all(
        capabilities_by_code.get(code, {}).get("status") == "PROHIBITED"
        and capabilities_by_code.get(code, {}).get("active") is False
        for code in candidate_media_codes
    )
    checks.extend(
        [
            _entry(
                "external_models",
                "UNAVAILABLE",
                "Hosted services are disabled. Local speech uses the browser or a private worker.",
            ),
            _entry(
                "exact_voice_cloning",
                "UNAVAILABLE" if exact_voice_unverified else "FAIL",
                (
                    "My voice accepts two or six readings. Exact human fidelity is unverified."
                    if exact_voice_unverified
                    else "Canonical fidelity review status is missing or invalid"
                ),
            ),
            _entry(
                "candidate_media_analysis",
                "UNAVAILABLE" if candidate_media_prohibited else "FAIL",
                (
                    "Candidate audio, video, facial, vocal, and biometric analysis is PROHIBITED"
                    if candidate_media_prohibited
                    else "One or more candidate-media prohibitions are missing or invalid"
                ),
            ),
        ]
    )
    try:
        from apps.governance.audit import verify_chain
        from apps.organizations.models import Organization

        results = [verify_chain(org) for org in Organization.objects.all()]
        healthy = all(result["valid"] for result in results)
        checks.append(
            _entry(
                "audit_chain",
                "PASS" if healthy else "FAIL",
                f"{len(results)} organization chain(s) verified",
            )
        )
        from apps.care_profiles.models import CareRecipient

        demo_exists = CareRecipient.objects.filter(is_demo=True).exists()
        checks.append(
            _entry(
                "demonstration_data",
                "PASS" if demo_exists else "WARNING",
                "Synthetic demonstration data present" if demo_exists else "No demo data seeded",
            )
        )
    except Exception as exc:
        checks.append(_entry("audit_chain", "FAIL", f"Unavailable ({type(exc).__name__})"))
        checks.append(_entry("demonstration_data", "WARNING", "Database not ready"))
    try:
        schema_count, artifact_count = validate_repository_schema_health()
        checks.append(
            _entry(
                "schemas",
                "PASS",
                f"{schema_count} schemas and {artifact_count} canonical artifacts validated",
            )
        )
    except Exception as exc:
        checks.append(_entry("schemas", "FAIL", f"Schema error ({type(exc).__name__})"))
    try:
        from apps.care_profiles.services import enforce_media_retention

        callable(enforce_media_retention)
        checks.append(_entry("retention_command", "PASS", "Retention service is importable"))
    except Exception:
        checks.append(_entry("retention_command", "FAIL", "Retention service unavailable"))
    return {
        "schema_version": "1.0",
        "operational_mode": settings.CARE4_OPERATIONAL_MODE,
        "checks": checks,
        "overall": "FAIL" if any(item["status"] == "FAIL" for item in checks) else "PASS",
    }
