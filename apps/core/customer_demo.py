"""Isolated synthetic customer-demo fixtures and readiness checks."""

from __future__ import annotations

import os
import secrets
import stat
import uuid
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.care_profiles.models import (
    CareRecipient,
    InteractionState,
    ProfileDimension,
    ProfileState,
    ProfileVersion,
    RoutineCaptureMode,
    RoutineContext,
    RoutineInteraction,
    SourceLabel,
    VerificationStatus,
)
from apps.care_profiles.services import (
    add_profile_item,
    capture_allowed,
    create_routine_interaction,
    profile_item_payload,
)
from apps.governance.audit import append_event
from apps.governance.consent_matrix import (
    AUDIO_MEDIA,
    CONSENT_CONTRACT_VERSION,
    RECIPIENT,
    STRUCTURED_ANNOTATION,
    STRUCTURED_PROFILE,
    validate_consent_contract,
)
from apps.governance.crypto import (
    VaultError,
    create_initial_keys,
    prepare_vault_record_deletion,
    put_encrypted_json,
)
from apps.governance.file_deletion import (
    finalize_physical_file_deletion,
    mark_journal_accounted,
    stage_vault_record_deletion,
)
from apps.governance.models import (
    AuthorityStatus,
    ClaimedAuthorityBasis,
    ConsentGrant,
    ConsentPurpose,
    ConsentScopeCode,
    ConsentState,
    ConsentSubjectKind,
    DeletionDataClass,
)
from apps.governance.services import (
    consent_details_payload,
    submit_consent_for_review,
    transition_consent,
)
from apps.organizations.models import (
    Membership,
    MembershipStatus,
    Organization,
    Role,
    User,
)
from care4.safe_files import SafeFileError, read_bounded_regular_file

CUSTOMER_DEMO_NAMESPACE = uuid.UUID("ca6e4297-e33b-4f0a-8b9c-23c1155ea782")
CUSTOMER_DEMO_USERNAME = "demo-customer-owner"
CUSTOMER_DEMO_CREDENTIALS_FILENAME = "customer-demo-credentials.txt"
CUSTOMER_DEMO_ORGANIZATION_ID = uuid.uuid5(CUSTOMER_DEMO_NAMESPACE, "organization")
CUSTOMER_DEMO_USER_ID = uuid.uuid5(CUSTOMER_DEMO_NAMESPACE, "owner")
CUSTOMER_DEMO_RECIPIENT_ID = uuid.uuid5(CUSTOMER_DEMO_NAMESPACE, "recipient-d101")
CUSTOMER_DEMO_PROFILE_ID = uuid.uuid5(CUSTOMER_DEMO_NAMESPACE, "profile-d101-v1")


@dataclass(frozen=True)
class CustomerDemoFixtures:
    organization: Organization
    owner: User
    recipient: CareRecipient
    profile: ProfileVersion
    recording_consent: ConsentGrant
    retention_consent: ConsentGrant
    interaction: RoutineInteraction


CUSTOMER_PROFILE_EXAMPLES: tuple[dict[str, Any], ...] = (
    {
        "dimension": ProfileDimension.ROUTINES,
        "content": (
            "Fictional D-101 usually starts the morning with tea before choosing an activity."
        ),
        "context": "Sample daily routine for the synthetic survey.",
    },
    {
        "dimension": ProfileDimension.COMMUNICATION,
        "content": "Use one clear question at a time and allow a quiet pause before repeating it.",
        "context": "Sample communication preference; not a diagnosis or inferred trait.",
    },
    {
        "dimension": ProfileDimension.FAMILY_BOUNDARY,
        "content": (
            "If D-101 says no to an optional activity, pause and offer another choice later."
        ),
        "context": "Sample refusal and boundary statement.",
    },
    {
        "dimension": ProfileDimension.STRESSORS,
        "content": "Unexpected changes to the morning plan are reported as difficult.",
        "context": "Sample reported stressor; no emotion inference is performed.",
    },
    {
        "dimension": ProfileDimension.REASSURING,
        "content": "A short explanation and two concrete choices are reported as helpful.",
        "context": "Sample helpful approach requiring independent review.",
    },
    {
        "dimension": ProfileDimension.UNHELPFUL,
        "content": "Repeating the same correction quickly is reported as unhelpful.",
        "context": "Sample ineffective approach requiring independent review.",
    },
    {
        "dimension": ProfileDimension.ACCESSIBILITY,
        "content": "Keep authoritative instructions visible in text and do not require audio.",
        "context": "Sample accessibility consideration.",
    },
    {
        "dimension": ProfileDimension.OPEN_QUESTION,
        "content": "Reports differ about whether afternoon tea should come before or after a walk.",
        "context": "Synthetic unresolved conflict; excluded from scenario generation.",
        "conflict_group": "DEMO_AFTERNOON_SEQUENCE",
        "verification_status": VerificationStatus.CONFLICTED,
        "may_use_for_scenarios": False,
    },
)


