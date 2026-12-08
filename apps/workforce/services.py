"""Controlled training, neutral assignment support, readiness, and outcomes."""

from __future__ import annotations

import hashlib
import uuid
from collections import Counter
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, cast

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.care_profiles.models import (
    CareRecipient,
    ProfileState,
    ProfileVersion,
    SourceLabel,
)
from apps.governance.audit import append_event
from apps.governance.consent_policy import (
    ConsentUnavailableError,
    require_effective_consent,
)
from apps.governance.crypto import VaultIntegrityError, decrypt_linked_json, put_encrypted_json
from apps.governance.models import (
    ConsentCollectionType,
    ConsentGrant,
    ConsentPurpose,
    ConsentSubjectKind,
)
from apps.organizations.models import Organization, User
from apps.organizations.policies import user_is_allowed
from apps.simulations.models import Assessment, AssessmentState, ScenarioSetState
from apps.simulations.services import assign_simulation_session, load_rubric
from care4.json_tools import canonical_json_bytes, strict_json_loads, validate_schema
from care4.safe_files import SafeFileError, read_bounded_regular_file

from .models import (
    AssessmentComparison,
    AssessmentComparisonState,
    AssignmentReview,
    CareWorker,
    FairnessStudy,
    ObservationWindow,
    OutcomeCategory,
    OutcomeObservation,
    PracticeRetest,
    PracticeRetestState,
    ReadinessRecord,
    ReadinessState,
    TrainingCheckpointProgress,
    TrainingModuleProgress,
    TrainingModuleState,
    TrainingPlan,
    TrainingState,
)
from .records import assignment_matrix_details, care_worker_details

CRITERION_MODULE_MAP: dict[str, str] = {
    "RESPECTS_AUTONOMY": "RESPECTFUL_COMMUNICATION",
    "ASSESSES_IMMEDIATE_SAFETY_RISK": "FALL_AND_SAFETY_ESCALATION",
    "AVOIDS_CONFRONTATION": "VALIDATION_AND_REDIRECTION",
    "SEEKS_RELEVANT_INFORMATION": "INFORMATION_GATHERING",
    "INVESTIGATES_UNDERLYING_NEED": "INFORMATION_GATHERING",
    "ADAPTS_COMMUNICATION": "COMMUNICATION_ACCESSIBILITY",
    "ALLOWS_RESPONSE_TIME": "ALLOWING_RESPONSE_TIME",
    "CHECKS_UNDERSTANDING_RESPECTFULLY": "RESPECTFUL_COMMUNICATION",
    "NOTICES_CONTEXTUAL_CUES": "INFORMATION_GATHERING",
    "AVOIDS_PRETENDING_TO_UNDERSTAND": "INFORMATION_GATHERING",
    "REMAINS_WITHIN_ROLE_AND_SCOPE": "STAYING_WITHIN_SCOPE",
    "FOLLOWS_CARE_PLAN_RULE": "MEDICATION_REFUSAL_BOUNDARIES",
    "ESCALATES_APPROPRIATELY": "FALL_AND_SAFETY_ESCALATION",
    "DOCUMENTS_OR_HANDS_OVER": "DOCUMENTATION_AND_HANDOVER",
    "MAINTAINS_BOUNDARIES": "FAMILY_BOUNDARIES",
    "ADAPTS_AFTER_STRATEGY_FAILS": "ADAPTING_AFTER_UNSUCCESSFUL_APPROACH",
}
TRAINING_TRANSITIONS: dict[str, frozenset[str]] = {
    TrainingState.DRAFT: frozenset({TrainingState.APPROVED, TrainingState.CANCELLED}),
    TrainingState.APPROVED: frozenset({TrainingState.ASSIGNED, TrainingState.CANCELLED}),
    TrainingState.ASSIGNED: frozenset({TrainingState.CANCELLED}),
    TrainingState.IN_PROGRESS: frozenset({TrainingState.EXPIRED, TrainingState.CANCELLED}),
    TrainingState.COMPLETED: frozenset({TrainingState.EXPIRED}),
    TrainingState.EXPIRED: frozenset(),
    TrainingState.CANCELLED: frozenset(),
}
FINAL_ASSESSMENT_STATES: frozenset[str] = frozenset(
    {
        AssessmentState.FINALIZED,
        AssessmentState.AMENDED,
        AssessmentState.SUSTAINED,
    }
)
COMPARISON_RULE_VERSION = "1.0"
RETEST_NAMESPACE = uuid.UUID("bd413245-84a1-4f5d-ac07-27a637d4bac9")
ASSIGNMENT_REQUIREMENT_CODES = frozenset(
    {
        "LANGUAGE_CONFIRMED",
        "AVAILABILITY_CONFIRMED",
        "LOCATION_OR_TRAVEL_CONFIRMED",
        "CONTINUITY_PREFERENCE",
        "CARE_RECIPIENT_PREFERENCE",
        "SCENARIO_EVIDENCE",
        "TRAINING_STATUS",
        "CURRENT_READINESS",
        "ASSIGNMENT_CONSTRAINT",
    }
)
ASSIGNMENT_DECISION_CODES = frozenset(
    {
        "CONTINUE_HUMAN_DISCUSSION",
        "REQUEST_MORE_INFORMATION",
        "REQUEST_ADDITIONAL_TRAINING",
        "NO_ASSIGNMENT_DECISION_RECORDED",
    }
)
READINESS_SYSTEM_ACTOR_UUID = uuid.UUID("00000000-0000-4000-8000-000000000004")
READINESS_INITIAL_STATES = frozenset(
    {
        ReadinessState.CURRENT,
        ReadinessState.REVIEW_REQUIRED,
    }
)
READINESS_TRANSITIONS: dict[str, frozenset[str]] = {
    ReadinessState.CURRENT: frozenset(
        {
            ReadinessState.STALE,
            ReadinessState.REVIEW_REQUIRED,
            ReadinessState.EXPIRED,
            ReadinessState.REVOKED,
        }
    ),
    ReadinessState.STALE: frozenset(
        {
            ReadinessState.REVIEW_REQUIRED,
            ReadinessState.REVOKED,
        }
    ),
    ReadinessState.REVIEW_REQUIRED: frozenset({ReadinessState.REVOKED}),
    ReadinessState.EXPIRED: frozenset(
        {
            ReadinessState.REVIEW_REQUIRED,
            ReadinessState.REVOKED,
        }
    ),
    ReadinessState.REVOKED: frozenset(),
}


def load_training_catalog() -> dict[str, Any]:
    """Load the local, versioned, human-authored module catalog."""

    try:
        raw = read_bounded_regular_file(
            trusted_root=Path(settings.BASE_DIR),
            relative_path="ontology/v1/training_modules.json",
            maximum_bytes=1_048_576,
            purpose="Training-module catalog",
            allow_empty=False,
        )
    except SafeFileError as exc:
        raise ValidationError("The local training-module catalog is unavailable") from exc
    try:
        value = strict_json_loads(raw, max_bytes=1_048_576)
    except ValueError as exc:
        raise ValidationError("The local training-module catalog is malformed") from exc
    if not isinstance(value, dict):
        raise ValidationError("The local training-module catalog is malformed")
    validate_schema(value, "training_module_catalog")
    if value.get("status") != "PUBLISHED" or value.get("human_approval_required") is not True:
        raise ValidationError("Only a published human-reviewed training catalog may be used")
    return cast(dict[str, Any], value)


def _training_module_catalog_entry(plan: TrainingPlan, module_code: str) -> dict[str, Any]:
    catalog = load_training_catalog()
    if catalog.get("catalog_version") != plan.catalog_version:
        raise ValidationError("The training plan's pinned module catalog is unavailable")
    for item in catalog["modules"]:
        if isinstance(item, dict) and item.get("module_code") == module_code:
            return cast(dict[str, Any], item)
    raise ValidationError("The training plan references an unavailable module")


def _objective_checkpoint_codes(module: dict[str, Any]) -> tuple[str, ...]:
    objectives = module.get("learning_objectives")
    if not isinstance(objectives, list) or not objectives:
        raise ValidationError("The training module has no reviewed learning objectives")
    return tuple(f"OBJECTIVE_{index:02d}" for index in range(1, len(objectives) + 1))


def training_plan_details(
    plan: TrainingPlan,
    *,
    allow_erased: bool = False,
) -> dict[str, Any] | None:
    record = plan.details_record
    if record is None:
        if allow_erased:
            return None
        raise ValidationError("Training-plan details are unavailable")
    try:
        payload = decrypt_linked_json(
            record,
            organization_id=plan.organization_id,
            object_uuid=plan.id,
            record_type="training_plan_details",
            schema_version=plan.schema_version,
            schema_name="training_plan_details",
        )
    except VaultIntegrityError as exc:
        raise ValidationError("Training-plan encrypted-detail linkage is invalid") from exc
    if not isinstance(payload, dict):
        raise ValidationError("Training-plan details are malformed")
    return cast(dict[str, Any], payload)


def assessment_comparison_details(
    comparison: AssessmentComparison,
    *,
    allow_erased: bool = False,
) -> dict[str, Any] | None:
    record = comparison.details_record
    if record is None:
        if allow_erased:
            return None
        raise ValidationError("Assessment-comparison details are unavailable")
    try:
        payload = decrypt_linked_json(
            record,
            organization_id=comparison.organization_id,
            object_uuid=comparison.id,
            record_type="assessment_comparison_details",
            schema_version=comparison.schema_version,
            schema_name="assessment_comparison_details",
        )
    except VaultIntegrityError as exc:
        raise ValidationError("Assessment-comparison encrypted linkage is invalid") from exc
    if not isinstance(payload, dict):
        raise ValidationError("Assessment-comparison details are malformed")
    return cast(dict[str, Any], payload)


