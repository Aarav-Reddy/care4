from __future__ import annotations

import uuid

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.care_profiles.models import CareRecipient
from apps.organizations.models import Membership, MembershipStatus, Organization, Role
from apps.organizations.policies import require_action, tenant_object_or_404, user_is_allowed
from apps.workforce.models import CareWorker
from care4.types import Care4Request

from .audit import append_event, verify_chain
from .crypto import put_encrypted_json
from .exporting import generate_privacy_export, read_privacy_export
from .forms import (
    CandidateDeletionRequestForm,
    CandidateExportRequestForm,
    ConsentGrantForm,
    DeletionAuthorityReviewForm,
    DeletionExecutionForm,
    DeletionRequestForm,
    OrganizationRecordingControlsForm,
    OrganizationSyntheticSpeechControlsForm,
    PrivacyExportForm,
)
from .models import (
    ConsentGrant,
    ConsentState,
    DeletionRequest,
    DeletionState,
    PrivacyExport,
)
from .privacy_requests import (
    CandidatePrivacyRequestError,
    create_candidate_deletion_request,
    create_candidate_export_request,
)
from .services import (
    GovernanceTransitionError,
    begin_deletion_review,
    create_deletion_request,
    create_export_request,
    decide_deletion_request,
    deletion_impact_preview,
    deletion_request_details_payload,
    deletion_review_payload,
    execute_deletion,
    release_deletion_request_hold,
    reopen_deletion_review,
    transition_consent,
)


def _resolve_consent_subject(
    request: Care4Request,
    *,
    subject_kind: str,
    subject_uuid: uuid.UUID,
) -> uuid.UUID | None:
    """Resolve a posted pseudonymous subject only through the active tenant."""
    organization = request.active_organization
    if subject_kind == "CARE_RECIPIENT":
        return (
            subject_uuid
            if CareRecipient.objects.filter(
                organization=organization,
                id=subject_uuid,
                active=True,
            ).exists()
            else None
        )
    if subject_kind != "CARE_WORKER_CANDIDATE":
        return None
    worker = (
        CareWorker.objects.filter(organization=organization, active=True)
        .filter(Q(id=subject_uuid) | Q(user_id=subject_uuid))
        .only("id", "user_id")
        .first()
    )
    if worker is not None:
        return worker.user_id or worker.id
    candidate_exists = Membership.objects.filter(
        organization=organization,
        user_id=subject_uuid,
        user__is_active=True,
        user__deleted_at__isnull=True,
        role=Role.CARE_WORKER,
        status=MembershipStatus.ACTIVE,
    ).exists()
    return subject_uuid if candidate_exists else None


@require_GET
@require_action("consent.view")
def privacy_center(request: Care4Request) -> HttpResponse:
    organization = request.active_organization
    return render(
        request,
        "governance/privacy_center.html",
        {
            "consents": ConsentGrant.objects.filter(organization=organization).order_by(
                "-created_at"
            ),
            "exports": PrivacyExport.objects.filter(
                organization=organization,
                export_kind=PrivacyExport.ExportKind.PRIVACY_PACKAGE,
            ).order_by("-created_at"),
            "deletions": DeletionRequest.objects.filter(organization=organization).order_by(
                "-created_at"
            ),
            "can_manage_recording": user_is_allowed(
                request.user,
                request.active_organization,
                "recording.manage",
            ),
            "can_manage_synthetic_speech": user_is_allowed(
                request.user,
                request.active_organization,
                "synthetic_speech.manage",
            ),
            "can_review_consent": user_is_allowed(
                request.user,
                request.active_organization,
                "consent.review",
            ),
            "can_export": user_is_allowed(
                request.user, request.active_organization, "privacy.export"
            ),
            "can_delete": user_is_allowed(
                request.user, request.active_organization, "privacy.delete"
            ),
            "can_audit": user_is_allowed(request.user, request.active_organization, "audit.view"),
        },
    )


