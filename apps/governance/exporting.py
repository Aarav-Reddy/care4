"""Bounded tenant-scoped privacy export generation and retrieval."""

from __future__ import annotations

import base64
import hashlib
import os
import secrets
import uuid
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from apps.care_profiles.models import (
    CommunicationStyleProfileVersion,
    CommunicationStyleState,
    ProfileState,
)
from apps.care_profiles.services import (
    communication_style_payload,
    profile_item_payload,
    routine_annotation_payload,
)
from apps.organizations.policies import user_is_allowed
from apps.simulations.models import Assessment, RecipientResultShare, SimulationSession
from apps.simulations.services import (
    assessment_plan_payload,
    recipient_result_share_subject_export_payload,
    scenario_instance_payload,
    simulation_turn_response,
    system_draft_observation_payload,
)
from apps.workforce.models import (
    AssignmentReview,
    CareWorker,
    OutcomeObservation,
    PracticeRetest,
    ReadinessRecord,
    TrainingPlan,
)
from apps.workforce.records import assignment_decision_details, assignment_matrix_details
from apps.workforce.services import (
    assessment_comparison_details,
    readiness_record_details,
    training_plan_details,
)
from care4.json_tools import canonical_json_bytes, utc_timestamp, validate_schema
from care4.safe_files import SafeFileError, read_bounded_regular_file

from .atomic_files import write_private_file_atomic
from .audit import append_event
from .consent_matrix import EXPORT_PACKAGE
from .consent_policy import ConsentUnavailableError, require_effective_consent
from .crypto import VaultIntegrityError, active_data_key, decrypt_linked_json, unwrap_data_key
from .file_deletion import (
    PhysicalDeletionOutcome,
    PhysicalFileDeletionError,
    PhysicalFileDeletionIntegrityError,
    finalize_physical_file_deletion,
    mark_journal_accounted,
    prune_expired_file_deletion_journals,
    safe_internal_file_path,
    stage_privacy_export_deletion,
)
from .models import (
    ConsentGrant,
    ConsentPurpose,
    ConsentSubjectKind,
    PhysicalFileDeletion,
    PhysicalFileDeletionArea,
    PhysicalFileDeletionState,
    PrivacyExport,
)
from .services import consent_details_payload, consent_document
from .subject_inventory import (
    SubjectExportInventory,
    privacy_export_request_fingerprint,
    resolve_export_subject,
    subject_export_source_revision,
)

MAX_EXPORT_BYTES = 8 * 1024 * 1024
AES_GCM_TAG_BYTES = 16
RECORD_SCHEMAS: dict[str, tuple[str, str | None]] = {
    "ASSESSMENT_PACKAGE": ("assessment-package", "package_id"),
    "ASSIGNMENT_SUPPORT_REVIEW": ("assignment-support-review", "review_id"),
    "AUDIT_METADATA": ("audit-event", "event_id"),
    "CARE_RECIPIENT_PROFILE": ("care-recipient-profile", "profile_id"),
    "COMMUNICATION_STYLE_PROFILE": ("communication-style-profile", None),
    "CONSENT_GRANT": ("consent-grant", "grant_id"),
    "OUTCOME_OBSERVATION": ("outcome-observation", "outcome_id"),
    "PROFILE_SOURCE_ITEM": ("profile-source-item", "item_id"),
    "READINESS_RECORD": ("readiness-record", "readiness_id"),
    "ROUTINE_INTERACTION_ANNOTATION": (
        "routine-interaction-annotation",
        "annotation_id",
    ),
    "ROUTINE_INTERACTION_METADATA": (
        "routine-interaction-metadata-export",
        "interaction_id",
    ),
    "SCENARIO_SET": ("scenario-set-export", "scenario_set_id"),
    "SUBJECT_CONSENT": ("subject-consent-export", "grant_id"),
    "CANDIDATE_PARTICIPATION": (
        "candidate-participation-export",
        "session_id",
    ),
    "CANDIDATE_ASSESSMENT": ("candidate-assessment-export", "assessment_id"),
    "CANDIDATE_TRAINING": ("candidate-training-export", "plan_id"),
    "CANDIDATE_RETEST": ("candidate-retest-export", "retest_id"),
    "CANDIDATE_RETEST_COMPARISON": ("assessment-comparison-details", None),
    "CANDIDATE_READINESS": ("candidate-readiness-export", "readiness_id"),
    "RECIPIENT_ASSESSMENT_PLAN": ("assessment-plan-snapshot", "plan_id"),
    "AUTHORIZED_REDACTED_RESULT": ("redacted-result-summary-export", "share_id"),
    "TRAINING_PLAN": ("training-plan", "plan_id"),
}


def _export_consent_is_active(export: PrivacyExport, *, at: Any | None = None) -> bool:
    if export.consent_grant_id is None or export.subject_kind not in ConsentSubjectKind.values:
        return False
    try:
        require_effective_consent(
            export.organization,
            subject_uuid=export.subject_uuid,
            purpose=ConsentPurpose.EXPORT,
            grant_id=export.consent_grant_id,
            subject_kind=export.subject_kind,
            required_collections=(EXPORT_PACKAGE,),
            at=at,
        )
    except ConsentUnavailableError:
        return False
    return True


def _require_active_export_consent(export: PrivacyExport) -> None:
    if not _export_consent_is_active(export):
        raise ValidationError(
            "The exact purpose-specific export consent is unavailable or no longer active"
        )


def _require_export_actor(export: PrivacyExport, *, actor: Any, generation: bool) -> None:
    if user_is_allowed(actor, export.organization, "privacy.export"):
        return
    if (
        not generation
        and export.subject_kind == ConsentSubjectKind.CARE_WORKER_CANDIDATE
        and getattr(actor, "id", None) == export.subject_uuid
        and user_is_allowed(actor, export.organization, "privacy.request")
    ):
        return
    raise PermissionDenied


def _require_privacy_package(export: PrivacyExport) -> None:
    if (
        export.export_kind != PrivacyExport.ExportKind.PRIVACY_PACKAGE
        or export.export_format != PrivacyExport.ExportFormat.INTERNAL_ENCRYPTED
    ):
        raise ValidationError("This operation accepts only an application-encrypted privacy export")


def _current_export_inventory(export: PrivacyExport) -> SubjectExportInventory:
    inventory = resolve_export_subject(
        export.organization,
        subject_kind=export.subject_kind,
        subject_uuid=export.subject_uuid,
    )
    if export.request_fingerprint:
        expected = privacy_export_request_fingerprint(
            export.organization_id,
            subject_kind=export.subject_kind,
            subject_uuid=export.subject_uuid,
            source_revision=subject_export_source_revision(inventory),
        )
        if expected != export.request_fingerprint:
            raise ValidationError(
                "The subject data or consent state changed; request a fresh privacy export"
            )
    return inventory


