from __future__ import annotations

import ipaddress
import uuid
from pathlib import Path

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_GET, require_http_methods

from apps.care_profiles.models import CareRecipient, ProfileVersion
from apps.care_profiles.policies import scope_recipient_queryset
from apps.governance.audit import append_event
from apps.governance.models import AuditEvent
from apps.organizations.policies import require_action, user_is_allowed
from care4.diagnostics import doctor_report
from care4.json_tools import strict_json_loads
from care4.safe_files import read_bounded_regular_file
from care4.types import Care4Request

from .forms import (
    SAFETY_NOTICE_DIGEST,
    SAFETY_NOTICE_ITEMS,
    SAFETY_NOTICE_VERSION,
    SafetyNoticeAcknowledgementForm,
)
from .presenter import presenter_journey_context

SAFETY_NOTICE_NAMESPACE = uuid.UUID("20e2e8b2-dbae-4a54-a9ed-e0a34a660668")


@login_required
@require_action("dashboard.view")
def dashboard(request: Care4Request) -> HttpResponse:
    organization = request.active_organization
    membership = request.active_membership
    profile_access = user_is_allowed(request.user, organization, "profile.view")
    scenario_access = user_is_allowed(request.user, organization, "scenario.view")
    scenario_review_access = user_is_allowed(request.user, organization, "scenario.review")
    simulation_access = user_is_allowed(request.user, organization, "simulation.view")
    assessment_access = user_is_allowed(request.user, organization, "assessment.review")
    workforce_access = user_is_allowed(request.user, organization, "workforce.view")
    session_query = organization.simulation_sessions.all()
    if (
        user_is_allowed(request.user, organization, "simulation.participate")
        and not assessment_access
    ):
        session_query = session_query.filter(candidate=request.user)
    visible_recipients = scope_recipient_queryset(
        CareRecipient.objects.all(),
        membership,
        "profile.view",
    )
    context = {
        "organization": organization,
        "profile_access": profile_access,
        "scenario_access": scenario_access,
        "scenario_review_access": scenario_review_access,
        "simulation_access": simulation_access,
        "assessment_access": assessment_access,
        "workforce_access": workforce_access,
        "counts": {
            "recipients": visible_recipients.count() if profile_access else 0,
            "profiles": (
                ProfileVersion.objects.filter(
                    organization=organization,
                    recipient_id__in=visible_recipients.values("id"),
                ).count()
                if profile_access
                else 0
            ),
            "scenario_sets": organization.scenario_sets.count() if scenario_access else 0,
            "sessions": session_query.count() if simulation_access else 0,
            "assessments": organization.assessments.count() if assessment_access else 0,
            "training_plans": organization.training_plans.count() if workforce_access else 0,
        },
    }
    return render(request, "core/dashboard.html", context)


@login_required
@require_http_methods(["GET", "POST"])
@require_action("dashboard.view")
def safety_notice(request: Care4Request) -> HttpResponse:
    notice_uuid = uuid.uuid5(SAFETY_NOTICE_NAMESPACE, SAFETY_NOTICE_DIGEST)
    acknowledged = AuditEvent.objects.filter(
        organization=request.active_organization,
        actor_uuid=request.user.id,
        action_code="safety_notice.acknowledged",
        object_type="safety_notice",
        object_uuid=notice_uuid,
        policy_version=SAFETY_NOTICE_VERSION,
        result_code="SUCCESS",
    ).exists()
    form = SafetyNoticeAcknowledgementForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if not acknowledged:
            append_event(
                organization=request.active_organization,
                actor_uuid=request.user.id,
                action_code="safety_notice.acknowledged",
                object_type="safety_notice",
                object_uuid=notice_uuid,
                policy_version=SAFETY_NOTICE_VERSION,
                result_code="SUCCESS",
            )
        messages.success(request, "Current local-demo safety boundaries acknowledged.")
        return redirect("safety_notice")
    return render(
        request,
        "core/safety_notice.html",
        {
            "acknowledged": acknowledged,
            "form": form,
            "notice_items": SAFETY_NOTICE_ITEMS,
            "notice_version": SAFETY_NOTICE_VERSION,
        },
    )


@login_required
@require_action("capabilities.view")
def capabilities(request: Care4Request) -> HttpResponse:
    manifest = strict_json_loads(
        read_bounded_regular_file(
            trusted_root=Path(settings.BASE_DIR),
            relative_path="policies/capabilities.v1.json",
            maximum_bytes=256 * 1024,
            purpose="Capability manifest",
            allow_empty=False,
        )
    )
    return render(request, "core/capabilities.html", {"manifest": manifest})


@login_required
@require_action("dashboard.view")
def system_doctor(request: Care4Request) -> HttpResponse:
    return render(request, "core/doctor.html", {"report": doctor_report()})


@login_required
def help_and_limitations(request: Care4Request) -> HttpResponse:
    return render(request, "core/help.html")


def legal_notices(request: Care4Request) -> HttpResponse:
    return render(request, "core/legal.html")


def _is_loopback_request(request: Care4Request) -> bool:
    try:
        return ipaddress.ip_address(request.META.get("REMOTE_ADDR", "")).is_loopback
    except ValueError:
        return False


@require_GET
def health(request: Care4Request) -> HttpResponse:
    if not _is_loopback_request(request):
        raise Http404
    response = JsonResponse({"status": "ok", "mode": settings.CARE4_OPERATIONAL_MODE})
    response.headers["Cache-Control"] = "no-store"
    return response


@login_required
@require_GET
@require_action("demo.present")
def presenter_hub(request: Care4Request) -> HttpResponse:
    if settings.CARE4_OPERATIONAL_MODE != "DEMO" or not _is_loopback_request(request):
        raise Http404
    context = presenter_journey_context()
    if context["organization"] != request.active_organization:
        raise Http404
    context["presenter_access"] = {
        "profile": user_is_allowed(request.user, request.active_organization, "profile.view"),
        "scenario": user_is_allowed(request.user, request.active_organization, "scenario.view"),
        "assessment": user_is_allowed(
            request.user,
            request.active_organization,
            "assessment.review",
        ),
        "training": user_is_allowed(
            request.user,
            request.active_organization,
            "training.view",
        ),
        "assignment": user_is_allowed(
            request.user,
            request.active_organization,
            "assignment.view",
        ),
        "outcome": user_is_allowed(request.user, request.active_organization, "outcome.view"),
        "result": user_is_allowed(request.user, request.active_organization, "result.publish"),
        "privacy": user_is_allowed(request.user, request.active_organization, "consent.view"),
        "audit": user_is_allowed(request.user, request.active_organization, "audit.view"),
    }
    return render(request, "core/presenter_hub.html", context)


@login_required
@require_GET
def vision_vs_demo(request: Care4Request) -> HttpResponse:
    return render(request, "core/vision_versus_demo.html")
