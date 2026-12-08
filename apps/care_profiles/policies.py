"""Centralized recipient scope for care-profile and interaction access."""

from __future__ import annotations

from typing import Any

from django.core.exceptions import ValidationError
from django.db.models import Q, QuerySet
from django.http import Http404

from apps.organizations.models import Membership, MembershipStatus, Role
from apps.organizations.policies import is_allowed, tenant_object_or_404

from .models import CareRecipient, FamilyRecipientAccess, RecipientSelfAccess


def _single_membership_can_access_recipient(
    membership: Membership | None,
    recipient: CareRecipient,
    action: str,
) -> bool:
    if (
        not is_allowed(membership, action)
        or membership is None
        or recipient.organization_id != membership.organization_id
    ):
        return False
    if membership.user.is_superuser:
        return True
    if membership.role == Role.FAMILY_CONTRIBUTOR:
        return FamilyRecipientAccess.objects.filter(
            organization_id=membership.organization_id,
            membership=membership,
            recipient=recipient,
            is_active=True,
        ).exists()
    if membership.role == Role.RECIPIENT:
        return RecipientSelfAccess.objects.filter(
            organization_id=membership.organization_id,
            membership=membership,
            recipient=recipient,
            is_active=True,
        ).exists()
    return True


def membership_can_access_recipient(
    membership: Membership | None,
    recipient: CareRecipient,
    action: str,
) -> bool:
    """Aggregate active tenant roles, then apply exact scope to scoped roles."""

    if membership is None or recipient.organization_id != membership.organization_id:
        return False
    memberships = membership.user.memberships.filter(
        organization_id=membership.organization_id,
        status=MembershipStatus.ACTIVE,
    ).select_related("organization", "user")
    return any(
        _single_membership_can_access_recipient(item, recipient, action) for item in memberships
    )


def user_can_access_recipient(user: Any, recipient: CareRecipient, action: str) -> bool:
    """Evaluate direct service calls using the same recipient-scope policy."""

    if (
        user is None
        or not getattr(user, "is_authenticated", False)
        or not user.is_active
        or user.deleted_at is not None
        or not recipient.organization.is_active
    ):
        return False
    memberships = user.memberships.filter(
        organization=recipient.organization,
        status=MembershipStatus.ACTIVE,
    ).select_related("organization", "user")
    return any(
        _single_membership_can_access_recipient(membership, recipient, action)
        for membership in memberships
    )


def require_user_recipient_access(user: Any, recipient: CareRecipient, action: str) -> None:
    if not user_can_access_recipient(user, recipient, action):
        raise ValidationError("Actor is not authorized for this care recipient")


def scope_recipient_queryset(
    queryset: QuerySet[CareRecipient],
    membership: Membership | None,
    action: str,
) -> QuerySet[CareRecipient]:
    """Return only recipients visible to the active membership and action."""

    if membership is None:
        return queryset.none()
    scoped = queryset.filter(organization_id=membership.organization_id)
    active_memberships = list(
        membership.user.memberships.filter(
            organization_id=membership.organization_id,
            status=MembershipStatus.ACTIVE,
        ).select_related("organization", "user")
    )
    allowed_memberships = [item for item in active_memberships if is_allowed(item, action)]
    if not allowed_memberships:
        return queryset.none()
    scoped_roles = {Role.FAMILY_CONTRIBUTOR, Role.RECIPIENT}
    if membership.user.is_superuser or any(
        item.role not in scoped_roles for item in allowed_memberships
    ):
        return scoped
    membership_ids = [item.id for item in allowed_memberships]
    family_ids = FamilyRecipientAccess.objects.filter(
        organization_id=membership.organization_id,
        membership_id__in=membership_ids,
        is_active=True,
    ).values("recipient_id")
    self_ids = RecipientSelfAccess.objects.filter(
        organization_id=membership.organization_id,
        membership_id__in=membership_ids,
        is_active=True,
    ).values("recipient_id")
    return scoped.filter(Q(id__in=family_ids) | Q(id__in=self_ids)).distinct()


def scope_recipient_related_queryset(
    queryset: QuerySet[Any],
    membership: Membership | None,
    action: str,
    *,
    recipient_field: str = "recipient",
) -> QuerySet[Any]:
    recipients = scope_recipient_queryset(CareRecipient.objects.all(), membership, action)
    return queryset.filter(**{f"{recipient_field}_id__in": recipients.values("id")})


def tenant_recipient_object_or_404(
    model: Any,
    *,
    organization: Any,
    membership: Membership | None,
    object_id: Any,
    action: str,
    recipient_attribute: str | None = "recipient",
    **filters: Any,
) -> Any:
    """Combine tenant lookup and recipient scope with generic not-found behavior."""

    obj = tenant_object_or_404(
        model,
        organization=organization,
        object_id=object_id,
        **filters,
    )
    recipient = obj if recipient_attribute is None else getattr(obj, recipient_attribute)
    if not membership_can_access_recipient(membership, recipient, action):
        raise Http404
    return obj