def _export_aad(export: PrivacyExport, key_version: int) -> bytes:
    value = {
        "schema_version": export.schema_version,
        "organization_uuid": str(export.organization_id),
        "export_uuid": str(export.id),
        "subject_uuid": str(export.subject_uuid),
        "key_version": key_version,
        "purpose": "privacy-export-at-rest",
    }
    if export.request_fingerprint:
        value["subject_kind"] = export.subject_kind
    return canonical_json_bytes(value)


def _root() -> Path:
    root = Path(getattr(settings, "EXPORT_ROOT", settings.DATA_ROOT / "exports"))
    if root.exists() and root.is_symlink():
        raise ValidationError("Export root must not be a symlink")
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        root.chmod(0o700)
    except OSError:
        pass
    return root


def _path(export: PrivacyExport) -> Path:
    try:
        return safe_internal_file_path(
            area=PhysicalFileDeletionArea.EXPORT,
            organization_id=export.organization_id,
            storage_name=export.storage_name,
        )
    except (PhysicalFileDeletionError, PhysicalFileDeletionIntegrityError) as exc:
        raise ValidationError(str(exc)) from exc


def _record(
    record_type: str, record_id: uuid.UUID, schema_name: str, value: dict[str, Any]
) -> dict[str, Any]:
    expected = RECORD_SCHEMAS.get(record_type)
    if expected is None or expected[0] != schema_name:
        raise ValidationError("Privacy export record type and schema do not match")
    validate_schema(value, schema_name.replace("-", "_"))
    identifier_field = expected[1]
    if identifier_field is not None and value.get(identifier_field) != str(record_id):
        raise ValidationError("Privacy export record identifier does not match")
    encoded = canonical_json_bytes(value)
    return {
        "record_type": record_type,
        "record_id": str(record_id),
        "record_schema_id": (f"https://care4.local/schemas/v1/{schema_name}.schema.json"),
        "record_schema_version": "1.0",
        "canonical_json_base64url": base64.urlsafe_b64encode(encoded).decode("ascii"),
        "content_digest": hashlib.sha256(encoded).hexdigest(),
    }


def _timestamp(value: Any | None) -> str | None:
    return utc_timestamp(value) if value is not None else None


def _consent_export_document(grant: ConsentGrant) -> dict[str, Any] | None:
    if grant.details_record_id is None:
        return None
    return consent_document(grant)


def _profile_document(
    profile: Any, source_documents: list[dict[str, Any]]
) -> dict[str, Any] | None:
    if not source_documents:
        return None
    published_state = profile.state in {
        ProfileState.PUBLISHED,
        ProfileState.SUPERSEDED,
    }
    was_published = profile.published_at is not None
    if published_state and (profile.reviewed_by_id is None or profile.published_at is None):
        return None
    prior_profile_id = (
        profile.recipient.profile_versions.filter(version_number__lt=profile.version_number)
        .order_by("-version_number")
        .values_list("id", flat=True)
        .first()
    )
    human_review = None
    if profile.reviewed_by_id is not None and profile.published_at is not None:
        human_review = {
            "reviewer_pseudonymous_id": str(profile.reviewed_by_id),
            "reviewed_at": utc_timestamp(profile.published_at),
            "limitations_acknowledged": True,
            "conflicts_resolved": True,
        }
    return {
        "schema_version": profile.schema_version,
        "profile_id": str(profile.id),
        "organization_id": str(profile.organization_id),
        "recipient_pseudonymous_id": str(profile.recipient_id),
        "profile_version": profile.version_number,
        "state": profile.state,
        "title": (f"Care Recipient Behavioural Profile {profile.recipient.display_code}"),
        "items": source_documents,
        "created_at": utc_timestamp(profile.created_at),
        "published_at": _timestamp(profile.published_at),
        "supersedes_profile_id": (str(prior_profile_id) if prior_profile_id is not None else None),
        "human_review": human_review,
        "immutable": published_state or (profile.state == ProfileState.REVOKED and was_published),
    }


def _routine_metadata_document(interaction: Any) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "interaction_id": str(interaction.id),
        "organization_id": str(interaction.organization_id),
        "recipient_pseudonymous_id": str(interaction.recipient_id),
        "routine_context": interaction.context,
        "state": interaction.state,
        "consent_grant_id": (
            str(interaction.consent_grant_id) if interaction.consent_grant_id is not None else None
        ),
        "encrypted_raw_media_present": interaction.media_record_id is not None,
        "declared_content_type": interaction.media_content_type or None,
        "declared_duration_seconds": interaction.declared_duration_seconds,
        "uploaded_at": _timestamp(interaction.uploaded_at),
        "media_expires_at": _timestamp(interaction.media_expires_at),
        "privacy_hold_until": _timestamp(interaction.hold_until),
        "privacy_hold_reason_code": interaction.hold_reason_code or None,
        "annotation_included": interaction.annotation_record_id is not None,
        "raw_media_included": False,
        "created_at": utc_timestamp(interaction.created_at),
    }


def _scenario_set_document(scenario_set: Any) -> dict[str, Any] | None:
    instances: list[dict[str, Any]] = []
    for instance in scenario_set.instances.select_related("content_record").order_by("ordinal"):
        if instance.content_record is None:
            return None
        document = scenario_instance_payload(instance)
        instances.append(document)
    if not instances:
        return None
    try:
        numeric_seed = int(scenario_set.seed)
    except (TypeError, ValueError) as exc:
        raise ValidationError("Scenario-set seed metadata is invalid") from exc
    return {
        "schema_version": scenario_set.schema_version,
        "scenario_set_id": str(scenario_set.id),
        "organization_id": str(scenario_set.organization_id),
        "profile_id": str(scenario_set.profile_version_id),
        "profile_version": scenario_set.profile_version.version_number,
        "scenario_set_version": scenario_set.scenario_set_version,
        "ontology_version": scenario_set.ontology_version,
        "rubric_version": scenario_set.rubric_version,
        "policy_version": scenario_set.policy_version,
        "operational_mode": scenario_set.operational_mode,
        "seed": numeric_seed,
        "selected_categories": sorted({str(value) for value in scenario_set.selected_categories}),
        "difficulty_distribution": {
            str(key): value for key, value in sorted(scenario_set.difficulty_distribution.items())
        },
        "state": scenario_set.state,
        "compiler_digest": scenario_set.compiler_digest,
        "created_by_pseudonymous_id": str(scenario_set.created_by_id),
        "reviewed_by_pseudonymous_id": (
            str(scenario_set.reviewed_by_id) if scenario_set.reviewed_by_id is not None else None
        ),
        "created_at": utc_timestamp(scenario_set.created_at),
        "published_at": _timestamp(scenario_set.published_at),
        "instances": instances,
    }


