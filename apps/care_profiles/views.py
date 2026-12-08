from __future__ import annotations

import uuid

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import QuerySet
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_GET, require_http_methods

from apps.governance.consent_matrix import (
    RECIPIENT,
    SYNTHETIC_SPEECH_CHARACTERISTICS,
    validate_consent_contract,
)
from apps.governance.consent_policy import effective_consent_queryset
from apps.governance.crypto import VaultError
from apps.governance.models import ConsentGrant, ConsentPurpose
from apps.governance.services import consent_details_payload
from apps.organizations.models import MembershipStatus, Role
from apps.organizations.policies import (
    require_action,
    tenant_object_or_404,
    user_is_allowed,
)
from care4.types import Care4Request

from .forms import (
    CommunicationStyleForm,
    MediaCaptureUploadForm,
    ProfileItemForm,
    ProfileItemReviewForm,
    ProfileRevisionForm,
    RecipientForm,
    RoutineAnnotationForm,
    RoutineInteractionForm,
)
from .models import (
    CareRecipient,
    CommunicationStyleProfileVersion,
    CommunicationStyleState,
    ProfileItem,
    ProfileState,
    ProfileVersion,
    RoutineCaptureMode,
    RoutineInteraction,
    SourceLabel,
)
from .policies import (
    membership_can_access_recipient,
    scope_recipient_queryset,
    scope_recipient_related_queryset,
    tenant_recipient_object_or_404,
)
from .services import (
    CommunicationStyleError,
    add_profile_item,
    annotate_interaction,
    capture_allowed,
    communication_style_edit_projection,
    communication_style_payload,
    create_communication_style_version,
    create_routine_interaction,
    draft_from_published,
    profile_item_payload,
    publish_communication_style_version,
    read_interaction_annotation,
    review_profile_item,
    routine_media_bytes,
    store_routine_media,
    transition_profile,
    update_communication_style_draft,
)

INTAKE_SECTIONS = (
    (
        "communication",
        "Communication and accessibility",
        "Used only to present respectful, accessible representative dialogue and choices.",
        frozenset(
            {
                "COMMUNICATION",
                "SPEECH_RESPONSE",
                "LANGUAGE_ADDRESS",
                "ACCESSIBILITY",
            }
        ),
    ),
    (
        "routines",
        "Routines, preferences, and refusals",
        "Helps select bounded everyday practice contexts; it does not predict behaviour.",
        frozenset(
            {
                "ROUTINES",
                "FOOD_DRINK",
                "CULTURAL_RELIGIOUS",
                "ENVIRONMENT",
                "ROUTINE_CHANGE",
                "SUPPORT_NEEDS",
            }
        ),
    ),
    (
        "stressors",
        "Stressors and observable responses",
        "Supports plausible challenge selection without inferring emotion, intent, or diagnosis.",
        frozenset({"STRESSORS", "CORRECTION", "RUSHING", "UNEXPECTED_TOUCH", "OBSERVED_RESPONSE"}),
    ),
    (
        "approaches",
        "Helpful and ineffective approaches",
        "Links source-labelled reports to reviewed scenario presentation and observable criteria.",
        frozenset(
            {"REASSURING", "UNHELPFUL", "EFFECTIVE_INTERVENTION", "INEFFECTIVE_INTERVENTION"}
        ),
    ),
    (
        "boundaries",
        "Boundaries, safety, and escalation",
        (
            "Preserves reviewed rules and unresolved conflicts; the system does not "
            "invent care advice."
        ),
        frozenset({"FAMILY_BOUNDARY", "SAFETY_CONCERN", "CARE_PLAN_RULE", "ESCALATION"}),
    ),
    (
        "questions",
        "Open questions and unresolved conflicts",
        "Keeps uncertainty visible rather than silently choosing one contributor's account.",
        frozenset({"OPEN_QUESTION"}),
    ),
)


def _profile_source_choices(request: Care4Request) -> tuple[tuple[str, str], ...]:
    roles = set(
        request.user.memberships.filter(
            organization=request.active_organization,
            status=MembershipStatus.ACTIVE,
        ).values_list("role", flat=True)
    )
    scoped_roles = {Role.RECIPIENT, Role.FAMILY_CONTRIBUTOR}
    if roles and roles <= scoped_roles:
        choices: list[tuple[str, str]] = []
        if Role.RECIPIENT in roles:
            choices.append((SourceLabel.RECIPIENT_REPORTED, "Recipient report"))
        if Role.FAMILY_CONTRIBUTOR in roles:
            choices.append((SourceLabel.FAMILY_REPORTED, "Authorized family report"))
        return tuple(choices)
    return tuple(SourceLabel.choices)