def customer_credentials_path() -> Path:
    return Path(settings.DATA_ROOT) / CUSTOMER_DEMO_CREDENTIALS_FILENAME


def _consent_id(purpose: str) -> uuid.UUID:
    return uuid.uuid5(CUSTOMER_DEMO_NAMESPACE, f"consent:{purpose}")


def _ensure_active_consent(
    *,
    organization: Organization,
    recipient: CareRecipient,
    actor: User,
    purpose: str,
    collections: list[str],
    retention_days: int,
) -> ConsentGrant:
    identifier = _consent_id(purpose)
    grant = ConsentGrant.objects.filter(id=identifier).select_related("details_record").first()
    if grant is not None:
        try:
            validate_consent_contract(
                grant,
                expected_subject_kind=RECIPIENT,
                required_collections=collections,
                require_effective_dates=True,
            )
            details_payload = consent_details_payload(grant)
        except (ValidationError, VaultError) as exc:
            raise ValidationError(
                f"The existing synthetic {purpose.lower()} grant is not reusable"
            ) from exc
        if (
            grant.organization_id != organization.id
            or grant.subject_uuid != recipient.id
            or grant.status != ConsentState.ACTIVE
            or grant.authority_status != AuthorityStatus.ACCEPTED
            or details_payload["retention_terms"]["default_days"] != retention_days
        ):
            raise ValidationError(
                f"The existing synthetic {purpose.lower()} grant has unexpected scope"
            )
        return grant

    details_value = {
        "schema_version": "1.0",
        "subject_kind": ConsentSubjectKind.CARE_RECIPIENT,
        "collection_types": collections,
        "retention_terms": {
            "default_days": retention_days,
            "maximum_days": retention_days,
            "delete_on_revocation": True,
            "backup_limitation_acknowledged": True,
        },
        "supporting_details": (
            "Synthetic customer-demo authority and purpose record. No real-person data."
        ),
    }
    details_record = put_encrypted_json(
        organization=organization,
        object_uuid=identifier,
        record_type="consent_supporting_details",
        schema_version="1.0",
        value=details_value,
    )
    grant = ConsentGrant.objects.create(
        id=identifier,
        organization=organization,
        notice_id=uuid.uuid5(CUSTOMER_DEMO_NAMESPACE, f"notice:{purpose}"),
        notice_version="1.0",
        subject_uuid=recipient.id,
        subject_kind=ConsentSubjectKind.CARE_RECIPIENT,
        contract_version=CONSENT_CONTRACT_VERSION,
        collection_types=collections,
        grantor_uuid=actor.id,
        claimed_authority_basis=ClaimedAuthorityBasis.CUSTOMER_REVIEWED_REPRESENTATIVE,
        purpose=purpose,
        scope_code=ConsentScopeCode.PURPOSE_SPECIFIC_MINIMUM,
        expires_at=timezone.now() + timedelta(days=365),
        details_record=details_record,
    )
    submit_consent_for_review(grant, actor=actor)
    return transition_consent(
        grant,
        ConsentState.ACTIVE,
        actor=actor,
        authority_status=AuthorityStatus.ACCEPTED,
    )