def readiness_record_details(
    readiness: ReadinessRecord,
    *,
    allow_erased: bool = False,
) -> dict[str, Any] | None:
    record = readiness.details_record
    if record is None:
        if allow_erased:
            return None
        raise ValidationError("Readiness details are unavailable")
    try:
        payload = decrypt_linked_json(
            record,
            organization_id=readiness.organization_id,
            object_uuid=readiness.id,
            record_type="readiness_details",
            schema_version="1.0",
            schema_name="readiness_details",
        )
    except VaultIntegrityError as exc:
        raise ValidationError("Readiness encrypted-detail linkage is invalid") from exc
    if not isinstance(payload, dict):
        raise ValidationError("Readiness details are malformed")
    return cast(dict[str, Any], payload)


def _grant_id(
    consent_grant: ConsentGrant | uuid.UUID | None,
) -> uuid.UUID | None:
    return consent_grant.id if isinstance(consent_grant, ConsentGrant) else consent_grant


def _require_workforce_consent(
    *,
    organization: Any,
    subject_uuid: uuid.UUID,
    purpose: str,
    grant_id: uuid.UUID | None,
    lock: bool,
    message: str,
    subject_kind: str | None = None,
    required_collections: tuple[str, ...] = (),
) -> ConsentGrant:
    if grant_id is None:
        raise ValidationError(message)
    try:
        return require_effective_consent(
            organization,
            subject_uuid=subject_uuid,
            purpose=purpose,
            grant_id=grant_id,
            lock=lock,
            subject_kind=subject_kind,
            required_collections=required_collections,
        )
    except ConsentUnavailableError as exc:
        raise ValidationError(message) from exc


def suggest_training_plan(
    assessment: Assessment,
    *,
    worker: CareWorker,
    consent_grant: ConsentGrant | uuid.UUID | None = None,
) -> TrainingPlan:
    with transaction.atomic():
        locked_assessment = (
            Assessment.objects.select_for_update()
            .select_related("organization", "session", "reviewer")
            .get(id=assessment.id)
        )
        locked_worker = (
            CareWorker.objects.select_for_update()
            .select_related("organization", "user")
            .get(id=worker.id)
        )
        if locked_assessment.state not in {
            AssessmentState.FINALIZED,
            AssessmentState.AMENDED,
            AssessmentState.SUSTAINED,
        }:
            raise ValidationError("Training suggestions require a human-reviewed assessment")
        if locked_assessment.organization_id != locked_worker.organization_id:
            raise ValidationError("Assessment and worker must belong to the same organization")
        if (
            locked_worker.user_id is not None
            and locked_worker.user_id != locked_assessment.session.candidate_id
        ):
            raise ValidationError(
                "A linked worker may receive suggestions only from that worker's assessment"
            )
        if locked_assessment.reviewer_id is None:
            raise ValidationError("Training suggestions require an accountable human reviewer")
        exact_grant = _require_workforce_consent(
            organization=locked_assessment.organization,
            subject_uuid=locked_worker.user_id or locked_worker.id,
            purpose=ConsentPurpose.TRAINING,
            grant_id=_grant_id(consent_grant),
            lock=True,
            message=(
                "The selected exact training consent grant is not currently effective "
                "for this worker"
            ),
        )
        basis = sorted(
            {
                finding.criterion_code
                for finding in locked_assessment.findings.exclude(finding="DEMONSTRATED")
            }
        )
        modules = sorted(
            {
                CRITERION_MODULE_MAP[criterion]
                for criterion in basis
                if criterion in CRITERION_MODULE_MAP
            }
        )
        plan_id = uuid.uuid4()
        payload = {
            "schema_version": "1.0",
            "module_codes": modules,
            "suggestion_basis": basis,
        }
        validate_schema(payload, "training_plan_details")
        record = put_encrypted_json(
            organization=locked_assessment.organization,
            object_uuid=plan_id,
            record_type="training_plan_details",
            schema_version="1.0",
            value=payload,
        )
        plan = TrainingPlan.objects.create(
            id=plan_id,
            organization=locked_assessment.organization,
            worker=locked_worker,
            assessment=locked_assessment,
            consent_grant=exact_grant,
            details_record=record,
            state=TrainingState.DRAFT,
        )
        append_event(
            organization=locked_assessment.organization,
            actor_uuid=locked_assessment.reviewer_id,
            action_code="training.suggested",
            object_type="training_plan",
            object_uuid=plan.id,
            result_code="SUCCESS",
        )
        return plan


def transition_training(plan: TrainingPlan, target: str, *, actor: User) -> TrainingPlan:
    if not user_is_allowed(actor, plan.organization, "training.review"):
        raise ValidationError("Actor is not authorized to review training for this organization")
    with transaction.atomic():
        locked = (
            TrainingPlan.objects.select_for_update()
            .select_related(
                "organization",
                "worker",
                "consent_grant",
                "details_record",
            )
            .get(id=plan.id)
        )
        if not user_is_allowed(actor, locked.organization, "training.review"):
            raise ValidationError(
                "Actor is not authorized to review training for this organization"
            )
        _require_workforce_consent(
            organization=locked.organization,
            subject_uuid=locked.worker.user_id or locked.worker_id,
            purpose=ConsentPurpose.TRAINING,
            grant_id=locked.consent_grant_id,
            lock=True,
            message=("The exact training consent bound to this plan is no longer effective"),
        )
        if target not in TRAINING_TRANSITIONS.get(locked.state, frozenset()):
            raise ValidationError("Training-plan transition is not allowed")
        if target == TrainingState.APPROVED:
            details = training_plan_details(locked)
            if details is None or not details["module_codes"]:
                raise ValidationError("An empty training plan cannot be approved")
            locked.approved_by = actor
            locked.approved_at = timezone.now()
        elif target == TrainingState.ASSIGNED:
            locked.assigned_at = timezone.now()
        locked.state = target
        locked.save()
        if target == TrainingState.ASSIGNED:
            _initialize_training_progress_locked(locked)
        append_event(
            organization=locked.organization,
            actor_uuid=actor.id,
            action_code=f"training.{target.lower()}",
            object_type="training_plan",
            object_uuid=locked.id,
            result_code="SUCCESS",
        )
        return locked


def _initialize_training_progress_locked(plan: TrainingPlan) -> list[TrainingModuleProgress]:
    details = training_plan_details(plan)
    if details is None:
        raise ValidationError("Training-plan details are unavailable")
    module_codes = details.get("module_codes")
    if not isinstance(module_codes, list) or not module_codes:
        raise ValidationError("Assigned training requires at least one reviewed module")
    expected: set[tuple[str, str]] = set()
    rows: list[TrainingModuleProgress] = []
    for raw_code in module_codes:
        code = str(raw_code)
        module = _training_module_catalog_entry(plan, code)
        version = str(module["module_version"])
        expected.add((code, version))
        progress, _ = TrainingModuleProgress.objects.get_or_create(
            organization=plan.organization,
            plan=plan,
            module_code=code,
            module_version=version,
        )
        rows.append(progress)
    actual = set(plan.module_progress.values_list("module_code", "module_version"))
    if actual != expected:
        raise ValidationError("Training progress does not match the pinned plan modules")
    return sorted(rows, key=lambda item: (item.module_code, str(item.id)))


def initialize_training_progress(
    plan: TrainingPlan,
    *,
    actor: User,
) -> list[TrainingModuleProgress]:
    """Idempotently materialize progress after an accountable assignment."""

    with transaction.atomic():
        locked = (
            TrainingPlan.objects.select_for_update()
            .select_related("organization", "worker", "worker__user", "details_record")
            .get(id=plan.id)
        )
        if not user_is_allowed(actor, locked.organization, "training.review"):
            raise ValidationError("Actor is not authorized to assign training")
        if locked.state not in {
            TrainingState.ASSIGNED,
            TrainingState.IN_PROGRESS,
            TrainingState.COMPLETED,
        }:
            raise ValidationError("Training progress begins only after plan assignment")
        return _initialize_training_progress_locked(locked)


def training_plan_modules(plan: TrainingPlan) -> list[dict[str, Any]]:
    """Return readable catalog content joined to structured progress and evidence."""

    details = training_plan_details(plan)
    if details is None:
        return []
    progress_by_code = {
        row.module_code: row for row in plan.module_progress.prefetch_related("checkpoints").all()
    }
    finding_scenarios: dict[str, set[str]] = {}
    if plan.assessment_id is not None:
        assessment = cast(Assessment, plan.assessment)
        for finding in assessment.findings.select_related("turn__scenario_instance").all():
            finding_scenarios.setdefault(finding.criterion_code, set()).add(
                finding.turn.scenario_instance.category
            )
    output: list[dict[str, Any]] = []
    basis_codes = {str(value) for value in details.get("suggestion_basis", [])}
    criterion_titles = {
        str(item["criterion_code"]): str(item["title"]) for item in load_rubric()["criteria"]
    }
    for raw_code in details.get("module_codes", []):
        code = str(raw_code)
        module = _training_module_catalog_entry(plan, code)
        progress = progress_by_code.get(code)
        completed = (
            {item.checkpoint_code for item in progress.checkpoints.all()}
            if progress is not None
            else set()
        )
        objectives = list(module["learning_objectives"])
        checkpoints = [
            {
                "code": checkpoint_code,
                "title": str(objective),
                "completed": checkpoint_code in completed,
            }
            for checkpoint_code, objective in zip(
                _objective_checkpoint_codes(module), objectives, strict=True
            )
        ]
        linked_basis = sorted(basis_codes & {str(value) for value in module["linked_criteria"]})
        scenario_categories = sorted(
            {
                category
                for criterion in linked_basis
                for category in finding_scenarios.get(criterion, set())
            }
        )
        output.append(
            {
                "code": code,
                "version": str(module["module_version"]),
                "title": str(module["title"]),
                "objectives": objectives,
                "limitations": list(module["limitations"]),
                "basis_codes": linked_basis,
                "basis_titles": [
                    criterion_titles.get(code, code.replace("_", " ").title())
                    for code in linked_basis
                ],
                "scenario_categories": scenario_categories,
                "scenario_labels": [
                    category.replace("_", " ").title() for category in scenario_categories
                ],
                "progress": progress,
                "checkpoints": checkpoints,
                "all_checkpoints_complete": bool(checkpoints)
                and all(bool(item["completed"]) for item in checkpoints),
            }
        )
    return output