def _synthetic_speech_consent_queryset(
    request: Care4Request,
    *,
    subject_uuid: uuid.UUID,
) -> QuerySet[ConsentGrant]:
    effective = effective_consent_queryset(
        request.active_organization,
        subject_uuid=subject_uuid,
        purpose=(ConsentPurpose.NON_IDENTIFYING_SYNTHETIC_SPEECH_PRESENTATION),
    ).select_related("details_record")
    eligible_ids = []
    for grant in effective:
        try:
            validate_consent_contract(
                grant,
                expected_subject_kind=RECIPIENT,
                required_collections=(SYNTHETIC_SPEECH_CHARACTERISTICS,),
                require_effective_dates=True,
            )
            details = consent_details_payload(grant)
        except (ValidationError, VaultError):
            # A stale or internally inconsistent grant is unavailable rather than a page error.
            continue
        if SYNTHETIC_SPEECH_CHARACTERISTICS in details["collection_types"]:
            eligible_ids.append(grant.id)
    return ConsentGrant.objects.filter(id__in=eligible_ids)


def _communication_style_form_initial(
    payload: dict[str, object],
    *,
    revision: int,
) -> dict[str, object] | None:
    provenance = payload.get("characteristic_provenance")
    if not isinstance(provenance, dict) or not provenance:
        return None
    expected_characteristics = {
        characteristic
        for characteristic, _label in CommunicationStyleForm.PROVENANCE_CHARACTERISTICS
    }
    expected_characteristics.add("playback_rate")
    if set(provenance) != expected_characteristics:
        return None
    shared_values = {
        (
            value.get("source_label"),
            value.get("verification_state"),
            value.get("may_use_in_simulation"),
        )
        for value in provenance.values()
        if isinstance(value, dict)
    }
    latency = payload.get("initial_response_latency_ms")
    if not isinstance(latency, dict):
        return None

    def line_value(name: str) -> str:
        value = payload.get(name)
        return "\n".join(str(item) for item in value) if isinstance(value, list) else ""

    initial: dict[str, object] = {
        "expected_revision": revision,
        "preferred_language": payload.get("preferred_language"),
        "speech_pace_category": payload.get("speech_pace_category"),
        "initial_response_latency_minimum_ms": latency.get("minimum"),
        "initial_response_latency_maximum_ms": latency.get("maximum"),
        "between_clause_pause_ms": payload.get("between_clause_pause_ms"),
        "between_sentence_pause_ms": payload.get("between_sentence_pause_ms"),
        "repetition_frequency": payload.get("repetition_frequency"),
        "repetition_maximum": payload.get("repetition_maximum"),
        "permitted_repeated_phrases": line_value("permitted_repeated_phrases"),
        "permitted_repeated_questions": line_value("permitted_repeated_questions"),
        "preferred_vocabulary": line_value("preferred_vocabulary"),
        "forms_of_address": line_value("forms_of_address"),
        "common_sentence_length": payload.get("common_sentence_length"),
        "observed_unfinished_sentence_pattern": payload.get("observed_unfinished_sentence_pattern"),
        "unfinished_sentence_presentation_mode": payload.get(
            "unfinished_sentence_presentation_mode"
        ),
        "conversational_turn_length": payload.get("conversational_turn_length"),
        "acknowledgement_phrases": line_value("acknowledgement_phrases"),
        "one_instruction_at_a_time": payload.get("one_instruction_at_a_time"),
    }
    if len(shared_values) == 1:
        source_label, verification_state, may_use = shared_values.pop()
        initial.update(
            {
                "source_label": source_label,
                "verification_state": verification_state,
                "may_use_in_simulation": may_use,
            }
        )
    for characteristic, _label in CommunicationStyleForm.PROVENANCE_CHARACTERISTICS:
        value = provenance.get(characteristic)
        if not isinstance(value, dict):
            return None
        initial[
            CommunicationStyleForm._provenance_field_name(
                characteristic,
                "source_label",
            )
        ] = value.get("source_label")
        initial[
            CommunicationStyleForm._provenance_field_name(
                characteristic,
                "verification_state",
            )
        ] = value.get("verification_state")
        initial[
            CommunicationStyleForm._provenance_field_name(
                characteristic,
                "may_use_in_simulation",
            )
        ] = value.get("may_use_in_simulation")
    return initial