def _training_document(plan: TrainingPlan) -> dict[str, Any] | None:
    assessment = plan.assessment
    details = training_plan_details(plan, allow_erased=True)
    if details is None:
        return None
    module_codes = sorted({str(value) for value in details["module_codes"]})
    finding_codes = sorted({str(value) for value in details["suggestion_basis"]})
    if assessment is None or not module_codes or not finding_codes:
        return None
    module_status = {
        "DRAFT": "NOT_STARTED",
        "APPROVED": "NOT_STARTED",
        "ASSIGNED": "NOT_STARTED",
        "IN_PROGRESS": "IN_PROGRESS",
        "COMPLETED": "COMPLETED",
        "EXPIRED": "COMPLETED" if plan.completed_at is not None else "NOT_STARTED",
        "CANCELLED": "NOT_STARTED",
    }.get(plan.state)
    if module_status is None:
        raise ValidationError("Training-plan state metadata is invalid")
    return {
        "schema_version": plan.schema_version,
        "plan_id": str(plan.id),
        "organization_id": str(plan.organization_id),
        "candidate_pseudonymous_id": (
            str(plan.worker.user_id) if plan.worker.user_id is not None else str(plan.worker_id)
        ),
        "care_recipient_pseudonymous_id": str(assessment.session.recipient_id),
        "plan_version": 1,
        "profile_version": (assessment.session.scenario_set.profile_version.version_number),
        "rubric_version": assessment.rubric_version,
        "source_assessment_id": str(assessment.id),
        "source_human_reviewed_findings": finding_codes,
        "modules": [
            {
                "module_code": code,
                "module_version": plan.catalog_version,
                "status": module_status,
                "completed_at": (
                    _timestamp(plan.completed_at) if module_status == "COMPLETED" else None
                ),
            }
            for code in module_codes
        ],
        "state": plan.state,
        "approved_by_pseudonymous_id": (
            str(plan.approved_by_id) if plan.approved_by_id is not None else None
        ),
        "approved_at": _timestamp(plan.approved_at),
        "assigned_at": None,
        "completed_at": _timestamp(plan.completed_at),
        "expires_at": _timestamp(plan.expires_at),
        "limitations_acknowledged": plan.approved_by_id is not None,
    }


def _readiness_document(readiness: ReadinessRecord) -> dict[str, Any]:
    details = readiness_record_details(readiness)
    if details is None:
        raise ValidationError("Readiness details are unavailable")
    trigger = details["condition_change_trigger"]
    scenario_versions: list[str] = []
    for value in details["scenario_versions"]:
        if isinstance(value, dict):
            version = value.get("version", value.get("scenario_version"))
        else:
            version = value
        if not isinstance(version, str):
            raise ValidationError("Readiness scenario-version metadata is invalid")
        scenario_versions.append(version)
    canonical_triggers = {
        "MATERIAL_PROFILE_CHANGE",
        "SAFETY_RULE_CHANGE",
        "SCENARIO_RETIRED",
        "RUBRIC_RETIRED",
        "ACCEPTED_CONDITION_CHANGE",
        "CONSENT_SCOPE_CHANGE",
        "REVIEW_PERIOD_EXPIRED",
        "INCIDENT_REVIEW",
    }
    trigger_aliases = {
        "PUBLISHED_PROFILE_CHANGED": "MATERIAL_PROFILE_CHANGE",
    }
    canonical_trigger = trigger_aliases.get(trigger or "", trigger)
    return {
        "schema_version": "1.0",
        "readiness_id": str(readiness.id),
        "organization_id": str(readiness.organization_id),
        "care_recipient_pseudonymous_id": str(readiness.recipient_id),
        "care_worker_pseudonymous_id": str(readiness.worker_id),
        "profile_version": readiness.profile_version.version_number,
        "scenario_versions": scenario_versions,
        "rubric_version": readiness.rubric_version,
        "training_plan_ids": (
            [str(readiness.training_plan_id)] if readiness.training_plan_id is not None else []
        ),
        "state": readiness.state,
        "reviewed_by_pseudonymous_id": str(readiness.reviewed_by_id),
        "reviewed_at": utc_timestamp(readiness.created_at),
        "expires_at": utc_timestamp(readiness.expires_at),
        "condition_change_triggers": (
            [canonical_trigger] if canonical_trigger in canonical_triggers else []
        ),
        "stale_reasons": (
            [trigger.replace("_", " ").capitalize()]
            if trigger is not None and canonical_trigger not in canonical_triggers
            else []
        ),
        "human_review_required": True,
    }