def _ensure_customer_profile_items(
    profile: ProfileVersion,
    *,
    owner: User,
    contribution_consent: ConsentGrant,
) -> None:
    source_date = date(2026, 9, 1)
    for example in CUSTOMER_PROFILE_EXAMPLES:
        dimension = str(example["dimension"])
        existing = (
            profile.items.filter(dimension=dimension).select_related("content_record").first()
        )
        if existing is not None:
            payload = profile_item_payload(existing)
            if payload.get("content") != example["content"]:
                raise ValidationError(
                    "An existing customer-demo profile item differs from the reviewed fixture"
                )
            continue
        add_profile_item(
            profile,
            actor=owner,
            contribution_consent_grant=contribution_consent,
            dimension=dimension,
            source_label=SourceLabel.RECIPIENT_REPORTED,
            source_date=source_date,
            review_by=date(2027, 3, 1),
            content=str(example["content"]),
            source_reference="Fictional D-101 sample intake response",
            applicable_context=str(example["context"]),
            conflict_group=str(example.get("conflict_group", "")),
            may_use_for_scenarios=bool(example.get("may_use_for_scenarios", True)),
            verification_status=str(
                example.get("verification_status", VerificationStatus.UNVERIFIED)
            ),
        )


def seed_customer_demo() -> CustomerDemoFixtures:
    """Create or validate only the stable synthetic customer sandbox fixtures."""

    if settings.CARE4_OPERATIONAL_MODE != "DEMO" or not getattr(
        settings, "CARE4_CUSTOMER_DEMO", False
    ):
        raise ValidationError("Customer-demo fixtures require the isolated DEMO settings")

    with transaction.atomic():
        organization, _ = Organization.objects.get_or_create(
            id=CUSTOMER_DEMO_ORGANIZATION_ID,
            defaults={
                "display_name": "Demo Customer Sandbox",
                "recording_enabled": True,
                "synthetic_speech_enabled": False,
                "raw_media_retention_days": 1,
                "export_retention_hours": 1,
            },
        )
        organization.display_name = "Demo Customer Sandbox"
        organization.is_active = True
        organization.recording_enabled = True
        organization.synthetic_speech_enabled = False
        organization.raw_media_retention_days = 1
        organization.export_retention_hours = 1
        organization.full_clean()
        organization.save()

        conflicting_user = User.objects.filter(username=CUSTOMER_DEMO_USERNAME).exclude(
            id=CUSTOMER_DEMO_USER_ID
        )
        if conflicting_user.exists():
            raise ValidationError("The customer-demo username is already assigned")
        owner, created = User.objects.get_or_create(
            id=CUSTOMER_DEMO_USER_ID,
            defaults={
                "username": CUSTOMER_DEMO_USERNAME,
                "display_label": "Demo Customer Owner",
                "is_active": True,
            },
        )
        if owner.username != CUSTOMER_DEMO_USERNAME or owner.is_superuser:
            raise ValidationError("The customer-demo owner identity is inconsistent")
        owner.display_label = "Demo Customer Owner"
        owner.is_active = True
        owner.deleted_at = None
        if created:
            owner.set_unusable_password()
        owner.save()

        membership, _ = Membership.objects.get_or_create(
            organization=organization,
            user=owner,
            role=Role.ORGANIZATION_OWNER,
            defaults={"status": MembershipStatus.ACTIVE},
        )
        if membership.status != MembershipStatus.ACTIVE:
            membership.status = MembershipStatus.ACTIVE
            membership.save(update_fields=("status", "updated_at"))

        recipient, _ = CareRecipient.objects.get_or_create(
            id=CUSTOMER_DEMO_RECIPIENT_ID,
            defaults={
                "organization": organization,
                "display_code": "Fictional Sample Recipient D-101",
                "is_demo": True,
                "active": True,
            },
        )
        if recipient.organization_id != organization.id:
            raise ValidationError("The customer-demo recipient is assigned to another tenant")
        recipient.display_code = "Fictional Sample Recipient D-101"
        recipient.is_demo = True
        recipient.active = True
        recipient.save()

    create_initial_keys(organization)
    contribution_consent = _ensure_active_consent(
        organization=organization,
        recipient=recipient,
        actor=owner,
        purpose=ConsentPurpose.PROFILE_CONTRIBUTION,
        collections=[STRUCTURED_PROFILE],
        retention_days=365,
    )
    recording_consent = _ensure_active_consent(
        organization=organization,
        recipient=recipient,
        actor=owner,
        purpose=ConsentPurpose.ROUTINE_RECORDING,
        collections=[AUDIO_MEDIA],
        retention_days=1,
    )
    retention_consent = _ensure_active_consent(
        organization=organization,
        recipient=recipient,
        actor=owner,
        purpose=ConsentPurpose.ROUTINE_RETENTION,
        collections=[STRUCTURED_ANNOTATION],
        retention_days=365,
    )

    profile, _ = ProfileVersion.objects.get_or_create(
        id=CUSTOMER_DEMO_PROFILE_ID,
        defaults={
            "organization": organization,
            "recipient": recipient,
            "contribution_consent_grant": contribution_consent,
            "version_number": 1,
            "state": ProfileState.DRAFT,
            "created_by": owner,
        },
    )
    if (
        profile.organization_id != organization.id
        or profile.recipient_id != recipient.id
        or profile.created_by_id != owner.id
        or profile.state != ProfileState.DRAFT
        or profile.contribution_consent_grant_id != contribution_consent.id
    ):
        raise ValidationError("The customer-demo draft profile is inconsistent")
    _ensure_customer_profile_items(
        profile,
        owner=owner,
        contribution_consent=contribution_consent,
    )

    interaction = (
        RoutineInteraction.objects.filter(
            organization=organization,
            recipient=recipient,
            created_by=owner,
            capture_mode=RoutineCaptureMode.AUDIO_RECORDING,
            consent_grant=recording_consent,
        )
        .order_by("created_at", "id")
        .first()
    )
    if interaction is None:
        interaction = create_routine_interaction(
            recipient,
            actor=owner,
            context=RoutineContext.MORNING_GREETING,
            capture_mode=RoutineCaptureMode.AUDIO_RECORDING,
            recording_consent_grant=recording_consent,
        )
    return CustomerDemoFixtures(
        organization=organization,
        owner=owner,
        recipient=recipient,
        profile=profile,
        recording_consent=recording_consent,
        retention_consent=retention_consent,
        interaction=interaction,
    )