@require_GET
@require_action("profile.view")
def recipient_list(request: Care4Request) -> HttpResponse:
    recipients = scope_recipient_queryset(
        CareRecipient.objects.all(),
        request.active_membership,
        "profile.view",
    ).prefetch_related("profile_versions")
    return render(
        request,
        "care_profiles/recipient_list.html",
        {
            "recipients": recipients,
            "can_create_recipient": user_is_allowed(
                request.user,
                request.active_organization,
                "recipient.create",
            ),
            "can_manage_routines": user_is_allowed(
                request.user,
                request.active_organization,
                "profile.create",
            ),
        },
    )


@require_http_methods(["GET", "POST"])
@require_action("recipient.create")
def recipient_create(request: Care4Request) -> HttpResponse:
    form = RecipientForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        recipient = CareRecipient.objects.create(
            organization=request.active_organization,
            display_code=form.cleaned_data["display_code"],
        )
        ProfileVersion.objects.create(
            organization=request.active_organization,
            recipient=recipient,
            version_number=1,
            created_by=request.user,
        )
        messages.success(request, "Pseudonymous care-recipient shell created.")
        return redirect("care_profiles:recipient_detail", recipient_id=recipient.id)
    return render(request, "care_profiles/recipient_form.html", {"form": form})


@require_GET
@require_action("profile.view")
def recipient_detail(request: Care4Request, recipient_id: uuid.UUID) -> HttpResponse:
    from .sample_speech import active_style, may_authorize, may_review, sample_review_surface

    recipient = tenant_recipient_object_or_404(
        CareRecipient,
        organization=request.active_organization,
        membership=request.active_membership,
        object_id=recipient_id,
        action="profile.view",
        recipient_attribute=None,
    )
    styles = list(
        CommunicationStyleProfileVersion.objects.filter(
            organization=request.active_organization,
            style_profile__recipient=recipient,
        )
        .select_related("source_profile_version", "style_profile__recipient", "consent_grant")
        .order_by("-version_number")
    )
    sample_reviews = (
        [
            version
            for version in styles
            if active_style(version)
            and (may_authorize(version, request.user) or may_review(version, request.user))
        ]
        if sample_review_surface(request)
        else []
    )
    return render(
        request,
        "care_profiles/recipient_detail.html",
        {
            "recipient": recipient,
            "profiles": recipient.profile_versions.order_by("-version_number"),
            "interactions": recipient.routine_interactions.order_by("-created_at"),
            "communication_styles": styles,
            "sample_reviews": sample_reviews,
            "can_manage_synthetic_speech": user_is_allowed(
                request.user,
                request.active_organization,
                "synthetic_speech.manage",
            ),
            "can_contribute": membership_can_access_recipient(
                request.active_membership,
                recipient,
                "profile.create",
            ),
        },
    )


@require_http_methods(["GET", "POST"])
@require_action("profile.create")
def profile_intake(request: Care4Request, profile_id: uuid.UUID) -> HttpResponse:
    profile = tenant_recipient_object_or_404(
        ProfileVersion,
        organization=request.active_organization,
        membership=request.active_membership,
        object_id=profile_id,
        action="profile.create",
    )
    if profile.state != ProfileState.DRAFT:
        return redirect("care_profiles:profile_review", profile_id=profile.id)
    consent_grants = effective_consent_queryset(
        request.active_organization,
        subject_uuid=profile.recipient_id,
        purpose=ConsentPurpose.PROFILE_CONTRIBUTION,
        grant_id=profile.contribution_consent_grant_id,
    )
    bound_consent_grant = profile.contribution_consent_grant
    consent_ok = consent_grants.exists()
    form = ProfileItemForm(
        request.POST or None,
        consent_grants=consent_grants,
        bound_consent_grant=bound_consent_grant,
        source_choices=_profile_source_choices(request),
    )
    if request.method == "POST":
        if not consent_ok:
            form.add_error(None, "Active profile-contribution consent is required.")
        elif form.is_valid():
            try:
                add_profile_item(profile, actor=request.user, **form.cleaned_data)
            except ValidationError as exc:
                form.add_error(None, exc)
            else:
                messages.success(request, "Source-labelled item saved to the encrypted profile.")
                return redirect("care_profiles:profile_intake", profile_id=profile.id)
    items = [
        {"row": item, "payload": profile_item_payload(item)}
        for item in profile.items.select_related("content_record")
    ]
    intake_sections = [
        {
            "code": code,
            "title": title,
            "why": why,
            "items": [item for item in items if item["row"].dimension in dimensions],
        }
        for code, title, why, dimensions in INTAKE_SECTIONS
    ]
    return render(
        request,
        "care_profiles/profile_intake.html",
        {
            "profile": profile,
            "form": form,
            "items": items,
            "consent_ok": consent_ok,
            "bound_consent_grant": bound_consent_grant,
            "intake_sections": intake_sections,
        },
    )