def _assignment_document(
    review: AssignmentReview, *, worker: CareWorker | None
) -> dict[str, Any] | None:
    if review.matrix_record is None:
        return None
    matrix = assignment_matrix_details(review)
    if matrix is None:
        return None
    rows = matrix.get("rows")
    if not isinstance(rows, list):
        raise ValidationError("Assignment-support matrix rows are invalid")
    if worker is not None:
        rows = [
            row
            for row in rows
            if isinstance(row, dict) and row.get("worker_uuid") == str(worker.id)
        ]
        if not rows:
            return None
    requirements = matrix.get("requirements")
    if not isinstance(requirements, list) or not requirements:
        return None
    if (
        review.decision_record_id is None
        or review.decided_by_id is None
        or review.decided_at is None
    ):
        return None
    if review.decision_record is None:
        return None
    details = assignment_decision_details(review)
    if details is None:
        return None
    decision_map = {
        "DISCUSSION_CONTINUE": "CONTINUE_HUMAN_DISCUSSION",
        "CONTINUE_HUMAN_DISCUSSION": "CONTINUE_HUMAN_DISCUSSION",
        "REQUEST_MORE_INFORMATION": "REQUEST_MORE_INFORMATION",
        "REQUEST_ADDITIONAL_TRAINING": "REQUEST_ADDITIONAL_TRAINING",
        "NO_ASSIGNMENT_DECISION_RECORDED": "NO_ASSIGNMENT_DECISION_RECORDED",
    }
    decision = decision_map.get(review.decision_code)
    if decision is None:
        return None
    status_map = {
        "UNKNOWN": "NO_PLAN",
        "NO_PLAN": "NO_PLAN",
        "DRAFT": "PLANNED",
        "APPROVED": "PLANNED",
        "ASSIGNED": "PLANNED",
        "PLAN_APPROVED": "PLANNED",
        "IN_PROGRESS": "IN_PROGRESS",
        "COMPLETED": "COMPLETED",
        "EXPIRED": "EXPIRED",
    }
    candidate_entries = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValidationError("Assignment-support matrix row is invalid")
        training_status = status_map.get(str(row.get("training_status")))
        if training_status is None:
            return None
        display_label = str(row.get("display_code", ""))
        if display_label.startswith("Demo "):
            display_label = display_label.removeprefix("Demo ")
        candidate_entries.append(
            {
                "candidate_pseudonymous_id": row.get("worker_uuid"),
                "neutral_display_label": display_label,
                "confirmed_matches": row.get("confirmed_matches"),
                "unresolved_requirements": row.get("unresolved_requirements"),
                "explicit_conflicts": row.get("explicit_conflicts"),
                "missing_evidence": row.get("missing_evidence"),
                "stale_evidence": row.get("stale_evidence"),
                "reviewed_simulation_observations": row.get("reviewed_simulation_observations"),
                "training_status": training_status,
            }
        )
    overrides = details.get("overrides", "")
    return {
        "schema_version": review.schema_version,
        "review_id": str(review.id),
        "organization_id": str(review.organization_id),
        "care_recipient_pseudonymous_id": str(review.recipient_id),
        "operational_mode": settings.CARE4_OPERATIONAL_MODE,
        "neutral_ordering": "ALPHABETICAL_PSEUDONYM",
        "requirements": [
            {
                "requirement_code": requirement.get("code"),
                "description": requirement.get("description"),
                "source": requirement.get("source"),
                "job_or_care_relevance_confirmed": bool(requirement.get("required")),
            }
            for requirement in requirements
            if isinstance(requirement, dict)
        ],
        "candidate_entries": candidate_entries,
        "human_decision": {
            "reviewer_pseudonymous_id": str(review.decided_by_id),
            "decision": decision,
            "reason": details.get("reason"),
            "overrides": [overrides] if overrides else [],
            "unresolved_risk": details.get("unresolved_risk", ""),
            "additional_training_required": review.additional_training_required,
            "decided_at": utc_timestamp(review.decided_at),
        },
        "automatic_assignment": False,
        "automatic_rejection": False,
        "created_at": utc_timestamp(review.created_at),
    }


def _outcome_document(outcome: OutcomeObservation) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "outcome_id": str(outcome.id),
        "organization_id": str(outcome.organization_id),
        "assignment_pseudonymous_id": str(outcome.assignment_uuid),
        "subject_kind": outcome.subject_kind,
        "subject_pseudonymous_id": str(outcome.subject_uuid),
        "purpose": outcome.purpose_code,
        "authority_basis": outcome.authority_basis_code,
        "source": outcome.source_code,
        "source_label": outcome.source_label,
        "observed_on": outcome.observed_on.isoformat(),
        "observation_window": outcome.observation_window,
        "category": outcome.category,
        "encrypted_details_reference": str(outcome.details_record_id),
        "verification_status": outcome.verification_status,
        "reviewer_pseudonymous_id": str(outcome.reviewer_id),
        "causal_claim": False,
    }


def _audit_document(event: Any) -> dict[str, Any]:
    return {
        "version": event.version,
        "organization_id": str(event.organization_id),
        "event_id": str(event.id),
        "sequence": event.sequence,
        "timestamp": utc_timestamp(event.occurred_at),
        "actor_pseudonymous_id": str(event.actor_uuid),
        "action_code": event.action_code,
        "object_type": event.object_type,
        "object_pseudonymous_id": str(event.object_uuid),
        "policy_or_schema_version": event.policy_version,
        "prior_event_hash": event.prior_hash,
        "current_event_hash": event.event_hash,
        "result_code": event.result_code,
    }


def _subject_consent_document(grant: ConsentGrant) -> dict[str, Any]:
    """Export consent history without another person's actor identifiers or notes."""

    return {
        "schema_version": "1.0",
        "grant_id": str(grant.id),
        "organization_id": str(grant.organization_id),
        "subject_pseudonymous_id": str(grant.subject_uuid),
        "subject_kind": grant.subject_kind,
        "notice_version": grant.notice_version,
        "purpose": grant.purpose,
        "scope_code": grant.scope_code,
        "collection_types": sorted({str(value) for value in grant.collection_types}),
        "status": grant.status,
        "authority_review_status": grant.authority_status,
        "effective_at": _timestamp(grant.effective_at),
        "expires_at": _timestamp(grant.expires_at),
        "revoked_at": _timestamp(grant.revoked_at),
    }


def _candidate_participation_document(session: SimulationSession) -> dict[str, Any]:
    turns: list[dict[str, Any]] = []
    for turn in session.turns.select_related("response_record", "rationale_record").order_by(
        "sequence", "id"
    ):
        response = simulation_turn_response(turn, allow_erased=True)
        if response is None:
            continue
        turns.append(
            {
                "turn_id": str(turn.id),
                "sequence": turn.sequence,
                "action_codes": response["action_codes"],
                "question_code": response["question_code"],
                "state_before": response["state_before"],
                "state_after": response["state_after"],
                "transition_code": response["transition_code"],
                "critical_review": response["critical_review"],
                "rationale_present": turn.rationale_record_id is not None,
            }
        )
    requested_adjustment: str | None = None
    if session.accommodation_record_id is not None:
        accommodation_record = session.accommodation_record
        if accommodation_record is None:
            raise VaultIntegrityError("Candidate accommodation metadata is missing")
        accommodation = decrypt_linked_json(
            accommodation_record,
            organization_id=session.organization_id,
            object_uuid=session.id,
            record_type="simulation_accommodation",
            schema_version="1.0",
        )
        if (
            not isinstance(accommodation, dict)
            or set(accommodation) != {"schema_version", "requested_adjustment"}
            or accommodation.get("schema_version") != "1.0"
            or not isinstance(accommodation.get("requested_adjustment"), str)
        ):
            raise VaultIntegrityError("Candidate accommodation payload is invalid")
        requested_adjustment = accommodation["requested_adjustment"]
    acceptance = session.notice_acceptance
    return {
        "schema_version": "1.0",
        "session_id": str(session.id),
        "organization_id": str(session.organization_id),
        "candidate_pseudonymous_id": str(session.candidate_id),
        "state": session.state,
        "notice_version": acceptance.notice_version if acceptance is not None else None,
        "notice_accepted_at": (
            _timestamp(acceptance.accepted_at) if acceptance is not None else None
        ),
        "accommodation_requested": session.accommodation_requested,
        "requested_adjustment": requested_adjustment,
        "turns": turns,
        "started_at": _timestamp(session.started_at),
        "completed_at": _timestamp(session.completed_at),
        "created_at": utc_timestamp(session.created_at),
        "updated_at": utc_timestamp(session.updated_at),
    }


