"""Authenticated, loopback-only views for the isolated synthetic customer demo."""

from __future__ import annotations

from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.care_profiles.models import ProfileVersion, RoutineInteraction
from apps.care_profiles.services import enforce_media_retention
from apps.care_profiles.views import capture, profile_intake
from apps.governance.crypto import VaultError
from apps.organizations.policies import user_is_allowed
from care4.types import Care4Request

from .customer_demo import (
    CUSTOMER_DEMO_ORGANIZATION_ID,
    CUSTOMER_DEMO_PROFILE_ID,
    CUSTOMER_DEMO_RECIPIENT_ID,
    CUSTOMER_DEMO_USER_ID,
    customer_demo_readiness,
    delete_customer_demo_media,
)
from .views import _is_loopback_request


class DemoPlanForm(forms.Form):
    confirm_no_charge = forms.BooleanField(
        label="I understand this is a local preview and no payment will be processed"
    )


def _require_customer(request: Care4Request) -> None:
    if (
        settings.CARE4_OPERATIONAL_MODE != "DEMO"
        or not getattr(settings, "CARE4_CUSTOMER_DEMO", False)
        or not _is_loopback_request(request)
    ):
        raise Http404
    organization = getattr(request, "active_organization", None)
    if (
        organization is None
        or organization.id != CUSTOMER_DEMO_ORGANIZATION_ID
        or request.user.id != CUSTOMER_DEMO_USER_ID
    ):
        raise Http404
    if not user_is_allowed(request.user, organization, "demo.present"):
        raise PermissionDenied


def _enforce_customer_retention() -> None:
    result = enforce_media_retention()
    if result["failures"]:
        raise Http404


def _profile() -> ProfileVersion:
    try:
        return ProfileVersion.objects.select_related(
            "organization", "recipient", "contribution_consent_grant"
        ).get(
            id=CUSTOMER_DEMO_PROFILE_ID,
            organization_id=CUSTOMER_DEMO_ORGANIZATION_ID,
            recipient_id=CUSTOMER_DEMO_RECIPIENT_ID,
        )
    except ProfileVersion.DoesNotExist as exc:
        raise Http404 from exc


def _interaction() -> RoutineInteraction:
    try:
        interactions = (
            RoutineInteraction.objects.select_related(
                "organization", "recipient", "consent_grant", "media_record"
            )
            .filter(
                organization_id=CUSTOMER_DEMO_ORGANIZATION_ID,
                recipient_id=CUSTOMER_DEMO_RECIPIENT_ID,
                created_by_id=CUSTOMER_DEMO_USER_ID,
                capture_mode="AUDIO_RECORDING",
            )
            .order_by("created_at", "id")
        )
        interaction = interactions.first()
        if interaction is None:
            raise RoutineInteraction.DoesNotExist
        return interaction
    except RoutineInteraction.DoesNotExist as exc:
        raise Http404 from exc


@login_required
@require_GET
def hub(request: Care4Request) -> HttpResponse:
    _require_customer(request)
    _enforce_customer_retention()
    try:
        readiness = customer_demo_readiness()
    except (ValidationError, OSError) as exc:
        raise Http404 from exc
    profile = _profile()
    interaction = _interaction()
    return render(
        request,
        "core/customer_demo_hub.html",
        {
            "profile": profile,
            "interaction": interaction,
            "readiness": readiness,
            "plan_selected": bool(request.session.get("customer_demo_plan_selected")),
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def intake(request: Care4Request) -> HttpResponse:
    _require_customer(request)
    response = profile_intake(request, profile_id=_profile().id)
    if request.method == "POST" and 300 <= response.status_code < 400:
        return redirect("customer_demo_intake")
    return response


@login_required
@require_http_methods(["GET", "POST"])
def audio(request: Care4Request) -> HttpResponse:
    _require_customer(request)
    _enforce_customer_retention()
    interaction = _interaction()
    if interaction.media_record_id is not None:
        if request.method == "POST":
            messages.info(
                request,
                "The encrypted sample is already stored; the repeated upload was ignored.",
            )
        return render(
            request,
            "core/customer_demo_audio.html",
            {"interaction": interaction},
        )
    response = capture(request, interaction_id=interaction.id)
    if request.method == "POST" and 300 <= response.status_code < 400:
        return redirect("customer_demo_audio")
    return response


@login_required
@require_POST
def audio_delete(request: Care4Request) -> HttpResponse:
    _require_customer(request)
    interaction = _interaction()
    try:
        deleted = delete_customer_demo_media(interaction, actor=request.user)
    except (ValidationError, VaultError, OSError):
        messages.error(
            request,
            "Care4 could not verify complete deletion. The sample remains unavailable; "
            "review the local retention status before retrying.",
        )
    else:
        if deleted:
            messages.success(request, "The encrypted synthetic audio sample was deleted now.")
        else:
            messages.info(request, "No retained synthetic audio sample remained to delete.")
    return redirect("customer_demo_audio")


@login_required
@require_http_methods(["GET", "POST"])
def payment(request: Care4Request) -> HttpResponse:
    _require_customer(request)
    form = DemoPlanForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        request.session["customer_demo_plan_selected"] = "sample-pilot-no-charge"
        messages.success(
            request,
            "Demo plan selected. No charge, payment transaction, subscription, or invoice "
            "was created.",
        )
        return redirect("customer_demo_payment")
    return render(
        request,
        "core/customer_demo_payment.html",
        {
            "form": form,
            "plan_selected": bool(request.session.get("customer_demo_plan_selected")),
        },
    )