@require_http_methods(["GET", "POST"])
@require_action("recording.manage")
def recording_controls(request: Care4Request) -> HttpResponse:
    organization = request.active_organization
    form = OrganizationRecordingControlsForm(
        request.POST or None,
        initial={
            "recording_enabled": organization.recording_enabled,
            "raw_media_retention_days": organization.raw_media_retention_days,
        },
    )
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            locked = Organization.objects.select_for_update().get(id=organization.id)
            locked.recording_enabled = form.cleaned_data["recording_enabled"]
            locked.raw_media_retention_days = form.cleaned_data["raw_media_retention_days"]
            locked.save(
                update_fields=(
                    "recording_enabled",
                    "raw_media_retention_days",
                )
            )
            append_event(
                organization=locked,
                actor_uuid=request.user.id,
                action_code="recording.controls_updated",
                object_type="organization",
                object_uuid=locked.id,
                result_code="SUCCESS",
            )
        if locked.recording_enabled:
            messages.success(
                request,
                "Organization recording gate enabled. Recording remains blocked unless "
                "the global gate, exact consent, accepted authority review, disclosure, "
                "and operator attestations also pass.",
            )
        else:
            messages.success(
                request,
                "Organization recording gate disabled. New recording is blocked; existing "
                "data remains subject to retention and verified deletion.",
            )
        return redirect("governance:recording_controls")
    return render(
        request,
        "governance/recording_controls.html",
        {
            "form": form,
            "global_recording_gate": settings.ROUTINE_RECORDING_ENABLED,
        },
    )


@require_http_methods(["GET", "POST"])
@require_action("synthetic_speech.manage")
def synthetic_speech_controls(request: Care4Request) -> HttpResponse:
    organization = request.active_organization
    form = OrganizationSyntheticSpeechControlsForm(
        request.POST or None,
        initial={
            "synthetic_speech_enabled": organization.synthetic_speech_enabled,
        },
    )
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            locked = Organization.objects.select_for_update().get(id=organization.id)
            locked.synthetic_speech_enabled = form.cleaned_data["synthetic_speech_enabled"]
            locked.save(update_fields=("synthetic_speech_enabled",))
            append_event(
                organization=locked,
                actor_uuid=request.user.id,
                action_code="synthetic_speech.controls_updated",
                object_type="organization",
                object_uuid=locked.id,
                result_code="SUCCESS",
            )
        if locked.synthetic_speech_enabled:
            messages.success(
                request,
                "Organization speech gate enabled. Presentation remains blocked unless "
                "the exact profile, consent, authority, mode, conflict, and browser-local "
                "voice checks also pass.",
            )
        else:
            request.session["cancel_synthetic_speech"] = True
            messages.success(
                request,
                "Organization speech gate disabled. Future synthetic speech presentation "
                "is blocked; complete text-only simulation remains available.",
            )
        return redirect("governance:synthetic_speech_controls")
    return render(
        request,
        "governance/synthetic_speech_controls.html",
        {"form": form},
    )