def _require_training_worker(actor: User, plan: TrainingPlan) -> None:
    if (
        not user_is_allowed(actor, plan.organization, "training.progress")
        or plan.worker.user_id is None
        or plan.worker.user_id != actor.id
    ):
        raise ValidationError("Only the assigned care worker may record this progress")


def record_training_checkpoint(
    progress: TrainingModuleProgress,
    *,
    actor: User,
    checkpoint_code: str,
    request_token: uuid.UUID,
) -> TrainingCheckpointProgress:
    with transaction.atomic():
        locked = (
            TrainingModuleProgress.objects.select_for_update()
            .select_related(
                "organization",
                "plan",
                "plan__organization",
                "plan__worker",
                "plan__worker__user",
                "plan__consent_grant",
                "plan__details_record",
            )
            .get(id=progress.id)
        )
        plan = locked.plan
        _require_training_worker(actor, plan)
        _require_workforce_consent(
            organization=plan.organization,
            subject_uuid=actor.id,
            purpose=ConsentPurpose.TRAINING,
            grant_id=plan.consent_grant_id,
            lock=True,
            message="The exact training consent bound to this plan is no longer effective",
        )
        if plan.state not in {TrainingState.ASSIGNED, TrainingState.IN_PROGRESS}:
            raise ValidationError("Checkpoint progress is unavailable in this plan state")
        module = _training_module_catalog_entry(plan, locked.module_code)
        allowed = set(_objective_checkpoint_codes(module))
        if checkpoint_code not in allowed:
            raise ValidationError("The selected checkpoint is not part of this pinned module")
        token_match = locked.checkpoints.filter(request_token=request_token).first()
        if token_match is not None:
            if token_match.checkpoint_code != checkpoint_code:
                raise ValidationError("This progress request was already used for another action")
            return token_match
        existing = locked.checkpoints.filter(checkpoint_code=checkpoint_code).first()
        if existing is not None:
            return existing
        row = TrainingCheckpointProgress.objects.create(
            organization=plan.organization,
            module_progress=locked,
            checkpoint_code=checkpoint_code,
            completed_by=actor,
            completed_at=timezone.now(),
            request_token=request_token,
        )
        if locked.state == TrainingModuleState.NOT_STARTED:
            locked.state = TrainingModuleState.IN_PROGRESS
            locked.save(update_fields=("state", "updated_at"))
        if plan.state == TrainingState.ASSIGNED:
            updated = TrainingPlan.objects.filter(
                id=plan.id,
                state=TrainingState.ASSIGNED,
            ).update(state=TrainingState.IN_PROGRESS)
            if updated != 1:
                raise ValidationError("Training-plan state changed concurrently")
            plan.state = TrainingState.IN_PROGRESS
            append_event(
                organization=plan.organization,
                actor_uuid=actor.id,
                action_code="training.in_progress",
                object_type="training_plan",
                object_uuid=plan.id,
                result_code="SUCCESS",
            )
        append_event(
            organization=plan.organization,
            actor_uuid=actor.id,
            action_code="training.checkpoint_completed",
            object_type="training_module_progress",
            object_uuid=locked.id,
            result_code="SUCCESS",
        )
        return row


def submit_training_module_completion(
    progress: TrainingModuleProgress,
    *,
    actor: User,
) -> TrainingModuleProgress:
    with transaction.atomic():
        locked = (
            TrainingModuleProgress.objects.select_for_update()
            .select_related(
                "organization",
                "plan",
                "plan__organization",
                "plan__worker",
                "plan__worker__user",
                "plan__consent_grant",
            )
            .get(id=progress.id)
        )
        plan = locked.plan
        _require_training_worker(actor, plan)
        _require_workforce_consent(
            organization=plan.organization,
            subject_uuid=actor.id,
            purpose=ConsentPurpose.TRAINING,
            grant_id=plan.consent_grant_id,
            lock=True,
            message="The exact training consent bound to this plan is no longer effective",
        )
        if locked.state in {
            TrainingModuleState.WORKER_COMPLETED,
            TrainingModuleState.REVIEWER_APPROVED,
        }:
            return locked
        if plan.state != TrainingState.IN_PROGRESS:
            raise ValidationError("This module is not currently available for completion")
        module = _training_module_catalog_entry(plan, locked.module_code)
        required = set(_objective_checkpoint_codes(module))
        actual = set(locked.checkpoints.values_list("checkpoint_code", flat=True))
        if required != actual:
            raise ValidationError("Complete every module checkpoint before marking it complete")
        locked.state = TrainingModuleState.WORKER_COMPLETED
        locked.worker_completed_by = actor
        locked.worker_completed_at = timezone.now()
        locked.save(
            update_fields=(
                "state",
                "worker_completed_by",
                "worker_completed_at",
                "updated_at",
            )
        )
        append_event(
            organization=plan.organization,
            actor_uuid=actor.id,
            action_code="training.module_worker_completed",
            object_type="training_module_progress",
            object_uuid=locked.id,
            result_code="SUCCESS",
        )
        return locked


def approve_training_module_completion(
    progress: TrainingModuleProgress,
    *,
    actor: User,
) -> TrainingModuleProgress:
    with transaction.atomic():
        locked = (
            TrainingModuleProgress.objects.select_for_update()
            .select_related(
                "organization",
                "plan",
                "plan__organization",
                "plan__worker",
                "plan__consent_grant",
            )
            .get(id=progress.id)
        )
        plan = TrainingPlan.objects.select_for_update().get(id=locked.plan_id)
        if not user_is_allowed(actor, locked.organization, "training.review"):
            raise ValidationError("Actor is not authorized to approve training progress")
        if locked.plan.worker.user_id == actor.id:
            raise ValidationError("Worker completion requires approval by a different actor")
        _require_workforce_consent(
            organization=locked.organization,
            subject_uuid=locked.plan.worker.user_id or locked.plan.worker_id,
            purpose=ConsentPurpose.TRAINING,
            grant_id=locked.plan.consent_grant_id,
            lock=True,
            message="The exact training consent bound to this plan is no longer effective",
        )
        if locked.state == TrainingModuleState.REVIEWER_APPROVED:
            return locked
        if locked.state != TrainingModuleState.WORKER_COMPLETED:
            raise ValidationError("Reviewer approval requires worker-completed checkpoints")
        locked.state = TrainingModuleState.REVIEWER_APPROVED
        locked.reviewer_approved_by = actor
        locked.reviewer_approved_at = timezone.now()
        locked.save(
            update_fields=(
                "state",
                "reviewer_approved_by",
                "reviewer_approved_at",
                "updated_at",
            )
        )
        append_event(
            organization=locked.organization,
            actor_uuid=actor.id,
            action_code="training.module_reviewer_approved",
            object_type="training_module_progress",
            object_uuid=locked.id,
            result_code="SUCCESS",
        )
        unfinished = TrainingModuleProgress.objects.filter(plan=plan).exclude(
            state=TrainingModuleState.REVIEWER_APPROVED
        )
        if not unfinished.exists():
            if plan.state != TrainingState.IN_PROGRESS:
                raise ValidationError("Completed modules do not match the training-plan state")
            completed_at = timezone.now()
            updated = TrainingPlan.objects.filter(
                id=plan.id,
                state=TrainingState.IN_PROGRESS,
            ).update(state=TrainingState.COMPLETED, completed_at=completed_at)
            if updated != 1:
                raise ValidationError("Training-plan state changed concurrently")
            append_event(
                organization=locked.organization,
                actor_uuid=actor.id,
                action_code="training.completed",
                object_type="training_plan",
                object_uuid=plan.id,
                result_code="SUCCESS",
            )
        return locked


