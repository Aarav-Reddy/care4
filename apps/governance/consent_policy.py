"""Central fail-closed evaluation for purpose-specific consent grants."""

from __future__ import annotations

import uuid
from typing import Any

from django.core.exceptions import ValidationError
from django.db.models import Q, QuerySet
from django.utils import timezone

from apps.organizations.models import Organization

from .consent_matrix import CONSENT_CONTRACT_VERSION, validate_consent_contract
from .crypto import VaultIntegrityError
from .models import AuthorityStatus, ConsentGrant, ConsentState


class ConsentUnavailableError(ValueError):
    """Raised when no exact, currently effective reviewed grant authorizes a use."""


def effective_consent_queryset(
    organization: Organization,
    *,
    subject_uuid: uuid.UUID,
    purpose: str,
    grant_id: uuid.UUID | None = None,
    scope_code: str | None = None,
    notice_version: str | None = None,
    at: Any | None = None,
    lock: bool = False,
    subject_kind: str | None = None,
) -> QuerySet[ConsentGrant]:
    """Return only grants effective for the exact tenant, subject, and purpose."""
    now = at or timezone.now()
    query = ConsentGrant.objects.filter(
        organization=organization,
        subject_uuid=subject_uuid,
        purpose=purpose,
        status=ConsentState.ACTIVE,
        authority_status=AuthorityStatus.ACCEPTED,
        contract_version=CONSENT_CONTRACT_VERSION,
        effective_at__isnull=False,
        effective_at__lte=now,
    ).filter(Q(expires_at__isnull=True) | Q(expires_at__gt=now))
    if grant_id is not None:
        query = query.filter(id=grant_id)
    if scope_code is not None:
        query = query.filter(scope_code=scope_code)
    if notice_version is not None:
        query = query.filter(notice_version=notice_version)
    if subject_kind is not None:
        query = query.filter(subject_kind=subject_kind)
    if lock:
        query = query.select_for_update()
    return query.order_by("-effective_at", "id")


def require_effective_consent(
    organization: Organization,
    *,
    subject_uuid: uuid.UUID,
    purpose: str,
    grant_id: uuid.UUID | None = None,
    scope_code: str | None = None,
    notice_version: str | None = None,
    at: Any | None = None,
    lock: bool = False,
    subject_kind: str | None = None,
    required_collections: tuple[str, ...] = (),
) -> ConsentGrant:
    """Return one qualifying grant or fail without substituting another exact grant."""
    query = effective_consent_queryset(
        organization,
        subject_uuid=subject_uuid,
        purpose=purpose,
        grant_id=grant_id,
        scope_code=scope_code,
        notice_version=notice_version,
        at=at,
        lock=lock,
        subject_kind=subject_kind,
    )
    for grant in query:
        try:
            validate_consent_contract(
                grant,
                at=at,
                expected_subject_kind=subject_kind,
                required_collections=required_collections,
                require_effective_dates=True,
            )
            from .services import consent_details_payload

            consent_details_payload(grant)
        except (ValidationError, VaultIntegrityError):
            if grant_id is not None:
                break
            continue
        return grant
    raise ConsentUnavailableError(
        "A currently effective, authority-accepted purpose-specific consent grant is required"
    )
