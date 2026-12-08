"""Candidate self-service privacy request creation.

This module deliberately creates reviewable request metadata only. It cannot
generate exports, download files, approve deletions, or execute deletion work.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from apps.organizations.models import Membership, MembershipStatus, Organization, Role, User
from apps.organizations.policies import user_is_allowed

from .audit import append_event
from .consent_matrix import EXPORT_PACKAGE
from .consent_policy import require_effective_consent
from .models import (
    ConsentPurpose,
    ConsentSubjectKind,
    DeletionDataClass,
    DeletionRequest,
    PrivacyExport,
)
from .subject_inventory import (
    OPEN_EXPORT_STATUSES,
    PRIVACY_EXPORT_SCHEMA_VERSION,
    privacy_export_request_fingerprint,
    resolve_export_subject,
    subject_export_source_revision,
)

CANDIDATE_SELF_DELETION_CLASSES = (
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
_CANDIDATE_SELF_DELETION_CLASS_SET = frozenset(CANDIDATE_SELF_DELETION_CLASSES)


class CandidatePrivacyRequestError(ValueError):
    """Raised when candidate self-service request authority is unavailable."""


def _require_candidate_request_access(actor: User, organization: Organization) -> None:
    if not user_is_allowed(actor, organization, "privacy.request"):
        raise CandidatePrivacyRequestError(
            "An active care-worker membership is required for this self-service request"
        )
    if not Membership.objects.filter(
        organization=organization,
        user=actor,
        role=Role.CARE_WORKER,
        status=MembershipStatus.ACTIVE,
        user__is_active=True,
        user__deleted_at__isnull=True,
        organization__is_active=True,
    ).exists():
        raise CandidatePrivacyRequestError(
            "An active care-worker membership is required for this self-service request"
        )


@transaction.atomic
def create_candidate_export_request(
    *,
    actor: User,
    organization: Organization,
) -> PrivacyExport:
    """Create an ungenerated export request bound to the candidate's exact grant."""
    _require_candidate_request_access(actor, organization)
    inventory = resolve_export_subject(
        organization,
        subject_kind=ConsentSubjectKind.CARE_WORKER_CANDIDATE,
        subject_uuid=actor.id,
    )
    consent_grant = require_effective_consent(
        organization,
        subject_uuid=actor.id,
        purpose=ConsentPurpose.EXPORT,
        subject_kind=ConsentSubjectKind.CARE_WORKER_CANDIDATE,
        required_collections=(EXPORT_PACKAGE,),
        lock=True,
    )
    now = timezone.now()
    fingerprint = privacy_export_request_fingerprint(
        organization.id,
        subject_kind=ConsentSubjectKind.CARE_WORKER_CANDIDATE,
        subject_uuid=actor.id,
        source_revision=subject_export_source_revision(inventory),
    )
    superseded = list(
        PrivacyExport.objects.select_for_update()
        .filter(
            organization=organization,
            subject_kind=ConsentSubjectKind.CARE_WORKER_CANDIDATE,
            subject_uuid=actor.id,
            status__in=OPEN_EXPORT_STATUSES,
        )
        .exclude(request_fingerprint=fingerprint)
    )
    for prior in superseded:
        prior.status = "EXPIRED"
        prior.save(update_fields=("status",))
        append_event(
            organization=organization,
            actor_uuid=actor.id,
            action_code="privacy.export_expired",
            object_type="privacy_export",
            object_uuid=prior.id,
            result_code="SUCCESS",
        )
    expired = list(
        PrivacyExport.objects.select_for_update().filter(
            organization=organization,
            request_fingerprint=fingerprint,
            status="READY",
            expires_at__lte=now,
        )
    )
    for prior in expired:
        prior.status = "EXPIRED"
        prior.save(update_fields=("status",))
        append_event(
            organization=organization,
            actor_uuid=actor.id,
            action_code="privacy.export_expired",
            object_type="privacy_export",
            object_uuid=prior.id,
            result_code="SUCCESS",
        )
    existing = (
        PrivacyExport.objects.select_for_update()
        .filter(
            organization=organization,
            request_fingerprint=fingerprint,
            status__in=OPEN_EXPORT_STATUSES,
            expires_at__gt=now,
        )
        .order_by("created_at", "id")
        .first()
    )
    if existing is not None:
        return existing
    export = PrivacyExport.objects.create(
        organization=organization,
        subject_uuid=actor.id,
        subject_kind=ConsentSubjectKind.CARE_WORKER_CANDIDATE,
        consent_grant=consent_grant,
        schema_version=PRIVACY_EXPORT_SCHEMA_VERSION,
        request_fingerprint=fingerprint,
        requested_by=actor,
        encrypted=True,
        status="REQUESTED",
        expires_at=now + timedelta(hours=organization.export_retention_hours),
    )
    append_event(
        organization=organization,
        actor_uuid=actor.id,
        action_code="privacy.export_requested",
        object_type="privacy_export",
        object_uuid=export.id,
        result_code="SUCCESS",
    )
    return export


def _normalize_candidate_deletion_classes(values: Iterable[str]) -> list[str]:
    selected = list(values)
    if not selected:
        raise CandidatePrivacyRequestError("At least one deletion data class is required")
    if len(selected) != len(set(selected)):
        raise CandidatePrivacyRequestError("Each deletion data class may be selected only once")
    if any(value not in _CANDIDATE_SELF_DELETION_CLASS_SET for value in selected):
        raise CandidatePrivacyRequestError(
            "A selected data class is unavailable for candidate self-service"
        )
    selected_set = set(selected)
    return [value for value in CANDIDATE_SELF_DELETION_CLASSES if value in selected_set]


@transaction.atomic
def create_candidate_deletion_request(
    *,
    actor: User,
    organization: Organization,
    requested_classes: Iterable[str],
) -> DeletionRequest:
    """Create a candidate-subject deletion request pending administrator review."""
    _require_candidate_request_access(actor, organization)
    normalized_classes = _normalize_candidate_deletion_classes(requested_classes)
    # Local import avoids a module cycle while keeping every deletion request on
    # the same tenant lock, fingerprint, encrypted-reason, and audit path.
    from .services import GovernanceTransitionError, create_deletion_request

    try:
        deletion, _created = create_deletion_request(
            organization,
            subject_kind=ConsentSubjectKind.CARE_WORKER_CANDIDATE,
            subject_uuid=actor.id,
            requested_classes=normalized_classes,
            actor=actor,
            request_reason=(
                "Candidate requested deletion of the selected candidate-owned data classes."
            ),
            confirmation_method="CANDIDATE_SELF_SERVICE",
            confirmation_text="CANDIDATE_SELF_SERVICE",
            self_service=True,
        )
    except GovernanceTransitionError as exc:
        raise CandidatePrivacyRequestError(str(exc)) from exc
    return deletion