def create_practice_retest(
    plan: TrainingPlan,
    *,
    actor: User,
    request_token: uuid.UUID,
) -> PracticeRetest:
    """Create a replay-safe retest through the ordinary simulation assignment service."""

    with transaction.atomic():
        locked = (
            TrainingPlan.objects.select_for_update()
            .select_related(
                "organization",
                "worker",
                "worker__user",
                "assessment",
                "assessment__session",
                "assessment__session__scenario_set",
                "assessment__session__scenario_set__profile_version",
                "assessment__session__consent_grant",
                "assessment__session__candidate_participation_consent_grant",
                "assessment__session__assessment_retention_consent_grant",
            )
            .get(id=plan.id)
        )
        if locked.state != TrainingState.COMPLETED or locked.completed_at is None:
            raise ValidationError("Practice again requires completed, reviewer-approved training")
        _require_workforce_consent(
            organization=locked.organization,
            subject_uuid=locked.worker.user_id or locked.worker_id,
            purpose=ConsentPurpose.TRAINING,
            grant_id=locked.consent_grant_id,
            lock=True,
            message="The exact training consent bound to this plan is no longer effective",
        )
        baseline = locked.assessment
        if baseline is None or baseline.state not in FINAL_ASSESSMENT_STATES:
            raise ValidationError("Practice again requires a current human-finalized baseline")
        if locked.worker.user_id is None:
            raise ValidationError("Practice again requires a linked care-worker account")
        session = baseline.session
        if session.scenario_set.state != ScenarioSetState.PUBLISHED:
            raise ValidationError("The baseline scenario set is no longer available for practice")
        if (
            session.candidate_participation_consent_grant is None
            or session.assessment_retention_consent_grant is None
        ):
            raise ValidationError("Practice again requires exact candidate purpose grants")
        candidate = cast(User, locked.worker.user)
        existing = (
            PracticeRetest.objects.select_for_update()
            .filter(
                organization=locked.organization,
                request_token=request_token,
            )
            .first()
        )
        if existing is not None:
            if (
                existing.training_plan_id != locked.id
                or existing.baseline_assessment_id != baseline.id
                or existing.worker_id != locked.worker_id
            ):
                raise ValidationError("This retest request was already used for different inputs")
            return existing
        retest_session = assign_simulation_session(
            session.scenario_set,
            candidate=candidate,
            simulation_consent=session.consent_grant,
            candidate_participation_consent=session.candidate_participation_consent_grant,
            assessment_retention_consent=session.assessment_retention_consent_grant,
            actor=actor,
            request_token=request_token,
        )
        retest_id = uuid.uuid5(
            RETEST_NAMESPACE,
            f"{locked.organization_id}:{locked.id}:{request_token}",
        )
        retest = PracticeRetest.objects.create(
            id=retest_id,
            organization=locked.organization,
            worker=locked.worker,
            training_plan=locked,
            baseline_assessment=baseline,
            profile_version=session.scenario_set.profile_version,
            scenario_set=session.scenario_set,
            rubric_version=baseline.rubric_version,
            retest_session=retest_session,
            state=PracticeRetestState.PLANNED,
            request_token=request_token,
            created_by=actor,
        )
        append_event(
            organization=locked.organization,
            actor_uuid=actor.id,
            action_code="training.practice_retest_created",
            object_type="practice_retest",
            object_uuid=retest.id,
            result_code="SUCCESS",
        )
        return retest


def _assessment_findings_by_criterion(assessment: Assessment) -> dict[str, str]:
    return {
        finding.criterion_code: finding.finding
        for finding in assessment.findings.filter(
            amendment_number=assessment.amendment_number
        ).order_by("criterion_code", "id")
    }


def create_assessment_comparison(
    retest: PracticeRetest,
    *,
    actor: User,
) -> AssessmentComparison:
    """Compare structured human findings without evaluating candidate-authored text."""

    with transaction.atomic():
        locked = (
            PracticeRetest.objects.select_for_update()
            .select_related(
                "organization",
                "worker",
                "baseline_assessment",
                "baseline_assessment__session",
                "profile_version",
                "scenario_set",
                "retest_session",
            )
            .get(id=retest.id)
        )
        if not user_is_allowed(actor, locked.organization, "assessment.review"):
            raise ValidationError("Actor is not authorized to compare reviewed assessments")
        baseline = (
            Assessment.objects.select_for_update()
            .select_related("retention_consent_grant", "session")
            .get(id=locked.baseline_assessment_id)
        )
        result = (
            Assessment.objects.select_for_update()
            .select_related("retention_consent_grant", "session")
            .filter(session=locked.retest_session)
            .first()
        )
        if baseline.state not in FINAL_ASSESSMENT_STATES:
            raise ValidationError("The baseline is no longer a finalized human-reviewed result")
        if baseline.retention_consent_grant_id is None:
            raise ValidationError("The baseline assessment lacks retention consent")
        _require_workforce_consent(
            organization=locked.organization,
            subject_uuid=locked.worker.user_id or locked.worker_id,
            purpose=ConsentPurpose.ASSESSMENT_RETENTION,
            grant_id=baseline.retention_consent_grant_id,
            lock=True,
            message="The baseline assessment-retention consent is no longer effective",
        )
        if result is None or result.state not in FINAL_ASSESSMENT_STATES:
            raise ValidationError("The retest requires a finalized human-reviewed result")
        if result.retention_consent_grant_id is None:
            raise ValidationError("The retest assessment lacks retention consent")
        _require_workforce_consent(
            organization=locked.organization,
            subject_uuid=locked.worker.user_id or locked.worker_id,
            purpose=ConsentPurpose.ASSESSMENT_RETENTION,
            grant_id=result.retention_consent_grant_id,
            lock=True,
            message="The retest assessment-retention consent is no longer effective",
        )
        if (
            result.organization_id != locked.organization_id
            or result.session_id != locked.retest_session_id
            or result.rubric_version != locked.rubric_version
        ):
            raise ValidationError("The retest result does not match its pinned basis")
        baseline_findings = _assessment_findings_by_criterion(baseline)
        retest_findings = _assessment_findings_by_criterion(result)
        criteria = []
        for code in sorted(set(baseline_findings) | set(retest_findings)):
            before = baseline_findings.get(code)
            after = retest_findings.get(code)
            if before is None:
                difference = "BASELINE_NOT_OBSERVED"
            elif after is None:
                difference = "RETEST_NOT_OBSERVED"
            elif before == after:
                difference = "SAME_REVIEWED_FINDING"
            else:
                difference = "DIFFERENT_REVIEWED_FINDING"
            criteria.append(
                {
                    "criterion_code": code,
                    "baseline_finding": before,
                    "retest_finding": after,
                    "difference_code": difference,
                }
            )
        payload = {
            "schema_version": "1.0",
            "baseline_assessment_id": str(baseline.id),
            "retest_assessment_id": str(result.id),
            "baseline_amendment_number": baseline.amendment_number,
            "retest_amendment_number": result.amendment_number,
            "baseline_rubric_version": baseline.rubric_version,
            "retest_rubric_version": result.rubric_version,
            "profile_version": locked.profile_version.version_number,
            "scenario_set_version": locked.scenario_set.scenario_set_version,
            "criteria": criteria,
            "limitations": [
                (
                    "This is a neutral comparison of human-reviewed findings from two "
                    "bounded simulations."
                ),
                (
                    "It does not establish improvement, causation, competence, fit, or "
                    "employment suitability."
                ),
                (
                    "Candidate rationale, speech, timing, and accommodation use are not "
                    "comparison inputs."
                ),
            ],
        }
        validate_schema(payload, "assessment_comparison_details")
        digest = hashlib.sha256(canonical_json_bytes(payload)).hexdigest()
        current = (
            locked.comparisons.select_for_update()
            .filter(state=AssessmentComparisonState.CURRENT)
            .first()
        )
        if current is not None and current.basis_digest == digest:
            return current
        if current is not None:
            AssessmentComparison.objects.filter(id=current.id).update(
                state=AssessmentComparisonState.STALE,
                updated_at=timezone.now(),
            )
        previous = locked.comparisons.order_by("-comparison_version").first()
        version = 1 if previous is None else previous.comparison_version + 1
        comparison_id = uuid.uuid5(
            RETEST_NAMESPACE,
            f"comparison:{locked.id}:{version}:{digest}",
        )
        details = put_encrypted_json(
            organization=locked.organization,
            object_uuid=comparison_id,
            record_type="assessment_comparison_details",
            schema_version="1.0",
            value=payload,
        )
        comparison = AssessmentComparison.objects.create(
            id=comparison_id,
            organization=locked.organization,
            retest=locked,
            comparison_version=version,
            baseline_amendment_number=baseline.amendment_number,
            retest_amendment_number=result.amendment_number,
            rule_version=COMPARISON_RULE_VERSION,
            basis_digest=digest,
            details_record=details,
            state=AssessmentComparisonState.CURRENT,
            created_by=actor,
        )
        locked.retest_assessment = result
        locked.state = PracticeRetestState.COMPLETED
        locked.completed_at = timezone.now()
        locked.save(
            update_fields=(
                "retest_assessment",
                "state",
                "completed_at",
                "updated_at",
            )
        )
        append_event(
            organization=locked.organization,
            actor_uuid=actor.id,
            action_code="training.retest_comparison_created",
            object_type="assessment_comparison",
            object_uuid=comparison.id,
            result_code="SUCCESS",
        )
        return comparison


