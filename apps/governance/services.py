"""Consent transitions, retention, export metadata, and deletion orchestration."""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import timedelta
from re import fullmatch
from typing import Any, cast

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import F, Q
from django.utils import timezone

from apps.organizations.models import Organization, User
from apps.organizations.policies import user_is_allowed
from care4.json_tools import canonical_json_bytes, utc_timestamp, validate_schema

from .audit import append_event
from .consent_matrix import (
    ALL_COLLECTION_TYPES,
    CONSENT_CONTRACT_VERSION,
    EXPORT_PACKAGE,
    validate_consent_contract,
)
from .consent_policy import ConsentUnavailableError, require_effective_consent
from .crypto import (
    VaultError,
    VaultIntegrityError,
    decrypt_linked_json,
    delete_vault_record,
    prepare_vault_record_deletion,
    put_encrypted_json,
)
from .file_deletion import (
    JournalProgress,
    PhysicalFileDeletionError,
    PhysicalFileDeletionIntegrityError,
    adopt_subject_file_deletions,
    finalize_physical_file_deletion,
    mark_journal_progress_accounted,
    recover_physical_file_deletions,
    stage_vault_record_deletion,
    unaccounted_journal_progress,
)
from .models import (
    AuthorityStatus,
    ConsentGrant,
    ConsentPurpose,
    ConsentState,
    ConsentSubjectKind,
    DeletionDataClass,
    DeletionRequest,
    DeletionState,
    PrivacyExport,
    VaultRecord,
)
from .subject_inventory import (
    OPEN_DELETION_STATES,
    OPEN_EXPORT_STATUSES,
    PRIVACY_EXPORT_SCHEMA_VERSION,
    SubjectExportInventory,
    deletion_classes_for_subject_kind,
    deletion_request_fingerprint,
    deletion_subject_label,
    privacy_export_request_fingerprint,
    resolve_export_subject,
    subject_export_source_revision,
)

CONSENT_TRANSITIONS: dict[str, frozenset[str]] = {
    ConsentState.DRAFT: frozenset({ConsentState.PENDING_REVIEW, ConsentState.REJECTED}),
    ConsentState.PENDING_REVIEW: frozenset({ConsentState.ACTIVE, ConsentState.REJECTED}),
    ConsentState.ACTIVE: frozenset({ConsentState.REVOKED, ConsentState.EXPIRED}),
    ConsentState.REVOKED: frozenset(),
    ConsentState.EXPIRED: frozenset(),
    ConsentState.REJECTED: frozenset(),
}


class GovernanceTransitionError(ValueError):
    pass


def consent_details_payload(grant: ConsentGrant) -> dict[str, Any]:
    """Return bounded supporting details bound to this exact consent grant."""
    record = grant.details_record
    if record is None:
        return {
            "schema_version": grant.schema_version,
            "collection_types": [],
            "retention_terms": {
                "default_days": 0,
                "maximum_days": 1,
                "delete_on_revocation": False,
                "backup_limitation_acknowledged": False,
            },
        }
    payload = decrypt_linked_json(
        record,
        organization_id=grant.organization_id,
        object_uuid=grant.id,
        record_type="consent_supporting_details",
        schema_version=grant.schema_version,
    )
    allowed_keys = {
        "schema_version",
        "subject_kind",
        "collection_types",
        "retention_terms",
        "supporting_details",
    }
    if not isinstance(payload, dict) or not set(payload).issubset(allowed_keys):
        raise VaultIntegrityError("Encrypted consent details are invalid")
    collection_types = payload.get("collection_types")
    retention_terms = payload.get("retention_terms")
    if (
        payload.get("schema_version") != grant.schema_version
        or not isinstance(collection_types, list)
        or not collection_types
        or len(collection_types) > 16
        or len(collection_types) != len(set(collection_types))
        or any(item not in ALL_COLLECTION_TYPES for item in collection_types)
        or not isinstance(retention_terms, dict)
        or set(retention_terms)
        != {
            "default_days",
            "maximum_days",
            "delete_on_revocation",
            "backup_limitation_acknowledged",
        }
    ):
        raise VaultIntegrityError("Encrypted consent details are invalid")
    default_days = retention_terms["default_days"]
    maximum_days = retention_terms["maximum_days"]
    if (
        type(default_days) is not int
        or type(maximum_days) is not int
        or not 0 <= default_days <= 3650
        or not 1 <= maximum_days <= 3650
        or default_days > maximum_days
        or type(retention_terms["delete_on_revocation"]) is not bool
        or type(retention_terms["backup_limitation_acknowledged"]) is not bool
    ):
        raise VaultIntegrityError("Encrypted consent details are invalid")
    subject_kind = payload.get("subject_kind")
    supporting_details = payload.get("supporting_details", "")
    if (
        (
            subject_kind is not None
            and subject_kind not in {"CARE_RECIPIENT", "CARE_WORKER_CANDIDATE"}
        )
        or not isinstance(supporting_details, str)
        or len(supporting_details) > 2000
    ):
        raise VaultIntegrityError("Encrypted consent details are invalid")
    if grant.contract_version == CONSENT_CONTRACT_VERSION and (
        subject_kind != grant.subject_kind or collection_types != grant.collection_types
    ):
        raise VaultIntegrityError("Encrypted and relational consent scope metadata do not agree")
    return cast(dict[str, Any], payload)


def consent_document(grant: ConsentGrant) -> dict[str, Any]:
    details = consent_details_payload(grant)
    authority_by_status: dict[str, str] = {
        AuthorityStatus.UNVERIFIED: (
            "PENDING" if grant.status == ConsentState.PENDING_REVIEW else "NOT_REVIEWED"
        ),
        AuthorityStatus.ACCEPTED: "ACCEPTED_BY_CUSTOMER",
        AuthorityStatus.REJECTED: "REJECTED_BY_CUSTOMER",
    }
    authority = authority_by_status[grant.authority_status]
    return {
        "schema_version": grant.schema_version,
        "grant_id": str(grant.id),
        "organization_id": str(grant.organization_id),
        "subject_pseudonymous_id": str(grant.subject_uuid),
        "grantor_pseudonymous_id": str(grant.grantor_uuid),
        "notice_id": str(grant.notice_id),
        "notice_version": grant.notice_version,
        "contract_version": grant.contract_version,
        "subject_kind": grant.subject_kind,
        "claimed_authority_basis": grant.claimed_authority_basis,
        "authority_verification_status": authority,
        "purpose": grant.purpose,
        "scope": [grant.scope_code],
        "collection_types": grant.collection_types,
        "retention_terms": details["retention_terms"],
        "state": grant.status,
        "effective_at": utc_timestamp(grant.effective_at) if grant.effective_at else None,
        "expires_at": utc_timestamp(grant.expires_at) if grant.expires_at else None,
        "revoked_at": utc_timestamp(grant.revoked_at) if grant.revoked_at else None,
        "reviewer_pseudonymous_id": (str(grant.reviewed_by_id) if grant.reviewed_by_id else None),
        "encrypted_supporting_details_reference": (
            str(grant.details_record_id) if grant.details_record_id else None
        ),
        "audit_event_id": str(grant.audit_event_uuid) if grant.audit_event_uuid else None,
    }


def submit_consent_for_review(grant: ConsentGrant, *, actor: User) -> ConsentGrant:
    return transition_consent(grant, ConsentState.PENDING_REVIEW, actor=actor)


def transition_consent(
    grant: ConsentGrant,
    target: str,
    *,
    actor: User,
    authority_status: str | None = None,
) -> ConsentGrant:
    if not user_is_allowed(actor, grant.organization, "consent.review"):
        raise GovernanceTransitionError(
            "Actor is not authorized to review consent for this organization"
        )
    if authority_status is not None and authority_status not in AuthorityStatus.values:
        raise GovernanceTransitionError("Unsupported authority-review status")
    with transaction.atomic():
        locked = (
            ConsentGrant.objects.select_for_update()
            .select_related("organization", "details_record")
            .get(id=grant.id)
        )
        if not user_is_allowed(actor, locked.organization, "consent.review"):
            raise GovernanceTransitionError(
                "Actor is not authorized to review consent for this organization"
            )
        if target not in CONSENT_TRANSITIONS.get(locked.status, frozenset()):
            raise GovernanceTransitionError(
                f"Consent transition {locked.status} -> {target} is not allowed"
            )
        if target == ConsentState.ACTIVE:
            if authority_status is not None:
                locked.authority_status = authority_status
            if locked.authority_status != AuthorityStatus.ACCEPTED:
                raise GovernanceTransitionError("Accepted authority review is required")
            activated_at = timezone.now()
            try:
                validate_consent_contract(locked, at=activated_at)
                details = consent_details_payload(locked)
            except (ValidationError, VaultIntegrityError) as exc:
                raise GovernanceTransitionError(
                    "Consent purpose, subject, collections, or encrypted scope is invalid"
                ) from exc
            if (
                details["retention_terms"]["default_days"]
                > details["retention_terms"]["maximum_days"]
            ):
                raise GovernanceTransitionError("Consent retention terms are invalid")
            if locked.expires_at is not None and locked.expires_at <= activated_at:
                raise GovernanceTransitionError("An expired consent grant cannot be activated")
            locked.reviewed_by = actor
            locked.effective_at = activated_at
        elif target == ConsentState.REVOKED:
            locked.revoked_at = timezone.now()
        elif target == ConsentState.REJECTED:
            locked.reviewed_by = actor
            if authority_status:
                locked.authority_status = authority_status
        locked.status = target
        locked.save()
        validate_schema(consent_document(locked), "consent_grant")
        event = append_event(
            organization=locked.organization,
            actor_uuid=actor.id,
            action_code=f"consent.{target.lower()}",
            object_type="consent_grant",
            object_uuid=locked.id,
            result_code="SUCCESS",
        )
        ConsentGrant.objects.filter(id=locked.id).update(audit_event_uuid=event.id)
        locked.audit_event_uuid = event.id
        if target == ConsentState.REVOKED:
            _apply_consent_revocation_consequences(locked, actor=actor)
        return locked


