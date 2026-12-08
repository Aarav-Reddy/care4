"""Tenant context and security headers."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect
from django.urls import reverse


class ActiveOrganizationMiddleware:
    """Resolve active tenant only from authenticated, active memberships."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        request.active_organization = None  # type: ignore[attr-defined]
        request.active_membership = None  # type: ignore[attr-defined]
        request.active_memberships = ()  # type: ignore[attr-defined]
        if request.user.is_authenticated:
            from django.contrib.auth import logout
            from django.core.exceptions import PermissionDenied

            from apps.core.interview_login import (
                CANDIDATE_ID,
                PUBLIC_USERNAME,
                STAFF_ID,
                eligible_interview_user,
                interview_runtime,
            )
            from care4.types import is_loopback_request

            if request.user.pk == STAFF_ID:
                if (
                    not interview_runtime()
                    or not is_loopback_request(request)
                    or not eligible_interview_user(request.user)
                ):
                    logout(request)
                    raise PermissionDenied
                if request.path_info == reverse("dashboard") and request.method == "GET":
                    return redirect("interview_staff_walkthrough")
                if request.path_info not in {
                    reverse("interview_staff_walkthrough"),
                    reverse("logout"),
                }:
                    raise PermissionDenied
                return self.get_response(request)
            if (
                request.user.pk == CANDIDATE_ID
                and request.user.username == PUBLIC_USERNAME
                and not is_loopback_request(request)
            ):
                logout(request)
                return self.get_response(request)
            memberships = request.user.memberships.filter(
                status="ACTIVE", organization__is_active=True
            ).select_related("organization")
            requested = request.session.get("active_organization_uuid")
            membership = (
                memberships.filter(organization_id=requested).first() if requested else None
            )
            if membership is None:
                membership = memberships.order_by("created_at").first()
            if membership is not None:
                request.active_organization = membership.organization  # type: ignore[attr-defined]
                request.active_membership = membership  # type: ignore[attr-defined]
                request.active_memberships = memberships.filter(  # type: ignore[attr-defined]
                    organization=membership.organization
                )
                request.session["active_organization_uuid"] = str(membership.organization_id)
            elif requested:
                request.session.pop("active_organization_uuid", None)
        return self.get_response(request)


class SecurityHeadersMiddleware:
    """Apply a strict local-only browser security policy."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        response = self.get_response(request)
        policy = (
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; "
            "connect-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'self'; "
            "form-action 'self'"
        )
        match = request.resolver_match
        if (
            response.status_code == 200
            and match is not None
            and match.view_name in {"local_voice_asset", "local_asr_asset"}
            and match.kwargs.get("name") == "worker.js"
        ):
            policy = (
                "default-src 'none'; script-src 'self' 'wasm-unsafe-eval'; "
                "connect-src 'self'; worker-src 'none'; object-src 'none'; base-uri 'none'"
            )
        response.headers["Content-Security-Policy"] = policy
        # ``no-referrer`` can cause browser form POSTs to serialize their Origin
        # as the opaque value ``null``. The loopback demo uses ``same-origin`` so
        # Django receives the exact tuple origin while cross-origin referrers stay
        # suppressed. Production retains its independently configured policy.
        response.headers["Referrer-Policy"] = settings.SECURE_REFERRER_POLICY
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
        capture_allowed = settings.ROUTINE_RECORDING_ENABLED and bool(
            getattr(request, "media_permissions_allowed", False)
        )
        response.headers["Permissions-Policy"] = (
            "camera=(self), microphone=(self), geolocation=()"
            if capture_allowed
            else "camera=(), microphone=(), geolocation=()"
        )
        if (
            response.status_code == 200
            and match is not None
            and match.view_name == "simulations:session"
            and getattr(request, "candidate_dictation_allowed", False)
        ):
            response.headers["Permissions-Policy"] = "camera=(), microphone=(self), geolocation=()"
            response.headers["Cache-Control"] = "private, no-store"
        if response.status_code == 200 and match is not None and match.view_name == "private_voice":
            response.headers["Permissions-Policy"] = "camera=(), microphone=(self), geolocation=()"
            response.headers["Referrer-Policy"] = "same-origin"
        return response


def operational_mode(request: HttpRequest) -> dict[str, Any]:
    from apps.core.interview_login import STAFF_ID
    from apps.core.private_voice import available as private_voice_available
    from apps.organizations.policies import user_is_allowed

    organization = getattr(request, "active_organization", None)
    user = getattr(request, "user", None)
    is_authenticated = bool(user is not None and user.is_authenticated)

    def allowed(action: str) -> bool:
        return bool(
            organization is not None
            and is_authenticated
            and user is not None
            and user_is_allowed(user, organization, action)
        )

    organizations = []
    if is_authenticated and user is not None:
        seen: set[Any] = set()
        for membership in (
            user.memberships.filter(
                status="ACTIVE",
                organization__is_active=True,
            )
            .select_related("organization")
            .order_by("organization__display_name", "organization_id")
        ):
            if membership.organization_id in seen:
                continue
            seen.add(membership.organization_id)
            organizations.append(membership.organization)
    cancel_synthetic_speech = bool(
        request.session.pop("cancel_synthetic_speech", False)
        if is_authenticated and hasattr(request, "session")
        else False
    )
    return {
        "operational_mode": settings.CARE4_OPERATIONAL_MODE,
        "care4_customer_demo": bool(getattr(settings, "CARE4_CUSTOMER_DEMO", False)),
        "care4_build_id": settings.CARE4_BUILD_ID,
        "cancel_synthetic_speech": cancel_synthetic_speech,
        "active_organization": organization,
        "available_organizations": organizations,
        "private_voice_available": is_authenticated
        and user is not None
        and user.pk != STAFF_ID
        and private_voice_available(request),
        "navigation_access": {
            "profiles": allowed("profile.view"),
            "scenarios": allowed("scenario.view"),
            "scenario_sets": allowed("scenario.view"),
            "scenario_generate": allowed("scenario.generate"),
            "simulations": allowed("simulation.view"),
            "simulation_assign": allowed("simulation.assign"),
            "assessments": allowed("assessment.review"),
            "results": allowed("result.view"),
            "workforce": allowed("workforce.view"),
            "training": allowed("training.view"),
            "assignments": allowed("assignment.view"),
            "fairness": allowed("fairness.review"),
            "privacy": allowed("consent.view"),
            "privacy_export": allowed("privacy.export"),
            "privacy_delete": allowed("privacy.delete"),
            "privacy_requests": allowed("privacy.request"),
            "presenter": allowed("demo.present"),
        },
    }