def _candidate_assessment_document(assessment: Assessment) -> dict[str, Any]:
    system_drafts = []
    for observation in assessment.system_draft_observations.order_by("criterion_code", "id"):
        payload = system_draft_observation_payload(observation)
        resulting_finding = observation.resulting_finding
        if observation.resulting_finding_id is not None and resulting_finding is None:
            raise VaultIntegrityError("System-draft finding linkage is unavailable")
        system_drafts.append(
            {
                "draft_id": str(observation.id),
                "turn_id": str(observation.turn_id),
                "criterion_code": observation.criterion_code,
                "structured_evidence": payload["structured_evidence"],
                "reason_code": observation.reason_code,
                "explanation": payload["explanation"],
                "generator_version": observation.generator_version,
                "rule_version": observation.rule_version,
                "uncertainty_and_limitations": payload["uncertainty_and_limitations"],
                "disposition": observation.disposition,
                "resulting_finding": (
                    resulting_finding.finding if resulting_finding is not None else None
                ),
                "human_free_text_included": False,
                "disposed_at": _timestamp(observation.disposed_at),
            }
        )
    reconciliation = getattr(assessment, "reconciliation", None)
    return {
        "schema_version": "1.0",
        "assessment_id": str(assessment.id),
        "organization_id": str(assessment.organization_id),
        "candidate_pseudonymous_id": str(assessment.session.candidate_id),
        "rubric_version": assessment.rubric_version,
        "state": assessment.state,
        "human_review_outcome": assessment.human_review_outcome or None,
        "critical_review_required": assessment.critical_review_required,
        "second_review_decision": assessment.second_review_decision or None,
        "amendment_number": assessment.amendment_number,
        "result_version": getattr(assessment, "result_version", 0),
        "findings": [
            {
                "finding_id": str(finding.id),
                "criterion_code": finding.criterion_code,
                "finding": finding.finding,
                "critical_flag": finding.critical_flag,
                "reviewed_at": utc_timestamp(finding.reviewed_at),
                "amendment_number": finding.amendment_number,
            }
            for finding in assessment.findings.order_by("criterion_code", "amendment_number", "id")
        ],
        "appeals": [
            {
                "appeal_id": str(appeal.id),
                "state": appeal.state,
                "narrative_included": False,
                "created_at": utc_timestamp(appeal.created_at),
                "updated_at": utc_timestamp(appeal.updated_at),
            }
            for appeal in assessment.appeals.order_by("created_at", "id")
        ],
        "system_drafts": system_drafts,
        "reconciliation": (
            {
                "reconciliation_id": str(reconciliation.id),
                "state": reconciliation.state,
                "opened_at": utc_timestamp(reconciliation.opened_at),
                "resolved_outcome": reconciliation.resolved_outcome or None,
                "resolved_at": _timestamp(reconciliation.resolved_at),
                "human_free_text_included": False,
            }
            if reconciliation is not None
            else None
        ),
        "finalized_at": _timestamp(assessment.finalized_at),
        "created_at": utc_timestamp(assessment.created_at),
        "updated_at": utc_timestamp(assessment.updated_at),
    }


def _candidate_training_document(plan: TrainingPlan) -> dict[str, Any]:
    details = training_plan_details(plan, allow_erased=True)
    module_codes = (
        sorted({str(value) for value in details.get("module_codes", [])})
        if details is not None
        else []
    )
    suggestion_basis = (
        sorted({str(value) for value in details.get("suggestion_basis", [])})
        if details is not None
        else []
    )
    module_progress = []
    progress_manager = getattr(plan, "module_progress", None)
    if progress_manager is not None:
        for progress in progress_manager.prefetch_related("checkpoints").order_by(
            "module_code", "module_version", "id"
        ):
            module_progress.append(
                {
                    "module_code": progress.module_code,
                    "module_version": progress.module_version,
                    "state": progress.state,
                    "worker_completed_at": _timestamp(progress.worker_completed_at),
                    "reviewer_approved_at": _timestamp(progress.reviewer_approved_at),
                    "completed_checkpoints": [
                        {
                            "checkpoint_code": checkpoint.checkpoint_code,
                            "completed_at": utc_timestamp(checkpoint.completed_at),
                        }
                        for checkpoint in progress.checkpoints.order_by("checkpoint_code", "id")
                    ],
                }
            )
    return {
        "schema_version": "1.0",
        "plan_id": str(plan.id),
        "organization_id": str(plan.organization_id),
        "candidate_pseudonymous_id": str(plan.consent_subject_uuid),
        "catalog_version": plan.catalog_version,
        "state": plan.state,
        "module_codes": module_codes,
        "suggestion_basis": suggestion_basis,
        "module_progress": module_progress,
        "approved_at": _timestamp(plan.approved_at),
        "assigned_at": _timestamp(getattr(plan, "assigned_at", None)),
        "completed_at": _timestamp(plan.completed_at),
        "expires_at": _timestamp(plan.expires_at),
        "created_at": utc_timestamp(plan.created_at),
    }


def _candidate_readiness_document(readiness: ReadinessRecord) -> dict[str, Any]:
    details = readiness_record_details(readiness)
    trigger = details.get("condition_change_trigger") if details is not None else None
    return {
        "schema_version": "1.0",
        "readiness_id": str(readiness.id),
        "organization_id": str(readiness.organization_id),
        "candidate_pseudonymous_id": str(readiness.worker.user_id or readiness.worker_id),
        "rubric_version": readiness.rubric_version,
        "state": readiness.state,
        "review_date": readiness.review_date.isoformat(),
        "expires_at": utc_timestamp(readiness.expires_at),
        "training_plan_id": (
            str(readiness.training_plan_id) if readiness.training_plan_id is not None else None
        ),
        "condition_change_trigger": str(trigger) if trigger else None,
        "created_at": utc_timestamp(readiness.created_at),
        "updated_at": utc_timestamp(readiness.updated_at),
    }