def _apply_consent_revocation_consequences(grant: ConsentGrant, *, actor: User) -> None:
    """Apply the centralized, purpose-specific fail-closed consequence matrix."""

    from apps.simulations.models import (
        AssessmentPlanSnapshot,
        AssessmentPlanState,
        RecipientResultShare,
        RecipientResultShareState,
        ScenarioSet,
        ScenarioSetState,
        SessionState,
        SimulationSession,
        SyntheticUtterancePlan,
        SyntheticUtterancePlanState,
    )
    from apps.workforce.models import (
        AssessmentComparison,
        AssessmentComparisonState,
        PracticeRetest,
        PracticeRetestState,
        ReadinessRecord,
        ReadinessState,
        TrainingPlan,
        TrainingState,
    )

    now = timezone.now()
    affected_session_ids: set[uuid.UUID] = set()
    if grant.purpose == ConsentPurpose.NON_IDENTIFYING_SYNTHETIC_SPEECH_PRESENTATION:
        from apps.care_profiles.services import revoke_communication_styles_for_consent

        revoke_communication_styles_for_consent(grant, actor_uuid=actor.id)

    if grant.purpose in {ConsentPurpose.ROUTINE_RECORDING, ConsentPurpose.ROUTINE_RETENTION}:
        requested_classes: list[str] = [str(DeletionDataClass.ROUTINE_MEDIA)]
        if grant.purpose == ConsentPurpose.ROUTINE_RETENTION:
            requested_classes.append(str(DeletionDataClass.ROUTINE_ANNOTATIONS))
        create_deletion_request(
            grant.organization,
            subject_kind=grant.subject_kind,
            subject_uuid=grant.subject_uuid,
            requested_classes=requested_classes,
            actor=actor,
            request_reason=(
                "Purpose-specific consent was revoked; eligible application-managed routine "
                "content is queued for reviewed deletion under the recorded retention policy."
            ),
            confirmation_method="POLICY_TRIGGERED",
            confirmation_text="POLICY_TRIGGERED",
            policy_triggered=True,
        )

    if grant.purpose == ConsentPurpose.EXPORT:
        for export in PrivacyExport.objects.select_for_update().filter(
            organization=grant.organization,
            consent_grant=grant,
            status__in=OPEN_EXPORT_STATUSES,
        ):
            export.status = "EXPIRED"
            export.save(update_fields=("status",))
            append_event(
                organization=grant.organization,
                actor_uuid=actor.id,
                action_code="privacy.export_expired",
                object_type="privacy_export",
                object_uuid=export.id,
                result_code="SUCCESS",
            )

    if grant.purpose in {
        ConsentPurpose.RECIPIENT_RESULT_SHARING,
        ConsentPurpose.ASSESSMENT_RETENTION,
    }:
        from apps.simulations.services import expire_recipient_result_shares_for_consent

        expire_recipient_result_shares_for_consent(grant, actor_uuid=actor.id)

    if grant.purpose == ConsentPurpose.PROFILE_CONTRIBUTION:
        from apps.care_profiles.models import ProfileState, ProfileVersion

        profile_ids = list(
            ProfileVersion.objects.filter(
                organization=grant.organization,
                contribution_consent_grant=grant,
            ).values_list("id", flat=True)
        )
        ProfileVersion.objects.filter(id__in=profile_ids).exclude(
            state=ProfileState.REVOKED
        ).update(state=ProfileState.REVOKED, revoked_at=now)
        scenario_ids = list(
            ScenarioSet.objects.filter(
                organization=grant.organization,
                profile_version_id__in=profile_ids,
            ).values_list("id", flat=True)
        )
        ScenarioSet.objects.filter(id__in=scenario_ids).exclude(
            state=ScenarioSetState.RETIRED
        ).update(state=ScenarioSetState.RETIRED)
        affected_session_ids.update(
            SimulationSession.objects.filter(
                organization=grant.organization,
                scenario_set_id__in=scenario_ids,
            ).values_list("id", flat=True)
        )

    if grant.purpose == ConsentPurpose.SCENARIO_USE:
        scenario_ids = list(
            ScenarioSet.objects.filter(
                organization=grant.organization,
                consent_grant=grant,
            ).values_list("id", flat=True)
        )
        ScenarioSet.objects.filter(id__in=scenario_ids).exclude(
            state=ScenarioSetState.RETIRED
        ).update(state=ScenarioSetState.RETIRED)
        AssessmentPlanSnapshot.objects.filter(
            organization=grant.organization,
            scenario_set_id__in=scenario_ids,
        ).exclude(state=AssessmentPlanState.RETIRED).update(state=AssessmentPlanState.RETIRED)
        affected_session_ids.update(
            SimulationSession.objects.filter(
                organization=grant.organization,
                scenario_set_id__in=scenario_ids,
            ).values_list("id", flat=True)
        )

    if grant.purpose == ConsentPurpose.SIMULATION:
        affected_session_ids.update(
            SimulationSession.objects.filter(
                organization=grant.organization,
                consent_grant=grant,
            ).values_list("id", flat=True)
        )
    if grant.purpose == ConsentPurpose.CANDIDATE_PARTICIPATION:
        affected_session_ids.update(
            SimulationSession.objects.filter(
                organization=grant.organization,
                candidate_participation_consent_grant=grant,
            ).values_list("id", flat=True)
        )
    if grant.purpose == ConsentPurpose.ASSESSMENT_RETENTION:
        affected_session_ids.update(
            SimulationSession.objects.filter(
                organization=grant.organization,
                assessment_retention_consent_grant=grant,
            )
            .exclude(state=SessionState.COMPLETED)
            .values_list("id", flat=True)
        )
        ReadinessRecord.objects.filter(
            organization=grant.organization,
            assessment_retention_consent_grant=grant,
        ).update(state=ReadinessState.REVOKED, updated_at=now)

    if affected_session_ids:
        SimulationSession.objects.filter(
            organization=grant.organization,
            id__in=affected_session_ids,
        ).exclude(state__in=(SessionState.COMPLETED, SessionState.ABANDONED)).update(
            state=SessionState.INVALIDATED,
            revision=F("revision") + 1,
            updated_at=now,
        )
        SyntheticUtterancePlan.objects.filter(
            organization=grant.organization,
            session_id__in=affected_session_ids,
        ).exclude(state=SyntheticUtterancePlanState.REVOKED).update(
            state=SyntheticUtterancePlanState.STALE,
            stale_reason_code="SOURCE_CONSENT_REVOKED",
        )
        RecipientResultShare.objects.filter(
            organization=grant.organization,
            assessment__session_id__in=affected_session_ids,
            state=RecipientResultShareState.CURRENT,
        ).update(
            state=RecipientResultShareState.STALE,
            stale_reason_code="SOURCE_CONSENT_REVOKED",
            staled_at=now,
        )

    if grant.purpose == ConsentPurpose.TRAINING:
        plan_ids = list(
            TrainingPlan.objects.filter(
                organization=grant.organization,
                consent_grant=grant,
            ).values_list("id", flat=True)
        )
        TrainingPlan.objects.filter(id__in=plan_ids).exclude(
            state__in=(TrainingState.COMPLETED, TrainingState.CANCELLED)
        ).update(state=TrainingState.CANCELLED)
        retest_ids = list(
            PracticeRetest.objects.filter(
                organization=grant.organization,
                training_plan_id__in=plan_ids,
            ).values_list("id", flat=True)
        )
        PracticeRetest.objects.filter(id__in=retest_ids).exclude(
            state=PracticeRetestState.CANCELLED
        ).update(state=PracticeRetestState.STALE, updated_at=now)
        AssessmentComparison.objects.filter(
            organization=grant.organization,
            retest_id__in=retest_ids,
            state=AssessmentComparisonState.CURRENT,
        ).update(state=AssessmentComparisonState.STALE, updated_at=now)
        ReadinessRecord.objects.filter(
            organization=grant.organization,
            training_plan_id__in=plan_ids,
        ).update(state=ReadinessState.REVOKED, updated_at=now)

    append_event(
        organization=grant.organization,
        actor_uuid=actor.id,
        action_code="consent.revocation_consequences_applied",
        object_type="consent_grant",
        object_uuid=grant.id,
        result_code="SUCCESS",
    )


def has_active_consent(
    organization: Organization,
    *,
    subject_uuid: uuid.UUID,
    purpose: str,
    scope_code: str | None = None,
    notice_version: str | None = None,
    at: Any | None = None,
) -> bool:
    now = at or timezone.now()
    query = ConsentGrant.objects.filter(
        organization=organization,
        subject_uuid=subject_uuid,
        purpose=purpose,
        status=ConsentState.ACTIVE,
        authority_status=AuthorityStatus.ACCEPTED,
        effective_at__lte=now,
    ).filter(expires_at__isnull=True) | ConsentGrant.objects.filter(
        organization=organization,
        subject_uuid=subject_uuid,
        purpose=purpose,
        status=ConsentState.ACTIVE,
        authority_status=AuthorityStatus.ACCEPTED,
        effective_at__lte=now,
        expires_at__gt=now,
    )
    if scope_code:
        query = query.filter(scope_code=scope_code)
    if notice_version:
        query = query.filter(notice_version=notice_version)
    return query.exists()