@require_http_methods(["GET", "POST"])
@require_action("privacy.request")
def candidate_privacy_requests(request: Care4Request) -> HttpResponse:
    """Show and create only the authenticated candidate's own review requests."""
    action = request.POST.get("action", "") if request.method == "POST" else ""
    export_form = CandidateExportRequestForm(request.POST if action == "request_export" else None)
    deletion_form = CandidateDeletionRequestForm(
        request.POST if action == "request_deletion" else None
    )
    if request.method == "POST" and action == "request_export" and export_form.is_valid():
        try:
            create_candidate_export_request(
                actor=request.user,
                organization=request.active_organization,
            )
        except ValueError as exc:
            export_form.add_error(None, str(exc))
        else:
            messages.success(
                request,
                "Export request recorded for privacy-administrator review and generation.",
            )
            return redirect("governance:candidate_privacy_requests")
    elif request.method == "POST" and action == "request_deletion" and deletion_form.is_valid():
        try:
            create_candidate_deletion_request(
                actor=request.user,
                organization=request.active_organization,
                requested_classes=deletion_form.cleaned_data["requested_classes"],
            )
        except CandidatePrivacyRequestError as exc:
            deletion_form.add_error(None, str(exc))
        else:
            messages.success(
                request,
                "Deletion request recorded for identity or authority review.",
            )
            return redirect("governance:candidate_privacy_requests")
    elif request.method == "POST" and action not in {
        "request_export",
        "request_deletion",
    }:
        export_form = CandidateExportRequestForm(request.POST)
        export_form.is_valid()
        export_form.add_error(None, "Unsupported privacy request action.")

    organization = request.active_organization
    subject_uuid = request.user.id
    return render(
        request,
        "governance/candidate_privacy_requests.html",
        {
            "consents": ConsentGrant.objects.filter(
                organization=organization,
                subject_uuid=subject_uuid,
            ).order_by("-created_at"),
            "exports": PrivacyExport.objects.filter(
                organization=organization,
                subject_uuid=subject_uuid,
                export_kind=PrivacyExport.ExportKind.PRIVACY_PACKAGE,
            ).order_by("-created_at"),
            "deletions": DeletionRequest.objects.filter(
                organization=organization,
                subject_uuid=subject_uuid,
            ).order_by("-created_at"),
            "export_form": export_form,
            "deletion_form": deletion_form,
        },
    )


@require_http_methods(["GET", "POST"])
@require_action("consent.review")
def consent_create(request: Care4Request) -> HttpResponse:
    form = ConsentGrantForm(
        request.POST or None,
        organization=request.active_organization,
    )
    if request.method == "POST" and form.is_valid():
        subject_uuid = _resolve_consent_subject(
            request,
            subject_kind=form.cleaned_data["subject_kind"],
            subject_uuid=form.cleaned_data["subject_uuid"],
        )
        if subject_uuid is None:
            form.add_error(
                "subject_uuid",
                "Subject was not found in the selected category for this organization.",
            )
        else:
            with transaction.atomic():
                grant_id = uuid.uuid4()
                details = put_encrypted_json(
                    organization=request.active_organization,
                    object_uuid=grant_id,
                    record_type="consent_supporting_details",
                    schema_version="1.0",
                    value={
                        "schema_version": "1.0",
                        "subject_kind": form.cleaned_data["subject_kind"],
                        "collection_types": form.cleaned_data["collection_types"],
                        "retention_terms": {
                            "default_days": form.cleaned_data["default_retention_days"],
                            "maximum_days": form.cleaned_data["maximum_retention_days"],
                            "delete_on_revocation": form.cleaned_data["delete_on_revocation"],
                            "backup_limitation_acknowledged": form.cleaned_data[
                                "backup_limitation_acknowledged"
                            ],
                        },
                        "supporting_details": form.cleaned_data["supporting_details"],
                    },
                )
                grant = ConsentGrant.objects.create(
                    id=grant_id,
                    organization=request.active_organization,
                    subject_uuid=subject_uuid,
                    subject_kind=form.cleaned_data["subject_kind"],
                    collection_types=form.cleaned_data["collection_types"],
                    grantor_uuid=request.user.id,
                    notice_version=form.cleaned_data["notice_version"],
                    purpose=form.cleaned_data["purpose"],
                    claimed_authority_basis=form.cleaned_data["claimed_authority_basis"],
                    scope_code=form.cleaned_data["scope_code"],
                    expires_at=form.cleaned_data["expires_at"],
                    details_record=details,
                )
                event = append_event(
                    organization=request.active_organization,
                    actor_uuid=request.user.id,
                    action_code="consent.draft_created",
                    object_type="consent_grant",
                    object_uuid=grant.id,
                    result_code="SUCCESS",
                )
                grant.audit_event_uuid = event.id
                grant.save(update_fields=("audit_event_uuid", "updated_at"))
            messages.success(
                request,
                "Draft consent recorded. Claimed authority still requires human review.",
            )
            return redirect("governance:consent_review", grant_id=grant.id)
    return render(
        request,
        "governance/consent_form.html",
        {
            "form": form,
            "recipients": CareRecipient.objects.filter(organization=request.active_organization),
            "candidate_workers": CareWorker.objects.filter(
                organization=request.active_organization,
                active=True,
            ).select_related("user"),
            "candidate_memberships": Membership.objects.filter(
                organization=request.active_organization,
                role=Role.CARE_WORKER,
                status=MembershipStatus.ACTIVE,
                user__is_active=True,
                user__deleted_at__isnull=True,
            )
            .select_related("user")
            .order_by("user_id"),
        },
    )


