"""Per-organization cryptographic audit-chain operations."""

from __future__ import annotations

import hashlib
import re
import threading
import uuid
from typing import Any

from django.db import transaction
from django.utils import timezone

from apps.organizations.models import Organization
from care4.json_tools import canonical_json_bytes

from .models import AuditEvent

GENESIS_HASH = "0" * 64
_SQLITE_APPEND_LOCK = threading.RLock()
_ACTION_CODE = re.compile(r"^[A-Za-z][A-Za-z0-9._]{0,79}$")
_OBJECT_TYPE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")
_POLICY_VERSION = re.compile(r"^[1-9][0-9]*\.[0-9]+(?:\.[0-9]+)?$")
_HASH = re.compile(r"^[a-f0-9]{64}$")
ALLOWED_RESULT_CODES = frozenset(
    {
        "SUCCESS",
        "DENIED",
        "VALIDATION_FAILED",
        "CONFLICT",
        "UNAVAILABLE",
        "PARTIAL_FAILURE",
        "TOMBSTONED",
    }
)


class AuditIntegrityError(RuntimeError):
    pass


def event_payload(event: AuditEvent | dict[str, Any]) -> dict[str, Any]:
    if isinstance(event, dict):
        return event
    return {
        "action_code": event.action_code,
        "actor_uuid": str(event.actor_uuid),
        "event_uuid": str(event.id),
        "object_type": event.object_type,
        "object_uuid": str(event.object_uuid),
        "occurred_at": event.occurred_at,
        "organization_uuid": str(event.organization_id),
        "policy_version": event.policy_version,
        "prior_hash": event.prior_hash,
        "result_code": event.result_code,
        "sequence": event.sequence,
        "version": event.version,
    }


def append_event(
    *,
    organization: Organization,
    actor_uuid: uuid.UUID,
    action_code: str,
    object_type: str,
    object_uuid: uuid.UUID,
    result_code: str,
    policy_version: str = "1.0",
) -> AuditEvent:
    if not isinstance(actor_uuid, uuid.UUID) or not isinstance(object_uuid, uuid.UUID):
        raise ValueError("Audit identifiers must be UUID values")
    if _ACTION_CODE.fullmatch(action_code) is None:
        raise ValueError("Invalid audit action code")
    if _OBJECT_TYPE.fullmatch(object_type) is None:
        raise ValueError("Invalid audit object type")
    if result_code not in ALLOWED_RESULT_CODES:
        raise ValueError("Invalid audit result code")
    if _POLICY_VERSION.fullmatch(policy_version) is None or len(policy_version) > 32:
        raise ValueError("Invalid audit policy or schema version")
    # SQLite does not implement SELECT ... FOR UPDATE. The local pilot is a
    # single-process deployment, so an in-process guard complements the
    # database uniqueness constraints and prevents two request threads from
    # deriving the same sequence/hash head. PostgreSQL still receives the row
    # lock below on the documented future deployment path.
    with _SQLITE_APPEND_LOCK, transaction.atomic():
        Organization.objects.select_for_update().get(id=organization.id)
        previous = (
            AuditEvent.objects.filter(organization=organization).order_by("-sequence").first()
        )
        sequence = 1 if previous is None else previous.sequence + 1
        prior_hash = GENESIS_HASH if previous is None else previous.event_hash
        event_id = uuid.uuid4()
        occurred_at = timezone.now()
        payload = {
            "action_code": action_code,
            "actor_uuid": str(actor_uuid),
            "event_uuid": str(event_id),
            "object_type": object_type,
            "object_uuid": str(object_uuid),
            "occurred_at": occurred_at,
            "organization_uuid": str(organization.id),
            "policy_version": policy_version,
            "prior_hash": prior_hash,
            "result_code": result_code,
            "sequence": sequence,
            "version": "1.0",
        }
        digest = hashlib.sha256(canonical_json_bytes(payload)).hexdigest()
        return AuditEvent.objects.create(
            id=event_id,
            organization=organization,
            sequence=sequence,
            occurred_at=occurred_at,
            actor_uuid=actor_uuid,
            action_code=action_code,
            object_type=object_type,
            object_uuid=object_uuid,
            policy_version=policy_version,
            prior_hash=prior_hash,
            event_hash=digest,
            result_code=result_code,
        )


def verify_chain(organization: Organization) -> dict[str, Any]:
    prior = GENESIS_HASH
    expected_sequence = 1
    seen_hashes: set[str] = set()
    errors: list[str] = []
    for event in AuditEvent.objects.filter(organization=organization).order_by("sequence"):
        if event.version != "1.0":
            errors.append(f"sequence {event.sequence}: unsupported event version")
        if event.organization_id != organization.id:
            errors.append(f"sequence {event.sequence}: organization mismatch")
        if _ACTION_CODE.fullmatch(event.action_code) is None:
            errors.append(f"sequence {event.sequence}: malformed action code")
        if _OBJECT_TYPE.fullmatch(event.object_type) is None:
            errors.append(f"sequence {event.sequence}: malformed object type")
        if event.result_code not in ALLOWED_RESULT_CODES:
            errors.append(f"sequence {event.sequence}: malformed result code")
        if (
            _POLICY_VERSION.fullmatch(event.policy_version) is None
            or len(event.policy_version) > 32
        ):
            errors.append(f"sequence {event.sequence}: malformed policy or schema version")
        if not timezone.is_aware(event.occurred_at) or event.occurred_at.utcoffset() is None:
            errors.append(f"sequence {event.sequence}: malformed timestamp")
        if _HASH.fullmatch(event.prior_hash) is None:
            errors.append(f"sequence {event.sequence}: malformed prior hash")
        if _HASH.fullmatch(event.event_hash) is None:
            errors.append(f"sequence {event.sequence}: malformed event hash")
        if event.sequence != expected_sequence:
            errors.append(f"sequence {event.sequence}: expected {expected_sequence}")
        if event.prior_hash != prior:
            errors.append(f"sequence {event.sequence}: prior hash mismatch")
        digest = hashlib.sha256(canonical_json_bytes(event_payload(event))).hexdigest()
        if digest != event.event_hash:
            errors.append(f"sequence {event.sequence}: event hash mismatch")
        if event.event_hash in seen_hashes:
            errors.append(f"sequence {event.sequence}: duplicate event hash")
        seen_hashes.add(event.event_hash)
        prior = event.event_hash
        expected_sequence += 1
    return {
        "organization_uuid": str(organization.id),
        "event_count": expected_sequence - 1,
        "valid": not errors,
        "errors": errors[:50],
        "guarantee": "application-level ordering and tamper evidence; not DBA-proof immutability",
    }