def _candidate_retest_document(retest: PracticeRetest) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "retest_id": str(retest.id),
        "organization_id": str(retest.organization_id),
        "candidate_pseudonymous_id": str(retest.worker.user_id or retest.worker_id),
        "training_plan_id": str(retest.training_plan_id),
        "baseline_assessment_id": str(retest.baseline_assessment_id),
        "retest_session_id": str(retest.retest_session_id),
        "retest_assessment_id": (
            str(retest.retest_assessment_id) if retest.retest_assessment_id is not None else None
        ),
        "profile_version": retest.profile_version.version_number,
        "scenario_set_version": retest.scenario_set.scenario_set_version,
        "rubric_version": retest.rubric_version,
        "state": retest.state,
        "completed_at": _timestamp(retest.completed_at),
        "created_at": utc_timestamp(retest.created_at),
        "updated_at": utc_timestamp(retest.updated_at),
    }


def _subject_consent_records(inventory: SubjectExportInventory) -> list[dict[str, Any]]:
    records = []
    for grant in ConsentGrant.objects.filter(
        organization=inventory.organization,
        subject_uuid=inventory.subject_uuid,
        subject_kind=inventory.subject_kind,
    ).order_by("created_at", "id"):
        records.append(
            _record(
                "SUBJECT_CONSENT",
                grant.id,
                "subject-consent-export",
                _subject_consent_document(grant),
            )
        )
    return records


def _recipient_owned_records(inventory: SubjectExportInventory) -> list[dict[str, Any]]:
    recipient = inventory.recipient
    if recipient is None:
        raise ValidationError("Care-recipient export inventory is incomplete")
    records = _subject_consent_records(inventory)
    for profile in recipient.profile_versions.order_by("version_number", "id"):
        source_documents: list[dict[str, Any]] = []
        for item in profile.items.select_related("content_record").order_by("id"):
            source_value = profile_item_payload(item)
            records.append(
                _record(
                    "PROFILE_SOURCE_ITEM",
                    item.id,
                    "profile-source-item",
                    source_value,
                )
            )
            source_documents.append(source_value)
        profile_value = _profile_document(profile, source_documents)
        if profile_value is not None:
            records.append(
                _record(
                    "CARE_RECIPIENT_PROFILE",
                    profile.id,
                    "care-recipient-profile",
                    profile_value,
                )
            )
        for style in (
            CommunicationStyleProfileVersion.objects.filter(
                organization=inventory.organization,
                source_profile_version=profile,
                content_record__isnull=False,
            )
            .exclude(state=CommunicationStyleState.REVOKED)
            .select_related("consent_grant__details_record", "content_record")
            .order_by("version_number", "id")
        ):
            try:
                exact_grant = require_effective_consent(
                    inventory.organization,
                    subject_uuid=recipient.id,
                    purpose=ConsentPurpose.NON_IDENTIFYING_SYNTHETIC_SPEECH_PRESENTATION,
                    grant_id=style.consent_grant_id,
                    subject_kind=ConsentSubjectKind.CARE_RECIPIENT,
                    required_collections=("SYNTHETIC_SPEECH_CHARACTERISTICS",),
                )
            except ConsentUnavailableError:
                continue
            if (
                "SYNTHETIC_SPEECH_CHARACTERISTICS"
                not in consent_details_payload(exact_grant)["collection_types"]
            ):
                continue
            style_document = communication_style_payload(style)
            style_document["playback_rate"] = float(style_document["playback_rate"])
            records.append(
                _record(
                    "COMMUNICATION_STYLE_PROFILE",
                    style.id,
                    "communication-style-profile",
                    style_document,
                )
            )
    for interaction in recipient.routine_interactions.select_related("annotation_record").order_by(
        "created_at", "id"
    ):
        records.append(
            _record(
                "ROUTINE_INTERACTION_METADATA",
                interaction.id,
                "routine-interaction-metadata-export",
                _routine_metadata_document(interaction),
            )
        )
        if interaction.annotation_record_id:
            if interaction.retention_consent_grant_id is None:
                raise ValidationError("Routine annotation has no bound retention consent grant")
            try:
                require_effective_consent(
                    inventory.organization,
                    subject_uuid=interaction.recipient_id,
                    purpose=ConsentPurpose.ROUTINE_RETENTION,
                    grant_id=interaction.retention_consent_grant_id,
                    subject_kind=ConsentSubjectKind.CARE_RECIPIENT,
                    required_collections=("STRUCTURED_ANNOTATION",),
                )
            except ConsentUnavailableError as exc:
                raise ValidationError(
                    "The exact routine-retention consent grant is not currently effective"
                ) from exc
            if interaction.annotation_record is None:
                raise ValidationError("Routine interaction annotation metadata is missing")
            records.append(
                _record(
                    "ROUTINE_INTERACTION_ANNOTATION",
                    interaction.id,
                    "routine-interaction-annotation",
                    routine_annotation_payload(interaction),
                )
            )
    for profile in recipient.profile_versions.prefetch_related("scenario_sets"):
        for scenario_set in profile.scenario_sets.select_related("profile_version").order_by(
            "created_at", "id"
        ):
            scenario_document = _scenario_set_document(scenario_set)
            if scenario_document is not None:
                records.append(
                    _record(
                        "SCENARIO_SET",
                        scenario_set.id,
                        "scenario-set-export",
                        scenario_document,
                    )
                )
            plan = getattr(scenario_set, "assessment_plan_snapshot", None)
            if plan is not None:
                records.append(
                    _record(
                        "RECIPIENT_ASSESSMENT_PLAN",
                        plan.id,
                        "assessment-plan-snapshot",
                        assessment_plan_payload(plan),
                    )
                )
    for share in (
        RecipientResultShare.objects.filter(
            organization=inventory.organization,
            recipient=recipient,
        )
        .select_related(
            "organization",
            "recipient",
            "candidate",
            "summary_record",
            "recipient_consent_grant",
            "candidate_consent_grant",
            "package__package_record",
            "assessment__retention_consent_grant",
            "assessment__assessment_plan__content_record",
            "assessment__session__candidate",
            "assessment__session__recipient",
            "assessment__session__notice_acceptance",
            "assessment__session__scenario_set__profile_version",
            "assessment__session__consent_grant",
        )
        .order_by("published_at", "id")
    ):
        result_document = recipient_result_share_subject_export_payload(
            share,
            subject_kind=inventory.subject_kind,
            subject_uuid=inventory.subject_uuid,
        )
        if result_document is not None:
            records.append(
                _record(
                    "AUTHORIZED_REDACTED_RESULT",
                    share.id,
                    "redacted-result-summary-export",
                    result_document,
                )
            )
    for outcome in (
        OutcomeObservation.objects.filter(
            organization=inventory.organization,
            subject_kind=ConsentSubjectKind.CARE_RECIPIENT,
            subject_uuid=inventory.subject_uuid,
        )
        .select_related("details_record")
        .order_by("created_at", "id")
    ):
        records.append(
            _record(
                "OUTCOME_OBSERVATION",
                outcome.id,
                "outcome-observation",
                _outcome_document(outcome),
            )
        )
    return records


