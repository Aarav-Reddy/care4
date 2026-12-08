"""Bounded structured logging without sensitive request content."""

from __future__ import annotations

import json
import logging
from typing import Any

SAFE_KEYS = frozenset(
    {
        "request_id",
        "route",
        "result",
        "duration_bucket",
        "actor_uuid",
        "organization_uuid",
        "object_uuid",
        "error_class",
        "safe_error_code",
    }
)
REDACT_KEYS = frozenset(
    {
        "password",
        "token",
        "secret",
        "key",
        "email",
        "name",
        "body",
        "payload",
        "response",
        "profile",
        "rationale",
        "evidence",
        "accommodation",
    }
)


class SafeJsonFormatter(logging.Formatter):
    """Serialize a fixed safe event vocabulary."""

    def format(self, record: logging.LogRecord) -> str:
        event: dict[str, Any] = {
            "level": record.levelname,
            "logger": record.name[:80],
            "message": record.getMessage()[:240],
        }
        metadata = getattr(record, "safe_metadata", {})
        if isinstance(metadata, dict):
            for key, value in metadata.items():
                if key in SAFE_KEYS and key not in REDACT_KEYS:
                    event[key] = str(value)[:128]
        if record.exc_info:
            exception_type = record.exc_info[0]
            if exception_type is not None:
                event["error_class"] = exception_type.__name__
        return json.dumps(event, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


class RedactionFilter(logging.Filter):
    """Fail closed: ordinary log messages become a stable event code."""

    def filter(self, record: logging.LogRecord) -> bool:
        safe_event_code = getattr(record, "safe_event_code", None)
        if not isinstance(safe_event_code, str) or not safe_event_code:
            safe_event_code = "event.redacted"
        record.msg = safe_event_code[:80]
        record.args = ()
        for key in REDACT_KEYS:
            if hasattr(record, key):
                setattr(record, key, "[REDACTED]")
        return True
