"""Short-lived, two-party permission to use selected stock voice characteristics."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from threading import RLock, Timer
from time import monotonic
from typing import Any

from django import forms
from django.conf import settings
from django.core.exceptions import ValidationError
from django.http import HttpRequest
from django.utils import timezone

from apps.governance.audit import append_event
from apps.governance.consent_policy import ConsentUnavailableError, require_effective_consent
from apps.governance.crypto import VaultError, validate_vault_record_linkage, verified_ciphertext
from apps.governance.models import ClaimedAuthorityBasis, ConsentGrant, ConsentPurpose
from apps.organizations.models import MembershipStatus, Role, User
from care4.types import is_loopback_request

from .models import (
    CommunicationStyleProfileVersion,
    CommunicationStyleState,
    FamilyRecipientAccess,
    InteractionState,
    RecipientSelfAccess,
    RoutineCaptureMode,
    RoutineInteraction,
)
from .policies import user_can_access_recipient
from .services import capture_allowed, routine_media_bytes

CLEAR_STYLE = "PLAIN.STANDARD.CLEAR"
FICTION_STYLE = "NON_RHOTIC.LONG.SOFT_ENDING"
STYLE_TTL = 3600


@dataclass
class Permission:
    selection: dict[str, Any]
    deadline: float
    expiry: Timer
    listening_by: uuid.UUID | None = None
    opened_by: uuid.UUID | None = None
    reviewer: uuid.UUID | None = None


_lock = RLock()
_reviews: dict[tuple[uuid.UUID, uuid.UUID], Permission] = {}


def _expire(key: tuple[uuid.UUID, uuid.UUID], token: str) -> None:
    with _lock:
        item = _reviews.get(key)
        if item is not None and item.selection["token"] == token:
            del _reviews[key]


def _current(version: CommunicationStyleProfileVersion) -> Permission | None:
    key = (version.organization_id, version.id)
    with _lock:
        item = _reviews.get(key)
        if item and monotonic() >= item.deadline:
            item.expiry.cancel()
            del _reviews[key]
            return None
        return item


def _audit(version: CommunicationStyleProfileVersion, actor: User, action: str) -> None:
    append_event(
        organization=version.organization,
        actor_uuid=actor.id,
        action_code=f"sample_style.{action}",
        object_type="communication_style_version",
        object_uuid=version.id,
        result_code="SUCCESS",
    )


def sample_training_enabled() -> bool:
    return bool(
        settings.CARE4_OPERATIONAL_MODE == "TRAINING" and settings.SAMPLE_VOICE_REVIEW_ENABLED
    )


def sample_review_surface(request: HttpRequest) -> bool:
    return is_loopback_request(request) and request.META.get("wsgi.multiprocess") is False


class SampleChoice(forms.ModelChoiceField):  # type: ignore[type-arg]
    def label_from_instance(self, obj: RoutineInteraction) -> str:
        return f"{obj.get_context_display()} · {obj.created_at:%Y-%m-%d %H:%M} · {str(obj.id)[:8]}"


class SampleStyleForm(forms.Form):
    options = {
        "pronunciation": {
            "PLAIN": "Stock English pronunciation",
            "NON_RHOTIC": "Omit the final R in selected words such as ‘before’",
            "BROAD_A": "Use a broad AH vowel in ‘after’, ‘answer’, ‘last’ and ‘task’",
        },
        "pause": {
            "STANDARD": "Use the approved plan pauses",
            "LONG": "Pause after ‘please wait’, ‘a moment’ or ‘moment to finish’",
        },
        "articulation": {
            "CLEAR": "Clear endings",
            "SOFT_ENDING": "Soften selected ordinary phrase endings",
        },
    }
    sample = SampleChoice(queryset=RoutineInteraction.objects.none())
    pronunciation = forms.ChoiceField(choices=options["pronunciation"])
    pause = forms.ChoiceField(choices=options["pause"])
    articulation = forms.ChoiceField(choices=options["articulation"])
    authorize = forms.BooleanField(
        label=(
            "I confirm that this sample contains only the authorized speaker. "
            "I authorize a reviewer to listen and use these three choices in local practice "
            "for up to one hour."
        )
    )

    def selected_labels(self, style: str) -> list[str]:
        return [
            choices[value]
            for choices, value in zip(self.options.values(), style.split("."), strict=True)
        ]


def active_style(version: CommunicationStyleProfileVersion) -> bool:
    recipient = version.style_profile.recipient
    if not (
        (
            (settings.CARE4_OPERATIONAL_MODE == "DEMO" and recipient.is_demo)
            or sample_training_enabled()
        )
        and recipient.active
        and recipient.organization.is_active
        and version.organization_id == version.style_profile.organization_id
        and version.organization_id == recipient.organization_id
        and version.source_profile_version.organization_id == recipient.organization_id
        and version.source_profile_version.recipient_id == recipient.id
        and recipient.organization.synthetic_speech_enabled
        and version.state == CommunicationStyleState.PUBLISHED
        and version.source_profile_version.state == "PUBLISHED"
    ):
        return False
    try:
        require_effective_consent(
            recipient.organization,
            subject_uuid=recipient.id,
            purpose=ConsentPurpose.NON_IDENTIFYING_SYNTHETIC_SPEECH_PRESENTATION,
            grant_id=version.consent_grant_id,
            required_collections=("SYNTHETIC_SPEECH_CHARACTERISTICS",),
        )
    except ConsentUnavailableError:
        return False
    return True


def may_authorize(version: CommunicationStyleProfileVersion, actor: User) -> bool:
    if not actor.is_active or actor.deleted_at is not None:
        return False
    recipient = version.style_profile.recipient
    scope = dict(
        organization=recipient.organization,
        recipient=recipient,
        is_active=True,
        membership__organization=recipient.organization,
        membership__status=MembershipStatus.ACTIVE,
        membership__user=actor,
    )
    if RecipientSelfAccess.objects.filter(**scope, membership__role=Role.RECIPIENT).exists():
        return True
    grant: ConsentGrant = version.consent_grant
    return bool(
        grant.grantor_uuid == actor.id
        and grant.claimed_authority_basis == ClaimedAuthorityBasis.CUSTOMER_REVIEWED_REPRESENTATIVE
        and FamilyRecipientAccess.objects.filter(
            **scope, membership__role=Role.FAMILY_CONTRIBUTOR
        ).exists()
    )


def may_review(version: CommunicationStyleProfileVersion, actor: User) -> bool:
    recipient = version.style_profile.recipient
    return all(
        user_can_access_recipient(actor, recipient, action)
        for action in ("recording.manage", "synthetic_speech.manage")
    )


def retained_samples(version: CommunicationStyleProfileVersion) -> Any:
    return RoutineInteraction.objects.filter(
        organization=version.organization,
        recipient=version.style_profile.recipient,
        capture_mode=RoutineCaptureMode.AUDIO_RECORDING,
        state=InteractionState.MEDIA_RETAINED,
        media_record__isnull=False,
        media_content_type__startswith="audio/",
        media_expires_at__gt=timezone.now(),
    ).select_related("media_record", "consent_grant", "organization", "recipient")


def authorize_sample(
    version: CommunicationStyleProfileVersion, actor: User, form: SampleStyleForm
) -> None:
    if not active_style(version) or not may_authorize(version, actor) or not form.is_valid():
        raise ValidationError("Sample permission is unavailable.")
    sample = retained_samples(version).filter(pk=form.cleaned_data["sample"].pk).first()
    if sample is None or not capture_allowed(sample)[0]:
        raise ValidationError("The selected recording or its recording consent is unavailable.")
    choice = ".".join(
        form.cleaned_data[field] for field in ("pronunciation", "pause", "articulation")
    )
    permission = {
        "token": uuid.uuid4().hex,
        "actor": actor.pk,
        "sample": sample.pk,
        "media": sample.media_record_id,
        "media_revision": sample.media_record.revision,
        "style": choice,
    }
    key = (version.organization_id, version.id)
    timer = Timer(STYLE_TTL, _expire, args=(key, permission["token"]))
    timer.daemon = True
    with _lock:
        previous = _reviews.get(key)
        if previous is None and len(_reviews) >= 128:
            raise ValidationError("Local review capacity is full. Try again after a review ends.")
        _audit(version, actor, "authorized")
        if previous:
            previous.expiry.cancel()
        _reviews[key] = Permission(permission, monotonic() + STYLE_TTL, timer)
        timer.start()


def withdraw_sample(
    version: CommunicationStyleProfileVersion, actor: User, *, rejected_token: str | None = None
) -> None:
    if not (may_authorize(version, actor) or may_review(version, actor)):
        raise ValidationError("You cannot withdraw this sample review.")
    with _lock:
        item = _current(version)
        if not item:
            return
        if rejected_token is not None and (
            rejected_token != item.selection["token"] or not may_review(version, actor)
        ):
            raise ValidationError("The sample selection changed.")
        item.expiry.cancel()
        del _reviews[(version.organization_id, version.id)]
        _audit(version, actor, "rejected" if rejected_token else "withdrawn")


def pending_permission(version: CommunicationStyleProfileVersion) -> dict[str, Any] | None:
    item = _current(version)
    return item.selection.copy() if item else None


def _eligible_source(version: CommunicationStyleProfileVersion, consent: dict[str, Any]) -> Any:
    author = User.objects.filter(pk=consent["actor"]).first()
    sample = (
        retained_samples(version)
        .filter(
            pk=consent["sample"],
            media_record_id=consent["media"],
            media_record__revision=consent["media_revision"],
        )
        .first()
    )
    if (
        author is None
        or not may_authorize(version, author)
        or sample is None
        or not capture_allowed(sample)[0]
    ):
        raise ValidationError("The exact approved source or its permission is unavailable.")
    return sample


def _review_source(version: CommunicationStyleProfileVersion, actor: User, token: str) -> Any:
    permission = pending_permission(version)
    if (
        not may_review(version, actor)
        or not active_style(version)
        or not permission
        or permission["actor"] == actor.id
        or permission["token"] != token
    ):
        raise ValidationError("A separate current sample permission and review are required.")
    return _eligible_source(version, permission)


def start_listening(version: CommunicationStyleProfileVersion, actor: User, token: str) -> None:
    _review_source(version, actor, token)
    with _lock:
        item = _current(version)
        if not item or item.selection["token"] != token:
            raise ValidationError("The sample selection changed.")
        item.listening_by = actor.id


def open_sample(version: CommunicationStyleProfileVersion, actor: User) -> tuple[bytes, str]:
    item = _current(version)
    if not item or item.listening_by != actor.id:
        raise ValidationError("Open the selected sample from its review page.")
    token = item.selection["token"]
    sample = _review_source(version, actor, token)
    payload = routine_media_bytes(sample)
    with _lock:
        if _current(version) is not item or item.listening_by != actor.id:
            raise ValidationError("The sample selection changed.")
        if item.opened_by != actor.id:
            _audit(version, actor, "opened")
        item.opened_by = actor.id
    return payload, sample.media_content_type


def confirm_review(version: CommunicationStyleProfileVersion, actor: User, token: str) -> None:
    sample = _review_source(version, actor, token)
    verified_ciphertext(sample.media_record)
    with _lock:
        item = _current(version)
        if not item or item.selection["token"] != token or item.opened_by != actor.id:
            raise ValidationError("Open the selected sample before confirming the review.")
        _audit(version, actor, "confirmed")
        item.reviewer = actor.id


def approved_sample_style(version: CommunicationStyleProfileVersion) -> str | None:
    item = _current(version)
    if not item or not item.reviewer or not active_style(version):
        return None
    permission = item.selection
    reviewer = User.objects.filter(pk=item.reviewer).first()
    if reviewer is None or not may_review(version, reviewer):
        return None
    try:
        sample = _eligible_source(version, permission)
        # Never decrypt sample audio during candidate playback.
        validate_vault_record_linkage(
            sample.media_record,
            organization_id=sample.organization_id,
            object_uuid=sample.id,
            record_type="routine_media",
            schema_version="1.0",
            storage_kind="FILE",
        )
        verified_ciphertext(sample.media_record)
    except (ValidationError, VaultError):
        return None
    return str(permission["style"]) if _current(version) is item else None