def _candidate_owned_records(inventory: SubjectExportInventory) -> list[dict[str, Any]]:
    records = _subject_consent_records(inventory)
    candidate = inventory.candidate_user
    if candidate is not None:
        sessions = (
            SimulationSession.objects.filter(
                organization=inventory.organization,
                candidate=candidate,
            )
            .select_related("notice_acceptance", "accommodation_record")
            .order_by("created_at", "id")
        )
        for session in sessions:
            records.append(
                _record(
                    "CANDIDATE_PARTICIPATION",
                    session.id,
                    "candidate-participation-export",
                    _candidate_participation_document(session),
                )
            )
        for assessment in (
            Assessment.objects.filter(
                organization=inventory.organization,
                session__candidate=candidate,
            )
            .select_related("session")
            .prefetch_related(
                "findings",
                "appeals",
                "system_draft_observations__draft_record",
                "system_draft_observations__resulting_finding",
            )
            .order_by("created_at", "id")
        ):
            records.append(
                _record(
                    "CANDIDATE_ASSESSMENT",
                    assessment.id,
                    "candidate-assessment-export",
                    _candidate_assessment_document(assessment),
                )
            )
    worker = inventory.worker
    if worker is not None:
        for plan in (
            TrainingPlan.objects.filter(
                organization=inventory.organization,
                worker=worker,
            )
            .select_related("details_record")
            .order_by("created_at", "id")
        ):
            records.append(
                _record(
                    "CANDIDATE_TRAINING",
                    plan.id,
                    "candidate-training-export",
                    _candidate_training_document(plan),
                )
            )
        for readiness in (
            ReadinessRecord.objects.filter(
                organization=inventory.organization,
                worker=worker,
            )
            .select_related("worker", "details_record")
            .order_by("created_at", "id")
        ):
            records.append(
                _record(
                    "CANDIDATE_READINESS",
                    readiness.id,
                    "candidate-readiness-export",
                    _candidate_readiness_document(readiness),
                )
            )
        for retest in (
            PracticeRetest.objects.filter(
                organization=inventory.organization,
                worker=worker,
            )
            .select_related("worker", "profile_version", "scenario_set")
            .prefetch_related("comparisons__details_record")
            .order_by("created_at", "id")
        ):
            records.append(
                _record(
                    "CANDIDATE_RETEST",
                    retest.id,
                    "candidate-retest-export",
                    _candidate_retest_document(retest),
                )
            )
            for comparison in retest.comparisons.order_by("comparison_version", "id"):
                comparison_document = assessment_comparison_details(
                    comparison,
                    allow_erased=True,
                )
                if comparison_document is not None:
                    records.append(
                        _record(
                            "CANDIDATE_RETEST_COMPARISON",
                            comparison.id,
                            "assessment-comparison-details",
                            comparison_document,
                        )
                    )
    if candidate is not None:
        for share in (
            RecipientResultShare.objects.filter(
                organization=inventory.organization,
                candidate=candidate,
            )
            .select_related(
                "organization",
                "recipient",
                "candidate",
                "summary_record",
                "recipient_consent_grant",
                "candidate_consent_grant",
                "package__package_record",
                "assessment__retention_consent_grant",
                "assessment__assessment_plan__content_record",
                "assessment__session__candidate",
                "assessment__session__recipient",
                "assessment__session__notice_acceptance",
                "assessment__session__scenario_set__profile_version",
                "assessment__session__consent_grant",
            )
            .order_by("published_at", "id")
        ):
            result_document = recipient_result_share_subject_export_payload(
                share,
                subject_kind=inventory.subject_kind,
                subject_uuid=inventory.subject_uuid,
            )
            if result_document is not None:
                records.append(
                    _record(
                        "AUTHORIZED_REDACTED_RESULT",
                        share.id,
                        "redacted-result-summary-export",
                        result_document,
                    )
                )
    for outcome in (
        OutcomeObservation.objects.filter(
            organization=inventory.organization,
            subject_kind=ConsentSubjectKind.CARE_WORKER_CANDIDATE,
            subject_uuid=inventory.subject_uuid,
        )
        .select_related("details_record")
        .order_by("created_at", "id")
    ):
        records.append(
            _record(
                "OUTCOME_OBSERVATION",
                outcome.id,
                "outcome-observation",
                _outcome_document(outcome),
            )
        )
    return records


def build_privacy_export_payload(export: PrivacyExport) -> dict[str, Any]:
    _require_privacy_package(export)
    _require_active_export_consent(export)
    inventory = _current_export_inventory(export)
    records = (
        _recipient_owned_records(inventory)
        if inventory.subject_kind == ConsentSubjectKind.CARE_RECIPIENT
        else _candidate_owned_records(inventory)
    )
    records.sort(key=lambda item: (item["record_type"], item["record_id"]))
    manifest = inventory.manifest()
    manifest_digest = hashlib.sha256(
        canonical_json_bytes({"records": records, **manifest})
    ).hexdigest()
    if export.authorized_by_id is None:
        raise ValidationError("Privacy export requires a recorded authorizing actor")
    payload = {
        "schema_version": export.schema_version,
        "export_id": str(export.id),
        "organization_id": str(export.organization_id),
        "subject_pseudonymous_id": str(export.subject_uuid),
        "subject_kind": export.subject_kind,
        "requested_by_pseudonymous_id": str(export.requested_by_id),
        "authorized_by_pseudonymous_id": str(export.authorized_by_id),
        "created_at": utc_timestamp(export.created_at),
        "expires_at": utc_timestamp(export.expires_at),
        "format": "CANONICAL_PLAINTEXT_JSON",
        "sensitivity_warning": (
            "This export is sensitive. It leaves Care4-controlled access, deletion, "
            "and retention protections when copied."
        ),
        "raw_media_included": False,
        "records": records,
        **manifest,
        "manifest_digest": manifest_digest,
    }
    validate_schema(payload, "privacy_export")
    return payload