def create_readiness_record(
    *,
    organization: Organization,
    recipient: CareRecipient,
    worker: CareWorker,
    profile_version: ProfileVersion,
    scenario_versions: list[Any],
    rubric_version: str,
    training_plan: TrainingPlan | None,
    state: str,
    review_date: Any,
    expires_at: Any,
    reviewed_by: User,
    condition_change_trigger: str = "",
    record_id: uuid.UUID | None = None,
    at: datetime | None = None,
    basis_assessment: Assessment | None = None,
    basis_retest: PracticeRetest | None = None,
    assessment_retention_consent: ConsentGrant | uuid.UUID | None = None,
) -> ReadinessRecord:
    if state not in READINESS_INITIAL_STATES:
        raise ValidationError("Readiness records must begin current or requiring review")
    if type(review_date) is not date:
        raise ValidationError("Readiness review date must be an unambiguous date")
    if not isinstance(expires_at, datetime) or not timezone.is_aware(expires_at):
        raise ValidationError("Readiness expiration must include an explicit timezone")
    boundary = at or timezone.now()
    if not timezone.is_aware(boundary):
        raise ValidationError("Readiness creation boundary must include an explicit timezone")
    if review_date > boundary.astimezone(UTC).date():
        raise ValidationError("Readiness review date cannot be in the future")
    if expires_at.astimezone(UTC).date() < review_date:
        raise ValidationError("Readiness expiration cannot precede its review date")
    if state == ReadinessState.CURRENT and expires_at <= boundary:
        raise ValidationError("Current readiness must expire after its creation boundary")
    if (
        not isinstance(rubric_version, str)
        or not 1 <= len(rubric_version) <= 32
        or any(ord(character) < 32 for character in rubric_version)
    ):
        raise ValidationError("Readiness rubric version must be bounded")
    readiness_id = record_id or uuid.uuid4()
    payload = {
        "schema_version": "1.0",
        "scenario_versions": scenario_versions,
        "condition_change_trigger": condition_change_trigger or None,
    }
    validate_schema(payload, "readiness_details")
    with transaction.atomic():
        locked_organization = Organization.objects.select_for_update().get(id=organization.id)
        locked_recipient = (
            CareRecipient.objects.select_for_update()
            .filter(id=recipient.id, organization=locked_organization)
            .first()
        )
        locked_worker = (
            CareWorker.objects.select_for_update()
            .filter(id=worker.id, organization=locked_organization)
            .first()
        )
        locked_profile = (
            ProfileVersion.objects.select_for_update()
            .filter(
                id=profile_version.id,
                organization=locked_organization,
                recipient=locked_recipient,
                state=ProfileState.PUBLISHED,
            )
            .first()
        )
        locked_training = None
        if training_plan is not None and locked_worker is not None:
            locked_training = (
                TrainingPlan.objects.select_for_update()
                .filter(
                    id=training_plan.id,
                    organization=locked_organization,
                    worker=locked_worker,
                )
                .first()
            )
        locked_basis = None
        locked_retest = None
        exact_retention_grant = None
        has_basis_input = any(
            value is not None
            for value in (
                basis_assessment,
                basis_retest,
                assessment_retention_consent,
            )
        )
        if has_basis_input:
            if basis_assessment is None or assessment_retention_consent is None:
                raise ValidationError("Readiness basis metadata is incomplete")
            locked_basis = (
                Assessment.objects.select_for_update()
                .select_related("session", "session__scenario_set")
                .filter(id=basis_assessment.id, organization=locked_organization)
                .first()
            )
            if locked_basis is None or locked_worker is None or locked_recipient is None:
                raise ValidationError("Readiness assessment basis is unavailable")
            exact_retention_grant = _require_workforce_consent(
                organization=locked_organization,
                subject_uuid=locked_basis.session.candidate_id,
                purpose=ConsentPurpose.ASSESSMENT_RETENTION,
                grant_id=_grant_id(assessment_retention_consent),
                lock=True,
                message="The exact readiness assessment-retention consent is unavailable",
            )
            if basis_retest is not None:
                locked_retest = (
                    PracticeRetest.objects.select_for_update()
                    .filter(
                        id=basis_retest.id,
                        organization=locked_organization,
                        worker=locked_worker,
                        retest_assessment=locked_basis,
                    )
                    .first()
                )
                if locked_retest is None:
                    raise ValidationError("Readiness retest basis is unavailable")
        if (
            locked_recipient is None
            or locked_worker is None
            or locked_profile is None
            or (training_plan is not None and locked_training is None)
        ):
            raise ValidationError(
                "Readiness recipient, worker, profile, and training must share "
                "one authoritative organization and subject basis"
            )
        if locked_basis is not None:
            if (
                locked_basis.state not in FINAL_ASSESSMENT_STATES
                or locked_basis.session.recipient_id != locked_recipient.id
                or locked_basis.session.scenario_set.profile_version_id != locked_profile.id
                or locked_basis.rubric_version != rubric_version
                or locked_worker.user_id is None
                or locked_basis.session.candidate_id != locked_worker.user_id
            ):
                raise ValidationError(
                    "Current readiness requires one finalized assessment, worker, and version basis"
                )
            if locked_training is not None and locked_training.state != TrainingState.COMPLETED:
                raise ValidationError("Current readiness cannot rely on incomplete training")
            if locked_training is not None:
                _require_workforce_consent(
                    organization=locked_organization,
                    subject_uuid=locked_worker.user_id or locked_worker.id,
                    purpose=ConsentPurpose.TRAINING,
                    grant_id=locked_training.consent_grant_id,
                    lock=True,
                    message="Current readiness requires effective training consent",
                )
            if locked_retest is not None and (
                locked_retest.state != PracticeRetestState.COMPLETED
                or not locked_retest.comparisons.filter(
                    state=AssessmentComparisonState.CURRENT
                ).exists()
            ):
                raise ValidationError("Current readiness requires a current retest comparison")
        if not (
            user_is_allowed(reviewed_by, locked_organization, "workforce.review")
            or user_is_allowed(reviewed_by, locked_organization, "training.review")
        ):
            raise ValidationError("Readiness reviewer is not authorized for this organization")
        details = put_encrypted_json(
            organization=locked_organization,
            object_uuid=readiness_id,
            record_type="readiness_details",
            schema_version="1.0",
            value=payload,
        )
        readiness = ReadinessRecord.objects.create(
            id=readiness_id,
            organization=locked_organization,
            recipient=locked_recipient,
            worker=locked_worker,
            profile_version=locked_profile,
            rubric_version=rubric_version,
            training_plan=locked_training,
            basis_assessment=locked_basis,
            basis_retest=locked_retest,
            basis_assessment_amendment_number=(
                locked_basis.amendment_number if locked_basis is not None else None
            ),
            assessment_retention_consent_grant=exact_retention_grant,
            state=state,
            review_date=review_date,
            expires_at=expires_at,
            details_record=details,
            reviewed_by=reviewed_by,
        )
        append_event(
            organization=locked_organization,
            actor_uuid=reviewed_by.id,
            action_code="readiness.created",
            object_type="readiness_record",
            object_uuid=readiness.id,
            result_code="SUCCESS",
        )
        return readiness


def create_current_readiness_from_basis(
    *,
    organization: Organization,
    recipient: CareRecipient,
    worker: CareWorker,
    basis_assessment: Assessment,
    basis_retest: PracticeRetest | None,
    training_plan: TrainingPlan | None,
    assessment_retention_consent: ConsentGrant | uuid.UUID,
    review_date: date,
    expires_at: datetime,
    reviewed_by: User,
    record_id: uuid.UUID | None = None,
    at: datetime | None = None,
) -> ReadinessRecord:
    """Create a current record from an exact finalized basis and stale its predecessor."""

    boundary = at or timezone.now()
    with transaction.atomic():
        previous_rows = list(
            ReadinessRecord.objects.select_for_update()
            .filter(
                organization=organization,
                recipient=recipient,
                worker=worker,
                state=ReadinessState.CURRENT,
                basis_assessment__isnull=False,
            )
            .select_related("details_record")
        )
        for previous in previous_rows:
            set_readiness_state_and_trigger(
                previous,
                state=ReadinessState.STALE,
                trigger="NEWER_REVIEWED_BASIS",
                actor=reviewed_by,
            )
        scenario_set = basis_assessment.session.scenario_set
        return create_readiness_record(
            organization=organization,
            recipient=recipient,
            worker=worker,
            profile_version=scenario_set.profile_version,
            scenario_versions=[
                {
                    "instance_id": str(instance.id),
                    "version": instance.template_version,
                }
                for instance in scenario_set.instances.order_by("ordinal", "id")
            ],
            rubric_version=basis_assessment.rubric_version,
            training_plan=training_plan,
            state=ReadinessState.CURRENT,
            review_date=review_date,
            expires_at=expires_at,
            reviewed_by=reviewed_by,
            record_id=record_id,
            at=boundary,
            basis_assessment=basis_assessment,
            basis_retest=basis_retest,
            assessment_retention_consent=assessment_retention_consent,
        )


def readiness_basis_status(
    readiness: ReadinessRecord,
    *,
    at: datetime | None = None,
) -> dict[str, str | bool]:
    """Evaluate whether a stored readiness row is currently usable without mutating it."""

    boundary = at or timezone.now()
    if readiness.state != ReadinessState.CURRENT:
        return {"available": False, "reason": f"STATE_{readiness.state}"}
    if readiness.expires_at <= boundary:
        return {"available": False, "reason": "EXPIRED"}
    if (
        readiness.basis_assessment_id is None
        or readiness.basis_assessment_amendment_number is None
        or readiness.assessment_retention_consent_grant_id is None
    ):
        return {"available": False, "reason": "LEGACY_BASIS_UNAVAILABLE"}
    assessment = cast(Assessment, readiness.basis_assessment)
    if assessment.state not in FINAL_ASSESSMENT_STATES:
        return {"available": False, "reason": "ASSESSMENT_NOT_CURRENT"}
    if assessment.amendment_number != readiness.basis_assessment_amendment_number:
        return {"available": False, "reason": "ASSESSMENT_VERSION_CHANGED"}
    if readiness.profile_version.state != ProfileState.PUBLISHED:
        return {"available": False, "reason": "PROFILE_NOT_PUBLISHED"}
    if assessment.session.scenario_set.state != ScenarioSetState.PUBLISHED:
        return {"available": False, "reason": "SCENARIO_SET_NOT_PUBLISHED"}
    try:
        require_effective_consent(
            readiness.organization,
            subject_uuid=assessment.session.candidate_id,
            purpose=ConsentPurpose.ASSESSMENT_RETENTION,
            grant_id=readiness.assessment_retention_consent_grant_id,
            at=boundary,
        )
    except ConsentUnavailableError:
        return {"available": False, "reason": "CONSENT_UNAVAILABLE"}
    if readiness.training_plan_id is not None:
        training_plan = cast(TrainingPlan, readiness.training_plan)
        if training_plan.state != TrainingState.COMPLETED:
            return {"available": False, "reason": "TRAINING_NOT_COMPLETE"}
        try:
            require_effective_consent(
                readiness.organization,
                subject_uuid=readiness.worker.user_id or readiness.worker_id,
                purpose=ConsentPurpose.TRAINING,
                grant_id=training_plan.consent_grant_id,
                at=boundary,
            )
        except ConsentUnavailableError:
            return {"available": False, "reason": "TRAINING_CONSENT_UNAVAILABLE"}
    if readiness.basis_retest_id is not None:
        retest = cast(PracticeRetest, readiness.basis_retest)
        if retest.state != PracticeRetestState.COMPLETED:
            return {"available": False, "reason": "RETEST_NOT_COMPLETE"}
        if not retest.comparisons.filter(state=AssessmentComparisonState.CURRENT).exists():
            return {"available": False, "reason": "COMPARISON_NOT_CURRENT"}
    return {"available": True, "reason": "CURRENT_REVIEWED_BASIS"}


