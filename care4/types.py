"""Application-specific request types populated by authentication and tenant middleware."""

from __future__ import annotations

from collections.abc import Iterable

from django.conf import settings
from django.http import HttpRequest
from django.http.request import split_domain_port

from apps.organizations.models import Membership, Organization, User


class Care4Request(HttpRequest):
    """Authenticated request with a server-derived active organization context."""

    user: User
    active_organization: Organization
    active_membership: Membership
    active_memberships: Iterable[Membership]
    media_permissions_allowed: bool
    candidate_dictation_allowed: bool


def is_loopback_request(request: HttpRequest) -> bool:
    host, _port = split_domain_port(request.get_host())
    return request.META.get("REMOTE_ADDR") in {"127.0.0.1", "::1"} and host in {
        "127.0.0.1",
        "localhost",
        "[::1]",
    }


def is_loopback_demo(request: HttpRequest) -> bool:
    return settings.CARE4_OPERATIONAL_MODE == "DEMO" and is_loopback_request(request)