@require_http_methods(["GET", "POST"])
@require_action("consent.view")
def consent_review(request: Care4Request, grant_id: uuid.UUID) -> HttpResponse:
    grant = tenant_object_or_404(
        ConsentGrant, organization=request.active_organization, object_id=grant_id
    )
    if request.method == "POST":
        if not user_is_allowed(
            request.user,
            request.active_organization,
            "consent.review",
        ):
            raise PermissionDenied
        target = request.POST.get("target", "")
        authority_status = request.POST.get("authority_status") or None
        try:
            transition_consent(
                grant,
                target,
                actor=request.user,
                authority_status=authority_status,
            )
        except ValueError as exc:
            messages.error(request, f"Consent state was not changed: {exc}")
        else:
            if (
                grant.purpose == "NON_IDENTIFYING_SYNTHETIC_SPEECH_PRESENTATION"
                and target == ConsentState.REVOKED
            ):
                request.session["cancel_synthetic_speech"] = True
            messages.success(request, f"Consent moved to {target}.")
        return redirect("governance:consent_review", grant_id=grant.id)
    return render(
        request,
        "governance/consent_review.html",
        {
            "grant": grant,
            "can_review": user_is_allowed(
                request.user,
                request.active_organization,
                "consent.review",
            ),
        },
    )


@require_POST
@require_action("consent.review")
def consent_revoke(request: Care4Request, grant_id: uuid.UUID) -> HttpResponse:
    grant = tenant_object_or_404(
        ConsentGrant, organization=request.active_organization, object_id=grant_id
    )
    try:
        transition_consent(grant, ConsentState.REVOKED, actor=request.user)
    except ValueError as exc:
        messages.error(request, f"Consent was not revoked: {exc}")
    else:
        is_synthetic_speech = grant.purpose == "NON_IDENTIFYING_SYNTHETIC_SPEECH_PRESENTATION"
        if is_synthetic_speech:
            request.session["cancel_synthetic_speech"] = True
        messages.success(
            request,
            (
                "Consent revoked. Future synthetic speech is blocked; Care4 stores no "
                "generated audio or personal voice model."
                if is_synthetic_speech
                else "Consent revoked. Future use is blocked and applicable media "
                "deletion was requested."
            ),
        )
    return redirect("governance:privacy_center")


@require_http_methods(["GET", "POST"])
@require_action("privacy.export")
def export_request(request: Care4Request) -> HttpResponse:
    form = PrivacyExportForm(
        request.POST or None,
        organization=request.active_organization,
    )
    if request.method == "POST" and form.is_valid():
        subject_uuid = form.cleaned_data["subject_uuid"]
        try:
            export = create_export_request(
                request.active_organization,
                subject_kind=form.cleaned_data["subject_kind"],
                subject_uuid=subject_uuid,
                actor=request.user,
                encrypted=True,
            )
            generate_privacy_export(export, actor=request.user)
        except (GovernanceTransitionError, ValidationError) as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, "Bounded privacy export generated and encrypted at rest.")
            return redirect("governance:privacy_center")
    return render(request, "governance/export_request.html", {"form": form})