@require_http_methods(["GET", "POST"])
@require_action("profile.view")
def profile_review(request: Care4Request, profile_id: uuid.UUID) -> HttpResponse:
    profile = tenant_recipient_object_or_404(
        ProfileVersion,
        organization=request.active_organization,
        membership=request.active_membership,
        object_id=profile_id,
        action="profile.view",
    )
    can_publish = membership_can_access_recipient(
        request.active_membership,
        profile.recipient,
        "profile.publish",
    )
    can_revise = profile.state == ProfileState.PUBLISHED and membership_can_access_recipient(
        request.active_membership,
        profile.recipient,
        "profile.create",
    )
    replacement_grants = effective_consent_queryset(
        request.active_organization,
        subject_uuid=profile.recipient_id,
        purpose=ConsentPurpose.PROFILE_CONTRIBUTION,
    ).exclude(id=profile.contribution_consent_grant_id)
    action = request.POST.get("action", "") if request.method == "POST" else ""
    revision_form = ProfileRevisionForm(
        request.POST if action == "revise" else None,
        consent_grants=replacement_grants,
    )
    if request.method == "POST":
        if action == "revise":
            if not can_revise:
                raise PermissionDenied
            if revision_form.is_valid():
                try:
                    draft = draft_from_published(
                        profile,
                        actor=request.user,
                        contribution_consent_grant=(
                            revision_form.cleaned_data["contribution_consent_grant"]
                        ),
                    )
                except (ValueError, ValidationError, VaultError) as exc:
                    revision_form.add_error(None, str(exc))
                else:
                    messages.success(
                        request,
                        "Revision draft created with a new effective contribution grant. "
                        "Published history and original provenance remain unchanged.",
                    )
                    return redirect("care_profiles:profile_intake", profile_id=draft.id)
        else:
            if not can_publish:
                raise PermissionDenied
            target = request.POST.get("target", "")
            try:
                transition_profile(profile, target, actor=request.user)
            except (ValueError, ValidationError, VaultError) as exc:
                messages.error(request, f"Profile state was not changed: {exc}")
            else:
                messages.success(request, f"Profile moved to {target}.")
            return redirect("care_profiles:profile_review", profile_id=profile.id)
    items = [
        {"row": item, "payload": profile_item_payload(item)}
        for item in profile.items.select_related("content_record")
    ]
    conflict_groups: dict[str, list[object]] = {}
    for item in profile.items.exclude(conflict_group=""):
        conflict_groups.setdefault(item.conflict_group, []).append(item)
    prior = (
        ProfileVersion.objects.filter(
            recipient=profile.recipient,
            version_number__lt=profile.version_number,
            state__in={ProfileState.PUBLISHED, ProfileState.SUPERSEDED},
        )
        .order_by("-version_number")
        .first()
    )
    current_signatures = {
        (
            entry["row"].dimension,
            entry["row"].source_label,
            entry["payload"]["content"],
            entry["row"].verification_status,
        )
        for entry in items
    }
    prior_signatures: set[tuple[object, ...]] = set()
    if prior is not None:
        prior_signatures = {
            (
                row.dimension,
                row.source_label,
                profile_item_payload(row)["content"],
                row.verification_status,
            )
            for row in prior.items.select_related("content_record")
        }
    return render(
        request,
        "care_profiles/profile_review.html",
        {
            "profile": profile,
            "items": items,
            "conflict_groups": conflict_groups,
            "can_publish": can_publish,
            "can_revise": can_revise,
            "revision_form": revision_form,
            "replacement_grants_exist": replacement_grants.exists(),
            "change_summary": {
                "added": len(current_signatures - prior_signatures),
                "removed": len(prior_signatures - current_signatures),
                "unchanged": len(current_signatures & prior_signatures),
                "prior_version": prior.version_number if prior is not None else None,
            },
            "can_manage_synthetic_speech": membership_can_access_recipient(
                request.active_membership,
                profile.recipient,
                "synthetic_speech.manage",
            ),
        },
    )


