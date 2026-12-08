"""Strict JSON parsing, canonicalization, and schema validation."""

from __future__ import annotations

import json
import math
import unicodedata
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from django.conf import settings
from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource
from referencing.exceptions import Unresolvable

from care4.safe_files import (
    SafeFileError,
    list_bounded_directory_names,
    read_bounded_regular_file,
)


class StrictJsonError(ValueError):
    pass


def _object_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    output: dict[str, Any] = {}
    for key, value in pairs:
        normalized_key = _check_text(key, identifier=True)
        if normalized_key in output:
            raise StrictJsonError(f"Duplicate JSON key after Unicode normalization: {key}")
        output[normalized_key] = value
    return output


def _reject_constant(value: str) -> None:
    raise StrictJsonError(f"Non-finite number is not valid JSON: {value}")


def _check_text(value: str, *, identifier: bool = False) -> str:
    if any(0xD800 <= ord(char) <= 0xDFFF for char in value):
        raise StrictJsonError("Lone Unicode surrogates are not accepted")
    if "\x00" in value:
        raise StrictJsonError("NUL characters are not accepted")
    return unicodedata.normalize("NFC", value) if identifier else value


def _depth_and_text(value: Any, depth: int = 0) -> None:
    if depth > 32:
        raise StrictJsonError("JSON nesting exceeds 32 levels")
    if isinstance(value, str):
        _check_text(value)
    elif isinstance(value, dict):
        for key, child in value.items():
            _check_text(key, identifier=True)
            _depth_and_text(child, depth + 1)
    elif isinstance(value, list):
        for child in value:
            _depth_and_text(child, depth + 1)
    elif isinstance(value, float) and not math.isfinite(value):
        raise StrictJsonError("Non-finite numbers are not accepted")


def strict_json_loads(raw: bytes | str, *, max_bytes: int = 1_048_576) -> Any:
    if isinstance(raw, bytes):
        if len(raw) > max_bytes:
            raise StrictJsonError("JSON document exceeds the size limit")
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise StrictJsonError("JSON document is not valid UTF-8") from exc
    else:
        try:
            encoded = raw.encode("utf-8", errors="strict")
        except UnicodeEncodeError as exc:
            raise StrictJsonError("JSON document contains invalid Unicode") from exc
        if len(encoded) > max_bytes:
            raise StrictJsonError("JSON document exceeds the size limit")
        text = raw
    try:
        value = json.loads(
            text,
            object_pairs_hook=_object_pairs,
            parse_constant=_reject_constant,
            parse_float=Decimal,
        )
    except (json.JSONDecodeError, UnicodeEncodeError) as exc:
        raise StrictJsonError("Malformed JSON document") from exc
    _depth_and_text(value)
    return value


def _canonical_decimal_number(value: Decimal) -> int | float:
    if not value.is_finite():
        raise StrictJsonError("Canonical decimal numbers must be finite")
    if value == value.to_integral_value():
        return int(value)
    try:
        converted = float(value)
    except (OverflowError, ValueError) as exc:
        raise StrictJsonError("Decimal cannot be represented as a canonical JSON number") from exc
    if not math.isfinite(converted) or Decimal(str(converted)) != value.normalize():
        raise StrictJsonError("Decimal cannot be represented without precision loss")
    return converted


def _canonical_default(value: Any) -> Any:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            raise StrictJsonError("Canonical timestamps require an explicit timezone")
        utc = value.astimezone(UTC)
        return utc.isoformat(timespec="microseconds").replace("+00:00", "Z")
    if isinstance(value, Decimal):
        return _canonical_decimal_number(value)
    raise TypeError(f"Unsupported canonical JSON value: {type(value).__name__}")


def _normalize_canonical_keys(value: Any) -> Any:
    if isinstance(value, dict):
        normalized: dict[str, Any] = {}
        for key, child in value.items():
            if not isinstance(key, str):
                raise StrictJsonError("Canonical JSON object keys must be strings")
            normalized_key = _check_text(key, identifier=True)
            if normalized_key in normalized:
                raise StrictJsonError(
                    "Canonical JSON contains duplicate keys after Unicode normalization"
                )
            normalized[normalized_key] = _normalize_canonical_keys(child)
        return normalized
    if isinstance(value, list):
        return [_normalize_canonical_keys(child) for child in value]
    if isinstance(value, Decimal):
        return _canonical_decimal_number(value)
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def canonical_json_bytes(value: Any) -> bytes:
    _depth_and_text(value)
    normalized = _normalize_canonical_keys(value)
    try:
        encoded = json.dumps(
            normalized,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
            default=_canonical_default,
        )
    except (TypeError, ValueError, UnicodeEncodeError) as exc:
        raise StrictJsonError("Value cannot be canonically serialized") from exc
    return encoded.encode("utf-8")