def create_export_request(
    organization: Organization,
    *,
    subject_kind: str,
    subject_uuid: uuid.UUID,
    actor: User,
    encrypted: bool,
) -> PrivacyExport:
    if not user_is_allowed(actor, organization, "privacy.export"):
        raise GovernanceTransitionError("Actor is not authorized to export for this organization")
    if subject_kind not in ConsentSubjectKind.values:
        raise GovernanceTransitionError("Privacy export subject type is unsupported")
    try:
        inventory = resolve_export_subject(
            organization,
            subject_kind=subject_kind,
            subject_uuid=subject_uuid,
        )
    except ValidationError as exc:
        raise GovernanceTransitionError(str(exc)) from exc
    fingerprint = privacy_export_request_fingerprint(
        organization.id,
        subject_kind=subject_kind,
        subject_uuid=subject_uuid,
        source_revision=subject_export_source_revision(inventory),
    )
    now = timezone.now()
    with transaction.atomic():
        try:
            consent_grant = require_effective_consent(
                organization,
                subject_uuid=subject_uuid,
                purpose=ConsentPurpose.EXPORT,
                subject_kind=subject_kind,
                required_collections=(EXPORT_PACKAGE,),
                lock=True,
            )
        except ConsentUnavailableError as exc:
            raise GovernanceTransitionError(
                "Active purpose-specific export consent is required"
            ) from exc
        superseded = list(
            PrivacyExport.objects.select_for_update()
            .filter(
                organization=organization,
                subject_kind=subject_kind,
                subject_uuid=subject_uuid,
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
            subject_uuid=subject_uuid,
            subject_kind=subject_kind,
            consent_grant=consent_grant,
            schema_version=PRIVACY_EXPORT_SCHEMA_VERSION,
            request_fingerprint=fingerprint,
            requested_by=actor,
            encrypted=encrypted,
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


_LEGACY_DELETION_CLASS_ALIASES = {
    "routine_media": DeletionDataClass.ROUTINE_MEDIA,
    "exports": DeletionDataClass.EXPORTS,
    "subject_payloads": DeletionDataClass.PROFILE_CONTENT,
}
_ERASED_CODE = "ERASED_BY_VERIFIED_DELETION"
_COMPLETE_CLASS_STATUSES = frozenset({"COMPLETED", "NOT_FOUND"})
_FAILED_CLASS_STATUSES = frozenset({"HELD", "FAILED_RETRYABLE", "FAILED_REVIEW_REQUIRED"})
_DELETION_LEASE_SECONDS = 300


def _is_safe_code(value: str) -> bool:
    return fullmatch(r"[A-Z][A-Z0-9_]{1,63}", value) is not None


def _resolve_deletion_inventory(request: DeletionRequest) -> SubjectExportInventory:
    if request.subject_kind:
        try:
            return resolve_export_subject(
                request.organization,
                subject_kind=request.subject_kind,
                subject_uuid=request.subject_uuid,
            )
        except ValidationError as exc:
            raise GovernanceTransitionError("Deletion subject is unavailable") from exc
    matches: list[SubjectExportInventory] = []
    for subject_kind in ConsentSubjectKind.values:
        try:
            matches.append(
                resolve_export_subject(
                    request.organization,
                    subject_kind=subject_kind,
                    subject_uuid=request.subject_uuid,
                )
            )
        except ValidationError:
            continue
    if len(matches) != 1:
        raise GovernanceTransitionError(
            "Legacy deletion subject type is ambiguous and requires human review"
        )
    return matches[0]


def deletion_request_details_payload(request: DeletionRequest) -> dict[str, Any] | None:
    record = request.request_details_record
    if record is None:
        return None
    payload = decrypt_linked_json(
        record,
        organization_id=request.organization_id,
        object_uuid=request.id,
        record_type="deletion_request_details",
        schema_version="1.0",
        schema_name="deletion_request_details",
    )
    if not isinstance(payload, dict):
        raise GovernanceTransitionError("Deletion request details are unavailable")
    return cast(dict[str, Any], payload)


def deletion_review_payload(request: DeletionRequest) -> dict[str, Any] | None:
    record = request.review_record
    if record is None:
        return None
    payload = decrypt_linked_json(
        record,
        organization_id=request.organization_id,
        object_uuid=request.id,
        record_type="deletion_authority_review",
        schema_version="1.0",
        schema_name="deletion_authority_review",
    )
    if not isinstance(payload, dict):
        raise GovernanceTransitionError("Deletion authority review is unavailable")
    return cast(dict[str, Any], payload)


def create_deletion_request(
    organization: Organization,
    *,
    subject_kind: str,
    subject_uuid: uuid.UUID,
    requested_classes: list[str],
    actor: User,
    request_reason: str,
    confirmation_method: str = "TYPED_BY_REQUESTER",
    confirmation_text: str = "REQUEST DELETION",
    self_service: bool = False,
    policy_triggered: bool = False,
) -> tuple[DeletionRequest, bool]:
    if self_service and policy_triggered:
        raise GovernanceTransitionError("Deletion request authority mode is ambiguous")
    if self_service:
        if (
            subject_kind != ConsentSubjectKind.CARE_WORKER_CANDIDATE
            or subject_uuid != actor.id
            or not user_is_allowed(actor, organization, "privacy.request")
        ):
            raise GovernanceTransitionError("Candidate deletion request scope is unavailable")
    elif policy_triggered:
        if confirmation_method != "POLICY_TRIGGERED" or not user_is_allowed(
            actor, organization, "consent.review"
        ):
            raise GovernanceTransitionError("Policy-triggered deletion authority is unavailable")
    elif not user_is_allowed(actor, organization, "privacy.delete"):
        raise GovernanceTransitionError("Actor is not authorized to request deletion")
    reason = request_reason.strip()
    if not 1 <= len(reason) <= 2000:
        raise GovernanceTransitionError("A bounded deletion request reason is required")
    if confirmation_method not in {
        "TYPED_BY_REQUESTER",
        "CANDIDATE_SELF_SERVICE",
        "POLICY_TRIGGERED",
    }:
        raise GovernanceTransitionError("Deletion confirmation method is unsupported")
    try:
        inventory = resolve_export_subject(
            organization,
            subject_kind=subject_kind,
            subject_uuid=subject_uuid,
        )
        allowed = deletion_classes_for_subject_kind(subject_kind)
    except ValidationError as exc:
        raise GovernanceTransitionError("Deletion subject is unavailable") from exc
    selected = list(requested_classes)
    selected_set = set(selected)
    if (
        not selected
        or len(selected) != len(selected_set)
        or not selected_set.issubset(set(allowed))
    ):
        raise GovernanceTransitionError(
            "Deletion data classes are invalid for the selected subject type"
        )
    normalized = [value for value in allowed if value in selected_set]
    fingerprint = deletion_request_fingerprint(
        organization.id,
        subject_kind=inventory.subject_kind,
        subject_uuid=inventory.subject_uuid,
        requested_classes=normalized,
    )
    with transaction.atomic():
        Organization.objects.select_for_update().get(id=organization.id)
        existing = (
            DeletionRequest.objects.select_for_update()
            .filter(
                organization=organization,
                request_fingerprint=fingerprint,
                state__in=OPEN_DELETION_STATES,
            )
            .order_by("created_at", "id")
            .first()
        )
        if existing is not None:
            return existing, False
        request_id = uuid.uuid4()
        details = {
            "schema_version": "1.0",
            "request_reason": reason,
            "confirmation_method": confirmation_method,
            "confirmation_text_digest": hashlib.sha256(
                confirmation_text.encode("utf-8")
            ).hexdigest(),
        }
        validate_schema(details, "deletion_request_details")
        record = put_encrypted_json(
            organization=organization,
            object_uuid=request_id,
            record_type="deletion_request_details",
            schema_version="1.0",
            value=details,
        )
        deletion = DeletionRequest.objects.create(
            id=request_id,
            organization=organization,
            subject_kind=inventory.subject_kind,
            subject_uuid=inventory.subject_uuid,
            requested_classes=normalized,
            request_fingerprint=fingerprint,
            request_details_record=record,
            requested_by=actor,
        )
        append_event(
            organization=organization,
            actor_uuid=actor.id,
            action_code="privacy.deletion_requested",
            object_type="deletion_request",
            object_uuid=deletion.id,
            result_code="SUCCESS",
        )
        return deletion, True


@dataclass(frozen=True)
class _DeletionTargets:
    subject_kind: str
    subject_aliases: tuple[uuid.UUID, ...]
    recipient_ids: tuple[uuid.UUID, ...]
    worker_ids: tuple[uuid.UUID, ...]
    candidate_user_ids: tuple[uuid.UUID, ...]
    profile_ids: tuple[uuid.UUID, ...]
    scenario_set_ids: tuple[uuid.UUID, ...]
    session_ids: tuple[uuid.UUID, ...]
    assessment_ids: tuple[uuid.UUID, ...]
    training_plan_ids: tuple[uuid.UUID, ...]
    assignment_ids: tuple[uuid.UUID, ...]
    legacy_direct_subject_payloads: bool = False


@dataclass
class _ClassProgress:
    data_class: str
    status: str = "NOT_FOUND"
    records_deleted: int = 0
    files_deleted: int = 0
    safe_error_code: str | None = None
    found: bool = False
    hold_codes: list[str] = field(default_factory=list)
    journal_progress: JournalProgress | None = None

    def finish(self) -> _ClassProgress:
        if self.status in _FAILED_CLASS_STATUSES:
            return self
        self.status = "COMPLETED" if self.found else "NOT_FOUND"
        return self

    def schema_value(self) -> dict[str, Any]:
        return {
            "data_class": self.data_class,
            "status": self.status,
            "records_deleted": self.records_deleted,
            "files_deleted": self.files_deleted,
            "safe_error_code": self.safe_error_code,
        }


def _ordered_uuids(values: set[uuid.UUID]) -> tuple[uuid.UUID, ...]:
    return tuple(sorted(values, key=str))


def _normalize_deletion_classes(raw_classes: Any) -> tuple[list[str], bool]:
    if not isinstance(raw_classes, list) or not raw_classes:
        raise GovernanceTransitionError("At least one deletion data class is required")
    normalized: list[str] = []
    legacy_direct = False
    for raw_value in raw_classes:
        if not isinstance(raw_value, str):
            raise GovernanceTransitionError("Deletion data classes must be strings")
        if raw_value == "subject_payloads":
            legacy_direct = True
        value = _LEGACY_DELETION_CLASS_ALIASES.get(raw_value, raw_value)
        if value not in DeletionDataClass.values:
            raise GovernanceTransitionError("Unsupported deletion data class")
        if value not in normalized:
            normalized.append(value)
    order = {value: index for index, value in enumerate(DeletionDataClass.values)}
    return sorted(normalized, key=order.__getitem__), legacy_direct


def _build_deletion_targets(
    request: DeletionRequest, *, legacy_direct_subject_payloads: bool
) -> _DeletionTargets:
    from apps.care_profiles.models import ProfileVersion
    from apps.simulations.models import Assessment, ScenarioSet, SimulationSession
    from apps.workforce.models import AssignmentReview, TrainingPlan

    organization = request.organization
    inventory = _resolve_deletion_inventory(request)
    recipient_ids: set[uuid.UUID] = set()
    workers: list[Any] = []
    candidate_user_ids: set[uuid.UUID] = set()
    if inventory.subject_kind == ConsentSubjectKind.CARE_RECIPIENT:
        if inventory.recipient is None:
            raise GovernanceTransitionError("Deletion recipient is unavailable")
        recipient_ids.add(inventory.recipient.id)
    else:
        if inventory.worker is not None:
            workers.append(inventory.worker)
        if inventory.candidate_user is not None:
            candidate_user_ids.add(inventory.candidate_user.id)
    worker_ids = {worker.id for worker in workers}
    candidate_user_ids.update(worker.user_id for worker in workers if worker.user_id is not None)
    subject_aliases = {inventory.subject_uuid, *worker_ids, *candidate_user_ids}
    profile_ids = set(
        ProfileVersion.objects.filter(
            organization=organization, recipient_id__in=recipient_ids
        ).values_list("id", flat=True)
    )
    scenario_set_ids = set(
        ScenarioSet.objects.filter(
            organization=organization, profile_version_id__in=profile_ids
        ).values_list("id", flat=True)
    )
    session_query = SimulationSession.objects.filter(organization=organization)
    if inventory.subject_kind == ConsentSubjectKind.CARE_RECIPIENT:
        session_ids = set(
            session_query.filter(
                Q(recipient_id__in=recipient_ids) | Q(scenario_set_id__in=scenario_set_ids)
            ).values_list("id", flat=True)
        )
        # Sessions are co-subject records. Recipient deletion invalidates their future use,
        # but candidate-owned responses, assessments, and training remain candidate-owned.
        assessment_ids: set[uuid.UUID] = set()
        training_plan_ids: set[uuid.UUID] = set()
    else:
        session_ids = set(
            session_query.filter(candidate_id__in=candidate_user_ids).values_list("id", flat=True)
        )
        assessment_ids = set(
            Assessment.objects.filter(
                organization=organization, session_id__in=session_ids
            ).values_list("id", flat=True)
        )
        training_plan_ids = set(
            TrainingPlan.objects.filter(organization=organization)
            .filter(Q(worker_id__in=worker_ids) | Q(assessment_id__in=assessment_ids))
            .values_list("id", flat=True)
        )
    assignment_ids = set(
        AssignmentReview.objects.filter(organization=organization)
        .filter(Q(recipient_id__in=recipient_ids) | Q(candidate_workers__id__in=worker_ids))
        .distinct()
        .values_list("id", flat=True)
    )
    return _DeletionTargets(
        subject_kind=inventory.subject_kind,
        subject_aliases=_ordered_uuids(subject_aliases),
        recipient_ids=_ordered_uuids(recipient_ids),
        worker_ids=_ordered_uuids(worker_ids),
        candidate_user_ids=_ordered_uuids(candidate_user_ids),
        profile_ids=_ordered_uuids(profile_ids),
        scenario_set_ids=_ordered_uuids(scenario_set_ids),
        session_ids=_ordered_uuids(session_ids),
        assessment_ids=_ordered_uuids(assessment_ids),
        training_plan_ids=_ordered_uuids(training_plan_ids),
        assignment_ids=_ordered_uuids(assignment_ids),
        legacy_direct_subject_payloads=legacy_direct_subject_payloads,
    )


_DELETION_IMPACT_COPY: dict[str, tuple[str, str]] = {
    DeletionDataClass.CONSENT_SUPPORTING_DETAILS: (
        "DELETE",
        "Encrypted consent-supporting detail is erased; minimal consent and audit "
        "status is retained for accountability.",
    ),
    DeletionDataClass.PROFILE_CONTENT: (
        "DELETE",
        "Recipient profile content is erased and dependent profile/scenario use is revoked.",
    ),
    DeletionDataClass.ROUTINE_MEDIA: (
        "DELETE",
        "Application-managed routine media is physically deleted and its metadata is minimized.",
    ),
    DeletionDataClass.ROUTINE_ANNOTATIONS: (
        "DELETE",
        "Encrypted structured routine annotations are erased.",
    ),
    DeletionDataClass.GENERATED_SCENARIOS: (
        "REDACT",
        "Recipient-specific scenario content is erased and the scenario set is retired.",
    ),
    DeletionDataClass.SIMULATION_RESPONSES: (
        "REDACT",
        "The candidate's structured responses and optional rationale are erased; "
        "session tombstones remain.",
    ),
    DeletionDataClass.ASSESSMENTS: (
        "DELETE",
        "Candidate-owned assessment evidence, packages, and appeals are erased and "
        "dependent records are invalidated.",
    ),
    DeletionDataClass.ACCOMMODATIONS: (
        "DELETE",
        "Candidate accommodation detail is erased without using accommodation as "
        "assessment evidence.",
    ),
    DeletionDataClass.TRAINING: (
        "DELETE",
        "Candidate training detail and progress are erased and linked readiness is invalidated.",
    ),
    DeletionDataClass.READINESS: (
        "REDACT",
        "Readiness detail is erased and the shared status row is retained only as "
        "revoked accountability metadata.",
    ),
    DeletionDataClass.ASSIGNMENT_SUPPORT: (
        "REDACT",
        "Only this subject's assignment projection is erased; other candidates' "
        "evidence is preserved and the decision is invalidated.",
    ),
    DeletionDataClass.OUTCOMES: (
        "DELETE",
        "Only outcome observations explicitly owned by this subject are erased.",
    ),
    DeletionDataClass.EXPORTS: (
        "DELETE",
        "Application-managed export files for this exact subject are deleted; external "
        "copies remain outside Care4 control.",
    ),
}


def _deletion_target_counts(
    request: DeletionRequest,
    targets: _DeletionTargets,
) -> dict[str, int]:
    """Return bounded domain-row counts without decrypting subject content."""

    from apps.care_profiles.models import ProfileItem, RoutineInteraction
    from apps.simulations.models import (
        Assessment,
        ScenarioInstance,
        SimulationSession,
        SimulationTurn,
    )
    from apps.workforce.models import (
        AssignmentReview,
        OutcomeObservation,
        ReadinessRecord,
        TrainingPlan,
    )

    organization = request.organization
    exact_consent = ConsentGrant.objects.filter(
        organization=organization,
        subject_kind=targets.subject_kind,
        subject_uuid__in=targets.subject_aliases,
        details_record__isnull=False,
    )
    profile_items = ProfileItem.objects.filter(
        organization=organization,
        profile_version_id__in=targets.profile_ids,
        content_record__isnull=False,
    )
    interactions = RoutineInteraction.objects.filter(
        organization=organization,
        recipient_id__in=targets.recipient_ids,
    )
    sessions = SimulationSession.objects.filter(
        organization=organization,
        id__in=targets.session_ids,
    )
    return {
        DeletionDataClass.CONSENT_SUPPORTING_DETAILS: exact_consent.count(),
        DeletionDataClass.PROFILE_CONTENT: profile_items.count(),
        DeletionDataClass.ROUTINE_MEDIA: interactions.filter(media_record__isnull=False).count(),
        DeletionDataClass.ROUTINE_ANNOTATIONS: interactions.filter(
            annotation_record__isnull=False
        ).count(),
        DeletionDataClass.GENERATED_SCENARIOS: ScenarioInstance.objects.filter(
            organization=organization,
            scenario_set_id__in=targets.scenario_set_ids,
            content_record__isnull=False,
        ).count(),
        DeletionDataClass.SIMULATION_RESPONSES: SimulationTurn.objects.filter(
            organization=organization,
            session_id__in=targets.session_ids,
        ).count(),
        DeletionDataClass.ASSESSMENTS: Assessment.objects.filter(
            organization=organization,
            id__in=targets.assessment_ids,
        ).count(),
        DeletionDataClass.ACCOMMODATIONS: sessions.filter(
            accommodation_record__isnull=False
        ).count(),
        DeletionDataClass.TRAINING: TrainingPlan.objects.filter(
            organization=organization,
            id__in=targets.training_plan_ids,
        ).count(),
        DeletionDataClass.READINESS: ReadinessRecord.objects.filter(
            organization=organization,
        )
        .filter(
            Q(recipient_id__in=targets.recipient_ids)
            | Q(worker_id__in=targets.worker_ids)
            | Q(training_plan_id__in=targets.training_plan_ids)
        )
        .count(),
        DeletionDataClass.ASSIGNMENT_SUPPORT: AssignmentReview.objects.filter(
            organization=organization,
            id__in=targets.assignment_ids,
        ).count(),
        DeletionDataClass.OUTCOMES: OutcomeObservation.objects.filter(
            organization=organization,
            subject_kind=targets.subject_kind,
            subject_uuid__in=targets.subject_aliases,
        ).count(),
        DeletionDataClass.EXPORTS: PrivacyExport.objects.filter(
            organization=organization,
            subject_kind=targets.subject_kind,
            subject_uuid__in=targets.subject_aliases,
        )
        .exclude(status="DELETED")
        .count(),
    }


def deletion_impact_preview(request: DeletionRequest) -> dict[str, Any]:
    """Build a deterministic, content-free preview bound to one exact subject."""

    requested_classes, legacy_direct = _normalize_deletion_classes(request.requested_classes)
    inventory = _resolve_deletion_inventory(request)
    allowed = set(deletion_classes_for_subject_kind(inventory.subject_kind))
    if not set(requested_classes).issubset(allowed):
        raise GovernanceTransitionError(
            "Deletion data classes are invalid for the selected subject type"
        )
    targets = _build_deletion_targets(
        request,
        legacy_direct_subject_payloads=legacy_direct,
    )
    counts = _deletion_target_counts(request, targets)
    impact_entries = [
        {
            "data_class": data_class,
            "matched_record_count": counts[data_class],
            "effect": _DELETION_IMPACT_COPY[data_class][0],
            "explanation": _DELETION_IMPACT_COPY[data_class][1],
        }
        for data_class in requested_classes
    ]
    protected_effects = [
        "Minimal audit and consent-state tombstones are retained for accountability.",
        "Records explicitly owned by another person are not deleted by this request.",
    ]
    if targets.subject_kind == ConsentSubjectKind.CARE_RECIPIENT:
        protected_effects.append(
            "Candidate responses, assessments, training, comparisons, and "
            "candidate-owned outcomes are preserved."
        )
    else:
        protected_effects.append(
            "The care profile, recipient-owned outcomes, and other candidates' "
            "comparison evidence are preserved."
        )
    scope = {
        "contract": "deletion-impact-1.0",
        "organization_id": str(request.organization_id),
        "subject_kind": targets.subject_kind,
        "subject_uuid": str(inventory.subject_uuid),
        "requested_classes": requested_classes,
        "target_ids": {
            "recipient": [str(value) for value in targets.recipient_ids],
            "worker": [str(value) for value in targets.worker_ids],
            "profile": [str(value) for value in targets.profile_ids],
            "scenario_set": [str(value) for value in targets.scenario_set_ids],
            "session": [str(value) for value in targets.session_ids],
            "assessment": [str(value) for value in targets.assessment_ids],
            "training_plan": [str(value) for value in targets.training_plan_ids],
            "assignment": [str(value) for value in targets.assignment_ids],
        },
        "counts": counts,
    }
    return {
        "subject_kind": inventory.subject_kind,
        "subject_label": deletion_subject_label(inventory),
        "requested_classes": requested_classes,
        "impact_entries": impact_entries,
        "protected_co_subject_effects": protected_effects,
        "impact_digest": hashlib.sha256(canonical_json_bytes(scope)).hexdigest(),
    }


def begin_deletion_review(request: DeletionRequest, *, actor: User) -> DeletionRequest:
    if not user_is_allowed(actor, request.organization, "privacy.delete"):
        raise GovernanceTransitionError("Actor is not authorized to review deletion")
    with transaction.atomic():
        locked = (
            DeletionRequest.objects.select_for_update()
            .select_related("organization")
            .get(id=request.id)
        )
        if locked.organization_id != request.organization_id:
            raise GovernanceTransitionError("Deletion request organization changed")
        if locked.state == DeletionState.AUTHORITY_REVIEW and locked.reviewed_by_id == actor.id:
            return locked
        if locked.state != DeletionState.REQUESTED:
            raise GovernanceTransitionError("Deletion request is not awaiting authority review")
        deletion_impact_preview(locked)
        locked.state = DeletionState.AUTHORITY_REVIEW
        locked.reviewed_by = actor
        locked.save(update_fields=("state", "reviewed_by", "updated_at"))
        append_event(
            organization=locked.organization,
            actor_uuid=actor.id,
            action_code="privacy.deletion_authority_review_started",
            object_type="deletion_request",
            object_uuid=locked.id,
            result_code="SUCCESS",
        )
        return locked


def decide_deletion_request(
    request: DeletionRequest,
    *,
    actor: User,
    decision: str,
    authority_evidence: str,
    review_reason: str,
    hold_reason_code: str = "",
) -> DeletionRequest:
    if not user_is_allowed(actor, request.organization, "privacy.delete"):
        raise GovernanceTransitionError("Actor is not authorized to decide deletion")
    evidence = authority_evidence.strip()
    reason = review_reason.strip()
    if decision not in {DeletionState.APPROVED, DeletionState.REJECTED}:
        raise GovernanceTransitionError("Deletion review decision is unsupported")
    if not evidence or len(evidence) > 2000 or not reason or len(reason) > 2000:
        raise GovernanceTransitionError("Bounded authority evidence and review reason are required")
    hold = hold_reason_code.strip()
    if hold and not _is_safe_code(hold):
        raise GovernanceTransitionError("Documented deletion hold code is invalid")
    with transaction.atomic():
        locked = (
            DeletionRequest.objects.select_for_update()
            .select_related("organization", "review_record")
            .get(id=request.id)
        )
        if locked.organization_id != request.organization_id:
            raise GovernanceTransitionError("Deletion request organization changed")
        if locked.state != DeletionState.AUTHORITY_REVIEW:
            raise GovernanceTransitionError("Deletion request is not in authority review")
        preview = deletion_impact_preview(locked)
        payload = {
            "schema_version": "1.0",
            "authority_evidence": evidence,
            "review_reason": reason,
            "decision": decision,
            "hold_reason_code": hold or None,
            "impact_digest": preview["impact_digest"],
            "impact_entries": preview["impact_entries"],
            "protected_co_subject_effects": preview["protected_co_subject_effects"],
            "reviewed_at": utc_timestamp(timezone.now()),
        }
        validate_schema(payload, "deletion_authority_review")
        review_record = put_encrypted_json(
            organization=locked.organization,
            object_uuid=locked.id,
            record_type="deletion_authority_review",
            schema_version="1.0",
            value=payload,
            expected_revision=(
                locked.review_record.revision if locked.review_record is not None else None
            ),
        )
        locked.state = decision
        locked.reviewed_by = actor
        locked.review_record = review_record
        locked.hold_reason_code = hold if decision == DeletionState.APPROVED else ""
        locked.approved_impact_digest = (
            str(preview["impact_digest"]) if decision == DeletionState.APPROVED else ""
        )
        locked.save(
            update_fields=(
                "state",
                "reviewed_by",
                "review_record",
                "hold_reason_code",
                "approved_impact_digest",
                "updated_at",
            )
        )
        append_event(
            organization=locked.organization,
            actor_uuid=actor.id,
            action_code=(
                "privacy.deletion_approved"
                if decision == DeletionState.APPROVED
                else "privacy.deletion_rejected"
            ),
            object_type="deletion_request",
            object_uuid=locked.id,
            result_code="SUCCESS",
        )
        return locked


def reopen_deletion_review(request: DeletionRequest, *, actor: User) -> DeletionRequest:
    """Reopen an approval only when its relational impact has materially changed."""

    if not user_is_allowed(actor, request.organization, "privacy.delete"):
        raise GovernanceTransitionError("Actor is not authorized to reopen deletion review")
    with transaction.atomic():
        locked = (
            DeletionRequest.objects.select_for_update()
            .select_related("organization")
            .get(id=request.id)
        )
        if locked.state != DeletionState.APPROVED:
            raise GovernanceTransitionError("Only an approved deletion can be reopened")
        preview = deletion_impact_preview(locked)
        if preview["impact_digest"] == locked.approved_impact_digest:
            raise GovernanceTransitionError("Deletion impact has not changed since approval")
        locked.state = DeletionState.AUTHORITY_REVIEW
        locked.approved_impact_digest = ""
        locked.hold_reason_code = ""
        locked.reviewed_by = actor
        locked.save(
            update_fields=(
                "state",
                "approved_impact_digest",
                "hold_reason_code",
                "reviewed_by",
                "updated_at",
            )
        )
        append_event(
            organization=locked.organization,
            actor_uuid=actor.id,
            action_code="privacy.deletion_review_reopened",
            object_type="deletion_request",
            object_uuid=locked.id,
            result_code="SUCCESS",
        )
        return locked


def release_deletion_request_hold(
    request: DeletionRequest,
    *,
    actor: User,
    authority_evidence: str,
    review_reason: str,
) -> DeletionRequest:
    """Release a request-level hold through a fresh encrypted human review."""

    if not user_is_allowed(actor, request.organization, "privacy.delete"):
        raise GovernanceTransitionError("Actor is not authorized to release a deletion hold")
    evidence = authority_evidence.strip()
    reason = review_reason.strip()
    if not evidence or len(evidence) > 2000 or not reason or len(reason) > 2000:
        raise GovernanceTransitionError(
            "Bounded authority evidence and release reason are required"
        )
    with transaction.atomic():
        locked = (
            DeletionRequest.objects.select_for_update()
            .select_related("organization", "review_record")
            .get(id=request.id)
        )
        if (
            locked.state not in {DeletionState.APPROVED, DeletionState.PARTIAL_FAILED}
            or not locked.hold_reason_code
        ):
            raise GovernanceTransitionError("Deletion request has no releasable hold")
        preview = deletion_impact_preview(locked)
        payload = {
            "schema_version": "1.0",
            "authority_evidence": evidence,
            "review_reason": reason,
            "decision": DeletionState.APPROVED,
            "hold_reason_code": None,
            "impact_digest": preview["impact_digest"],
            "impact_entries": preview["impact_entries"],
            "protected_co_subject_effects": preview["protected_co_subject_effects"],
            "reviewed_at": utc_timestamp(timezone.now()),
        }
        validate_schema(payload, "deletion_authority_review")
        review_record = put_encrypted_json(
            organization=locked.organization,
            object_uuid=locked.id,
            record_type="deletion_authority_review",
            schema_version="1.0",
            value=payload,
            expected_revision=(
                locked.review_record.revision if locked.review_record is not None else None
            ),
        )
        locked.state = DeletionState.APPROVED
        locked.review_record = review_record
        locked.reviewed_by = actor
        locked.hold_reason_code = ""
        locked.approved_impact_digest = str(preview["impact_digest"])
        locked.save(
            update_fields=(
                "state",
                "review_record",
                "reviewed_by",
                "hold_reason_code",
                "approved_impact_digest",
                "updated_at",
            )
        )
        append_event(
            organization=locked.organization,
            actor_uuid=actor.id,
            action_code="privacy.deletion_hold_released",
            object_type="deletion_request",
            object_uuid=locked.id,
            result_code="SUCCESS",
        )
        return locked


def _record_class_failure(progress: _ClassProgress, error: Exception) -> _ClassProgress:
    if isinstance(error, (OSError, PhysicalFileDeletionError)):
        progress.status = "FAILED_RETRYABLE"
        progress.safe_error_code = "DELETE_RETRY_REQUIRED"
    else:
        progress.status = "FAILED_REVIEW_REQUIRED"
        progress.safe_error_code = "DELETE_REVIEW_REQUIRED"
    return progress


def _run_deletion_units(
    data_class: str,
    units: list[Any],
    operation: Callable[[Any], tuple[int, int]],
) -> _ClassProgress:
    progress = _ClassProgress(data_class=data_class, found=bool(units))
    for unit in units:
        try:
            records_deleted, files_deleted = operation(unit)
        except (
            IntegrityError,
            OSError,
            GovernanceTransitionError,
            PhysicalFileDeletionIntegrityError,
            VaultError,
        ) as error:
            return _record_class_failure(progress, error)
        progress.records_deleted += records_deleted
        progress.files_deleted += files_deleted
    return progress.finish()


def _invalidate_subject_dependents(
    request: DeletionRequest,
    targets: _DeletionTargets,
    *,
    include_profiles: bool = False,
    include_scenarios: bool = False,
    include_sessions: bool = False,
    include_assessments: bool = False,
    include_training: bool = False,
) -> None:
    from apps.care_profiles.models import ProfileState, ProfileVersion
    from apps.simulations.models import (
        Assessment,
        AssessmentState,
        RecipientResultShare,
        RecipientResultShareState,
        ScenarioSet,
        ScenarioSetState,
        SessionState,
        SimulationSession,
    )
    from apps.workforce.models import (
        ReadinessRecord,
        ReadinessState,
        TrainingPlan,
        TrainingState,
    )
    from apps.workforce.services import set_readiness_state_and_trigger

    now = timezone.now()
    if include_profiles and targets.profile_ids:
        ProfileVersion.objects.filter(
            organization=request.organization, id__in=targets.profile_ids
        ).update(state=ProfileState.REVOKED, revoked_at=now)
    if include_scenarios and targets.scenario_set_ids:
        ScenarioSet.objects.filter(
            organization=request.organization, id__in=targets.scenario_set_ids
        ).update(
            state=ScenarioSetState.RETIRED,
            seed="",
            selected_categories=[],
            difficulty_distribution={},
            compiler_digest="",
        )
    if include_sessions and targets.session_ids:
        SimulationSession.objects.filter(
            organization=request.organization, id__in=targets.session_ids
        ).update(
            state=SessionState.INVALIDATED,
            engine_state=_ERASED_CODE,
            revision=F("revision") + 1,
            updated_at=now,
        )
    if include_assessments and targets.assessment_ids:
        Assessment.objects.filter(
            organization=request.organization,
            id__in=targets.assessment_ids,
            state__in=(AssessmentState.DRAFT, AssessmentState.REVIEW_PENDING),
        ).update(state=AssessmentState.VOIDED, updated_at=now)
        RecipientResultShare.objects.filter(
            organization=request.organization,
            assessment_id__in=targets.assessment_ids,
            state=RecipientResultShareState.CURRENT,
        ).update(
            state=RecipientResultShareState.STALE,
            stale_reason_code="SUBJECT_CONTENT_DELETION",
            staled_at=now,
        )
    if include_profiles or include_scenarios or include_sessions or include_assessments:
        share_scope = Q()
        if targets.recipient_ids:
            share_scope |= Q(recipient_id__in=targets.recipient_ids)
        if targets.candidate_user_ids:
            share_scope |= Q(candidate_id__in=targets.candidate_user_ids)
        if share_scope:
            RecipientResultShare.objects.filter(
                share_scope,
                organization=request.organization,
                state=RecipientResultShareState.CURRENT,
            ).update(
                state=RecipientResultShareState.STALE,
                stale_reason_code="SUBJECT_CONTENT_DELETION",
                staled_at=now,
            )
    if include_training and targets.training_plan_ids:
        TrainingPlan.objects.filter(
            organization=request.organization,
            id__in=targets.training_plan_ids,
            state__in=(
                TrainingState.DRAFT,
                TrainingState.APPROVED,
                TrainingState.ASSIGNED,
                TrainingState.IN_PROGRESS,
            ),
        ).update(state=TrainingState.CANCELLED)
    if targets.recipient_ids or targets.worker_ids or targets.training_plan_ids:
        readiness_records = list(
            ReadinessRecord.objects.filter(organization=request.organization)
            .filter(
                Q(recipient_id__in=targets.recipient_ids)
                | Q(worker_id__in=targets.worker_ids)
                | Q(training_plan_id__in=targets.training_plan_ids)
            )
            .select_related("details_record")
        )
        for readiness in readiness_records:
            if readiness.details_record_id is None:
                ReadinessRecord.objects.filter(id=readiness.id).update(
                    state=ReadinessState.REVOKED,
                    updated_at=now,
                )
            else:
                set_readiness_state_and_trigger(
                    readiness,
                    state=ReadinessState.REVOKED,
                    trigger="SOURCE_CONTENT_DELETED",
                )


def _delete_consent_supporting_details(
    request: DeletionRequest, targets: _DeletionTargets
) -> _ClassProgress:
    grants = list(
        ConsentGrant.objects.filter(
            organization=request.organization,
            subject_kind=targets.subject_kind,
            subject_uuid__in=targets.subject_aliases,
        ).select_related("details_record")
    )
    now = timezone.now()
    ConsentGrant.objects.filter(
        organization=request.organization,
        subject_kind=targets.subject_kind,
        subject_uuid__in=targets.subject_aliases,
        status__in=(
            ConsentState.DRAFT,
            ConsentState.PENDING_REVIEW,
            ConsentState.ACTIVE,
        ),
    ).update(status=ConsentState.REVOKED, revoked_at=now)
    _invalidate_subject_dependents(
        request,
        targets,
        include_scenarios=True,
        include_sessions=True,
        include_assessments=True,
        include_training=True,
    )
    units = [grant for grant in grants if grant.details_record_id is not None]

    def erase(grant: ConsentGrant) -> tuple[int, int]:
        record = grant.details_record
        if record is None:
            return 0, 0
        with transaction.atomic():
            ConsentGrant.objects.filter(id=grant.id, organization=request.organization).update(
                details_record=None
            )
            delete_vault_record(record)
        return 1, 0

    return _run_deletion_units(DeletionDataClass.CONSENT_SUPPORTING_DETAILS, units, erase)


def _delete_profile_content(request: DeletionRequest, targets: _DeletionTargets) -> _ClassProgress:
    from apps.care_profiles.models import (
        CommunicationStyleProfileVersion,
        CommunicationStyleState,
        ProfileItem,
    )
    from apps.simulations.models import (
        SyntheticUtterancePlan,
        SyntheticUtterancePlanState,
    )

    _invalidate_subject_dependents(
        request,
        targets,
        include_profiles=True,
        include_scenarios=True,
        include_sessions=True,
        include_assessments=True,
        include_training=True,
    )
    items = list(
        ProfileItem.objects.filter(
            organization=request.organization, profile_version_id__in=targets.profile_ids
        ).select_related("content_record")
    )
    style_ids = list(
        CommunicationStyleProfileVersion.objects.filter(
            organization=request.organization,
            source_profile_version_id__in=targets.profile_ids,
        ).values_list("id", flat=True)
    )
    plan_ids = list(
        SyntheticUtterancePlan.objects.filter(
            organization=request.organization,
            communication_style_version_id__in=style_ids,
            content_record__isnull=False,
        ).values_list("id", flat=True)
    )
    style_content_ids = list(
        CommunicationStyleProfileVersion.objects.filter(
            organization=request.organization,
            id__in=style_ids,
            content_record__isnull=False,
        ).values_list("id", flat=True)
    )
    now = timezone.now()
    with transaction.atomic():
        CommunicationStyleProfileVersion.objects.filter(
            organization=request.organization,
            id__in=style_ids,
        ).update(
            state=CommunicationStyleState.REVOKED,
            revoked_at=now,
        )
        SyntheticUtterancePlan.objects.filter(
            organization=request.organization,
            communication_style_version_id__in=style_ids,
        ).update(
            state=SyntheticUtterancePlanState.REVOKED,
            stale_reason_code="PROFILE_CONTENT_DELETED",
        )

    units: list[tuple[str, Any]] = (
        [("profile_item", item) for item in items]
        + [("utterance_plan", plan_id) for plan_id in plan_ids]
        + [("communication_style", style_id) for style_id in style_content_ids]
    )

    def erase(unit: tuple[str, Any]) -> tuple[int, int]:
        kind, value = unit
        if kind == "profile_item":
            record = value.content_record
            with transaction.atomic():
                value.delete()
                delete_vault_record(record)
            return 2, 0
        if kind == "utterance_plan":
            with transaction.atomic():
                plan = (
                    SyntheticUtterancePlan.objects.select_for_update()
                    .select_related("content_record")
                    .filter(
                        id=value,
                        organization=request.organization,
                    )
                    .first()
                )
                if plan is None or plan.content_record is None:
                    return 0, 0
                record = plan.content_record
                SyntheticUtterancePlan.objects.filter(
                    id=plan.id,
                    organization=request.organization,
                    content_record_id=record.id,
                ).update(
                    content_record=None,
                    state=SyntheticUtterancePlanState.REVOKED,
                    stale_reason_code="PROFILE_CONTENT_DELETED",
                )
                delete_vault_record(record)
            return 1, 0
        with transaction.atomic():
            style = (
                CommunicationStyleProfileVersion.objects.select_for_update()
                .select_related("content_record")
                .filter(
                    id=value,
                    organization=request.organization,
                )
                .first()
            )
            if style is None or style.content_record is None:
                return 0, 0
            record = style.content_record
            CommunicationStyleProfileVersion.objects.filter(
                id=style.id,
                organization=request.organization,
                content_record_id=record.id,
            ).update(
                content_record=None,
                state=CommunicationStyleState.REVOKED,
                revoked_at=now,
            )
            delete_vault_record(record)
        return 1, 0

    progress = _run_deletion_units(
        DeletionDataClass.PROFILE_CONTENT,
        units,
        erase,
    )
    if progress.status not in _FAILED_CLASS_STATUSES and targets.legacy_direct_subject_payloads:
        direct_records = list(
            VaultRecord.objects.filter(
                organization=request.organization,
                object_uuid__in=targets.subject_aliases,
            ).exclude(record_type="deletion_result")
        )
        legacy_progress = _run_deletion_units(
            DeletionDataClass.PROFILE_CONTENT,
            direct_records,
            lambda record: _delete_standalone_record(
                record,
                request=request,
                data_class=DeletionDataClass.PROFILE_CONTENT,
            ),
        )
        progress.found = progress.found or legacy_progress.found
        progress.records_deleted += legacy_progress.records_deleted
        progress.files_deleted += legacy_progress.files_deleted
        if legacy_progress.status in _FAILED_CLASS_STATUSES:
            progress.status = legacy_progress.status
            progress.safe_error_code = legacy_progress.safe_error_code
        else:
            progress.finish()
    return progress


def _delete_standalone_record(
    record: VaultRecord,
    *,
    request: DeletionRequest,
    data_class: str,
) -> tuple[int, int]:
    if record.storage_kind == VaultRecord.StorageKind.DATABASE:
        delete_vault_record(record)
        return 1, 0
    prepare_vault_record_deletion(record)
    with transaction.atomic():
        journal_id = stage_vault_record_deletion(
            record,
            operation_uuid=request.id,
            subject_uuid=request.subject_uuid,
            data_class=data_class,
        )
    if journal_id is None:
        raise GovernanceTransitionError("File-backed deletion did not create a journal")
    finalize_physical_file_deletion(journal_id)
    return 0, 0


def _delete_routine_media(request: DeletionRequest, targets: _DeletionTargets) -> _ClassProgress:
    from apps.care_profiles.models import InteractionState, RoutineInteraction

    progress = _ClassProgress(data_class=DeletionDataClass.ROUTINE_MEDIA)
    for recipient_id in targets.recipient_ids:
        adopt_subject_file_deletions(
            organization_id=request.organization_id,
            subject_uuid=recipient_id,
            operation_uuid=request.id,
            data_class=DeletionDataClass.ROUTINE_MEDIA,
        )
    try:
        recover_physical_file_deletions(
            organization_id=request.organization_id,
            operation_uuid=request.id,
            data_class=DeletionDataClass.ROUTINE_MEDIA,
        )
    except (OSError, PhysicalFileDeletionIntegrityError, VaultError) as error:
        progress.found = True
        return _record_class_failure(progress, error)

    interactions = list(
        RoutineInteraction.objects.filter(
            organization=request.organization,
            recipient_id__in=targets.recipient_ids,
            media_record__isnull=False,
        ).select_related("media_record")
    )
    progress.found = bool(interactions)
    now = timezone.now()
    active_hold_codes = {
        interaction.hold_reason_code
        for interaction in interactions
        if interaction.hold_reason_code
        and (interaction.hold_until is None or interaction.hold_until > now)
    }
    if len(active_hold_codes) > 32 or any(not _is_safe_code(code) for code in active_hold_codes):
        progress.status = "FAILED_REVIEW_REQUIRED"
        progress.safe_error_code = "DELETE_REVIEW_REQUIRED"
        return progress
    for interaction in interactions:
        if interaction.hold_reason_code and (
            interaction.hold_until is None or interaction.hold_until > now
        ):
            if interaction.hold_reason_code not in progress.hold_codes:
                progress.hold_codes.append(interaction.hold_reason_code)
            continue
        record = interaction.media_record
        if record is None:
            continue
        try:
            prepare_vault_record_deletion(record)
            with transaction.atomic():
                locked = RoutineInteraction.objects.select_for_update().get(
                    id=interaction.id,
                    organization=request.organization,
                    media_record_id=record.id,
                )
                locked.media_record = None
                locked.state = InteractionState.MEDIA_DELETED
                locked.save(update_fields=("media_record", "state"))
                journal_id = stage_vault_record_deletion(
                    record,
                    operation_uuid=request.id,
                    subject_uuid=locked.recipient_id,
                    data_class=DeletionDataClass.ROUTINE_MEDIA,
                )
            if journal_id is None:
                raise GovernanceTransitionError(
                    "Routine-media deletion did not create a file journal"
                )
            finalize_physical_file_deletion(journal_id)
        except (
            IntegrityError,
            OSError,
            GovernanceTransitionError,
            PhysicalFileDeletionIntegrityError,
            VaultError,
        ) as error:
            return _record_class_failure(progress, error)
    if progress.hold_codes:
        progress.status = "HELD"
        return progress
    return progress.finish()


def _delete_routine_annotations(
    request: DeletionRequest, targets: _DeletionTargets
) -> _ClassProgress:
    from apps.care_profiles.models import ProfileState, ProfileVersion, RoutineInteraction

    ProfileVersion.objects.filter(
        organization=request.organization,
        recipient_id__in=targets.recipient_ids,
        state__in=(ProfileState.DRAFT, ProfileState.UNDER_REVIEW),
    ).update(state=ProfileState.REVOKED, revoked_at=timezone.now())
    interactions = list(
        RoutineInteraction.objects.filter(
            organization=request.organization,
            recipient_id__in=targets.recipient_ids,
            annotation_record__isnull=False,
        ).select_related("annotation_record")
    )

    def erase(interaction: Any) -> tuple[int, int]:
        record = interaction.annotation_record
        if record is None:
            return 0, 0
        with transaction.atomic():
            RoutineInteraction.objects.filter(
                id=interaction.id, organization=request.organization
            ).update(annotation_record=None)
            delete_vault_record(record)
        return 1, 0

    return _run_deletion_units(DeletionDataClass.ROUTINE_ANNOTATIONS, interactions, erase)


def _delete_generated_scenarios(
    request: DeletionRequest, targets: _DeletionTargets
) -> _ClassProgress:
    from apps.simulations.models import ScenarioInstance

    _invalidate_subject_dependents(
        request,
        targets,
        include_scenarios=True,
        include_sessions=True,
        include_assessments=True,
        include_training=True,
    )
    instances = list(
        ScenarioInstance.objects.filter(
            organization=request.organization,
            scenario_set_id__in=targets.scenario_set_ids,
            content_record__isnull=False,
        ).select_related("content_record")
    )

    def erase(instance: Any) -> tuple[int, int]:
        record = instance.content_record
        if record is None:
            return 0, 0
        with transaction.atomic():
            ScenarioInstance.objects.filter(
                id=instance.id, organization=request.organization
            ).update(
                content_record=None,
                template_id=_ERASED_CODE,
                category="ERASED",
            )
            delete_vault_record(record)
        return 1, 0

    return _run_deletion_units(DeletionDataClass.GENERATED_SCENARIOS, instances, erase)


def _delete_simulation_responses(
    request: DeletionRequest, targets: _DeletionTargets
) -> _ClassProgress:
    from apps.simulations.models import (
        SimulationTurn,
        SyntheticUtterancePlan,
        SyntheticUtterancePlanState,
    )

    _invalidate_subject_dependents(
        request,
        targets,
        include_sessions=True,
        include_assessments=True,
        include_training=True,
    )
    turns = [
        turn
        for turn in SimulationTurn.objects.filter(
            organization=request.organization, session_id__in=targets.session_ids
        ).select_related("rationale_record", "dialogue_record", "response_record")
        if (
            turn.rationale_record_id is not None
            or turn.dialogue_record_id is not None
            or turn.response_record_id is not None
        )
    ]
    plan_ids = list(
        SyntheticUtterancePlan.objects.filter(
            organization=request.organization,
            session_id__in=targets.session_ids,
            content_record__isnull=False,
        ).values_list("id", flat=True)
    )
    SyntheticUtterancePlan.objects.filter(
        organization=request.organization,
        session_id__in=targets.session_ids,
    ).update(
        state=SyntheticUtterancePlanState.REVOKED,
        stale_reason_code="SIMULATION_RESPONSES_DELETED",
    )
    units: list[tuple[str, Any]] = [("simulation_turn", turn) for turn in turns] + [
        ("utterance_plan", plan_id) for plan_id in plan_ids
    ]

    def erase(unit: tuple[str, Any]) -> tuple[int, int]:
        kind, value = unit
        if kind == "simulation_turn":
            records = [
                record
                for record in (
                    value.rationale_record,
                    value.dialogue_record,
                    value.response_record,
                )
                if record is not None
            ]
            erased_values = {
                "rationale_record": None,
                "dialogue_record": None,
                "response_record": None,
            }
            with transaction.atomic():
                SimulationTurn.objects.filter(
                    id=value.id, organization=request.organization
                ).update(**erased_values)
                for record in records:
                    delete_vault_record(record)
            return 1 + len(records), 0
        with transaction.atomic():
            plan = (
                SyntheticUtterancePlan.objects.select_for_update()
                .select_related("content_record")
                .filter(id=value, organization=request.organization)
                .first()
            )
            if plan is None or plan.content_record is None:
                return 0, 0
            record = plan.content_record
            SyntheticUtterancePlan.objects.filter(
                id=plan.id,
                organization=request.organization,
                content_record_id=record.id,
            ).update(
                content_record=None,
                state=SyntheticUtterancePlanState.REVOKED,
                stale_reason_code="SIMULATION_RESPONSES_DELETED",
            )
            delete_vault_record(record)
        return 1, 0

    return _run_deletion_units(
        DeletionDataClass.SIMULATION_RESPONSES,
        units,
        erase,
    )


def _delete_accommodations(request: DeletionRequest, targets: _DeletionTargets) -> _ClassProgress:
    from apps.simulations.models import SimulationSession

    sessions = list(
        SimulationSession.objects.filter(
            organization=request.organization,
            id__in=targets.session_ids,
            accommodation_record__isnull=False,
        ).select_related("accommodation_record")
    )

    def erase(session: Any) -> tuple[int, int]:
        record = session.accommodation_record
        if record is None:
            return 0, 0
        with transaction.atomic():
            SimulationSession.objects.filter(
                id=session.id, organization=request.organization
            ).update(accommodation_record=None, updated_at=timezone.now())
            delete_vault_record(record)
        return 1, 0

    return _run_deletion_units(DeletionDataClass.ACCOMMODATIONS, sessions, erase)


def _delete_assessments(request: DeletionRequest, targets: _DeletionTargets) -> _ClassProgress:
    from apps.simulations.models import (
        Assessment,
        AssessmentAppeal,
        AssessmentFinding,
        AssessmentReconciliation,
        RecipientResultShare,
        SignedAssessmentPackage,
        SystemDraftObservation,
    )
    from apps.workforce.models import (
        AssessmentComparison,
        PracticeRetest,
        ReadinessRecord,
        ReadinessState,
        TrainingPlan,
        TrainingState,
    )
    from apps.workforce.services import set_readiness_state_and_trigger

    plans = TrainingPlan.objects.filter(
        organization=request.organization,
        assessment_id__in=targets.assessment_ids,
    )
    plan_ids = list(plans.values_list("id", flat=True))
    readiness_records = list(
        ReadinessRecord.objects.filter(
            organization=request.organization,
            training_plan_id__in=plan_ids,
        ).select_related("details_record")
    )
    for readiness in readiness_records:
        ReadinessRecord.objects.filter(id=readiness.id).update(training_plan=None)
        if readiness.details_record_id is None:
            ReadinessRecord.objects.filter(id=readiness.id).update(
                state=ReadinessState.REVOKED,
                updated_at=timezone.now(),
            )
        else:
            set_readiness_state_and_trigger(
                readiness,
                state=ReadinessState.REVOKED,
                trigger="ASSESSMENT_DELETED",
            )
    plans.update(assessment=None, state=TrainingState.CANCELLED)
    assessments = list(
        Assessment.objects.filter(organization=request.organization, id__in=targets.assessment_ids)
    )

    def erase(assessment: Any) -> tuple[int, int]:
        retests = list(
            PracticeRetest.objects.filter(organization=request.organization).filter(
                Q(baseline_assessment=assessment) | Q(retest_assessment=assessment)
            )
        )
        retest_ids = [retest.id for retest in retests]
        comparisons = list(
            AssessmentComparison.objects.filter(
                organization=request.organization,
                retest_id__in=retest_ids,
            ).select_related("details_record")
        )
        basis_readiness = list(
            ReadinessRecord.objects.filter(organization=request.organization)
            .filter(Q(basis_assessment=assessment) | Q(basis_retest_id__in=retest_ids))
            .select_related("details_record")
        )
        for readiness in basis_readiness:
            if readiness.details_record_id is None:
                ReadinessRecord.objects.filter(id=readiness.id).update(
                    state=ReadinessState.REVOKED,
                    updated_at=timezone.now(),
                )
            else:
                set_readiness_state_and_trigger(
                    readiness,
                    state=ReadinessState.REVOKED,
                    trigger="ASSESSMENT_DELETED",
                )
        ReadinessRecord.objects.filter(
            organization=request.organization,
            id__in=[readiness.id for readiness in basis_readiness],
        ).update(
            basis_assessment=None,
            basis_retest=None,
            basis_assessment_amendment_number=None,
            assessment_retention_consent_grant=None,
            updated_at=timezone.now(),
        )
        findings = list(
            AssessmentFinding.objects.filter(
                organization=request.organization, assessment=assessment
            ).select_related("evidence_record")
        )
        appeals = list(
            AssessmentAppeal.objects.filter(
                organization=request.organization, assessment=assessment
            ).select_related("request_record", "response_record")
        )
        packages = list(
            SignedAssessmentPackage.objects.filter(
                organization=request.organization, assessment=assessment
            ).select_related("package_record")
        )
        shares = list(
            RecipientResultShare.objects.filter(
                organization=request.organization,
                assessment=assessment,
            ).select_related("summary_record")
        )
        drafts = list(
            SystemDraftObservation.objects.filter(
                organization=request.organization,
                assessment=assessment,
            ).select_related("draft_record", "disposition_record")
        )
        reconciliations = list(
            AssessmentReconciliation.objects.filter(
                organization=request.organization,
                assessment=assessment,
            ).select_related("resolution_record")
        )
        vault_records = (
            [finding.evidence_record for finding in findings]
            + [
                record
                for appeal in appeals
                for record in (appeal.request_record, appeal.response_record)
                if record is not None
            ]
            + [package.package_record for package in packages]
            + [share.summary_record for share in shares if share.summary_record is not None]
            + [draft.draft_record for draft in drafts]
            + [draft.disposition_record for draft in drafts if draft.disposition_record is not None]
            + [
                reconciliation.resolution_record
                for reconciliation in reconciliations
                if reconciliation.resolution_record is not None
            ]
            + [
                comparison.details_record
                for comparison in comparisons
                if comparison.details_record is not None
            ]
        )
        with transaction.atomic():
            AssessmentComparison.objects.filter(
                organization=request.organization,
                retest_id__in=retest_ids,
            ).delete()
            PracticeRetest.objects.filter(
                organization=request.organization,
                id__in=retest_ids,
            ).delete()
            SystemDraftObservation.objects.filter(
                organization=request.organization,
                assessment=assessment,
            ).delete()
            AssessmentReconciliation.objects.filter(
                organization=request.organization,
                assessment=assessment,
            ).delete()
            AssessmentFinding.objects.filter(
                organization=request.organization, assessment=assessment
            ).delete()
            AssessmentAppeal.objects.filter(
                organization=request.organization, assessment=assessment
            ).delete()
            RecipientResultShare.objects.filter(
                organization=request.organization,
                assessment=assessment,
            ).delete()
            SignedAssessmentPackage.objects.filter(
                organization=request.organization, assessment=assessment
            ).delete()
            assessment.delete()
            for record in vault_records:
                delete_vault_record(record)
        domain_rows = (
            1
            + len(findings)
            + len(appeals)
            + len(packages)
            + len(shares)
            + len(drafts)
            + len(reconciliations)
            + len(retests)
            + len(comparisons)
        )
        return domain_rows + len(vault_records), 0

    return _run_deletion_units(DeletionDataClass.ASSESSMENTS, assessments, erase)


def _delete_training(request: DeletionRequest, targets: _DeletionTargets) -> _ClassProgress:
    from apps.workforce.models import (
        AssessmentComparison,
        PracticeRetest,
        ReadinessRecord,
        ReadinessState,
        TrainingCheckpointProgress,
        TrainingModuleProgress,
        TrainingPlan,
    )
    from apps.workforce.services import set_readiness_state_and_trigger

    plans = list(
        TrainingPlan.objects.filter(
            organization=request.organization, id__in=targets.training_plan_ids
        ).select_related("details_record")
    )

    def erase(plan: Any) -> tuple[int, int]:
        retests = list(
            PracticeRetest.objects.filter(
                organization=request.organization,
                training_plan=plan,
            )
        )
        retest_ids = [retest.id for retest in retests]
        comparisons = list(
            AssessmentComparison.objects.filter(
                organization=request.organization,
                retest_id__in=retest_ids,
            ).select_related("details_record")
        )
        module_progress = list(
            TrainingModuleProgress.objects.filter(
                organization=request.organization,
                plan=plan,
            )
        )
        module_progress_ids = [progress.id for progress in module_progress]
        checkpoint_count = TrainingCheckpointProgress.objects.filter(
            organization=request.organization,
            module_progress_id__in=module_progress_ids,
        ).count()
        readiness_records = list(
            ReadinessRecord.objects.filter(organization=request.organization)
            .filter(Q(training_plan=plan) | Q(basis_retest_id__in=retest_ids))
            .select_related("details_record")
        )
        detail_record = plan.details_record
        comparison_records = [
            comparison.details_record
            for comparison in comparisons
            if comparison.details_record is not None
        ]
        with transaction.atomic():
            for readiness in readiness_records:
                if readiness.details_record_id is None:
                    ReadinessRecord.objects.filter(id=readiness.id).update(
                        state=ReadinessState.REVOKED,
                        updated_at=timezone.now(),
                    )
                else:
                    set_readiness_state_and_trigger(
                        readiness,
                        state=ReadinessState.REVOKED,
                        trigger="TRAINING_DELETED",
                    )
                ReadinessRecord.objects.filter(id=readiness.id).update(
                    training_plan=None,
                    basis_retest=None,
                    updated_at=timezone.now(),
                )
            AssessmentComparison.objects.filter(
                organization=request.organization,
                retest_id__in=retest_ids,
            ).delete()
            PracticeRetest.objects.filter(
                organization=request.organization,
                id__in=retest_ids,
            ).delete()
            TrainingCheckpointProgress.objects.filter(
                organization=request.organization,
                module_progress_id__in=module_progress_ids,
            ).delete()
            TrainingModuleProgress.objects.filter(
                organization=request.organization,
                id__in=module_progress_ids,
            ).delete()
            plan.delete()
            for record in [*comparison_records, detail_record]:
                if record is not None:
                    delete_vault_record(record)
        relational_count = (
            1 + len(retests) + len(comparisons) + len(module_progress) + checkpoint_count
        )
        return relational_count + len(comparison_records) + int(detail_record is not None), 0

    return _run_deletion_units(DeletionDataClass.TRAINING, plans, erase)


def _delete_readiness(request: DeletionRequest, targets: _DeletionTargets) -> _ClassProgress:
    from apps.workforce.models import ReadinessRecord, ReadinessState

    records = list(
        ReadinessRecord.objects.filter(organization=request.organization)
        .filter(
            Q(recipient_id__in=targets.recipient_ids)
            | Q(worker_id__in=targets.worker_ids)
            | Q(training_plan_id__in=targets.training_plan_ids)
        )
        .select_related("details_record")
    )

    def erase(record: Any) -> tuple[int, int]:
        detail_record = record.details_record
        with transaction.atomic():
            # Readiness is a co-subject relationship. Preserve the minimal row so a
            # deletion for one person cannot erase the other person's history.
            ReadinessRecord.objects.filter(
                id=record.id,
                organization=request.organization,
            ).update(
                state=ReadinessState.REVOKED,
                details_record=None,
                updated_at=timezone.now(),
            )
            if detail_record is not None:
                delete_vault_record(detail_record)
        return int(detail_record is not None), 0

    return _run_deletion_units(DeletionDataClass.READINESS, records, erase)


def _delete_assignment_support(
    request: DeletionRequest, targets: _DeletionTargets
) -> _ClassProgress:
    from apps.workforce.models import AssignmentReview, CareWorker
    from apps.workforce.records import assignment_matrix_details

    assignments = [
        assignment
        for assignment in AssignmentReview.objects.filter(
            organization=request.organization, id__in=targets.assignment_ids
        ).select_related("matrix_record", "decision_record")
        if (
            assignment.matrix_record_id is not None
            or assignment.decision_record_id is not None
            or assignment.decision_code != _ERASED_CODE
        )
    ]
    workers = list(
        CareWorker.objects.filter(
            organization=request.organization,
            id__in=targets.worker_ids,
            confirmed_details_record__isnull=False,
        ).select_related("confirmed_details_record")
    )
    units: list[tuple[str, Any]] = [("assignment", assignment) for assignment in assignments] + [
        ("worker", worker) for worker in workers
    ]

    def erase(unit: tuple[str, Any]) -> tuple[int, int]:
        kind, row = unit
        if kind == "worker":
            record = row.confirmed_details_record
            if record is None:
                return 0, 0
            with transaction.atomic():
                CareWorker.objects.filter(id=row.id, organization=request.organization).update(
                    confirmed_details_record=None
                )
                delete_vault_record(record)
            return 1, 0
        with transaction.atomic():
            locked_assignment = (
                AssignmentReview.objects.select_for_update()
                .select_related("matrix_record", "decision_record")
                .get(id=row.id, organization=request.organization)
            )
            records_deleted = 0
            if targets.subject_kind == ConsentSubjectKind.CARE_RECIPIENT:
                records = [
                    record
                    for record in (
                        locked_assignment.matrix_record,
                        locked_assignment.decision_record,
                    )
                    if record is not None
                ]
                AssignmentReview.objects.filter(id=locked_assignment.id).update(
                    matrix_record=None,
                    decision_record=None,
                    decision_code=_ERASED_CODE,
                    additional_training_required=False,
                    decided_by=None,
                    decided_at=None,
                )
                for record in records:
                    delete_vault_record(record)
                return 1 + len(records), 0

            worker_ids = {str(value) for value in targets.worker_ids}
            matrix = assignment_matrix_details(locked_assignment, allow_erased=True)
            if matrix is not None and locked_assignment.matrix_record is not None:
                retained_rows = [
                    item
                    for item in matrix["rows"]
                    if str(item.get("worker_uuid")) not in worker_ids
                ]
                if len(retained_rows) != len(matrix["rows"]):
                    if retained_rows:
                        matrix["rows"] = retained_rows
                        put_encrypted_json(
                            organization=request.organization,
                            object_uuid=locked_assignment.id,
                            record_type="assignment_support_matrix",
                            schema_version=locked_assignment.schema_version,
                            value=matrix,
                            expected_revision=locked_assignment.matrix_record.revision,
                        )
                    else:
                        record = locked_assignment.matrix_record
                        AssignmentReview.objects.filter(id=locked_assignment.id).update(
                            matrix_record=None
                        )
                        delete_vault_record(record)
                        records_deleted += 1
            locked_assignment.candidate_workers.remove(*workers)
            # A human decision made over a different candidate set is no longer current.
            if locked_assignment.decision_record is not None:
                record = locked_assignment.decision_record
                AssignmentReview.objects.filter(id=locked_assignment.id).update(
                    decision_record=None,
                    decision_code="",
                    additional_training_required=False,
                    decided_by=None,
                    decided_at=None,
                )
                delete_vault_record(record)
                records_deleted += 1
            elif locked_assignment.decision_code:
                AssignmentReview.objects.filter(id=locked_assignment.id).update(
                    decision_code="",
                    additional_training_required=False,
                    decided_by=None,
                    decided_at=None,
                )
        return records_deleted + 1, 0

    return _run_deletion_units(DeletionDataClass.ASSIGNMENT_SUPPORT, units, erase)


def _delete_outcomes(request: DeletionRequest, targets: _DeletionTargets) -> _ClassProgress:
    from apps.workforce.models import OutcomeObservation

    outcomes = list(
        OutcomeObservation.objects.filter(
            organization=request.organization,
            subject_kind=targets.subject_kind,
            subject_uuid__in=targets.subject_aliases,
        ).select_related("details_record")
    )

    def erase(outcome: Any) -> tuple[int, int]:
        record = outcome.details_record
        with transaction.atomic():
            outcome.delete()
            delete_vault_record(record)
        return 2, 0

    return _run_deletion_units(DeletionDataClass.OUTCOMES, outcomes, erase)


def _delete_exports(request: DeletionRequest, targets: _DeletionTargets) -> _ClassProgress:
    from .exporting import delete_export_file

    exports = list(
        PrivacyExport.objects.filter(
            organization=request.organization,
            subject_kind=targets.subject_kind,
            subject_uuid__in=targets.subject_aliases,
        ).exclude(status="DELETED")
    )

    def erase(export: PrivacyExport) -> tuple[int, int]:
        delete_export_file(
            export,
            operation_uuid=request.id,
            subject_uuid=request.subject_uuid,
            data_class=DeletionDataClass.EXPORTS,
        )
        return 0, 0

    return _run_deletion_units(DeletionDataClass.EXPORTS, exports, erase)


_DELETION_HANDLERS: dict[str, Callable[[DeletionRequest, _DeletionTargets], _ClassProgress]] = {
    DeletionDataClass.CONSENT_SUPPORTING_DETAILS: _delete_consent_supporting_details,
    DeletionDataClass.PROFILE_CONTENT: _delete_profile_content,
    DeletionDataClass.ROUTINE_MEDIA: _delete_routine_media,
    DeletionDataClass.ROUTINE_ANNOTATIONS: _delete_routine_annotations,
    DeletionDataClass.GENERATED_SCENARIOS: _delete_generated_scenarios,
    DeletionDataClass.SIMULATION_RESPONSES: _delete_simulation_responses,
    DeletionDataClass.ASSESSMENTS: _delete_assessments,
    DeletionDataClass.ACCOMMODATIONS: _delete_accommodations,
    DeletionDataClass.TRAINING: _delete_training,
    DeletionDataClass.READINESS: _delete_readiness,
    DeletionDataClass.ASSIGNMENT_SUPPORT: _delete_assignment_support,
    DeletionDataClass.OUTCOMES: _delete_outcomes,
    DeletionDataClass.EXPORTS: _delete_exports,
}


def _merge_class_progress(progress: _ClassProgress, prior: dict[str, Any] | None) -> _ClassProgress:
    if prior and prior.get("status") in _FAILED_CLASS_STATUSES:
        progress.records_deleted += int(prior.get("records_deleted", 0))
        progress.files_deleted += int(prior.get("files_deleted", 0))
    return progress


def _attach_unaccounted_journal_progress(
    progress: _ClassProgress,
    *,
    request_id: uuid.UUID,
) -> _ClassProgress:
    journal_progress = unaccounted_journal_progress(
        operation_uuid=request_id,
        data_class=progress.data_class,
    )
    progress.journal_progress = journal_progress
    progress.records_deleted += journal_progress.records_deleted
    progress.files_deleted += journal_progress.files_deleted
    if journal_progress.metadata_journal_ids or journal_progress.physical_journal_ids:
        progress.found = True
        if progress.status == "NOT_FOUND":
            progress.status = "COMPLETED"
    return progress


def _checkpoint_class_progress(
    *,
    request_id: uuid.UUID,
    requested_classes: list[str],
    progress: _ClassProgress,
    lease_token: uuid.UUID | None,
) -> None:
    with transaction.atomic():
        locked = DeletionRequest.objects.select_for_update().get(id=request_id)
        if lease_token is not None and locked.execution_lease_token != lease_token:
            raise GovernanceTransitionError("Deletion execution lease changed")
        by_class = {
            item["data_class"]: item
            for item in locked.class_results
            if isinstance(item, dict) and isinstance(item.get("data_class"), str)
        }
        by_class[progress.data_class] = progress.schema_value()
        locked.class_results = [
            by_class[data_class] for data_class in requested_classes if data_class in by_class
        ]
        locked.completed_classes = [
            item["data_class"]
            for item in locked.class_results
            if item.get("status") in _COMPLETE_CLASS_STATUSES
        ]
        locked.failed_classes = [
            item["data_class"]
            for item in locked.class_results
            if item.get("status") in _FAILED_CLASS_STATUSES
        ]
        if lease_token is not None:
            locked.execution_lease_expires_at = timezone.now() + timedelta(
                seconds=_DELETION_LEASE_SECONDS
            )
        locked.save(
            update_fields=(
                "class_results",
                "completed_classes",
                "failed_classes",
                "execution_lease_expires_at",
                "updated_at",
            )
        )
        if progress.journal_progress is not None:
            mark_journal_progress_accounted(progress.journal_progress)


@contextmanager
def _release_deletion_lease_after_finalization_error(
    *,
    request_id: uuid.UUID,
    lease_token: uuid.UUID | None,
) -> Iterator[None]:
    """Release only this execution's lease after its final transaction rolls back."""

    try:
        yield
    except Exception:
        if lease_token is not None:
            DeletionRequest.objects.filter(
                id=request_id,
                state=DeletionState.EXECUTING,
                execution_lease_token=lease_token,
            ).update(
                execution_lease_token=None,
                execution_lease_expires_at=None,
                updated_at=timezone.now(),
            )
        raise


def _held_progress(
    requested_classes: list[str], prior_by_class: dict[str, dict[str, Any]]
) -> list[_ClassProgress]:
    progress: list[_ClassProgress] = []
    for data_class in requested_classes:
        prior = prior_by_class.get(data_class, {})
        progress.append(
            _ClassProgress(
                data_class=data_class,
                status="HELD",
                records_deleted=int(prior.get("records_deleted", 0)),
                files_deleted=int(prior.get("files_deleted", 0)),
                hold_codes=[],
            )
        )
    return progress


def _build_deletion_result(
    request: DeletionRequest,
    *,
    class_progress: list[_ClassProgress],
    audit_event_id: uuid.UUID | None,
) -> dict[str, Any]:
    holds: list[dict[str, Any]] = []
    if request.reviewed_by_id is not None:
        for progress in class_progress:
            codes = progress.hold_codes
            if progress.status == "HELD" and not codes and request.hold_reason_code:
                codes = [request.hold_reason_code]
            for code in codes:
                holds.append(
                    {
                        "data_class": progress.data_class,
                        "hold_code": code,
                        "reviewer_pseudonymous_id": str(request.reviewed_by_id),
                    }
                )
    result = {
        "schema_version": "1.0",
        "request_id": str(request.id),
        "organization_id": str(request.organization_id),
        "subject_pseudonymous_id": str(request.subject_uuid),
        "state": request.state,
        "requested_at": utc_timestamp(request.created_at),
        "execution_started_at": (
            utc_timestamp(request.execution_started_at) if request.execution_started_at else None
        ),
        "completed_at": (utc_timestamp(request.completed_at) if request.completed_at else None),
        "class_results": [item.schema_value() for item in class_progress],
        "holds": holds,
        "audit_tombstone_event_id": (str(audit_event_id) if audit_event_id is not None else None),
        "external_backups_deleted_by_application": False,
        "retry_safe": True,
    }
    validate_schema(result, "deletion_result")
    return result


def _persist_deletion_result(request: DeletionRequest, result: dict[str, Any]) -> None:
    prior_result = VaultRecord.objects.filter(
        organization=request.organization,
        object_uuid=request.id,
        record_type="deletion_result",
    ).first()
    put_encrypted_json(
        organization=request.organization,
        object_uuid=request.id,
        record_type="deletion_result",
        schema_version="1.0",
        value=result,
        expected_revision=prior_result.revision if prior_result is not None else None,
    )


def execute_deletion(
    request: DeletionRequest,
    *,
    actor: User,
    confirmed_impact_digest: str | None = None,
) -> dict[str, Any]:
    if not user_is_allowed(actor, request.organization, "privacy.delete"):
        raise GovernanceTransitionError("Actor is not authorized to delete for this organization")

    with transaction.atomic():
        locked = (
            DeletionRequest.objects.select_for_update()
            .select_related("organization", "reviewed_by", "review_record")
            .get(id=request.id)
        )
        if locked.organization_id != request.organization_id:
            raise GovernanceTransitionError("Deletion request organization changed")
        requested_classes, legacy_direct = _normalize_deletion_classes(locked.requested_classes)
        prior_by_class = {
            item["data_class"]: item
            for item in locked.class_results
            if isinstance(item, dict) and isinstance(item.get("data_class"), str)
        }
        if locked.state == DeletionState.COMPLETED:
            result_record = VaultRecord.objects.filter(
                organization=locked.organization,
                object_uuid=locked.id,
                record_type="deletion_result",
            ).first()
            if result_record is None:
                raise GovernanceTransitionError(
                    "Completed deletion result is unavailable for verification"
                )
            result = decrypt_linked_json(
                result_record,
                organization_id=locked.organization_id,
                object_uuid=locked.id,
                record_type="deletion_result",
                schema_version="1.0",
                schema_name="deletion_result",
            )
            if not isinstance(result, dict):
                raise GovernanceTransitionError(
                    "Completed deletion result has an invalid structure"
                )
            return cast(dict[str, Any], result)
        now = timezone.now()
        if (
            locked.state == DeletionState.EXECUTING
            and locked.execution_lease_token is not None
            and locked.execution_lease_expires_at is not None
            and locked.execution_lease_expires_at > now
        ):
            raise GovernanceTransitionError(
                "Deletion is already executing; wait for the current operation or lease expiry"
            )
        if locked.state not in {
            DeletionState.APPROVED,
            DeletionState.EXECUTING,
            DeletionState.PARTIAL_FAILED,
        }:
            raise GovernanceTransitionError("Deletion request is not approved")
        if locked.reviewed_by_id is None:
            raise GovernanceTransitionError(
                "Deletion execution requires an authorized human reviewer"
            )
        preview = deletion_impact_preview(locked)
        managed_request = bool(locked.request_fingerprint)
        if managed_request:
            if locked.review_record_id is None or not locked.approved_impact_digest:
                raise GovernanceTransitionError(
                    "Deletion execution requires a recorded authority review and impact preview"
                )
            if confirmed_impact_digest != locked.approved_impact_digest:
                raise GovernanceTransitionError(
                    "Confirm the reviewed deletion impact before execution"
                )
            if (
                locked.state == DeletionState.APPROVED
                and preview["impact_digest"] != locked.approved_impact_digest
            ):
                raise GovernanceTransitionError(
                    "Deletion impact changed after approval; return the request to review"
                )
        if locked.hold_reason_code and not _is_safe_code(locked.hold_reason_code):
            raise GovernanceTransitionError("Documented deletion hold code is invalid")
        documented_hold = locked.hold_reason_code
        if not documented_hold:
            if locked.execution_started_at is None:
                locked.execution_started_at = timezone.now()
            locked.state = DeletionState.EXECUTING
            lease_token = uuid.uuid4()
            locked.execution_lease_token = lease_token
            locked.execution_lease_expires_at = now + timedelta(seconds=_DELETION_LEASE_SECONDS)
            locked.save(
                update_fields=(
                    "state",
                    "execution_started_at",
                    "execution_lease_token",
                    "execution_lease_expires_at",
                    "updated_at",
                )
            )
        else:
            lease_token = None
        working_request = locked

    if documented_hold:
        class_progress = _held_progress(requested_classes, prior_by_class)
        for item in class_progress:
            item.hold_codes = [documented_hold]
    else:
        targets = _build_deletion_targets(
            working_request,
            legacy_direct_subject_payloads=legacy_direct,
        )
        class_progress = []
        for data_class in requested_classes:
            prior = prior_by_class.get(data_class)
            if prior and prior.get("status") in _COMPLETE_CLASS_STATUSES:
                class_progress.append(
                    _ClassProgress(
                        data_class=data_class,
                        status=str(prior["status"]),
                        records_deleted=int(prior.get("records_deleted", 0)),
                        files_deleted=int(prior.get("files_deleted", 0)),
                        safe_error_code=prior.get("safe_error_code"),
                        found=True,
                    )
                )
                continue
            try:
                recover_physical_file_deletions(
                    organization_id=working_request.organization_id,
                    operation_uuid=working_request.id,
                    data_class=data_class,
                )
                progress = _DELETION_HANDLERS[data_class](working_request, targets)
            except (
                IntegrityError,
                OSError,
                GovernanceTransitionError,
                PhysicalFileDeletionIntegrityError,
                VaultError,
            ) as error:
                progress = _record_class_failure(
                    _ClassProgress(data_class=data_class, found=True),
                    error,
                )
            progress = _attach_unaccounted_journal_progress(
                progress,
                request_id=working_request.id,
            )
            progress = _merge_class_progress(progress, prior)
            _checkpoint_class_progress(
                request_id=working_request.id,
                requested_classes=requested_classes,
                progress=progress,
                lease_token=lease_token,
            )
            prior_by_class[data_class] = progress.schema_value()
            class_progress.append(progress)

    with (
        _release_deletion_lease_after_finalization_error(
            request_id=request.id,
            lease_token=lease_token,
        ),
        transaction.atomic(),
    ):
        locked = (
            DeletionRequest.objects.select_for_update()
            .select_related("organization", "reviewed_by")
            .get(id=request.id)
        )
        if not documented_hold:
            if lease_token is None or locked.execution_lease_token != lease_token:
                raise GovernanceTransitionError("Deletion execution lease changed")
            checkpoint_by_class = {
                item["data_class"]: item
                for item in locked.class_results
                if isinstance(item, dict) and isinstance(item.get("data_class"), str)
            }
            refreshed_progress: list[_ClassProgress] = []
            local_by_class = {item.data_class: item for item in class_progress}
            for data_class in requested_classes:
                checkpoint = checkpoint_by_class.get(data_class)
                if checkpoint is None:
                    raise GovernanceTransitionError(
                        "Deletion class progress was not durably checkpointed"
                    )
                local = local_by_class[data_class]
                refreshed_progress.append(
                    _ClassProgress(
                        data_class=data_class,
                        status=str(checkpoint["status"]),
                        records_deleted=int(checkpoint.get("records_deleted", 0)),
                        files_deleted=int(checkpoint.get("files_deleted", 0)),
                        safe_error_code=checkpoint.get("safe_error_code"),
                        found=local.found,
                        hold_codes=local.hold_codes,
                    )
                )
            class_progress = refreshed_progress
        has_incomplete = any(item.status in _FAILED_CLASS_STATUSES for item in class_progress)
        locked.state = DeletionState.PARTIAL_FAILED if has_incomplete else DeletionState.COMPLETED
        locked.completed_at = None if has_incomplete else timezone.now()
        locked.class_results = [item.schema_value() for item in class_progress]
        locked.completed_classes = [
            item.data_class for item in class_progress if item.status in _COMPLETE_CLASS_STATUSES
        ]
        locked.failed_classes = [
            item.data_class for item in class_progress if item.status in _FAILED_CLASS_STATUSES
        ]
        locked.execution_lease_token = None
        locked.execution_lease_expires_at = None
        event = append_event(
            organization=locked.organization,
            actor_uuid=actor.id,
            action_code=(
                "privacy.deletion_held"
                if any(item.status == "HELD" for item in class_progress)
                else "privacy.deletion_executed"
            ),
            object_type="deletion_request",
            object_uuid=locked.id,
            result_code=(
                "SUCCESS" if locked.state == DeletionState.COMPLETED else "PARTIAL_FAILURE"
            ),
        )
        locked.audit_tombstone_event_uuid = event.id
        locked.save(
            update_fields=(
                "state",
                "class_results",
                "completed_classes",
                "failed_classes",
                "execution_started_at",
                "completed_at",
                "audit_tombstone_event_uuid",
                "execution_lease_token",
                "execution_lease_expires_at",
                "updated_at",
            )
        )
        result = _build_deletion_result(
            locked, class_progress=class_progress, audit_event_id=event.id
        )
        _persist_deletion_result(locked, result)
        return result
