"""Centralized role-to-action authorization policy."""

from __future__ import annotations

from collections.abc import Callable
from functools import wraps
from typing import Any, TypeVar

from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404, HttpRequest, HttpResponse

from .models import Membership, MembershipStatus, Role

R = TypeVar("R", bound=HttpResponse)

ALL_ACTIVE = frozenset(Role.values)
ROLE_ACTIONS: dict[str, frozenset[str]] = {
    "dashboard.view": ALL_ACTIVE,
    "capabilities.view": ALL_ACTIVE,
    "demo.present": frozenset({Role.SYSTEM_ADMINISTRATOR, Role.ORGANIZATION_OWNER}),
    "profile.view": frozenset(
        {
            Role.SYSTEM_ADMINISTRATOR,
            Role.ORGANIZATION_OWNER,
            Role.PRIVACY_ADMINISTRATOR,
            Role.CARE_COORDINATOR,
            Role.SCENARIO_REVIEWER,
            Role.RECIPIENT,
            Role.FAMILY_CONTRIBUTOR,
            Role.AUDITOR,
        }
    ),
    "profile.create": frozenset(
        {
            Role.ORGANIZATION_OWNER,
            Role.CARE_COORDINATOR,
            Role.SCENARIO_REVIEWER,
            Role.RECIPIENT,
            Role.FAMILY_CONTRIBUTOR,
        }
    ),
    "recipient.create": frozenset(
        {
            Role.ORGANIZATION_OWNER,
            Role.CARE_COORDINATOR,
            Role.SCENARIO_REVIEWER,
        }
    ),
    "profile.publish": frozenset(
        {Role.ORGANIZATION_OWNER, Role.CARE_COORDINATOR, Role.SCENARIO_REVIEWER}
    ),
    "consent.view": frozenset(
        {
            Role.ORGANIZATION_OWNER,
            Role.PRIVACY_ADMINISTRATOR,
            Role.CARE_COORDINATOR,
            Role.AUDITOR,
        }
    ),
    "consent.review": frozenset({Role.ORGANIZATION_OWNER, Role.PRIVACY_ADMINISTRATOR}),
    "recording.manage": frozenset({Role.ORGANIZATION_OWNER, Role.PRIVACY_ADMINISTRATOR}),
    "synthetic_speech.manage": frozenset({Role.ORGANIZATION_OWNER, Role.PRIVACY_ADMINISTRATOR}),
    "scenario.view": frozenset(
        {
            Role.SYSTEM_ADMINISTRATOR,
            Role.ORGANIZATION_OWNER,
            Role.CARE_COORDINATOR,
            Role.SCENARIO_REVIEWER,
            Role.ASSIGNMENT_REVIEWER,
            Role.TRAINING_REVIEWER,
            Role.AUDITOR,
        }
    ),
    "scenario.generate": frozenset(
        {Role.ORGANIZATION_OWNER, Role.CARE_COORDINATOR, Role.SCENARIO_REVIEWER}
    ),
    "scenario.review": frozenset(
        {
            Role.ORGANIZATION_OWNER,
            Role.CARE_COORDINATOR,
            Role.SCENARIO_REVIEWER,
            Role.ASSIGNMENT_REVIEWER,
        }
    ),
    "simulation.view": frozenset(
        {
            Role.SYSTEM_ADMINISTRATOR,
            Role.ORGANIZATION_OWNER,
            Role.CARE_COORDINATOR,
            Role.SCENARIO_REVIEWER,
            Role.ASSIGNMENT_REVIEWER,
            Role.TRAINING_REVIEWER,
            Role.CARE_WORKER,
            Role.AUDITOR,
        }
    ),
    "simulation.participate": frozenset({Role.CARE_WORKER}),
    "simulation.assign": frozenset({Role.CARE_COORDINATOR, Role.ASSIGNMENT_REVIEWER}),
    "assessment.review": frozenset(
        {
            Role.ORGANIZATION_OWNER,
            Role.SCENARIO_REVIEWER,
            Role.ASSIGNMENT_REVIEWER,
            Role.TRAINING_REVIEWER,
        }
    ),
    "result.publish": frozenset({Role.ORGANIZATION_OWNER, Role.SCENARIO_REVIEWER}),
    "result.view": frozenset({Role.RECIPIENT, Role.FAMILY_CONTRIBUTOR}),
    "workforce.view": frozenset(
        {
            Role.ORGANIZATION_OWNER,
            Role.CARE_COORDINATOR,
            Role.ASSIGNMENT_REVIEWER,
            Role.TRAINING_REVIEWER,
            Role.AUDITOR,
        }
    ),
    "training.view": frozenset(
        {
            Role.ORGANIZATION_OWNER,
            Role.CARE_COORDINATOR,
            Role.SCENARIO_REVIEWER,
            Role.ASSIGNMENT_REVIEWER,
            Role.TRAINING_REVIEWER,
            Role.CARE_WORKER,
            Role.AUDITOR,
        }
    ),
    "training.progress": frozenset({Role.CARE_WORKER}),
    "assignment.view": frozenset(
        {
            Role.ORGANIZATION_OWNER,
            Role.CARE_COORDINATOR,
            Role.SCENARIO_REVIEWER,
            Role.ASSIGNMENT_REVIEWER,
            Role.TRAINING_REVIEWER,
            Role.AUDITOR,
        }
    ),
    "outcome.view": frozenset(
        {
            Role.ORGANIZATION_OWNER,
            Role.CARE_COORDINATOR,
            Role.SCENARIO_REVIEWER,
            Role.ASSIGNMENT_REVIEWER,
            Role.TRAINING_REVIEWER,
            Role.AUDITOR,
        }
    ),
    "workforce.review": frozenset(
        {
            Role.ORGANIZATION_OWNER,
            Role.CARE_COORDINATOR,
            Role.ASSIGNMENT_REVIEWER,
            Role.TRAINING_REVIEWER,
        }
    ),
    "training.review": frozenset(
        {
            Role.ORGANIZATION_OWNER,
            Role.SCENARIO_REVIEWER,
            Role.TRAINING_REVIEWER,
        }
    ),
    "assignment.review": frozenset(
        {
            Role.ORGANIZATION_OWNER,
            Role.CARE_COORDINATOR,
            Role.SCENARIO_REVIEWER,
            Role.ASSIGNMENT_REVIEWER,
        }
    ),
    "outcome.review": frozenset(
        {
            Role.ORGANIZATION_OWNER,
            Role.CARE_COORDINATOR,
            Role.SCENARIO_REVIEWER,
            Role.ASSIGNMENT_REVIEWER,
            Role.TRAINING_REVIEWER,
        }
    ),
    "privacy.export": frozenset({Role.ORGANIZATION_OWNER, Role.PRIVACY_ADMINISTRATOR}),
    "privacy.delete": frozenset({Role.ORGANIZATION_OWNER, Role.PRIVACY_ADMINISTRATOR}),
    "privacy.request": frozenset({Role.CARE_WORKER}),
    "audit.view": frozenset({Role.ORGANIZATION_OWNER, Role.PRIVACY_ADMINISTRATOR, Role.AUDITOR}),
    "fairness.review": frozenset({Role.ORGANIZATION_OWNER, Role.ASSIGNMENT_REVIEWER, Role.AUDITOR}),
    "fairness.import": frozenset({Role.ORGANIZATION_OWNER, Role.ASSIGNMENT_REVIEWER}),
}