def parse_customer_credentials(path: Path) -> tuple[str, str]:
    try:
        raw = read_bounded_regular_file(
            trusted_root=path.parent,
            relative_path=path.name,
            maximum_bytes=4_096,
            purpose="Customer-demo credentials",
            allow_empty=False,
        ).decode("utf-8", errors="strict")
    except (SafeFileError, UnicodeError) as exc:
        raise ValidationError("Customer-demo credentials are unavailable or unsafe") from exc
    values: dict[str, str] = {}
    for line in raw.splitlines():
        key, separator, value = line.partition("=")
        if not separator or key not in {"username", "password"} or key in values or not value:
            raise ValidationError("Customer-demo credentials are malformed")
        values[key] = value
    if set(values) != {"username", "password"}:
        raise ValidationError("Customer-demo credentials are incomplete")
    if values["username"] != CUSTOMER_DEMO_USERNAME:
        raise ValidationError("Customer-demo credentials identify an unexpected account")
    return values["username"], values["password"]


def provision_customer_credentials(owner: User) -> bool:
    """Create the protected credential once, or validate the existing pair."""

    destination = customer_credentials_path()
    if destination.absolute() != (Path(settings.DATA_ROOT) / destination.name).absolute():
        raise ValidationError("Customer-demo credentials path is invalid")
    if destination.exists() and destination.is_symlink():
        raise ValidationError("Customer-demo credentials path must not be a symlink")
    if destination.is_file():
        _username, password = parse_customer_credentials(destination)
        if not owner.has_usable_password() or not owner.check_password(password):
            raise ValidationError("Customer-demo credential state is partial or mismatched")
        if os.name != "nt":
            destination.chmod(0o600)
        return False
    if destination.exists() or owner.has_usable_password():
        raise ValidationError("Customer-demo credential state is partial; refusing to overwrite")

    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    password = secrets.token_urlsafe(24)
    temporary = destination.with_name(f".{destination.name}.{secrets.token_hex(8)}.tmp")
    destination_installed = False
    try:
        descriptor = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(f"username={CUSTOMER_DEMO_USERNAME}\n")
            handle.write(f"password={password}\n")
            handle.flush()
            os.fsync(handle.fileno())
        with transaction.atomic():
            locked = User.objects.select_for_update().get(id=owner.id)
            if locked.has_usable_password():
                raise ValidationError("Customer-demo owner already has an undisclosed credential")
            locked.set_password(password)
            locked.save(update_fields=("password",))
            os.replace(temporary, destination)
            destination_installed = True
            if os.name != "nt":
                destination.chmod(0o600)
    except Exception:
        temporary.unlink(missing_ok=True)
        if destination_installed:
            destination.unlink(missing_ok=True)
        raise
    return True