@require_http_methods(["POST"])
@require_action("profile.publish")
def profile_item_review(
    request: Care4Request,
    profile_id: uuid.UUID,
    item_id: uuid.UUID,
) -> HttpResponse:
    profile = tenant_recipient_object_or_404(
        ProfileVersion,
        organization=request.active_organization,
        membership=request.active_membership,
        object_id=profile_id,
        action="profile.publish",
    )
    item = tenant_object_or_404(
        ProfileItem,
        organization=request.active_organization,
        object_id=item_id,
        profile_version=profile,
    )
    form = ProfileItemReviewForm(request.POST)
    if form.is_valid():
        try:
            review_profile_item(item, reviewer=request.user, **form.cleaned_data)
        except (ValueError, ValidationError, VaultError) as exc:
            messages.error(request, f"Profile item review was not saved: {exc}")
        else:
            messages.success(request, "Independent source review saved and audited.")
    else:
        messages.error(request, "Profile item review was not saved: check every review field.")
    return redirect("care_profiles:profile_review", profile_id=profile.id)


@require_http_methods(["GET", "POST"])
@require_action("synthetic_speech.manage")
def communication_style_intake(
    request: Care4Request,
    profile_id: uuid.UUID,
) -> HttpResponse:
    profile = tenant_recipient_object_or_404(
        ProfileVersion,
        organization=request.active_organization,
        membership=request.active_membership,
        object_id=profile_id,
        action="synthetic_speech.manage",
    )
    existing = (
        CommunicationStyleProfileVersion.objects.filter(
            organization=request.active_organization,
            source_profile_version=profile,
        )
        .select_related("style_profile__recipient")
        .order_by("-version_number")
        .first()
    )
    if existing is not None:
        return redirect(
            "care_profiles:communication_style_review",
            style_version_id=existing.id,
        )
    grants = _synthetic_speech_consent_queryset(
        request,
        subject_uuid=profile.recipient_id,
    )
    form = CommunicationStyleForm(
        request.POST or None,
        consent_grants=grants,
    )
    organization_enabled = request.active_organization.synthetic_speech_enabled
    if request.method == "POST":
        if not organization_enabled:
            form.add_error(
                None,
                "The organization privacy administrator has not enabled local "
                "synthetic-speech presentation.",
            )
        elif profile.state != ProfileState.PUBLISHED:
            form.add_error(
                None,
                "Communication-style intake requires this exact care profile to be published.",
            )
        elif not grants.exists():
            form.add_error(
                None,
                "An effective purpose-specific synthetic-speech consent is required.",
            )
        elif form.is_valid():
            try:
                style_version = create_communication_style_version(
                    profile,
                    actor=request.user,
                    consent_grant=form.cleaned_data["consent_grant"],
                    document=form.to_document(reviewer_id=str(request.user.id)),
                )
            except (CommunicationStyleError, ValidationError) as exc:
                form.add_error(None, str(exc))
            else:
                messages.success(
                    request,
                    "Encrypted communication-style draft created for human review.",
                )
                return redirect(
                    "care_profiles:communication_style_review",
                    style_version_id=style_version.id,
                )
    return render(
        request,
        "care_profiles/communication_style_form.html",
        {
            "profile": profile,
            "form": form,
            "organization_enabled": organization_enabled,
            "effective_consent_exists": grants.exists(),
        },
    )


@require_http_methods(["GET", "POST"])
@require_action("synthetic_speech.manage")
def communication_style_edit(
    request: Care4Request,
    style_version_id: uuid.UUID,
) -> HttpResponse:
    version = tenant_object_or_404(
        CommunicationStyleProfileVersion,
        organization=request.active_organization,
        object_id=style_version_id,
    )
    recipient = version.style_profile.recipient
    if not membership_can_access_recipient(
        request.active_membership,
        recipient,
        "synthetic_speech.manage",
    ):
        raise Http404
    if version.state != CommunicationStyleState.DRAFT:
        messages.error(
            request,
            "Published and historical communication-style versions are immutable. "
            "Create a new care-profile revision instead.",
        )
        return redirect(
            "care_profiles:communication_style_review",
            style_version_id=version.id,
        )
    payload = communication_style_edit_projection(communication_style_payload(version))
    initial = _communication_style_form_initial(
        payload,
        revision=version.content_record.revision,
    )
    if initial is None:
        messages.error(
            request,
            "This draft's provenance contract is incomplete or unsupported and cannot "
            "be edited safely. Its attributed content remains unchanged.",
        )
        return redirect(
            "care_profiles:communication_style_review",
            style_version_id=version.id,
        )
    grants = _synthetic_speech_consent_queryset(
        request,
        subject_uuid=recipient.id,
    ).filter(id=version.consent_grant_id)
    form = CommunicationStyleForm(
        request.POST or None,
        initial=initial,
        consent_grants=grants,
        bound_consent_grant=version.consent_grant,
        existing_document=payload,
    )
    organization_enabled = request.active_organization.synthetic_speech_enabled
    if request.method == "POST":
        if not organization_enabled:
            form.add_error(
                None,
                "The organization privacy administrator has disabled local "
                "synthetic-speech presentation.",
            )
        elif not grants.exists():
            form.add_error(
                None,
                "The exact bound synthetic-speech consent is no longer effective "
                "or no longer authorizes communication characteristics.",
            )
        elif form.is_valid():
            expected_revision = form.cleaned_data.get("expected_revision")
            if not isinstance(expected_revision, int):
                form.add_error(
                    None,
                    "The encrypted draft revision is missing; reload before editing.",
                )
            else:
                try:
                    update_communication_style_draft(
                        version,
                        actor=request.user,
                        document=form.to_document(reviewer_id=str(request.user.id)),
                        expected_revision=expected_revision,
                    )
                except (CommunicationStyleError, ValidationError) as exc:
                    form.add_error(None, str(exc))
                else:
                    messages.success(
                        request,
                        "Encrypted communication-style draft updated. No published "
                        "or historical version was changed.",
                    )
                    return redirect(
                        "care_profiles:communication_style_review",
                        style_version_id=version.id,
                    )
    return render(
        request,
        "care_profiles/communication_style_edit.html",
        {
            "form": form,
            "version": version,
            "profile": version.source_profile_version,
            "organization_enabled": organization_enabled,
            "effective_consent_exists": grants.exists(),
        },
    )