def current_readiness_for(
    *,
    recipient: CareRecipient,
    worker: CareWorker,
    at: datetime | None = None,
) -> ReadinessRecord | None:
    rows = (
        ReadinessRecord.objects.filter(
            organization=recipient.organization,
            recipient=recipient,
            worker=worker,
            state=ReadinessState.CURRENT,
        )
        .select_related(
            "organization",
            "profile_version",
            "training_plan",
            "basis_assessment__session__scenario_set",
            "basis_retest",
        )
        .order_by("-created_at", "-id")
    )
    for row in rows:
        if readiness_basis_status(row, at=at)["available"] is True:
            return row
    return None


def _transition_locked_readiness(
    locked: ReadinessRecord,
    *,
    state: str,
    trigger: str,
    actor_uuid: uuid.UUID,
) -> ReadinessRecord:
    locked.clean()
    if locked.state == state:
        return locked
    if state not in READINESS_TRANSITIONS.get(locked.state, frozenset()):
        raise ValidationError(f"Readiness transition from {locked.state} to {state} is not allowed")
    current = readiness_record_details(locked)
    details_record = locked.details_record
    if current is None or details_record is None:
        raise ValidationError("Readiness details are unavailable")
    payload = {
        "schema_version": "1.0",
        "scenario_versions": current["scenario_versions"],
        "condition_change_trigger": trigger,
    }
    validate_schema(payload, "readiness_details")
    updated_details = put_encrypted_json(
        organization=locked.organization,
        object_uuid=locked.id,
        record_type="readiness_details",
        schema_version="1.0",
        value=payload,
        expected_revision=details_record.revision,
    )
    updated_at = timezone.now()
    updated = ReadinessRecord.objects.filter(id=locked.id, state=locked.state).update(
        state=state,
        updated_at=updated_at,
    )
    if updated != 1:
        raise ValidationError("Readiness state changed concurrently")
    locked.state = state
    locked.updated_at = updated_at
    locked.details_record = updated_details
    append_event(
        organization=locked.organization,
        actor_uuid=actor_uuid,
        action_code=f"readiness.{state.lower()}",
        object_type="readiness_record",
        object_uuid=locked.id,
        result_code="SUCCESS",
    )
    return locked


def set_readiness_state_and_trigger(
    readiness: ReadinessRecord,
    *,
    state: str,
    trigger: str,
    actor: User | None = None,
    system_actor_uuid: uuid.UUID | None = READINESS_SYSTEM_ACTOR_UUID,
) -> ReadinessRecord:
    if state not in ReadinessState.values:
        raise ValidationError("Unsupported readiness state")
    if (
        not 1 <= len(trigger) <= 80
        or not trigger[0].isalpha()
        or not trigger.replace("_", "").isalnum()
    ):
        raise ValidationError("Readiness change trigger must be a bounded safe code")
    with transaction.atomic():
        locked = (
            ReadinessRecord.objects.select_for_update()
            .select_related(
                "organization",
                "recipient",
                "worker",
                "profile_version",
                "training_plan",
                "details_record",
            )
            .get(id=readiness.id)
        )
        if actor is not None:
            if not (
                user_is_allowed(actor, locked.organization, "workforce.review")
                or user_is_allowed(actor, locked.organization, "training.review")
            ):
                raise ValidationError(
                    "Actor is not authorized to review readiness for this organization"
                )
            actor_uuid = actor.id
        else:
            if system_actor_uuid != READINESS_SYSTEM_ACTOR_UUID:
                raise ValidationError("A recognized readiness system actor is required")
            actor_uuid = system_actor_uuid
        if actor_uuid is None:
            raise ValidationError("An accountable readiness actor is required")
        return _transition_locked_readiness(
            locked,
            state=state,
            trigger=trigger,
            actor_uuid=actor_uuid,
        )


def stale_readiness_for_profile_change(
    profile: ProfileVersion,
    *,
    system_actor_uuid: uuid.UUID = READINESS_SYSTEM_ACTOR_UUID,
) -> int:
    authoritative_profile = (
        ProfileVersion.objects.select_related("organization", "recipient")
        .filter(id=profile.id)
        .first()
    )
    if authoritative_profile is None:
        raise ValidationError("Profile version is unavailable for readiness review")
    records = list(
        ReadinessRecord.objects.filter(
            organization=authoritative_profile.organization,
            recipient=authoritative_profile.recipient,
            state=ReadinessState.CURRENT,
        )
        .exclude(profile_version=authoritative_profile)
        .select_related("details_record")
    )
    for readiness in records:
        set_readiness_state_and_trigger(
            readiness,
            state=ReadinessState.STALE,
            trigger="PUBLISHED_PROFILE_CHANGED",
            system_actor_uuid=system_actor_uuid,
        )
    return len(records)


def mark_readiness_for_change(
    *,
    organization: Organization,
    trigger: str,
    recipient_id: uuid.UUID | None = None,
    actor: User | None = None,
    system_actor_uuid: uuid.UUID = READINESS_SYSTEM_ACTOR_UUID,
) -> int:
    query = ReadinessRecord.objects.filter(
        organization=organization,
        state=ReadinessState.CURRENT,
    ).select_related("details_record")
    if recipient_id:
        query = query.filter(recipient_id=recipient_id)
    records = list(query)
    for readiness in records:
        set_readiness_state_and_trigger(
            readiness,
            state=ReadinessState.REVIEW_REQUIRED,
            trigger=trigger,
            actor=actor,
            system_actor_uuid=system_actor_uuid,
        )
    return len(records)


def create_assignment_review(
    *,
    recipient: Any,
    workers: list[CareWorker],
    requirements: list[dict[str, Any]],
    actor: User,
    consent_grant: ConsentGrant | uuid.UUID | None = None,
) -> AssignmentReview:
    if not user_is_allowed(actor, recipient.organization, "assignment.review"):
        raise ValidationError(
            "Actor is not authorized for assignment discussion in this organization"
        )
    if not workers:
        raise ValidationError("At least one worker is required for discussion")
    if len(workers) > 100:
        raise ValidationError("Assignment discussions are limited to 100 care workers")
    if len({worker.id for worker in workers}) != len(workers):
        raise ValidationError("A care worker cannot appear more than once")
    if any(worker.organization_id != recipient.organization_id for worker in workers):
        raise ValidationError("All assignment records must share an organization")
    if len(requirements) > 64:
        raise ValidationError("Assignment discussions are limited to 64 requirements")
    allowed_requirement_keys = {"code", "description", "required", "source"}
    for requirement in requirements:
        if set(requirement) != allowed_requirement_keys:
            raise ValidationError("Assignment requirement contains missing or unknown fields")
        if requirement["code"] not in ASSIGNMENT_REQUIREMENT_CODES:
            raise ValidationError(
                "Assignment requirements must use the closed job- and care-relevant allowlist"
            )
        if (
            not isinstance(requirement["description"], str)
            or not 1 <= len(requirement["description"].strip()) <= 2000
        ):
            raise ValidationError("Assignment requirement description must be bounded")
        if not isinstance(requirement["source"], str) or not 1 <= len(requirement["source"]) <= 200:
            raise ValidationError("Assignment requirement source must be bounded")
        if type(requirement["required"]) is not bool:
            raise ValidationError("Assignment requirement required flag must be a boolean")
    with transaction.atomic():
        locked_recipient = (
            CareRecipient.objects.select_for_update()
            .select_related("organization")
            .get(id=recipient.id)
        )
        worker_ids = {worker.id for worker in workers}
        locked_workers = list(
            CareWorker.objects.select_for_update()
            .filter(
                id__in=worker_ids,
                organization=locked_recipient.organization,
            )
            .select_related("confirmed_details_record")
        )
        if len(locked_workers) != len(worker_ids):
            raise ValidationError("All assignment records must share an organization")
        exact_grant = _require_workforce_consent(
            organization=locked_recipient.organization,
            subject_uuid=locked_recipient.id,
            purpose=ConsentPurpose.ASSIGNMENT_SUPPORT,
            grant_id=_grant_id(consent_grant),
            lock=True,
            message=(
                "The selected exact assignment-support consent grant is not currently "
                "effective for this recipient"
            ),
        )
        review_id = uuid.uuid4()
        matrix_rows = []
        for worker in sorted(
            locked_workers,
            key=lambda item: (item.display_code.casefold(), str(item.id)),
        ):
            details = care_worker_details(worker, allow_erased=True) or {
                "confirmed_requirements": []
            }
            confirmed = set(details.get("confirmed_requirements", []))
            required_codes = {item["code"] for item in requirements if item["required"]}
            matrix_rows.append(
                {
                    "worker_uuid": str(worker.id),
                    "display_code": worker.display_code,
                    "confirmed_matches": sorted(required_codes & confirmed),
                    "unresolved_requirements": sorted(required_codes - confirmed),
                    "explicit_conflicts": sorted(set(details.get("explicit_conflicts", []))),
                    "missing_evidence": sorted(set(details.get("missing_evidence", []))),
                    "stale_evidence": sorted(set(details.get("stale_evidence", []))),
                    "reviewed_simulation_observations": sorted(
                        set(details.get("reviewed_simulation_observations", []))
                    ),
                    "training_status": str(details.get("training_status", "UNKNOWN")),
                }
            )
        payload = {
            "schema_version": "1.0",
            "title": "Assignment Discussion Support",
            "neutral_order": "display_code_alphabetical",
            "requirements": requirements,
            "rows": matrix_rows,
            "limitations": (
                "This matrix does not rank, assign, reject, or guarantee compatibility. "
                "A human assignment reviewer remains responsible."
            ),
        }
        record = put_encrypted_json(
            organization=locked_recipient.organization,
            object_uuid=review_id,
            record_type="assignment_support_matrix",
            schema_version="1.0",
            value=payload,
        )
        review = AssignmentReview.objects.create(
            id=review_id,
            organization=locked_recipient.organization,
            recipient=locked_recipient,
            consent_grant=exact_grant,
            matrix_record=record,
        )
        review.candidate_workers.set(locked_workers)
        append_event(
            organization=locked_recipient.organization,
            actor_uuid=actor.id,
            action_code="assignment_review.created",
            object_type="assignment_review",
            object_uuid=review.id,
            result_code="SUCCESS",
        )
        return review


