"""Canonical subject ownership and redaction rules for privacy exports.

This module intentionally resolves exactly one declared subject kind.  It does
not infer that a UUID which happens to occur in several tables represents the
same person.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from django.core.exceptions import ValidationError
from django.db.models import Q

from apps.care_profiles.models import CareRecipient
from apps.organizations.models import Membership, Organization, Role, User
from apps.workforce.models import CareWorker
from care4.json_tools import canonical_json_bytes

from .models import ConsentSubjectKind, DeletionDataClass

PRIVACY_EXPORT_SCHEMA_VERSION = "1.0"
OPEN_EXPORT_STATUSES = frozenset({"REQUESTED", "GENERATING", "WRITING", "READY"})
OPEN_DELETION_STATES = frozenset(
    {
        "REQUESTED",
        "IDENTITY_OR_AUTHORITY_REVIEW",
        "APPROVED",
        "EXECUTING",
        "PARTIAL_FAILED",
    }
)
RECIPIENT_DELETION_CLASSES = (
    DeletionDataClass.CONSENT_SUPPORTING_DETAILS,
    DeletionDataClass.PROFILE_CONTENT,
    DeletionDataClass.ROUTINE_MEDIA,
    DeletionDataClass.ROUTINE_ANNOTATIONS,
    DeletionDataClass.GENERATED_SCENARIOS,
    DeletionDataClass.READINESS,
    DeletionDataClass.ASSIGNMENT_SUPPORT,
    DeletionDataClass.OUTCOMES,
    DeletionDataClass.EXPORTS,
)
CANDIDATE_DELETION_CLASSES = (
    DeletionDataClass.CONSENT_SUPPORTING_DETAILS,
    DeletionDataClass.SIMULATION_RESPONSES,
    DeletionDataClass.ASSESSMENTS,
    DeletionDataClass.ACCOMMODATIONS,
    DeletionDataClass.TRAINING,
    DeletionDataClass.READINESS,
    DeletionDataClass.ASSIGNMENT_SUPPORT,
    DeletionDataClass.OUTCOMES,
    DeletionDataClass.EXPORTS,
)


@dataclass(frozen=True)
class SubjectExportInventory:
    """One tenant-scoped export subject and its explicit disclosure boundary."""

    organization: Organization
    subject_kind: str
    subject_uuid: uuid.UUID
    recipient: CareRecipient | None = None
    worker: CareWorker | None = None
    candidate_user: User | None = None

    @property
    def included_data_classes(self) -> tuple[str, ...]:
        if self.subject_kind == ConsentSubjectKind.CARE_RECIPIENT:
            return (
                "CONSENT_HISTORY",
                "PROFILE_FACTS",
                "COMMUNICATION_PRESENTATION",
                "ROUTINE_METADATA",
                "ROUTINE_ANNOTATIONS",
                "RECIPIENT_SCENARIO_MATERIAL",
                "RECIPIENT_SPECIFIC_ASSESSMENT_PLAN",
                "AUTHORIZED_REDACTED_RESULT_SHARES",
                "RECIPIENT_OWNED_OUTCOME_OBSERVATIONS",
            )
        return (
            "CONSENT_HISTORY",
            "CANDIDATE_PARTICIPATION_METADATA",
            "STRUCTURED_CANDIDATE_RESPONSES",
            "CANDIDATE_ACCOMMODATION_REQUESTS",
            "HUMAN_REVIEWED_CANDIDATE_RESULTS",
            "SYSTEM_DRAFTED_STRUCTURED_OBSERVATIONS",
            "HUMAN_REVIEW_DISPOSITIONS",
            "CANDIDATE_TRAINING_PROGRESS",
            "LINKED_PRACTICE_RETEST",
            "NEUTRAL_BEFORE_AFTER_EVIDENCE",
            "CANDIDATE_READINESS_STATUS",
            "AUTHORIZED_REDACTED_RESULT_SHARES",
            "CANDIDATE_OWNED_OUTCOME_OBSERVATIONS",
        )

    @property
    def exclusions(self) -> tuple[dict[str, str], ...]:
        common = (
            {
                "data_class": "SECRETS_AND_CREDENTIALS",
                "reason_code": "NEVER_EXPORT",
                "explanation": "Secrets, credentials, and encryption material are never exported.",
            },
            {
                "data_class": "RAW_CARE_RECIPIENT_MEDIA",
                "reason_code": "RAW_MEDIA_NEVER_EXPORT",
                "explanation": (
                    "Raw care-recipient audio or video is excluded from privacy packages."
                ),
            },
            {
                "data_class": "GENERATED_AUDIO",
                "reason_code": "GENERATED_AUDIO_NOT_RETAINED",
                "explanation": "Generated presentation audio is not retained or exported.",
            },
        )
        if self.subject_kind == ConsentSubjectKind.CARE_RECIPIENT:
            return common + (
                {
                    "data_class": "CANDIDATE_PRIVATE_RECORDS",
                    "reason_code": "CO_SUBJECT_PRIVATE_DATA",
                    "explanation": (
                        "Candidate responses, rationale, accommodations, full assessments, "
                        "training details, readiness details, and comparison rows are excluded; "
                        "only a separately authorized redacted result projection may be included."
                    ),
                },
                {
                    "data_class": "INTERNAL_AUDIT_ACTOR_IDENTIFIERS",
                    "reason_code": "ACCOUNTABILITY_METADATA_REDACTED",
                    "explanation": "Other people's audit actor identifiers are excluded.",
                },
            )
        return common + (
            {
                "data_class": "CARE_RECIPIENT_PRIVATE_RECORDS",
                "reason_code": "CO_SUBJECT_PRIVATE_DATA",
                "explanation": (
                    "Care-recipient profiles, dialogue, scenario content, and identifiers are "
                    "excluded; only a separately authorized redacted result projection may be "
                    "included."
                ),
            },
            {
                "data_class": "OTHER_CANDIDATE_RECORDS",
                "reason_code": "UNRELATED_SUBJECT_DATA",
                "explanation": "Other candidates' records and comparison rows are excluded.",
            },
            {
                "data_class": "CANDIDATE_FREE_TEXT_WITH_CO_SUBJECT_CONTENT",
                "reason_code": "SEPARATE_REDACTION_REVIEW_REQUIRED",
                "explanation": (
                    "Optional rationale and appeal narrative are withheld from this automatic "
                    "package because they may contain another person's private information."
                ),
            },
            {
                "data_class": "HUMAN_REVIEW_FREE_TEXT_WITH_CO_SUBJECT_CONTENT",
                "reason_code": "SEPARATE_REDACTION_REVIEW_REQUIRED",
                "explanation": (
                    "Free-text finding evidence, dispositions, and reconciliation notes are "
                    "withheld because they may contain care-recipient information."
                ),
            },
            {
                "data_class": "INTERNAL_AUDIT_ACTOR_IDENTIFIERS",
                "reason_code": "ACCOUNTABILITY_METADATA_REDACTED",
                "explanation": "Other people's audit actor identifiers are excluded.",
            },
        )

    def manifest(self) -> dict[str, Any]:
        redacted_fields = (
            [
                "candidate identifiers",
                "candidate responses and rationale",
                "candidate accommodation details",
                "candidate assessment and training records",
            ]
            if self.subject_kind == ConsentSubjectKind.CARE_RECIPIENT
            else [
                "care-recipient identifier",
                "care-recipient profile and scenario content",
                "simulated care-recipient dialogue",
                "other candidate identifiers and comparison evidence",
                "reviewer identifiers and internal digests",
            ]
        )
        return {
            "included_data_classes": list(self.included_data_classes),
            "exclusions": list(self.exclusions),
            "media_manifest": {
                "raw_care_recipient_media_included": False,
                "generated_audio_included": False,
                "candidate_audio_collected": False,
                "candidate_video_collected": False,
            },
            "co_subject_manifest": {
                "handling": "REDACTED_OR_EXCLUDED",
                "redacted_fields": redacted_fields,
                "unrelated_subject_records_included": False,
            },
        }


def resolve_export_subject(
    organization: Organization,
    *,
    subject_kind: str,
    subject_uuid: uuid.UUID,
) -> SubjectExportInventory:
    """Resolve the declared subject without cross-kind or cross-tenant aliasing."""

    if subject_kind == ConsentSubjectKind.CARE_RECIPIENT:
        recipient = CareRecipient.objects.filter(
            organization=organization,
            id=subject_uuid,
        ).first()
        if recipient is None:
            raise ValidationError("The selected care recipient is unavailable in this organization")
        return SubjectExportInventory(
            organization=organization,
            subject_kind=subject_kind,
            subject_uuid=subject_uuid,
            recipient=recipient,
        )
    if subject_kind != ConsentSubjectKind.CARE_WORKER_CANDIDATE:
        raise ValidationError("Privacy export subject type is unsupported")

    workers = list(
        CareWorker.objects.filter(organization=organization)
        .filter(Q(id=subject_uuid) | Q(user_id=subject_uuid))
        .select_related("user")[:2]
    )
    if len(workers) > 1:
        raise ValidationError("Candidate subject identity is ambiguous and requires human review")
    worker = workers[0] if workers else None
    candidate_user = worker.user if worker is not None else None
    if candidate_user is None:
        candidate_user = (
            User.objects.filter(
                id=subject_uuid,
                memberships__organization=organization,
                memberships__role=Role.CARE_WORKER,
            )
            .distinct()
            .first()
        )
    candidate_is_known = worker is not None or (
        candidate_user is not None
        and Membership.objects.filter(
            organization=organization,
            user=candidate_user,
            role=Role.CARE_WORKER,
        ).exists()
    )
    if not candidate_is_known:
        raise ValidationError("The selected candidate is unavailable in this organization")
    if candidate_user is not None:
        canonical_uuid = candidate_user.id
    elif worker is not None:
        canonical_uuid = worker.id
    else:  # Defensive: candidate_is_known above already excludes this state.
        raise ValidationError("Candidate subject identity is unavailable")
    if subject_uuid != canonical_uuid:
        raise ValidationError("Candidate subject identity does not match the selected record")
    return SubjectExportInventory(
        organization=organization,
        subject_kind=subject_kind,
        subject_uuid=subject_uuid,
        worker=worker,
        candidate_user=candidate_user,
    )


def deletion_classes_for_subject_kind(subject_kind: str) -> tuple[str, ...]:
    if subject_kind == ConsentSubjectKind.CARE_RECIPIENT:
        return RECIPIENT_DELETION_CLASSES
    if subject_kind == ConsentSubjectKind.CARE_WORKER_CANDIDATE:
        return CANDIDATE_DELETION_CLASSES
    raise ValidationError("Deletion subject type is unsupported")


def deletion_subject_label(inventory: SubjectExportInventory) -> str:
    """Return a readable pseudonymous label without exposing a login identifier."""

    if inventory.recipient is not None:
        return f"Recipient — {inventory.recipient.display_code}"
    if inventory.worker is not None:
        return f"Candidate — {inventory.worker.display_code}"
    if inventory.candidate_user is not None:
        label = inventory.candidate_user.display_label.strip()
        return f"Candidate — {label or 'care worker'}"
    raise ValidationError("Deletion subject label is unavailable")


def deletion_request_fingerprint(
    organization_id: uuid.UUID,
    *,
    subject_kind: str,
    subject_uuid: uuid.UUID,
    requested_classes: Iterable[str],
) -> str:
    allowed = deletion_classes_for_subject_kind(subject_kind)
    selected = list(requested_classes)
    selected_set = set(selected)
    if not selected or len(selected) != len(selected_set):
        raise ValidationError("Deletion data classes must be a non-empty unique list")
    if not selected_set.issubset(set(allowed)):
        raise ValidationError("A deletion data class is incompatible with this subject type")
    ordered = [value for value in allowed if value in selected_set]
    value = {
        "contract": "deletion-request-2.0",
        "organization_id": str(organization_id),
        "subject_kind": subject_kind,
        "subject_uuid": str(subject_uuid),
        "requested_classes": ordered,
    }
    return hashlib.sha256(canonical_json_bytes(value)).hexdigest()


def privacy_export_request_fingerprint(
    organization_id: uuid.UUID,
    *,
    subject_kind: str,
    subject_uuid: uuid.UUID,
    source_revision: str,
) -> str:
    if subject_kind not in ConsentSubjectKind.values:
        raise ValidationError("Privacy export subject type is unsupported")
    if len(source_revision) != 64 or any(
        character not in "0123456789abcdef" for character in source_revision
    ):
        raise ValidationError("Privacy export source revision is invalid")
    value = {
        "contract": "privacy-export-request-1.0",
        "organization_id": str(organization_id),
        "subject_kind": subject_kind,
        "subject_uuid": str(subject_uuid),
        "export_kind": "PRIVACY_PACKAGE",
        "source_revision": source_revision,
    }
    return hashlib.sha256(canonical_json_bytes(value)).hexdigest()


def _revision_value(value: Any) -> Any:
    if isinstance(value, (date, datetime, uuid.UUID)):
        return str(value)
    if isinstance(value, bytes):
        return value.hex()
    if isinstance(value, dict):
        return {
            str(key): _revision_value(nested)
            for key, nested in sorted(value.items(), key=lambda item: str(item[0]))
        }
    if isinstance(value, (list, tuple)):
        return [_revision_value(item) for item in value]
    return value


def _revision_rows(query: Any, *fields: str) -> list[dict[str, Any]]:
    return [
        {key: _revision_value(value) for key, value in row.items()}
        for row in query.order_by("id").values(*fields)
    ]


def subject_export_source_revision(inventory: SubjectExportInventory) -> str:
    """Digest the exact relational/encrypted sources used by a subject package.

    Export requests are idempotent only while this revision is unchanged. This
    prevents an already-generated package from being silently reused after a
    consent, encrypted record, review state, or candidate-progress change.
    """

    from apps.care_profiles.models import (
        CommunicationStyleProfileVersion,
        ProfileItem,
        ProfileVersion,
        RoutineInteraction,
    )
    from apps.governance.models import ConsentGrant, VaultRecord
    from apps.simulations.models import (
        Assessment,
        AssessmentAppeal,
        AssessmentFinding,
        AssessmentPlanSnapshot,
        AssessmentReconciliation,
        RecipientResultShare,
        ScenarioInstance,
        ScenarioSet,
        SimulationSession,
        SimulationTurn,
        SystemDraftObservation,
    )
    from apps.workforce.models import (
        AssessmentComparison,
        PracticeRetest,
        ReadinessRecord,
        TrainingCheckpointProgress,
        TrainingModuleProgress,
        TrainingPlan,
    )

    organization = inventory.organization
    source_object_ids: set[uuid.UUID] = set()
    revision: dict[str, Any] = {
        "contract": "subject-export-source-revision-1.0",
        "organization_id": str(organization.id),
        "subject_kind": inventory.subject_kind,
        "subject_uuid": str(inventory.subject_uuid),
        "consents": _revision_rows(
            ConsentGrant.objects.filter(
                organization=organization,
                subject_uuid=inventory.subject_uuid,
                subject_kind=inventory.subject_kind,
            ),
            "id",
            "purpose",
            "status",
            "contract_version",
            "collection_types",
            "effective_at",
            "expires_at",
            "revoked_at",
            "details_record_id",
            "details_record__content_digest",
            "details_record__revision",
        ),
    }
    if inventory.recipient is not None:
        recipient = inventory.recipient
        profiles = ProfileVersion.objects.filter(
            organization=organization,
            recipient=recipient,
        )
        profile_ids = list(profiles.values_list("id", flat=True))
        items = ProfileItem.objects.filter(
            organization=organization,
            profile_version_id__in=profile_ids,
        )
        styles = CommunicationStyleProfileVersion.objects.filter(
            organization=organization,
            style_profile__recipient=recipient,
        )
        routines = RoutineInteraction.objects.filter(
            organization=organization,
            recipient=recipient,
        )
        scenario_sets = ScenarioSet.objects.filter(
            organization=organization,
            profile_version_id__in=profile_ids,
        )
        scenario_set_ids = list(scenario_sets.values_list("id", flat=True))
        instances = ScenarioInstance.objects.filter(
            organization=organization,
            scenario_set_id__in=scenario_set_ids,
        )
        plans = AssessmentPlanSnapshot.objects.filter(
            organization=organization,
            recipient=recipient,
        )
        result_shares = RecipientResultShare.objects.filter(
            organization=organization,
            recipient=recipient,
        )
        for query in (items, styles, routines, instances, plans, result_shares):
            source_object_ids.update(query.values_list("id", flat=True))
        revision.update(
            {
                "profiles": _revision_rows(
                    profiles,
                    "id",
                    "version_number",
                    "state",
                    "contribution_consent_grant_id",
                    "published_at",
                    "revoked_at",
                ),
                "profile_items": _revision_rows(
                    items,
                    "id",
                    "profile_version_id",
                    "dimension",
                    "source_label",
                    "verification_status",
                    "source_date",
                    "review_by",
                    "conflict_group",
                    "may_use_for_scenarios",
                    "content_record_id",
                ),
                "communication_styles": _revision_rows(
                    styles,
                    "id",
                    "source_profile_version_id",
                    "consent_grant_id",
                    "version_number",
                    "state",
                    "content_record_id",
                    "published_at",
                    "revoked_at",
                ),
                "routine_interactions": _revision_rows(
                    routines,
                    "id",
                    "state",
                    "consent_grant_id",
                    "retention_consent_grant_id",
                    "media_record_id",
                    "annotation_record_id",
                    "media_content_type",
                    "declared_duration_seconds",
                    "uploaded_at",
                    "media_expires_at",
                    "hold_until",
                    "hold_reason_code",
                ),
                "scenario_sets": _revision_rows(
                    scenario_sets,
                    "id",
                    "profile_version_id",
                    "consent_grant_id",
                    "ontology_version",
                    "rubric_version",
                    "policy_version",
                    "scenario_set_version",
                    "operational_mode",
                    "seed",
                    "selected_categories",
                    "difficulty_distribution",
                    "state",
                    "compiler_digest",
                    "published_at",
                ),
                "scenario_instances": _revision_rows(
                    instances,
                    "id",
                    "scenario_set_id",
                    "ordinal",
                    "template_id",
                    "category",
                    "template_version",
                    "content_record_id",
                ),
                "assessment_plans": _revision_rows(
                    plans,
                    "id",
                    "scenario_set_id",
                    "profile_version_id",
                    "state",
                    "plan_version",
                    "rubric_version",
                    "policy_version",
                    "generator_version",
                    "compiler_digest",
                    "plan_digest",
                    "published_at",
                    "content_record_id",
                ),
                "recipient_result_shares": _revision_rows(
                    result_shares,
                    "id",
                    "assessment_id",
                    "package_id",
                    "package__state",
                    "package__assessment_result_version",
                    "assessment_result_version",
                    "assessment__state",
                    "assessment__result_version",
                    "state",
                    "stale_reason_code",
                    "recipient_consent_grant_id",
                    "recipient_consent_grant__status",
                    "recipient_consent_grant__expires_at",
                    "candidate_consent_grant_id",
                    "candidate_consent_grant__status",
                    "candidate_consent_grant__expires_at",
                    "notice_version",
                    "notice_disclosure_digest",
                    "assessment__session__notice_acceptance__notice_version",
                    "assessment__session__notice_acceptance__disclosure_digest",
                    "summary_record_id",
                    "summary_record__content_digest",
                    "summary_record__revision",
                    "published_at",
                    "staled_at",
                ),
            }
        )
    else:
        candidate = inventory.candidate_user
        sessions = SimulationSession.objects.none()
        if candidate is not None:
            sessions = SimulationSession.objects.filter(
                organization=organization,
                candidate=candidate,
            )
        session_ids = list(sessions.values_list("id", flat=True))
        turns = SimulationTurn.objects.filter(
            organization=organization,
            session_id__in=session_ids,
        )
        assessments = Assessment.objects.filter(
            organization=organization,
            session_id__in=session_ids,
        )
        assessment_ids = list(assessments.values_list("id", flat=True))
        findings = AssessmentFinding.objects.filter(
            organization=organization,
            assessment_id__in=assessment_ids,
        )
        appeals = AssessmentAppeal.objects.filter(
            organization=organization,
            assessment_id__in=assessment_ids,
        )
        drafts = SystemDraftObservation.objects.filter(
            organization=organization,
            assessment_id__in=assessment_ids,
        )
        reconciliations = AssessmentReconciliation.objects.filter(
            organization=organization,
            assessment_id__in=assessment_ids,
        )
        result_shares = RecipientResultShare.objects.filter(
            organization=organization,
            candidate=candidate,
        )
        worker = inventory.worker
        training_plans = TrainingPlan.objects.none()
        readiness = ReadinessRecord.objects.none()
        retests = PracticeRetest.objects.none()
        if worker is not None:
            training_plans = TrainingPlan.objects.filter(
                organization=organization,
                worker=worker,
            )
            readiness = ReadinessRecord.objects.filter(
                organization=organization,
                worker=worker,
            )
            retests = PracticeRetest.objects.filter(
                organization=organization,
                worker=worker,
            )
        training_plan_ids = list(training_plans.values_list("id", flat=True))
        module_progress = TrainingModuleProgress.objects.filter(
            organization=organization,
            plan_id__in=training_plan_ids,
        )
        module_progress_ids = list(module_progress.values_list("id", flat=True))
        checkpoints = TrainingCheckpointProgress.objects.filter(
            organization=organization,
            module_progress_id__in=module_progress_ids,
        )
        retest_ids = list(retests.values_list("id", flat=True))
        comparisons = AssessmentComparison.objects.filter(
            organization=organization,
            retest_id__in=retest_ids,
        )
        source_object_ids.update(sessions.values_list("id", flat=True))
        source_object_ids.update(turns.values_list("id", flat=True))
        source_object_ids.update(drafts.values_list("id", flat=True))
        source_object_ids.update(training_plans.values_list("id", flat=True))
        source_object_ids.update(readiness.values_list("id", flat=True))
        source_object_ids.update(comparisons.values_list("id", flat=True))
        source_object_ids.update(result_shares.values_list("id", flat=True))
        revision.update(
            {
                "candidate_worker": (
                    {
                        "id": str(worker.id),
                        "user_id": str(worker.user_id) if worker.user_id is not None else None,
                        "active": worker.active,
                    }
                    if worker is not None
                    else None
                ),
                "sessions": _revision_rows(
                    sessions,
                    "id",
                    "notice_acceptance_id",
                    "state",
                    "current_ordinal",
                    "engine_state",
                    "revision",
                    "accommodation_requested",
                    "accommodation_record_id",
                    "started_at",
                    "completed_at",
                    "updated_at",
                ),
                "turns": _revision_rows(
                    turns,
                    "id",
                    "session_id",
                    "sequence",
                    "response_record_id",
                    "rationale_record_id",
                ),
                "assessments": _revision_rows(
                    assessments,
                    "id",
                    "session_id",
                    "rubric_version",
                    "state",
                    "critical_review_required",
                    "second_review_decision",
                    "human_review_outcome",
                    "finalized_at",
                    "amendment_number",
                    "result_version",
                    "updated_at",
                ),
                "findings": _revision_rows(
                    findings,
                    "id",
                    "assessment_id",
                    "criterion_code",
                    "finding",
                    "critical_flag",
                    "reviewed_at",
                    "amendment_number",
                    "origin",
                ),
                "appeals": _revision_rows(
                    appeals,
                    "id",
                    "assessment_id",
                    "state",
                    "created_at",
                    "updated_at",
                ),
                "system_drafts": _revision_rows(
                    drafts,
                    "id",
                    "assessment_id",
                    "turn_id",
                    "criterion_code",
                    "generator_version",
                    "rule_version",
                    "reason_code",
                    "draft_record_id",
                    "disposition",
                    "resulting_finding_id",
                    "disposed_at",
                ),
                "reconciliations": _revision_rows(
                    reconciliations,
                    "id",
                    "assessment_id",
                    "state",
                    "opened_at",
                    "resolved_outcome",
                    "resolved_at",
                ),
                "training_plans": _revision_rows(
                    training_plans,
                    "id",
                    "state",
                    "catalog_version",
                    "details_record_id",
                    "approved_at",
                    "assigned_at",
                    "completed_at",
                    "expires_at",
                ),
                "training_module_progress": _revision_rows(
                    module_progress,
                    "id",
                    "plan_id",
                    "module_code",
                    "module_version",
                    "state",
                    "worker_completed_at",
                    "reviewer_approved_at",
                    "updated_at",
                ),
                "training_checkpoints": _revision_rows(
                    checkpoints,
                    "id",
                    "module_progress_id",
                    "checkpoint_code",
                    "completed_at",
                ),
                "practice_retests": _revision_rows(
                    retests,
                    "id",
                    "training_plan_id",
                    "baseline_assessment_id",
                    "rubric_version",
                    "retest_session_id",
                    "retest_assessment_id",
                    "state",
                    "completed_at",
                    "updated_at",
                ),
                "assessment_comparisons": _revision_rows(
                    comparisons,
                    "id",
                    "retest_id",
                    "comparison_version",
                    "baseline_amendment_number",
                    "retest_amendment_number",
                    "rule_version",
                    "basis_digest",
                    "details_record_id",
                    "state",
                    "updated_at",
                ),
                "readiness": _revision_rows(
                    readiness,
                    "id",
                    "rubric_version",
                    "training_plan_id",
                    "basis_assessment_id",
                    "basis_retest_id",
                    "basis_assessment_amendment_number",
                    "state",
                    "review_date",
                    "expires_at",
                    "details_record_id",
                    "updated_at",
                ),
                "recipient_result_shares": _revision_rows(
                    result_shares,
                    "id",
                    "assessment_id",
                    "package_id",
                    "package__state",
                    "package__assessment_result_version",
                    "assessment_result_version",
                    "assessment__state",
                    "assessment__result_version",
                    "state",
                    "stale_reason_code",
                    "recipient_consent_grant_id",
                    "recipient_consent_grant__status",
                    "recipient_consent_grant__expires_at",
                    "candidate_consent_grant_id",
                    "candidate_consent_grant__status",
                    "candidate_consent_grant__expires_at",
                    "notice_version",
                    "notice_disclosure_digest",
                    "assessment__session__notice_acceptance__notice_version",
                    "assessment__session__notice_acceptance__disclosure_digest",
                    "summary_record_id",
                    "summary_record__content_digest",
                    "summary_record__revision",
                    "published_at",
                    "staled_at",
                ),
            }
        )
    revision["encrypted_sources"] = _revision_rows(
        VaultRecord.objects.filter(
            organization=organization,
            object_uuid__in=source_object_ids,
        ),
        "id",
        "object_uuid",
        "record_type",
        "schema_version",
        "content_digest",
        "payload_size",
        "revision",
    )
    return hashlib.sha256(canonical_json_bytes(revision)).hexdigest()