@require_http_methods(["GET", "POST"])
@require_action("synthetic_speech.manage")
def communication_style_review(
    request: Care4Request,
    style_version_id: uuid.UUID,
) -> HttpResponse:
    version = tenant_object_or_404(
        CommunicationStyleProfileVersion,
        organization=request.active_organization,
        object_id=style_version_id,
    )
    recipient = version.style_profile.recipient
    if not membership_can_access_recipient(
        request.active_membership,
        recipient,
        "synthetic_speech.manage",
    ):
        raise Http404
    organization_enabled = request.active_organization.synthetic_speech_enabled
    if request.method == "POST":
        action = request.POST.get("action", "")
        if action == "publish":
            if not organization_enabled:
                messages.error(
                    request,
                    "Communication style was not published: the organization feature is disabled.",
                )
            else:
                try:
                    publish_communication_style_version(
                        version,
                        reviewer=request.user,
                    )
                except (CommunicationStyleError, ValidationError) as exc:
                    messages.error(
                        request,
                        f"Communication style was not published: {exc}",
                    )
                else:
                    messages.success(
                        request,
                        "Communication-style version published after human review.",
                    )
        elif action == "revise_profile":
            messages.error(
                request,
                "Choose a new effective contribution grant on the care-profile review "
                "screen before creating a revision.",
            )
        else:
            messages.error(request, "Unsupported communication-style action.")
        return redirect(
            "care_profiles:communication_style_review",
            style_version_id=version.id,
        )
    payload = communication_style_payload(version)
    return render(
        request,
        "care_profiles/communication_style_review.html",
        {
            "version": version,
            "profile": version.source_profile_version,
            "payload": payload,
            "organization_enabled": organization_enabled,
            "can_revise_profile": membership_can_access_recipient(
                request.active_membership,
                recipient,
                "profile.create",
            ),
            "is_draft": version.state == CommunicationStyleState.DRAFT,
        },
    )