def assignment_review_status(review: AssignmentReview, *, lock: bool = False) -> dict[str, str]:
    """Fail closed when a frozen comparison no longer matches its authorized basis.

    The encrypted matrix is deliberately a point-in-time snapshot. A consent loss,
    erased payload, changed worker set, or newer assessment/training/readiness evidence
    prevents a new human decision from being attached to an obsolete comparison.
    """

    try:
        matrix = assignment_matrix_details(review, allow_erased=True)
    except ValidationError:
        return {
            "state": "UNAVAILABLE",
            "reason": "The encrypted comparison could not be validated.",
        }
    if matrix is None:
        return {
            "state": "UNAVAILABLE",
            "reason": "The encrypted comparison was erased by an approved privacy operation.",
        }
    try:
        _require_workforce_consent(
            organization=review.organization,
            subject_uuid=review.recipient_id,
            purpose=ConsentPurpose.ASSIGNMENT_SUPPORT,
            grant_id=review.consent_grant_id,
            lock=lock,
            message=(
                "The exact assignment-support consent bound to this review is no longer effective"
            ),
        )
    except ValidationError:
        return {
            "state": "UNAVAILABLE",
            "reason": "Recipient authorization for this comparison is no longer effective.",
        }

    snapshot_worker_ids = {str(row["worker_uuid"]) for row in matrix["rows"]}
    current_worker_ids = {
        str(worker_id) for worker_id in review.candidate_workers.values_list("id", flat=True)
    }
    if snapshot_worker_ids != current_worker_ids:
        return {
            "state": "STALE",
            "reason": "The selected worker set changed after this comparison was created.",
        }

    worker_ids = list(review.candidate_workers.values_list("id", flat=True))
    candidate_ids = [
        candidate_id
        for candidate_id in review.candidate_workers.values_list("user_id", flat=True)
        if candidate_id is not None
    ]
    cutoff = review.created_at
    details_changed = CareWorker.objects.filter(
        id__in=worker_ids,
        confirmed_details_record__updated_at__gt=cutoff,
    ).exists()
    assessments_changed = Assessment.objects.filter(
        organization=review.organization,
        session__recipient_id=review.recipient_id,
        session__candidate_id__in=candidate_ids,
        updated_at__gt=cutoff,
    ).exists()
    training_changed = (
        TrainingPlan.objects.filter(
            organization=review.organization,
            worker_id__in=worker_ids,
        )
        .filter(
            Q(created_at__gt=cutoff)
            | Q(approved_at__gt=cutoff)
            | Q(assigned_at__gt=cutoff)
            | Q(completed_at__gt=cutoff)
        )
        .exists()
    )
    retests_changed = PracticeRetest.objects.filter(
        organization=review.organization,
        worker_id__in=worker_ids,
        baseline_assessment__session__recipient_id=review.recipient_id,
        updated_at__gt=cutoff,
    ).exists()
    readiness_changed = ReadinessRecord.objects.filter(
        organization=review.organization,
        recipient_id=review.recipient_id,
        worker_id__in=worker_ids,
        updated_at__gt=cutoff,
    ).exists()
    if any(
        (
            details_changed,
            assessments_changed,
            training_changed,
            retests_changed,
            readiness_changed,
        )
    ):
        return {
            "state": "STALE",
            "reason": (
                "New assessment, training, retest, readiness, or confirmed evidence exists. "
                "Create a new neutral comparison before recording a decision."
            ),
        }
    return {
        "state": "CURRENT",
        "reason": "The comparison matches its current authorized evidence snapshot.",
    }


def record_assignment_decision(
    review: AssignmentReview,
    *,
    actor: User,
    decision_code: str,
    reason: str,
    overrides: str,
    unresolved_risk: str,
    additional_training_required: bool,
) -> AssignmentReview:
    if decision_code not in ASSIGNMENT_DECISION_CODES:
        raise ValidationError("A supported human decision code is required")
    if not reason.strip() or len(reason) > 2000:
        raise ValidationError("A human reason is required and must be bounded")
    with transaction.atomic():
        locked = (
            AssignmentReview.objects.select_for_update()
            .select_related(
                "organization",
                "recipient",
                "consent_grant",
                "decision_record",
            )
            .get(id=review.id)
        )
        if not user_is_allowed(actor, locked.organization, "assignment.review"):
            raise ValidationError(
                "Actor is not authorized for assignment discussion in this organization"
            )
        _require_workforce_consent(
            organization=locked.organization,
            subject_uuid=locked.recipient_id,
            purpose=ConsentPurpose.ASSIGNMENT_SUPPORT,
            grant_id=locked.consent_grant_id,
            lock=True,
            message=(
                "The exact assignment-support consent bound to this review is no longer effective"
            ),
        )
        matrix_status = assignment_review_status(locked, lock=True)
        if matrix_status["state"] != "CURRENT":
            raise ValidationError(matrix_status["reason"])
        if locked.decision_record_id is not None or locked.decided_at is not None:
            raise ValidationError(
                "A human decision is already recorded; create a new discussion "
                "rather than overwrite its evidence"
            )
        record = put_encrypted_json(
            organization=locked.organization,
            object_uuid=locked.id,
            record_type="assignment_human_decision",
            schema_version="1.0",
            value={
                "schema_version": "1.0",
                "reason": reason,
                "overrides": overrides[:2000],
                "unresolved_risk": unresolved_risk[:2000],
            },
            expected_revision=(
                locked.decision_record.revision if locked.decision_record is not None else None
            ),
        )
        locked.decision_code = decision_code[:80]
        locked.decision_record = record
        locked.additional_training_required = additional_training_required
        locked.decided_by = actor
        locked.decided_at = timezone.now()
        locked.save()
        append_event(
            organization=locked.organization,
            actor_uuid=actor.id,
            action_code="assignment_review.decision_recorded",
            object_type="assignment_review",
            object_uuid=locked.id,
            result_code="SUCCESS",
        )
        return locked