@require_GET
@require_action("privacy.export")
def export_download(request: Care4Request, export_id: uuid.UUID) -> HttpResponse:
    export = tenant_object_or_404(
        PrivacyExport,
        organization=request.active_organization,
        object_id=export_id,
        export_kind=PrivacyExport.ExportKind.PRIVACY_PACKAGE,
    )
    try:
        payload = read_privacy_export(export, actor=request.user)
    except (PermissionDenied, ValidationError) as exc:
        raise Http404 from exc
    response = HttpResponse(payload, content_type="application/json")
    response.headers["Content-Disposition"] = (
        'attachment; filename="care4-sensitive-privacy-export.json"'
    )
    response.headers["Cache-Control"] = "no-store, private"
    response.headers["Pragma"] = "no-cache"
    return response


@require_POST
@require_action("privacy.export")
def export_generate(request: Care4Request, export_id: uuid.UUID) -> HttpResponse:
    export = tenant_object_or_404(
        PrivacyExport,
        organization=request.active_organization,
        object_id=export_id,
        export_kind=PrivacyExport.ExportKind.PRIVACY_PACKAGE,
    )
    try:
        generate_privacy_export(export, actor=request.user)
    except ValidationError as exc:
        messages.error(request, f"Privacy export was not generated: {exc}")
    else:
        messages.success(request, "Bounded privacy export generated and encrypted at rest.")
    return redirect("governance:privacy_center")


@require_http_methods(["GET", "POST"])
@require_action("privacy.delete")
def deletion_request(request: Care4Request) -> HttpResponse:
    form = DeletionRequestForm(
        request.POST or None,
        organization=request.active_organization,
    )
    if request.method == "POST" and form.is_valid():
        try:
            deletion, created = create_deletion_request(
                request.active_organization,
                subject_kind=form.cleaned_data["subject_kind"],
                subject_uuid=form.cleaned_data["subject_uuid"],
                requested_classes=form.cleaned_data["requested_classes"],
                actor=request.user,
                request_reason=form.cleaned_data["request_reason"],
                confirmation_text=form.cleaned_data["typed_confirmation"],
            )
        except GovernanceTransitionError as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(
                request,
                (
                    "Deletion request recorded for authority review."
                    if created
                    else "The equivalent open deletion request is already available."
                ),
            )
            return redirect("governance:deletion_review", deletion_id=deletion.id)
    return render(request, "governance/deletion_request.html", {"form": form})