def customer_demo_readiness() -> dict[str, int]:
    """Validate the isolated customer fixtures without modifying them."""

    if settings.CARE4_OPERATIONAL_MODE != "DEMO" or not getattr(
        settings, "CARE4_CUSTOMER_DEMO", False
    ):
        raise ValidationError("The isolated customer-demo settings are required")
    credentials = customer_credentials_path()
    metadata = credentials.lstat()
    if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISREG(metadata.st_mode):
        raise ValidationError("Customer-demo credentials are not a regular file")
    if os.name != "nt" and stat.S_IMODE(metadata.st_mode) & 0o077:
        raise ValidationError("Customer-demo credentials must be owner-only")
    _username, password = parse_customer_credentials(credentials)

    organization = Organization.objects.get(id=CUSTOMER_DEMO_ORGANIZATION_ID)
    owner = User.objects.get(id=CUSTOMER_DEMO_USER_ID, username=CUSTOMER_DEMO_USERNAME)
    recipient = CareRecipient.objects.get(id=CUSTOMER_DEMO_RECIPIENT_ID)
    profile = ProfileVersion.objects.get(id=CUSTOMER_DEMO_PROFILE_ID)
    if not owner.check_password(password):
        raise ValidationError("Customer-demo credentials do not authenticate the owner")
    if owner.memberships.exclude(organization=organization).filter(
        status=MembershipStatus.ACTIVE
    ).exists():
        raise ValidationError("Customer-demo owner has unexpected tenant access")
    if not owner.memberships.filter(
        organization=organization,
        role=Role.ORGANIZATION_OWNER,
        status=MembershipStatus.ACTIVE,
    ).exists():
        raise ValidationError("Customer-demo owner membership is unavailable")
    if (
        organization.display_name != "Demo Customer Sandbox"
        or not organization.recording_enabled
        or organization.raw_media_retention_days != 1
        or recipient.organization_id != organization.id
        or not recipient.is_demo
        or profile.organization_id != organization.id
        or profile.recipient_id != recipient.id
        or profile.state != ProfileState.DRAFT
    ):
        raise ValidationError("Customer-demo tenant, recipient, or draft profile is inconsistent")

    grants = {
        purpose: ConsentGrant.objects.get(id=_consent_id(purpose))
        for purpose in (
            ConsentPurpose.PROFILE_CONTRIBUTION,
            ConsentPurpose.ROUTINE_RECORDING,
            ConsentPurpose.ROUTINE_RETENTION,
        )
    }
    required = {
        ConsentPurpose.PROFILE_CONTRIBUTION: [STRUCTURED_PROFILE],
        ConsentPurpose.ROUTINE_RECORDING: [AUDIO_MEDIA],
        ConsentPurpose.ROUTINE_RETENTION: [STRUCTURED_ANNOTATION],
    }
    for purpose, grant in grants.items():
        if grant.organization_id != organization.id or grant.subject_uuid != recipient.id:
            raise ValidationError("Customer-demo consent tenant or subject is inconsistent")
        validate_consent_contract(
            grant,
            expected_subject_kind=RECIPIENT,
            required_collections=required[purpose],
            require_effective_dates=True,
        )
        consent_details_payload(grant)

    items = list(profile.items.select_related("content_record"))
    if len(items) < len(CUSTOMER_PROFILE_EXAMPLES):
        raise ValidationError("Customer-demo sample intake coverage is incomplete")
    fixture_payloads: dict[str, Any] = {}
    for item in items:
        payload = profile_item_payload(item)
        content = payload.get("content")
        if isinstance(content, str):
            fixture_payloads[content] = item
    for example in CUSTOMER_PROFILE_EXAMPLES:
        fixture_item = fixture_payloads.get(str(example["content"]))
        if fixture_item is None or fixture_item.verification_status not in {
            VerificationStatus.UNVERIFIED,
            VerificationStatus.CONFLICTED,
        }:
            raise ValidationError("Customer-demo fixture reports are unavailable or reviewed")

    interactions = list(
        RoutineInteraction.objects.filter(
            organization=organization,
            recipient=recipient,
            created_by=owner,
            capture_mode=RoutineCaptureMode.AUDIO_RECORDING,
        ).select_related("organization", "recipient", "consent_grant")
    )
    if not interactions or not capture_allowed(interactions[0])[0]:
        raise ValidationError("Customer-demo audio capture is not ready")
    return {
        "active_consents": len(grants),
        "audio_slots": 1,
        "sample_intake_items": len(items),
        "tenants": 1,
    }