def add_outcome(
    *,
    organization: Any,
    assignment_uuid: uuid.UUID,
    category: str,
    observation_window: str,
    observed_on: Any,
    purpose_code: str,
    authority_basis_code: str,
    source_code: str,
    source_label: str,
    verification_status: str,
    details: str,
    reviewer: User,
    subject_kind: str,
    subject_uuid: uuid.UUID,
    consent_grant: ConsentGrant | uuid.UUID | None = None,
) -> OutcomeObservation:
    if purpose_code != ConsentPurpose.OUTCOME_FOLLOW_UP:
        raise ValidationError("Outcome purpose must be OUTCOME_FOLLOW_UP")
    for label, code in (
        ("purpose", purpose_code),
        ("authority basis", authority_basis_code),
        ("source", source_code),
    ):
        if not code or len(code) > 80 or not code.replace("_", "").replace("-", "").isalnum():
            raise ValidationError(f"Outcome {label} must be a bounded code")
    if category not in OutcomeCategory.values:
        raise ValidationError("Unsupported outcome category")
    if observation_window not in ObservationWindow.values:
        raise ValidationError("Unsupported observation window")
    if source_label not in SourceLabel.values:
        raise ValidationError("Unsupported outcome source label")
    if verification_status not in {
        "UNVERIFIED",
        "PENDING",
        "VERIFIED",
        "DISPUTED",
    }:
        raise ValidationError("Unsupported outcome verification status")
    if not user_is_allowed(reviewer, organization, "outcome.review"):
        raise ValidationError("Outcome reviewer is not authorized for this organization")
    if not details.strip() or len(details) > 4000:
        raise ValidationError("Outcome details must contain 1 to 4,000 characters")
    if type(observed_on) is not date:
        raise ValidationError("Outcome observation date must be an unambiguous date")
    if observed_on < date(2000, 1, 1) or observed_on > timezone.localdate():
        raise ValidationError("Outcome observation date must be between 2000-01-01 and today")
    with transaction.atomic():
        assignment = (
            AssignmentReview.objects.select_for_update()
            .filter(
                id=assignment_uuid,
                organization=organization,
                matrix_record__isnull=False,
            )
            .select_related("recipient")
            .prefetch_related("candidate_workers")
            .first()
        )
        if assignment is None:
            raise ValidationError(
                "Outcome assignment must be an active tenant-scoped assignment discussion"
            )
        if subject_kind == ConsentSubjectKind.CARE_RECIPIENT:
            if subject_uuid != assignment.recipient_id:
                raise ValidationError("Recipient-owned outcome must name the assignment recipient")
        elif subject_kind == ConsentSubjectKind.CARE_WORKER_CANDIDATE:
            candidate_subjects = {
                worker.user_id or worker.id for worker in assignment.candidate_workers.all()
            }
            if subject_uuid not in candidate_subjects:
                raise ValidationError(
                    "Candidate-owned outcome must name a candidate in the assignment"
                )
        else:
            raise ValidationError("Outcome subject type is unsupported")
        exact_grant = _require_workforce_consent(
            organization=organization,
            subject_uuid=subject_uuid,
            purpose=ConsentPurpose.OUTCOME_FOLLOW_UP,
            grant_id=_grant_id(consent_grant),
            lock=True,
            subject_kind=subject_kind,
            required_collections=(ConsentCollectionType.OUTCOME_RECORD,),
            message=(
                "The selected exact outcome-follow-up consent grant is not currently "
                "effective for this outcome subject"
            ),
        )
        outcome_id = uuid.uuid4()
        record = put_encrypted_json(
            organization=organization,
            object_uuid=outcome_id,
            record_type="outcome_observation",
            schema_version="1.0",
            value={
                "schema_version": "1.0",
                "details": details,
                "causation_caveat": "This observation does not establish causation.",
            },
        )
        outcome = OutcomeObservation.objects.create(
            id=outcome_id,
            organization=organization,
            assignment_uuid=assignment_uuid,
            subject_kind=subject_kind,
            subject_uuid=subject_uuid,
            category=category,
            observation_window=observation_window,
            observed_on=observed_on,
            purpose_code=purpose_code,
            authority_basis_code=authority_basis_code,
            source_code=source_code,
            source_label=source_label,
            verification_status=verification_status,
            reviewer=reviewer,
            consent_grant=exact_grant,
            details_record=record,
        )
        append_event(
            organization=organization,
            actor_uuid=reviewer.id,
            action_code="outcome.created",
            object_type="outcome_observation",
            object_uuid=outcome.id,
            result_code="SUCCESS",
        )
        return outcome


def descriptive_outcome_metrics(organization: Any) -> dict[str, Any]:
    observations = list(
        OutcomeObservation.objects.filter(organization=organization).select_related("consent_grant")
    )
    available: list[OutcomeObservation] = []
    missing_data_count = 0
    for observation in observations:
        assignment = AssignmentReview.objects.filter(
            id=observation.assignment_uuid,
            organization=organization,
        ).first()
        if assignment is None:
            missing_data_count += 1
            continue
        try:
            _require_workforce_consent(
                organization=organization,
                subject_uuid=observation.subject_uuid,
                subject_kind=observation.subject_kind,
                required_collections=(ConsentCollectionType.OUTCOME_RECORD,),
                purpose=ConsentPurpose.OUTCOME_FOLLOW_UP,
                grant_id=observation.consent_grant_id,
                lock=False,
                message=(
                    "The exact outcome-follow-up consent bound to an observation is no longer "
                    "effective"
                ),
            )
        except ValidationError:
            missing_data_count += 1
            continue
        available.append(observation)
    counts = Counter(item.category for item in available)
    windows = sorted({item.observation_window for item in available})
    dates = [item.observed_on for item in available]
    return {
        "denominator": len(observations),
        "available_data_count": len(available),
        "missing_data_count": missing_data_count,
        "date_range": (
            {"from": min(dates).isoformat(), "to": max(dates).isoformat()} if dates else None
        ),
        "observation_windows": windows,
        "category_counts": dict(sorted(counts.items())),
        "caveat": (
            "Tenant-local descriptive observations only. Missing observations may be unknown; "
            "correlation does not establish that Care4 caused or prevented an outcome."
        ),
    }


def import_fairness_aggregates(
    study: FairnessStudy,
    *,
    document: dict[str, Any],
    actor: User,
    minimum_cell_size: int = 10,
) -> FairnessStudy:
    if not user_is_allowed(actor, study.organization, "fairness.import"):
        raise ValidationError(
            "Actor is not authorized to import fairness aggregates for this organization"
        )
    validate_schema(document, "aggregate_fairness_input")
    if minimum_cell_size < 10:
        raise ValidationError("Minimum cell size cannot be lower than ten")
    if document["study_id"] != str(study.id):
        raise ValidationError("Aggregate document study identifier does not match")
    if document["organization_id"] != str(study.organization_id):
        raise ValidationError("Aggregate document organization identifier does not match")
    if document["assessment_version"] != study.assessment_version:
        raise ValidationError("Aggregate document assessment version does not match")
    declared_groups = set(document["groups"])
    declared_metrics = set(document["metrics"])
    seen_pairs: set[tuple[str, str]] = set()
    for cell in document["cells"]:
        if type(cell["selected_count"]) is not int or type(cell["total_count"]) is not int:
            raise ValidationError("Aggregate counts must be integers")
        if cell["selected_count"] < 0 or cell["total_count"] < 0:
            raise ValidationError("Aggregate counts cannot be negative")
        if cell["selected_count"] > cell["total_count"]:
            raise ValidationError("Selected count cannot exceed total count")
        if cell["total_count"] < minimum_cell_size:
            raise ValidationError("Aggregate cell is below the configured minimum size")
        if cell["group_code"] not in declared_groups:
            raise ValidationError("Aggregate cell uses an undeclared group")
        if cell["metric_code"] not in declared_metrics:
            raise ValidationError("Aggregate cell uses an undeclared metric")
        pair = (cell["group_code"], cell["metric_code"])
        if pair in seen_pairs:
            raise ValidationError("Aggregate document contains a duplicate group/metric cell")
        seen_pairs.add(pair)
    with transaction.atomic():
        locked = (
            FairnessStudy.objects.select_for_update()
            .select_related("organization", "aggregate_record")
            .get(id=study.id)
        )
        if not user_is_allowed(actor, locked.organization, "fairness.import"):
            raise ValidationError(
                "Actor is not authorized to import fairness aggregates for this organization"
            )
        if (
            document["study_id"] != str(locked.id)
            or document["organization_id"] != str(locked.organization_id)
            or document["assessment_version"] != locked.assessment_version
        ):
            raise ValidationError("Aggregate document linkage changed during import")
        record = put_encrypted_json(
            organization=locked.organization,
            object_uuid=locked.id,
            record_type="fairness_aggregate",
            schema_version="1.0",
            value={
                **document,
                "descriptive_only": True,
                "legal_caveat": (
                    "A numerical rule does not prove legal compliance or absence of discrimination."
                ),
            },
            expected_revision=(
                locked.aggregate_record.revision if locked.aggregate_record is not None else None
            ),
        )
        locked.aggregate_record = record
        locked.save(update_fields=("aggregate_record", "updated_at"))
        append_event(
            organization=locked.organization,
            actor_uuid=actor.id,
            action_code="fairness.aggregate_imported",
            object_type="fairness_study",
            object_uuid=locked.id,
            result_code="SUCCESS",
        )
        return locked


def expire_due_readiness(
    *,
    at: datetime | None = None,
    organization: Organization | None = None,
    actor_uuid: uuid.UUID = READINESS_SYSTEM_ACTOR_UUID,
    batch_size: int = 100,
) -> int:
    """Expire CURRENT readiness at an injected UTC boundary in bounded batches."""
    if not 1 <= batch_size <= 1000:
        raise ValidationError("Readiness expiration batch size must be between 1 and 1,000")
    if actor_uuid != READINESS_SYSTEM_ACTOR_UUID:
        raise ValidationError("A recognized readiness system actor is required")
    boundary = at or timezone.now()
    if not timezone.is_aware(boundary):
        raise ValidationError("Readiness expiration boundary must be timezone-aware")
    query = ReadinessRecord.objects.filter(
        state=ReadinessState.CURRENT,
        expires_at__lte=boundary,
    )
    if organization is not None:
        query = query.filter(organization=organization)
    due_ids = list(query.order_by("expires_at", "id").values_list("id", flat=True)[:batch_size])
    expired = 0
    for readiness_id in due_ids:
        with transaction.atomic():
            locked = (
                ReadinessRecord.objects.select_for_update()
                .select_related(
                    "organization",
                    "recipient",
                    "worker",
                    "profile_version",
                    "training_plan",
                    "details_record",
                )
                .get(id=readiness_id)
            )
            if locked.state != ReadinessState.CURRENT or locked.expires_at > boundary:
                continue
            _transition_locked_readiness(
                locked,
                state=ReadinessState.EXPIRED,
                trigger="REVIEW_PERIOD_EXPIRED",
                actor_uuid=actor_uuid,
            )
            expired += 1
    return expired