def utc_timestamp(value: datetime) -> str:
    if value.tzinfo is None:
        raise StrictJsonError("UTC timestamps require timezone-aware datetime values")
    return value.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def schema_path(name: str) -> Path:
    if not name.replace("_", "").isalnum():
        raise StrictJsonError("Invalid schema name")
    return Path(settings.BASE_DIR) / "schemas" / "v1" / f"{name.replace('_', '-')}.schema.json"


def _repository_bytes(
    relative_path: str,
    *,
    maximum_bytes: int,
    purpose: str,
) -> bytes:
    try:
        return read_bounded_regular_file(
            trusted_root=Path(settings.BASE_DIR),
            relative_path=relative_path,
            maximum_bytes=maximum_bytes,
            purpose=purpose,
            allow_empty=False,
        )
    except SafeFileError as exc:
        raise StrictJsonError(f"{purpose} is unavailable or unsafe") from exc


def _schema_names() -> tuple[str, ...]:
    try:
        names = list_bounded_directory_names(
            trusted_root=Path(settings.BASE_DIR),
            relative_directory="schemas/v1",
            purpose="Versioned schema directory",
        )
    except SafeFileError as exc:
        raise StrictJsonError("Versioned schema directory is unavailable or unsafe") from exc
    return tuple(name for name in names if name.endswith(".schema.json"))


def local_schema_registry() -> Registry[Any]:
    """Build a closed registry so `$ref` resolution never reaches a network."""
    registry: Registry[Any] = Registry()
    for name in _schema_names():
        schema = strict_json_loads(
            _repository_bytes(
                f"schemas/v1/{name}",
                maximum_bytes=2_097_152,
                purpose="Versioned JSON schema",
            ),
            max_bytes=2_097_152,
        )
        if not isinstance(schema, dict):
            raise StrictJsonError(f"Schema is not an object: {name}")
        identifier = schema.get("$id")
        if not isinstance(identifier, str) or not identifier.startswith(
            "https://care4.local/schemas/v1/"
        ):
            raise StrictJsonError(f"Schema has an invalid local identifier: {name}")
        registry = registry.with_resource(identifier, Resource.from_contents(schema))
    return registry


def validate_schema(value: Any, name: str) -> None:
    path = schema_path(name)
    schema = strict_json_loads(
        _repository_bytes(
            path.relative_to(Path(settings.BASE_DIR)).as_posix(),
            maximum_bytes=2_097_152,
            purpose="Required JSON schema",
        ),
        max_bytes=2_097_152,
    )
    validator = Draft202012Validator(
        schema, format_checker=FormatChecker(), registry=local_schema_registry()
    )
    try:
        errors = sorted(validator.iter_errors(value), key=lambda item: list(item.path))
    except Unresolvable as exc:
        raise StrictJsonError("Schema contains an unknown or non-local reference") from exc
    if errors:
        first = errors[0]
        location = "/".join(str(part) for part in first.path) or "<root>"
        raise StrictJsonError(f"Schema validation failed at {location}: {first.message}")


def validate_repository_schema_health() -> tuple[int, int]:
    """Validate every local schema plus each canonical ontology/policy artifact."""
    schema_names = _schema_names()
    if not schema_names:
        raise StrictJsonError("No versioned schemas are available")
    local_schema_registry()
    for name in schema_names:
        schema = strict_json_loads(
            _repository_bytes(
                f"schemas/v1/{name}",
                maximum_bytes=2_097_152,
                purpose="Versioned JSON schema",
            ),
            max_bytes=2_097_152,
        )
        if not isinstance(schema, dict):
            raise StrictJsonError(f"Schema is not an object: {name}")
        Draft202012Validator.check_schema(schema)

    artifacts = (
        ("ontology/v1/scenario_ontology.json", "ontology_version"),
        ("ontology/v1/rubric.json", "rubric"),
        (
            "ontology/v1/speech_presentation_variants.json",
            "speech_presentation_variant",
        ),
        ("ontology/v1/training_modules.json", "training_module_catalog"),
        ("policies/build_manifest.v1.json", "build_manifest"),
        ("policies/capabilities.v1.json", "capability_manifest"),
        ("policies/data_inventory.v1.json", "data_inventory"),
        ("policies/runtime-support.v1.json", "runtime_support"),
        (
            "policies/speech-presentation-safety.v1.json",
            "speech_presentation_safety",
        ),
    )
    for relative_path, schema_name in artifacts:
        validate_schema(
            strict_json_loads(
                _repository_bytes(
                    relative_path,
                    maximum_bytes=4_194_304,
                    purpose="Canonical repository artifact",
                ),
                max_bytes=4_194_304,
            ),
            schema_name,
        )
    return len(schema_names), len(artifacts)