@require_http_methods(["GET", "POST"])
@require_action("privacy.delete")
def deletion_review(request: Care4Request, deletion_id: uuid.UUID) -> HttpResponse:
    deletion = tenant_object_or_404(
        DeletionRequest,
        organization=request.active_organization,
        object_id=deletion_id,
    )
    try:
        preview = deletion_impact_preview(deletion)
        request_details = deletion_request_details_payload(deletion)
        review_details = deletion_review_payload(deletion)
    except GovernanceTransitionError as exc:
        messages.error(request, f"Deletion review is unavailable: {exc}")
        return redirect("governance:privacy_center")
    expected_execution_confirmation = f"DELETE {preview['subject_label']}"
    action = request.POST.get("action", "") if request.method == "POST" else ""
    approve_form = DeletionAuthorityReviewForm(
        request.POST if action == "approve" else None,
        decision=DeletionState.APPROVED,
        prefix="approve",
    )
    reject_form = DeletionAuthorityReviewForm(
        request.POST if action == "reject" else None,
        decision=DeletionState.REJECTED,
        prefix="reject",
    )
    release_form = DeletionAuthorityReviewForm(
        request.POST if action == "release_hold" else None,
        decision=DeletionState.APPROVED,
        expected_confirmation="RELEASE DELETION HOLD",
        prefix="release",
    )
    execute_form = DeletionExecutionForm(
        request.POST if action == "execute" else None,
        expected_confirmation=expected_execution_confirmation,
        prefix="execute",
        initial={"impact_digest": deletion.approved_impact_digest or preview["impact_digest"]},
    )
    if request.method == "POST":
        try:
            if action == "begin_review":
                begin_deletion_review(deletion, actor=request.user)
                messages.success(request, "Identity or authority review started.")
            elif action == "reopen_review":
                reopen_deletion_review(deletion, actor=request.user)
                messages.success(request, "Changed impact returned to authority review.")
            elif action == "approve" and approve_form.is_valid():
                decide_deletion_request(
                    deletion,
                    actor=request.user,
                    decision=DeletionState.APPROVED,
                    authority_evidence=approve_form.cleaned_data["authority_evidence"],
                    review_reason=approve_form.cleaned_data["review_reason"],
                    hold_reason_code=approve_form.cleaned_data["hold_reason_code"],
                )
                messages.success(request, "Deletion approved with a bound impact preview.")
            elif action == "reject" and reject_form.is_valid():
                decide_deletion_request(
                    deletion,
                    actor=request.user,
                    decision=DeletionState.REJECTED,
                    authority_evidence=reject_form.cleaned_data["authority_evidence"],
                    review_reason=reject_form.cleaned_data["review_reason"],
                    hold_reason_code="",
                )
                messages.success(request, "Deletion request rejected after authority review.")
            elif action == "execute" and execute_form.is_valid():
                result = execute_deletion(
                    deletion,
                    actor=request.user,
                    confirmed_impact_digest=execute_form.cleaned_data["impact_digest"],
                )
                incomplete = [
                    item
                    for item in result["class_results"]
                    if item["status"] in {"HELD", "FAILED_RETRYABLE", "FAILED_REVIEW_REQUIRED"}
                ]
                messages.success(
                    request,
                    f"Deletion finished with {len(incomplete)} incomplete class(es).",
                )
            elif action == "release_hold" and release_form.is_valid():
                release_deletion_request_hold(
                    deletion,
                    actor=request.user,
                    authority_evidence=release_form.cleaned_data["authority_evidence"],
                    review_reason=release_form.cleaned_data["review_reason"],
                )
                messages.success(request, "Deletion hold released after a fresh review.")
            elif action not in {"approve", "reject", "execute", "release_hold"}:
                raise GovernanceTransitionError("Unsupported deletion action")
            else:
                return render(
                    request,
                    "governance/deletion_review.html",
                    {
                        "deletion": deletion,
                        "preview": preview,
                        "request_details": request_details,
                        "review_details": review_details,
                        "approve_form": approve_form,
                        "reject_form": reject_form,
                        "release_form": release_form,
                        "execute_form": execute_form,
                        "expected_execution_confirmation": expected_execution_confirmation,
                        "impact_changed": bool(
                            deletion.approved_impact_digest
                            and deletion.approved_impact_digest != preview["impact_digest"]
                        ),
                    },
                )
        except (GovernanceTransitionError, ValidationError) as exc:
            messages.error(request, f"Deletion action was not completed: {exc}")
        return redirect("governance:deletion_review", deletion_id=deletion.id)
    return render(
        request,
        "governance/deletion_review.html",
        {
            "deletion": deletion,
            "preview": preview,
            "request_details": request_details,
            "review_details": review_details,
            "approve_form": approve_form,
            "reject_form": reject_form,
            "release_form": release_form,
            "execute_form": execute_form,
            "expected_execution_confirmation": expected_execution_confirmation,
            "impact_changed": bool(
                deletion.approved_impact_digest
                and deletion.approved_impact_digest != preview["impact_digest"]
            ),
        },
    )


@require_GET
@require_action("audit.view")
def audit_status(request: Care4Request) -> HttpResponse:
    return render(
        request,
        "governance/audit_status.html",
        {"result": verify_chain(request.active_organization)},
    )


@require_GET
@require_action("consent.view")
def retention_status(request: Care4Request) -> HttpResponse:
    now = timezone.now()
    interactions = request.active_organization.routine_interactions.filter(
        media_record__isnull=False
    ).order_by("media_expires_at")
    exports = request.active_organization.privacy_exports.filter(status="READY").order_by(
        "expires_at"
    )
    return render(
        request,
        "governance/retention_status.html",
        {"interactions": interactions, "exports": exports, "now": now},
    )