def generate_privacy_export(export: PrivacyExport, *, actor: Any) -> PrivacyExport:
    _require_privacy_package(export)
    _require_export_actor(export, actor=actor, generation=True)
    with transaction.atomic():
        locked = (
            PrivacyExport.objects.select_for_update()
            .select_related("organization", "consent_grant")
            .get(id=export.id)
        )
        if locked.organization_id != export.organization_id:
            raise ValidationError("Privacy export organization changed")
        _require_privacy_package(locked)
        _require_export_actor(locked, actor=actor, generation=True)
        _require_active_export_consent(locked)
        if locked.status == "READY":
            export.refresh_from_db()
            return export
        if locked.status not in {"REQUESTED", "FAILED"}:
            raise ValidationError("Privacy export is not available for generation")
        locked.authorized_by = actor
        plaintext = canonical_json_bytes(build_privacy_export_payload(locked))
        _current_export_inventory(locked)
        if len(plaintext) > MAX_EXPORT_BYTES:
            raise ValidationError("Privacy export exceeds the 8 MiB bounded limit")
        key_row, tenant_key = active_data_key(locked.organization)
        nonce = secrets.token_bytes(12)
        ciphertext = AESGCM(tenant_key).encrypt(
            nonce, plaintext, _export_aad(locked, key_row.key_version)
        )
        locked.storage_name = f"{uuid.uuid4().hex}.export"
        destination = _path(locked)
        tmp_root = Path(getattr(settings, "TMP_ROOT", settings.DATA_ROOT / "tmp"))
        if tmp_root.is_symlink():
            raise ValidationError("Temporary export root must not be a symlink")
        tmp_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if os.name == "posix":
            tmp_root.chmod(0o700)

        def commit_metadata() -> PrivacyExport:
            _require_active_export_consent(locked)
            locked.nonce = nonce
            locked.key_version = key_row.key_version
            locked.content_digest = hashlib.sha256(ciphertext).hexdigest()
            locked.payload_size = len(plaintext)
            locked.status = "READY"
            locked.save()
            append_event(
                organization=locked.organization,
                actor_uuid=actor.id,
                action_code="privacy.export_ready",
                object_type="privacy_export",
                object_uuid=locked.id,
                result_code="SUCCESS",
            )
            return locked

        result = write_private_file_atomic(
            payload=ciphertext,
            destination=destination,
            temporary_directory=tmp_root,
            temporary_prefix="export-",
            commit_metadata=commit_metadata,
        )
    export.refresh_from_db()
    return result


@transaction.atomic
def read_privacy_export(export: PrivacyExport, *, actor: Any) -> bytes:
    locked = (
        PrivacyExport.objects.select_for_update()
        .select_related("organization", "consent_grant")
        .filter(id=export.id, organization_id=export.organization_id)
        .first()
    )
    if locked is None:
        raise ValidationError("Privacy export metadata is unavailable")
    _require_privacy_package(locked)
    _require_export_actor(locked, actor=actor, generation=False)
    _require_active_export_consent(locked)
    _current_export_inventory(locked)
    if locked.status != "READY" or locked.expires_at <= timezone.now():
        raise ValidationError("Privacy export is unavailable or expired")
    if locked.key_version is None or locked.nonce is None:
        raise VaultIntegrityError("Privacy export encryption metadata is incomplete")
    if not 1 <= locked.payload_size <= MAX_EXPORT_BYTES:
        raise VaultIntegrityError("Privacy export size metadata is invalid")
    key_version = int(locked.key_version)
    path = _path(locked)
    expected_ciphertext_size = locked.payload_size + AES_GCM_TAG_BYTES
    try:
        ciphertext = read_bounded_regular_file(
            trusted_root=path.parent,
            relative_path=path.name,
            maximum_bytes=expected_ciphertext_size,
            purpose="Encrypted tenant privacy export",
            allow_empty=False,
        )
    except SafeFileError as exc:
        raise VaultIntegrityError("Privacy export file is missing or unsafe") from exc
    if len(ciphertext) != expected_ciphertext_size:
        raise VaultIntegrityError("Privacy export ciphertext size metadata mismatch")
    if hashlib.sha256(ciphertext).hexdigest() != locked.content_digest:
        raise VaultIntegrityError("Privacy export digest mismatch")
    tenant_key = unwrap_data_key(locked.organization, key_version)
    try:
        plaintext = AESGCM(tenant_key).decrypt(
            bytes(locked.nonce), ciphertext, _export_aad(locked, key_version)
        )
    except InvalidTag as exc:
        raise VaultIntegrityError("Privacy export authentication failed") from exc
    if len(plaintext) != locked.payload_size:
        raise VaultIntegrityError("Privacy export size metadata mismatch")
    append_event(
        organization=locked.organization,
        actor_uuid=actor.id,
        action_code="privacy.export_downloaded",
        object_type="privacy_export",
        object_uuid=locked.id,
        result_code="SUCCESS",
    )
    return plaintext


def delete_export_file(
    export: PrivacyExport,
    *,
    operation_uuid: uuid.UUID | None = None,
    subject_uuid: uuid.UUID | None = None,
    data_class: str = "",
) -> PhysicalDeletionOutcome | None:
    """Detach export metadata, then remove only its durable journal target."""

    with transaction.atomic():
        journal_id = stage_privacy_export_deletion(
            export,
            operation_uuid=operation_uuid,
            subject_uuid=subject_uuid,
            data_class=data_class,
        )
    if journal_id is None:
        return None
    outcome = finalize_physical_file_deletion(journal_id)
    if operation_uuid is None:
        mark_journal_accounted(journal_id)
    return outcome


def enforce_export_retention() -> dict[str, int]:
    deleted = 0
    failures = 0
    now = timezone.now()
    pending_ids = list(
        PhysicalFileDeletion.objects.filter(
            area=PhysicalFileDeletionArea.EXPORT,
            state=PhysicalFileDeletionState.STAGED,
            operation_uuid__isnull=True,
        )
        .order_by("created_at", "id")
        .values_list("id", flat=True)[:100]
    )
    for journal_id in pending_ids:
        try:
            finalize_physical_file_deletion(journal_id)
            mark_journal_accounted(journal_id)
            deleted += 1
        except (OSError, ValueError):
            failures += 1
    ready_exports = PrivacyExport.objects.filter(status="READY")
    for export in ready_exports:
        if export.expires_at > now and _export_consent_is_active(export, at=now):
            continue
        try:
            delete_export_file(export)
            deleted += 1
        except (OSError, ValueError):
            failures += 1
    prune_expired_file_deletion_journals()
    return {"deleted": deleted, "failures": failures}