def is_allowed(membership: Membership | None, action: str) -> bool:
    if (
        membership is None
        or membership.status != MembershipStatus.ACTIVE
        or not membership.organization.is_active
        or not membership.user.is_active
        or membership.user.deleted_at is not None
    ):
        return False
    if membership.user.is_superuser:
        return True
    return membership.role in ROLE_ACTIONS.get(action, frozenset())


def user_is_allowed(user: Any, organization: Any, action: str) -> bool:
    """Evaluate a user's active tenant memberships against the central policy."""
    if (
        user is None
        or not getattr(user, "is_authenticated", False)
        or not user.is_active
        or user.deleted_at is not None
        or not organization.is_active
    ):
        return False
    memberships = user.memberships.filter(
        organization=organization,
        status=MembershipStatus.ACTIVE,
    ).select_related("organization", "user")
    return any(is_allowed(membership, action) for membership in memberships)


def require_action(action: str) -> Callable[[Callable[..., R]], Callable[..., R]]:
    def decorator(view: Callable[..., R]) -> Callable[..., R]:
        @wraps(view)
        def wrapped(request: HttpRequest, *args: Any, **kwargs: Any) -> R:
            if not request.user.is_authenticated:
                raise PermissionDenied
            organization = getattr(request, "active_organization", None)
            if organization is None or not user_is_allowed(request.user, organization, action):
                raise PermissionDenied
            return view(request, *args, **kwargs)

        return wrapped

    return decorator


def tenant_object_or_404(model: Any, *, organization: Any, object_id: Any, **filters: Any) -> Any:
    """Return tenant-scoped object with indistinguishable not-found behavior."""
    try:
        return model.objects.get(id=object_id, organization=organization, **filters)
    except (model.DoesNotExist, ValidationError, ValueError, TypeError) as exc:
        raise Http404 from exc


def enforce_object_organization(obj: Any, organization: Any) -> None:
    if getattr(obj, "organization_id", None) != organization.id:
        raise Http404