@require_http_methods(["GET", "POST"])
@require_action("profile.create")
def routine_library(request: Care4Request) -> HttpResponse:
    recipients = scope_recipient_queryset(
        CareRecipient.objects.all(),
        request.active_membership,
        "profile.create",
    )
    recipient_ids = list(recipients.values_list("id", flat=True))
    recording_available = (
        settings.ROUTINE_RECORDING_ENABLED
        and request.active_organization.recording_enabled
        and user_is_allowed(
            request.user,
            request.active_organization,
            "recording.manage",
        )
    )
    eligible_recording_grant_ids: list[uuid.UUID] = []
    if recording_available:
        for recipient_id in recipient_ids:
            for grant in effective_consent_queryset(
                request.active_organization,
                subject_uuid=recipient_id,
                purpose=ConsentPurpose.ROUTINE_RECORDING,
            ).select_related("details_record"):
                try:
                    collection_types = consent_details_payload(grant)["collection_types"]
                except (ValidationError, VaultError):
                    continue
                if "AUDIO_MEDIA" in collection_types or "VIDEO_MEDIA" in collection_types:
                    eligible_recording_grant_ids.append(grant.id)
    recording_grants = ConsentGrant.objects.filter(id__in=eligible_recording_grant_ids)
    form = RoutineInteractionForm(
        request.POST or None,
        recipients=recipients,
        recording_grants=recording_grants,
        recording_available=recording_available,
    )
    if request.method == "POST" and form.is_valid():
        try:
            interaction = create_routine_interaction(
                form.cleaned_data["recipient"],
                actor=request.user,
                context=form.cleaned_data["context"],
                capture_mode=form.cleaned_data["capture_mode"],
                recording_consent_grant=form.cleaned_data.get("recording_consent_grant"),
            )
        except (ValueError, ValidationError, VaultError) as exc:
            form.add_error(None, str(exc))
        else:
            destination = (
                "care_profiles:capture"
                if interaction.capture_mode != RoutineCaptureMode.MANUAL_ONLY
                else "care_profiles:annotate"
            )
            return redirect(destination, interaction_id=interaction.id)
    interactions = list(
        scope_recipient_related_queryset(
            RoutineInteraction.objects.filter(
                organization=request.active_organization
            ).select_related("recipient", "organization", "consent_grant"),
            request.active_membership,
            "profile.create",
        )
    )
    interaction_rows = [
        {
            "row": interaction,
            "capture_allowed": (recording_available and capture_allowed(interaction)[0]),
        }
        for interaction in interactions
    ]
    return render(
        request,
        "care_profiles/routine_library.html",
        {
            "form": form,
            "interactions": interaction_rows,
            "recording_available": recording_available,
        },
    )


@require_http_methods(["GET", "POST"])
@require_action("profile.create")
def annotate(request: Care4Request, interaction_id: uuid.UUID) -> HttpResponse:
    interaction = tenant_recipient_object_or_404(
        RoutineInteraction,
        organization=request.active_organization,
        membership=request.active_membership,
        object_id=interaction_id,
        action="profile.create",
    )
    effective_grants = effective_consent_queryset(
        request.active_organization,
        subject_uuid=interaction.recipient_id,
        purpose=ConsentPurpose.ROUTINE_RETENTION,
        grant_id=interaction.retention_consent_grant_id,
    )
    form = RoutineAnnotationForm(
        request.POST or None,
        consent_grants=effective_grants,
        bound_consent_grant=interaction.retention_consent_grant,
    )
    if request.method == "POST" and form.is_valid():
        annotation = dict(form.cleaned_data)
        retention_consent_grant = annotation.pop("retention_consent_grant")
        try:
            annotate_interaction(
                interaction,
                actor=request.user,
                annotation=annotation,
                retention_consent_grant=retention_consent_grant,
            )
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            messages.success(request, "Manual interaction annotation encrypted and saved.")
            return redirect("care_profiles:routine_library")
    current_annotation = None
    annotation_unavailable = ""
    if interaction.annotation_record_id is not None:
        try:
            current_annotation = read_interaction_annotation(
                interaction,
                actor=request.user,
            )
        except ValidationError as exc:
            annotation_unavailable = str(exc)
    return render(
        request,
        "care_profiles/annotation_form.html",
        {
            "form": form,
            "interaction": interaction,
            "current_annotation": current_annotation,
            "annotation_unavailable": annotation_unavailable,
        },
    )


@require_http_methods(["GET", "POST"])
@require_action("recording.manage")
def capture(request: Care4Request, interaction_id: uuid.UUID) -> HttpResponse:
    interaction = tenant_recipient_object_or_404(
        RoutineInteraction,
        organization=request.active_organization,
        membership=request.active_membership,
        object_id=interaction_id,
        action="recording.manage",
    )
    allowed, reason = capture_allowed(interaction)
    request.media_permissions_allowed = allowed
    form = MediaCaptureUploadForm(request.POST or None, request.FILES or None)
    if request.method == "POST":
        if not allowed:
            raise PermissionDenied
        if form.is_valid():
            upload = form.cleaned_data["media"]
            try:
                store_routine_media(
                    interaction,
                    actor=request.user,
                    payload=upload.read(),
                    content_type=upload.content_type or "",
                    filename=upload.name,
                    declared_duration_seconds=form.cleaned_data["declared_duration_seconds"],
                    disclosure_visible=form.cleaned_data["disclosure_visible"],
                    subject_willing=form.cleaned_data["subject_willing"],
                    context_appropriate=form.cleaned_data["context_appropriate"],
                    third_parties_authorized=form.cleaned_data["third_parties_authorized"],
                    no_provocation=form.cleaned_data["no_provocation"],
                )
            except ValidationError as exc:
                form.add_error(None, exc)
            else:
                messages.success(request, "Encrypted routine media stored with bounded retention.")
                return redirect("care_profiles:routine_library")
    return render(
        request,
        "care_profiles/capture.html",
        {"interaction": interaction, "allowed": allowed, "reason": reason, "form": form},
    )