def delete_customer_demo_media(interaction: RoutineInteraction, *, actor: User) -> bool:
    """Immediately delete only the known synthetic customer's encrypted sample media."""

    if (
        interaction.organization_id != CUSTOMER_DEMO_ORGANIZATION_ID
        or interaction.recipient_id != CUSTOMER_DEMO_RECIPIENT_ID
        or actor.id != CUSTOMER_DEMO_USER_ID
    ):
        raise ValidationError("Only the isolated synthetic customer sample may be deleted here")
    record = interaction.media_record
    if record is None:
        return False
    prepare_vault_record_deletion(record)
    try:
        with transaction.atomic():
            locked = RoutineInteraction.objects.select_for_update().get(
                id=interaction.id,
                organization_id=CUSTOMER_DEMO_ORGANIZATION_ID,
                recipient_id=CUSTOMER_DEMO_RECIPIENT_ID,
                media_record_id=record.id,
            )
            locked.media_record = None
            locked.state = InteractionState.MEDIA_DELETED
            locked.save(update_fields=("media_record", "state"))
            journal_id = stage_vault_record_deletion(
                record,
                subject_uuid=locked.recipient_id,
                data_class=DeletionDataClass.ROUTINE_MEDIA,
            )
            append_event(
                organization=locked.organization,
                actor_uuid=actor.id,
                action_code="customer_demo.media_deleted",
                object_type="routine_interaction",
                object_uuid=locked.id,
                result_code="SUCCESS",
            )
    except RoutineInteraction.DoesNotExist as exc:
        if RoutineInteraction.objects.filter(
            id=interaction.id,
            organization_id=CUSTOMER_DEMO_ORGANIZATION_ID,
            recipient_id=CUSTOMER_DEMO_RECIPIENT_ID,
            media_record__isnull=True,
        ).exists():
            return False
        raise ValidationError("The synthetic audio sample changed; reload before retrying") from exc
    if journal_id is not None:
        finalize_physical_file_deletion(journal_id)
        mark_journal_accounted(journal_id)
    return True
