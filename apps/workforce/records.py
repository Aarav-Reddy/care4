"""Linkage-checked access to encrypted workforce records."""

from __future__ import annotations

from typing import Any, cast

from django.core.exceptions import ValidationError

from apps.governance.crypto import VaultIntegrityError, decrypt_linked_json
from apps.governance.models import VaultRecord

from .models import AssignmentReview, CareWorker, FairnessStudy


def _linked_payload(
    record: VaultRecord | None,
    *,
    organization_id: Any,
    object_id: Any,
    record_type: str,
    allow_erased: bool,
) -> dict[str, Any] | None:
    if record is None:
        if allow_erased:
            return None
        raise ValidationError("Encrypted workforce details are unavailable")
    try:
        payload = decrypt_linked_json(
            record,
            organization_id=organization_id,
            object_uuid=object_id,
            record_type=record_type,
            schema_version="1.0",
        )
    except VaultIntegrityError as exc:
        raise ValidationError("Encrypted workforce-detail linkage is invalid") from exc
    if not isinstance(payload, dict) or payload.get("schema_version") != "1.0":
        raise ValidationError("Encrypted workforce details are malformed")
    return cast(dict[str, Any], payload)


def care_worker_details(
    worker: CareWorker,
    *,
    allow_erased: bool = False,
) -> dict[str, Any] | None:
    payload = _linked_payload(
        worker.confirmed_details_record,
        organization_id=worker.organization_id,
        object_id=worker.id,
        record_type="care_worker_confirmed_details",
        allow_erased=allow_erased,
    )
    if payload is None:
        return None
    expected_keys = {
        "schema_version",
        "confirmed_requirements",
        "explicit_conflicts",
        "missing_evidence",
        "stale_evidence",
        "reviewed_simulation_observations",
        "training_status",
    }
    if set(payload) != expected_keys:
        raise ValidationError("Care-worker details contain missing or unknown fields")
    for field in expected_keys - {"schema_version", "training_status"}:
        values = payload[field]
        if (
            not isinstance(values, list)
            or len(values) > 64
            or any(not isinstance(value, str) or len(value) > 160 for value in values)
        ):
            raise ValidationError("Care-worker details contain malformed collections")
    if not isinstance(payload["training_status"], str) or len(payload["training_status"]) > 80:
        raise ValidationError("Care-worker training status is malformed")
    return payload


def assignment_matrix_details(
    review: AssignmentReview,
    *,
    allow_erased: bool = False,
) -> dict[str, Any] | None:
    payload = _linked_payload(
        review.matrix_record,
        organization_id=review.organization_id,
        object_id=review.id,
        record_type="assignment_support_matrix",
        allow_erased=allow_erased,
    )
    if payload is None:
        return None
    required_keys = {
        "schema_version",
        "title",
        "neutral_order",
        "requirements",
        "rows",
        "limitations",
    }
    if set(payload) != required_keys:
        raise ValidationError("Assignment matrix contains missing or unknown fields")
    requirements = payload["requirements"]
    rows = payload["rows"]
    if not isinstance(requirements, list) or not isinstance(rows, list):
        raise ValidationError("Assignment matrix collections are malformed")
    if len(requirements) > 64 or len(rows) > 100:
        raise ValidationError("Assignment matrix exceeds its bounded size")
    expected_requirement_keys = {"code", "description", "required", "source"}
    if any(
        not isinstance(item, dict) or set(item) != expected_requirement_keys
        for item in requirements
    ):
        raise ValidationError("Assignment requirement structure is malformed")
    expected_row_keys = {
        "worker_uuid",
        "display_code",
        "confirmed_matches",
        "unresolved_requirements",
        "explicit_conflicts",
        "missing_evidence",
        "stale_evidence",
        "reviewed_simulation_observations",
        "training_status",
    }
    if any(not isinstance(item, dict) or set(item) != expected_row_keys for item in rows):
        raise ValidationError("Assignment matrix row structure is malformed")
    sort_keys = [(str(item["display_code"]).casefold(), str(item["worker_uuid"])) for item in rows]
    if sort_keys != sorted(sort_keys):
        raise ValidationError("Assignment matrix is not neutrally ordered")
    return payload


def assignment_decision_details(
    review: AssignmentReview,
    *,
    allow_erased: bool = False,
) -> dict[str, Any] | None:
    payload = _linked_payload(
        review.decision_record,
        organization_id=review.organization_id,
        object_id=review.id,
        record_type="assignment_human_decision",
        allow_erased=allow_erased,
    )
    if payload is None:
        return None
    if set(payload) != {"schema_version", "reason", "overrides", "unresolved_risk"}:
        raise ValidationError("Assignment decision contains missing or unknown fields")
    if any(
        not isinstance(payload[field], str) or len(payload[field]) > 2000
        for field in ("reason", "overrides", "unresolved_risk")
    ):
        raise ValidationError("Assignment decision text is malformed")
    return payload


def fairness_aggregate_details(
    study: FairnessStudy,
    *,
    allow_erased: bool = False,
) -> dict[str, Any] | None:
    return _linked_payload(
        study.aggregate_record,
        organization_id=study.organization_id,
        object_id=study.id,
        record_type="fairness_aggregate",
        allow_erased=allow_erased,
    )