@require_GET
@require_action("recording.manage")
def media_download(request: Care4Request, interaction_id: uuid.UUID) -> HttpResponse:
    interaction = tenant_recipient_object_or_404(
        RoutineInteraction,
        organization=request.active_organization,
        membership=request.active_membership,
        object_id=interaction_id,
        action="recording.manage",
    )
    if interaction.media_record_id is None or not capture_allowed(interaction)[0]:
        raise Http404
    payload = routine_media_bytes(interaction)
    response = HttpResponse(payload, content_type=interaction.media_content_type)
    response.headers["Content-Disposition"] = 'attachment; filename="care4-routine-media.bin"'
    response.headers["Cache-Control"] = "no-store, private"
    response.headers["Pragma"] = "no-cache"
    return response


@require_http_methods(["GET", "POST"])
@require_action("profile.view")
def sample_voice_review(request: Care4Request, style_version_id: uuid.UUID) -> HttpResponse:
    from . import sample_speech

    version = tenant_object_or_404(
        CommunicationStyleProfileVersion,
        organization=request.active_organization,
        object_id=style_version_id,
    )
    if not sample_speech.sample_review_surface(request) or not sample_speech.active_style(version):
        raise Http404
    author = sample_speech.may_authorize(version, request.user)
    reviewer = sample_speech.may_review(version, request.user)
    if not (author or reviewer):
        raise Http404
    form = sample_speech.SampleStyleForm(request.POST or None)
    samples = sample_speech.retained_samples(version)
    eligible = [sample.id for sample in samples if capture_allowed(sample)[0]]
    form.fields["sample"].queryset = samples.filter(id__in=eligible)  # type: ignore[attr-defined]
    if request.method == "POST":
        action = request.POST.get("action")
        try:
            if action == "authorize" and author:
                sample_speech.authorize_sample(version, request.user, form)
                messages.success(
                    request, "Permission recorded. A separate reviewer must confirm the sample."
                )
            elif action == "listen" and reviewer:
                sample_speech.start_listening(version, request.user, request.POST.get("token", ""))
                return redirect("care_profiles:sample_voice_audio", style_version_id=version.id)
            elif action == "reject" and reviewer:
                sample_speech.withdraw_sample(
                    version, request.user, rejected_token=request.POST.get("token", "")
                )
                messages.success(request, "Review declined. The choices have been cleared.")
            elif action == "review" and reviewer and request.POST.get("heard") == "yes":
                sample_speech.confirm_review(version, request.user, request.POST.get("token", ""))
                messages.success(request, "Sample review accepted for local practice.")
            elif action == "withdraw":
                sample_speech.withdraw_sample(version, request.user)
                messages.success(request, "Sample permission and reviewed choices cleared.")
            else:
                raise ValidationError("The requested sample review is unavailable.")
        except (ValidationError, VaultError):
            messages.error(
                request, "The sample, permission, or required confirmation is unavailable."
            )
        return redirect("care_profiles:sample_voice_review", style_version_id=version.id)
    permission = sample_speech.pending_permission(version)
    sample = samples.filter(pk=permission["sample"]).first() if permission and reviewer else None
    return render(
        request,
        "care_profiles/sample_voice_review.html",
        {
            "version": version,
            "form": form,
            "can_authorize": author,
            "can_review": reviewer,
            "permission": permission,
            "selection_labels": form.selected_labels(permission["style"]) if permission else [],
            "sample": sample,
            "approved": bool(sample_speech.approved_sample_style(version)),
        },
    )


@require_GET
@require_action("recording.manage")
def sample_voice_audio(request: Care4Request, style_version_id: uuid.UUID) -> HttpResponse:
    from .sample_speech import open_sample, sample_review_surface

    if not sample_review_surface(request):
        raise Http404
    version = tenant_object_or_404(
        CommunicationStyleProfileVersion,
        object_id=style_version_id,
        organization=request.active_organization,
    )
    try:
        payload, content_type = open_sample(version, request.user)
    except (ValidationError, VaultError) as exc:
        raise Http404 from exc
    response = HttpResponse(payload, content_type=content_type)
    response.headers["Content-Disposition"] = "inline"
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response
