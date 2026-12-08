"""Profile lifecycle and strictly gated routine-media handling."""

from __future__ import annotations

import uuid
from copy import deepcopy
from datetime import timedelta
from decimal import Decimal
from pathlib import PurePath
from re import fullmatch
from typing import Any, cast

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.governance.audit import append_event
from apps.governance.consent_policy import (
    ConsentUnavailableError,
    require_effective_consent,
)
from apps.governance.crypto import (
    VaultError,
    VaultIntegrityError,
    decrypt_linked_bytes,
    decrypt_linked_json,
    prepare_vault_record_deletion,
    put_encrypted_file,
    put_encrypted_json,
    safe_vault_path,
)
from apps.governance.file_deletion import (
    finalize_physical_file_deletion,
    mark_journal_accounted,
    prune_expired_file_deletion_journals,
    stage_vault_record_deletion,
)
from apps.governance.models import (
    AuthorityStatus,
    ConsentCollectionType,
    ConsentGrant,
    ConsentPurpose,
    ConsentState,
    DeletionDataClass,
    PhysicalFileDeletion,
    PhysicalFileDeletionArea,
    PhysicalFileDeletionState,
    VaultRecord,
)
from apps.organizations.models import MembershipStatus, Organization, Role, User
from care4.json_tools import utc_timestamp, validate_schema
from care4.text_safety import PlainSpeechTextError, validate_plain_speech_text

from .models import (
    CareRecipient,
    CommunicationStyleProfile,
    CommunicationStyleProfileVersion,
    CommunicationStyleState,
    InteractionState,
    ProfileDimension,
    ProfileItem,
    ProfileState,
    ProfileVersion,
    RoutineCaptureMode,
    RoutineContext,
    RoutineInteraction,
    SourceLabel,
    VerificationStatus,
)
from .policies import require_user_recipient_access, user_can_access_recipient

PROFILE_TRANSITIONS: dict[str, frozenset[str]] = {
    ProfileState.DRAFT: frozenset({ProfileState.UNDER_REVIEW, ProfileState.REVOKED}),
    ProfileState.UNDER_REVIEW: frozenset(
        {ProfileState.DRAFT, ProfileState.PUBLISHED, ProfileState.REVOKED}
    ),
    ProfileState.PUBLISHED: frozenset({ProfileState.SUPERSEDED, ProfileState.REVOKED}),
    ProfileState.SUPERSEDED: frozenset(),
    ProfileState.REVOKED: frozenset(),
}

PROHIBITED_CONTEXT_WORDS = frozenset(
    {
        "bathing",
        "toileting",
        "intimate",
        "wound",
        "procedure",
        "examination",
        "covert",
        "surveillance",
        "provocation",
        "distress",
        "crisis",
    }
)

FORMAT_RULES: dict[str, tuple[frozenset[str], tuple[bytes, ...], int]] = {
    "video/webm": (frozenset({".webm"}), (b"\x1a\x45\xdf\xa3",), 16),
    "audio/webm": (frozenset({".webm"}), (b"\x1a\x45\xdf\xa3",), 16),
    "audio/ogg": (frozenset({".ogg", ".oga"}), (b"OggS",), 28),
    "video/mp4": (frozenset({".mp4", ".m4v"}), (b"ftyp",), 12),
    "audio/mp4": (frozenset({".m4a", ".mp4"}), (b"ftyp",), 12),
}


class ProfileTransitionError(ValueError):
    pass


class CommunicationStyleError(ValueError):
    pass


COMMUNICATION_STYLE_SCHEMA_VERSION = "1.1"
COMMUNICATION_CHARACTERISTICS_V1 = frozenset(
    {
        "preferred_language",
        "speech_pace_category",
        "playback_rate",
        "initial_response_latency_ms",
        "between_clause_pause_ms",
        "between_sentence_pause_ms",
        "repetition_frequency",
        "repetition_maximum",
        "permitted_repeated_phrases",
        "permitted_repeated_questions",
        "preferred_vocabulary",
        "forms_of_address",
        "common_sentence_length",
        "observed_unfinished_sentence_pattern",
        "conversational_turn_length",
        "acknowledgement_phrases",
        "one_instruction_at_a_time",
    }
)
COMMUNICATION_CHARACTERISTICS = frozenset(
    {
        *COMMUNICATION_CHARACTERISTICS_V1,
        "unfinished_sentence_presentation_mode",
    }
)
COMMUNICATION_ATTRIBUTION_AUTHENTICATED_ACTOR = "AUTHENTICATED_ACTOR"
COMMUNICATION_ATTRIBUTION_PRESERVE_REVIEWED = "PRESERVE_REVIEWED_PROVENANCE"
SPEECH_BOUND_STYLE_LIST_FIELDS = (
    "permitted_repeated_phrases",
    "permitted_repeated_questions",
    "preferred_vocabulary",
    "forms_of_address",
    "acknowledgement_phrases",
)
SAFETY_RELEVANT_DIMENSIONS = frozenset(
    {
        ProfileDimension.SAFETY_CONCERN,
        ProfileDimension.CARE_PLAN_RULE,
        ProfileDimension.ESCALATION,
    }
)


def communication_style_safety_conflicts(profile: ProfileVersion) -> set[str]:
    groups = {
        item.conflict_group
        for item in profile.items.all()
        if item.conflict_group and item.dimension in SAFETY_RELEVANT_DIMENSIONS
    }
    return {group for group in groups if profile.items.filter(conflict_group=group).count() > 1}


def _validate_communication_style_payload(
    payload: Any,
    *,
    source_profile_version_number: int,
    communication_style_version_number: int,
    consent_scope: str,
) -> dict[str, Any]:
    _reject_speech_control_characters(payload)
    validate_schema(payload, "communication_style_profile")
    if not isinstance(payload, dict):
        raise VaultIntegrityError("Encrypted communication-style profile is invalid")
    if (
        payload.get("profile_version") != source_profile_version_number
        or payload.get("communication_style_version") != communication_style_version_number
        or payload.get("consent_scope") != consent_scope
        or not isinstance(payload.get("preferred_language"), str)
        or fullmatch(
            r"[a-z]{2,3}(?:-[A-Z][a-z]{3})?(?:-(?:[A-Z]{2}|[0-9]{3}))?"
            r"(?:-(?:[A-Za-z0-9]{5,8}|[0-9][A-Za-z0-9]{3}))*"
            r"(?:-x(?:-[A-Za-z0-9]{1,8})+)?",
            payload["preferred_language"],
        )
        is None
    ):
        raise CommunicationStyleError("Communication-style profile metadata is invalid")
    latency = payload["initial_response_latency_ms"]
    if latency["minimum"] > latency["maximum"]:
        raise CommunicationStyleError("Initial response-latency minimum cannot exceed its maximum")
    frequency = payload["repetition_frequency"]
    maximum = payload["repetition_maximum"]
    if (frequency == "NONE" and maximum != 0) or (frequency != "NONE" and maximum == 0):
        raise CommunicationStyleError("Repetition frequency and maximum are inconsistent")
    pace_rate_bounds = {
        "SLOW": (0.75, 0.90),
        "MODERATE": (0.90, 1.10),
        "FAST": (1.10, 1.25),
    }
    minimum_rate, maximum_rate = pace_rate_bounds[payload["speech_pace_category"]]
    playback_rate = float(payload["playback_rate"])
    if not minimum_rate <= playback_rate <= maximum_rate:
        raise CommunicationStyleError(
            "Playback rate is inconsistent with the selected speech-pace category"
        )
    schema_version = payload.get("schema_version")
    expected_characteristics = (
        COMMUNICATION_CHARACTERISTICS_V1
        if schema_version == "1.0"
        else COMMUNICATION_CHARACTERISTICS
        if schema_version == COMMUNICATION_STYLE_SCHEMA_VERSION
        else frozenset()
    )
    provenance = payload["characteristic_provenance"]
    if not expected_characteristics or set(provenance) != expected_characteristics:
        raise CommunicationStyleError(
            "Every communication characteristic requires explicit provenance"
        )
    for field_name in SPEECH_BOUND_STYLE_LIST_FIELDS:
        for phrase in payload[field_name]:
            try:
                validate_plain_speech_text(phrase, maximum_length=200)
            except PlainSpeechTextError as exc:
                raise CommunicationStyleError(
                    f"{field_name} contains text that is unsafe for speech presentation"
                ) from exc
    for field_name in sorted(expected_characteristics):
        source = provenance[field_name]
        source_label = source["source_label"]
        verification = source["verification_state"]
        reviewer_id = source["reviewer_pseudonymous_id"]
        may_use = source["may_use_in_simulation"]
        if source_label == SourceLabel.SPECULATION and may_use:
            raise CommunicationStyleError(
                "Speculative communication characteristics cannot be used in simulation"
            )
        if verification in {"REJECTED", "CONFLICTED"} and may_use:
            raise CommunicationStyleError(
                "Rejected or conflicted communication characteristics cannot be used"
            )
        if source_label in {
            SourceLabel.CLINICAL_OR_CARE_PLAN_FACT,
            SourceLabel.POLICY_OR_SAFETY_RULE,
        } and (verification != "VERIFIED" or reviewer_id is None):
            raise CommunicationStyleError(
                "Facts and safety rules require a verified source and reviewer"
            )
    if provenance["playback_rate"] != provenance["speech_pace_category"]:
        raise CommunicationStyleError(
            "Playback-rate provenance must inherit speech-pace provenance"
        )
    return cast(dict[str, Any], payload)


def _reject_speech_control_characters(value: Any) -> None:
    if isinstance(value, str):
        if any(
            ord(character) == 0x7F
            or 0 <= ord(character) <= 0x08
            or 0x0B <= ord(character) <= 0x0C
            or 0x0E <= ord(character) <= 0x1F
            or 0xD800 <= ord(character) <= 0xDFFF
            for character in value
        ):
            raise CommunicationStyleError(
                "Communication-style text contains prohibited control characters"
            )
    elif isinstance(value, dict):
        for key, child in value.items():
            _reject_speech_control_characters(key)
            _reject_speech_control_characters(child)
    elif isinstance(value, list):
        for child in value:
            _reject_speech_control_characters(child)


def _json_number_copy(value: Any) -> Any:
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, dict):
        return {key: _json_number_copy(child) for key, child in value.items()}
    if isinstance(value, list):
        return [_json_number_copy(child) for child in value]
    return deepcopy(value)


def _attribute_communication_style_changes(
    payload: dict[str, Any],
    *,
    previous: dict[str, Any],
    actor_id: uuid.UUID,
) -> None:
    """Preserve unchanged attribution and attribute only actual changes.

    The browser never submits a reviewer identifier. This domain boundary
    compares encrypted prior content with the proposed values and provenance
    policy, then records the authenticated actor only for characteristics whose
    value or source/verification/use policy changed.
    """

    proposed_provenance = payload.get("characteristic_provenance")
    previous_provenance = previous.get("characteristic_provenance")
    if not isinstance(proposed_provenance, dict) or not isinstance(
        previous_provenance,
        dict,
    ):
        raise CommunicationStyleError(
            "Every communication characteristic requires explicit provenance"
        )
    for characteristic in sorted(COMMUNICATION_CHARACTERISTICS - {"playback_rate"}):
        proposed = proposed_provenance.get(characteristic)
        prior = previous_provenance.get(characteristic)
        if not isinstance(proposed, dict) or not isinstance(prior, dict):
            raise CommunicationStyleError(
                "Every communication characteristic requires explicit provenance"
            )
        policy_changed = any(
            proposed.get(attribute) != prior.get(attribute)
            for attribute in (
                "source_label",
                "verification_state",
                "may_use_in_simulation",
            )
        )
        value_changed = payload.get(characteristic) != previous.get(characteristic)
        proposed["reviewer_pseudonymous_id"] = (
            str(actor_id)
            if policy_changed or value_changed
            else prior.get("reviewer_pseudonymous_id")
        )
    proposed_provenance["playback_rate"] = deepcopy(proposed_provenance["speech_pace_category"])
    payload["may_use_in_simulation"] = any(
        value.get("may_use_in_simulation") is True
        for value in proposed_provenance.values()
        if isinstance(value, dict)
    )


def _attribute_new_communication_style(
    payload: dict[str, Any],
    *,
    actor_id: uuid.UUID,
    schema_version: str,
) -> None:
    """Bind every newly authored characteristic to the authenticated actor."""

    provenance = payload.get("characteristic_provenance")
    expected = (
        COMMUNICATION_CHARACTERISTICS_V1
        if schema_version == "1.0"
        else COMMUNICATION_CHARACTERISTICS
    )
    if not isinstance(provenance, dict) or set(provenance) != expected:
        raise CommunicationStyleError(
            "Every communication characteristic requires explicit provenance"
        )
    for characteristic in sorted(expected):
        value = provenance.get(characteristic)
        if not isinstance(value, dict):
            raise CommunicationStyleError(
                "Every communication characteristic requires explicit provenance"
            )
        value["reviewer_pseudonymous_id"] = str(actor_id)
    payload["may_use_in_simulation"] = any(
        value.get("may_use_in_simulation") is True
        for value in provenance.values()
        if isinstance(value, dict)
    )


def communication_style_edit_projection(payload: dict[str, Any]) -> dict[str, Any]:
    """Return a non-persisted current-schema projection for a legacy draft.

    The structured unfinished-sentence presentation field did not exist in
    schema 1.0. Its safe edit projection is independent from the observational
    note, disabled for simulation, and unattributed until an authorized editor
    explicitly saves the draft.
    """

    projected = cast(dict[str, Any], _json_number_copy(payload))
    if projected.get("schema_version") != "1.0":
        return projected
    provenance = projected.get("characteristic_provenance")
    if not isinstance(provenance, dict) or set(provenance) != (COMMUNICATION_CHARACTERISTICS_V1):
        raise CommunicationStyleError("Legacy communication-style provenance is incomplete")
    projected["schema_version"] = COMMUNICATION_STYLE_SCHEMA_VERSION
    projected["unfinished_sentence_presentation_mode"] = "NONE"
    provenance["unfinished_sentence_presentation_mode"] = {
        "source_label": SourceLabel.INTERPRETATION,
        "verification_state": "UNVERIFIED",
        "reviewer_pseudonymous_id": None,
        "may_use_in_simulation": False,
    }
    projected["may_use_in_simulation"] = any(
        value.get("may_use_in_simulation") is True
        for value in provenance.values()
        if isinstance(value, dict)
    )
    return projected


def communication_style_payload(
    version: CommunicationStyleProfileVersion,
) -> dict[str, Any]:
    """Decrypt a style version only after exact tenant/object/schema linkage checks."""
    record = version.content_record
    if record is None:
        raise VaultIntegrityError("Encrypted communication-style profile is unavailable")
    payload = decrypt_linked_json(
        record,
        organization_id=version.organization_id,
        object_uuid=version.id,
        record_type="communication_style_profile",
        schema_version=version.schema_version,
        schema_name="communication_style_profile",
    )
    return _validate_communication_style_payload(
        payload,
        source_profile_version_number=version.source_profile_version.version_number,
        communication_style_version_number=version.version_number,
        consent_scope=version.consent_grant.scope_code,
    )


def _create_communication_style_version_locked(
    source_profile: ProfileVersion,
    *,
    actor: User,
    consent_grant: ConsentGrant,
    document: dict[str, Any],
    schema_version: str = COMMUNICATION_STYLE_SCHEMA_VERSION,
    attribution_mode: str,
) -> CommunicationStyleProfileVersion:
    if schema_version not in {"1.0", COMMUNICATION_STYLE_SCHEMA_VERSION}:
        raise CommunicationStyleError("Communication-style schema version is unsupported")
    style_profile, _ = CommunicationStyleProfile.objects.get_or_create(
        recipient=source_profile.recipient,
        defaults={"organization": source_profile.organization},
    )
    style_profile = CommunicationStyleProfile.objects.select_for_update().get(id=style_profile.id)
    if CommunicationStyleProfileVersion.objects.filter(
        source_profile_version=source_profile,
        state__in={
            CommunicationStyleState.DRAFT,
            CommunicationStyleState.PUBLISHED,
        },
    ).exists():
        raise CommunicationStyleError(
            "The source profile already has a current communication-style version"
        )
    version_number = (
        style_profile.versions.order_by("-version_number")
        .values_list("version_number", flat=True)
        .first()
        or 0
    ) + 1
    payload = cast(dict[str, Any], _json_number_copy(document))
    payload["schema_version"] = schema_version
    payload["profile_version"] = source_profile.version_number
    payload["communication_style_version"] = version_number
    payload["consent_scope"] = consent_grant.scope_code
    if attribution_mode == COMMUNICATION_ATTRIBUTION_AUTHENTICATED_ACTOR:
        _attribute_new_communication_style(
            payload,
            actor_id=actor.id,
            schema_version=schema_version,
        )
    elif attribution_mode != COMMUNICATION_ATTRIBUTION_PRESERVE_REVIEWED:
        raise CommunicationStyleError("Communication-style attribution mode is unsupported")
    _validate_communication_style_payload(
        payload,
        source_profile_version_number=source_profile.version_number,
        communication_style_version_number=version_number,
        consent_scope=consent_grant.scope_code,
    )
    version_id = uuid.uuid4()
    record = put_encrypted_json(
        organization=source_profile.organization,
        object_uuid=version_id,
        record_type="communication_style_profile",
        schema_version=schema_version,
        value=payload,
    )
    version = CommunicationStyleProfileVersion.objects.create(
        id=version_id,
        organization=source_profile.organization,
        style_profile=style_profile,
        source_profile_version=source_profile,
        consent_grant=consent_grant,
        schema_version=schema_version,
        version_number=version_number,
        content_record=record,
        created_by=actor,
    )
    append_event(
        organization=source_profile.organization,
        actor_uuid=actor.id,
        action_code="communication_style.created",
        object_type="communication_style_version",
        object_uuid=version.id,
        result_code="SUCCESS",
    )
    return version


def _require_synthetic_speech_collection_scope(grant: ConsentGrant) -> None:
    from apps.governance.services import consent_details_payload

    details = consent_details_payload(grant)
    if "SYNTHETIC_SPEECH_CHARACTERISTICS" not in details["collection_types"]:
        raise CommunicationStyleError(
            "Consent scope does not authorize synthetic-speech characteristics"
        )


def create_communication_style_version(
    source_profile: ProfileVersion,
    *,
    actor: User,
    consent_grant: ConsentGrant | uuid.UUID,
    document: dict[str, Any],
) -> CommunicationStyleProfileVersion:
    if not user_can_access_recipient(actor, source_profile.recipient, "synthetic_speech.manage"):
        raise CommunicationStyleError(
            "Actor is not authorized to manage communication-style profiles"
        )
    if source_profile.state != ProfileState.PUBLISHED:
        raise CommunicationStyleError(
            "Communication-style intake requires an exact published profile version"
        )
    if not source_profile.organization.synthetic_speech_enabled:
        raise CommunicationStyleError("Organization synthetic-speech presentation is disabled")
    grant_id = consent_grant.id if isinstance(consent_grant, ConsentGrant) else consent_grant
    with transaction.atomic():
        locked_profile = (
            ProfileVersion.objects.select_for_update()
            .select_related("organization", "recipient")
            .get(id=source_profile.id)
        )
        if locked_profile.state != ProfileState.PUBLISHED:
            raise CommunicationStyleError("The exact source profile is no longer published")
        if not locked_profile.organization.synthetic_speech_enabled:
            raise CommunicationStyleError("Organization synthetic-speech presentation is disabled")
        if communication_style_safety_conflicts(locked_profile):
            raise CommunicationStyleError(
                "Safety-relevant source conflicts block communication-style use"
            )
        try:
            exact_grant = require_effective_consent(
                locked_profile.organization,
                subject_uuid=locked_profile.recipient_id,
                purpose=(ConsentPurpose.NON_IDENTIFYING_SYNTHETIC_SPEECH_PRESENTATION),
                grant_id=grant_id,
                lock=True,
            )
        except ConsentUnavailableError as exc:
            raise CommunicationStyleError(
                "The exact synthetic-speech presentation consent is unavailable"
            ) from exc
        _require_synthetic_speech_collection_scope(exact_grant)
        return _create_communication_style_version_locked(
            locked_profile,
            actor=actor,
            consent_grant=exact_grant,
            document=document,
            attribution_mode=COMMUNICATION_ATTRIBUTION_AUTHENTICATED_ACTOR,
        )


def publish_communication_style_schema_upgrade(
    published: CommunicationStyleProfileVersion,
    *,
    actor: User,
    reviewer: User,
    document: dict[str, Any],
) -> CommunicationStyleProfileVersion:
    """Atomically publish a current-schema successor without rewriting history.

    This narrowly supports a reviewed contract upgrade from historical schema
    1.0. The transaction preserves the predecessor as published unless the
    successor is fully created and published. Existing derived utterance plans
    are staled using the ordinary supersession reason.
    """

    if not user_can_access_recipient(
        actor,
        published.style_profile.recipient,
        "synthetic_speech.manage",
    ):
        raise CommunicationStyleError(
            "Actor is not authorized to upgrade communication-style profiles"
        )
    if not user_can_access_recipient(
        reviewer,
        published.style_profile.recipient,
        "synthetic_speech.manage",
    ):
        raise CommunicationStyleError(
            "Reviewer is not authorized to publish communication-style profiles"
        )
    with transaction.atomic():
        locked = (
            CommunicationStyleProfileVersion.objects.select_for_update()
            .select_related(
                "organization",
                "style_profile__recipient",
                "source_profile_version",
                "consent_grant",
            )
            .get(id=published.id)
        )
        locked_profile = (
            ProfileVersion.objects.select_for_update()
            .select_related("organization", "recipient")
            .get(id=locked.source_profile_version_id)
        )
        if (
            locked.state != CommunicationStyleState.PUBLISHED
            or locked.schema_version != "1.0"
            or COMMUNICATION_STYLE_SCHEMA_VERSION == "1.0"
        ):
            raise CommunicationStyleError(
                "Only a published historical 1.0 communication style may be upgraded"
            )
        if locked_profile.state != ProfileState.PUBLISHED:
            raise CommunicationStyleError("The exact source profile is no longer published")
        if not locked.organization.synthetic_speech_enabled:
            raise CommunicationStyleError("Organization synthetic-speech presentation is disabled")
        if communication_style_safety_conflicts(locked_profile):
            raise CommunicationStyleError(
                "Safety-relevant source conflicts block communication-style use"
            )
        try:
            exact_grant = require_effective_consent(
                locked.organization,
                subject_uuid=locked.style_profile.recipient_id,
                purpose=ConsentPurpose.NON_IDENTIFYING_SYNTHETIC_SPEECH_PRESENTATION,
                grant_id=locked.consent_grant_id,
                lock=True,
            )
        except ConsentUnavailableError as exc:
            raise CommunicationStyleError(
                "The exact synthetic-speech presentation consent is unavailable"
            ) from exc
        _require_synthetic_speech_collection_scope(exact_grant)
        CommunicationStyleProfileVersion.objects.filter(id=locked.id).update(
            state=CommunicationStyleState.SUPERSEDED
        )
        _mark_utterance_plans_for_styles(
            [locked.id],
            revoked=False,
            reason_code="COMMUNICATION_STYLE_SUPERSEDED",
        )
        upgraded_document = cast(dict[str, Any], _json_number_copy(document))
        previous_projection = communication_style_edit_projection(
            communication_style_payload(locked)
        )
        _attribute_communication_style_changes(
            upgraded_document,
            previous=previous_projection,
            actor_id=actor.id,
        )
        draft = _create_communication_style_version_locked(
            locked_profile,
            actor=actor,
            consent_grant=exact_grant,
            document=upgraded_document,
            schema_version=COMMUNICATION_STYLE_SCHEMA_VERSION,
            attribution_mode=COMMUNICATION_ATTRIBUTION_PRESERVE_REVIEWED,
        )
        return publish_communication_style_version(draft, reviewer=reviewer)


def update_communication_style_draft(
    version: CommunicationStyleProfileVersion,
    *,
    actor: User,
    document: dict[str, Any],
    expected_revision: int,
) -> CommunicationStyleProfileVersion:
    if not user_can_access_recipient(
        actor, version.style_profile.recipient, "synthetic_speech.manage"
    ):
        raise CommunicationStyleError(
            "Actor is not authorized to edit communication-style profiles"
        )
    with transaction.atomic():
        locked = (
            CommunicationStyleProfileVersion.objects.select_for_update()
            .select_related(
                "organization",
                "style_profile__recipient",
                "source_profile_version",
                "consent_grant",
                "content_record",
            )
            .get(id=version.id)
        )
        if locked.state != CommunicationStyleState.DRAFT:
            raise CommunicationStyleError("Only a draft communication-style version may be edited")
        if not locked.organization.synthetic_speech_enabled:
            raise CommunicationStyleError("Organization synthetic-speech presentation is disabled")
        try:
            require_effective_consent(
                locked.organization,
                subject_uuid=locked.style_profile.recipient_id,
                purpose=(ConsentPurpose.NON_IDENTIFYING_SYNTHETIC_SPEECH_PRESENTATION),
                grant_id=locked.consent_grant_id,
                lock=True,
            )
        except ConsentUnavailableError as exc:
            raise CommunicationStyleError(
                "The exact synthetic-speech presentation consent is unavailable"
            ) from exc
        _require_synthetic_speech_collection_scope(locked.consent_grant)
        previous_payload = communication_style_payload(locked)
        target_schema_version = locked.schema_version
        upgrading_legacy_draft = locked.schema_version == "1.0"
        if upgrading_legacy_draft:
            previous_payload = communication_style_edit_projection(previous_payload)
            target_schema_version = COMMUNICATION_STYLE_SCHEMA_VERSION
        payload = cast(dict[str, Any], _json_number_copy(document))
        payload["schema_version"] = target_schema_version
        payload["profile_version"] = locked.source_profile_version.version_number
        payload["communication_style_version"] = locked.version_number
        payload["consent_scope"] = locked.consent_grant.scope_code
        _attribute_communication_style_changes(
            payload,
            previous=previous_payload,
            actor_id=actor.id,
        )
        if upgrading_legacy_draft:
            payload["characteristic_provenance"]["unfinished_sentence_presentation_mode"][
                "reviewer_pseudonymous_id"
            ] = str(actor.id)
        _validate_communication_style_payload(
            payload,
            source_profile_version_number=(locked.source_profile_version.version_number),
            communication_style_version_number=locked.version_number,
            consent_scope=locked.consent_grant.scope_code,
        )
        record = locked.content_record
        if record is None:
            raise CommunicationStyleError("Communication-style draft content is unavailable")
        if expected_revision != record.revision:
            raise CommunicationStyleError(
                "Communication-style draft changed; reload before editing"
            )
        updated_record = put_encrypted_json(
            organization=locked.organization,
            object_uuid=locked.id,
            record_type="communication_style_profile",
            schema_version=target_schema_version,
            value=payload,
            expected_revision=expected_revision,
        )
        if target_schema_version != locked.schema_version:
            locked.content_record = updated_record
            locked.schema_version = target_schema_version
            locked.save(update_fields=("schema_version",))
        append_event(
            organization=locked.organization,
            actor_uuid=actor.id,
            action_code="communication_style.draft_updated",
            object_type="communication_style_version",
            object_uuid=locked.id,
            result_code="SUCCESS",
        )
        locked.refresh_from_db()
        return locked


def _mark_utterance_plans_for_styles(
    style_ids: list[uuid.UUID],
    *,
    revoked: bool,
    reason_code: str,
) -> int:
    if not style_ids:
        return 0
    from apps.simulations.models import (
        SyntheticUtterancePlan,
        SyntheticUtterancePlanState,
    )

    target = SyntheticUtterancePlanState.REVOKED if revoked else SyntheticUtterancePlanState.STALE
    states = (
        {
            SyntheticUtterancePlanState.CURRENT,
            SyntheticUtterancePlanState.STALE,
        }
        if revoked
        else {SyntheticUtterancePlanState.CURRENT}
    )
    with transaction.atomic():
        plans = SyntheticUtterancePlan.objects.filter(
            communication_style_version_id__in=style_ids,
            state__in=states,
        )
        record_ids = list(
            plans.exclude(content_record_id=None).values_list("content_record_id", flat=True)
        )
        update_values: dict[str, Any] = {
            "state": target,
            "stale_reason_code": reason_code,
        }
        if revoked:
            update_values["content_record"] = None
        updated = plans.update(**update_values)
        if revoked and record_ids:
            VaultRecord.objects.filter(id__in=record_ids).delete()
        return updated


def publish_communication_style_version(
    version: CommunicationStyleProfileVersion,
    *,
    reviewer: User,
) -> CommunicationStyleProfileVersion:
    if not user_can_access_recipient(
        reviewer, version.style_profile.recipient, "synthetic_speech.manage"
    ):
        raise CommunicationStyleError(
            "Reviewer is not authorized to publish communication-style profiles"
        )
    with transaction.atomic():
        locked = (
            CommunicationStyleProfileVersion.objects.select_for_update()
            .select_related(
                "organization",
                "style_profile__recipient",
                "source_profile_version",
                "consent_grant",
                "content_record",
            )
            .get(id=version.id)
        )
        if locked.state != CommunicationStyleState.DRAFT:
            raise CommunicationStyleError(
                "Only a draft communication-style version may be published"
            )
        if not locked.organization.synthetic_speech_enabled:
            raise CommunicationStyleError("Organization synthetic-speech presentation is disabled")
        if locked.source_profile_version.state != ProfileState.PUBLISHED:
            raise CommunicationStyleError("The exact source profile must remain published")
        if communication_style_safety_conflicts(locked.source_profile_version):
            raise CommunicationStyleError("Safety-relevant source conflicts block publication")
        try:
            require_effective_consent(
                locked.organization,
                subject_uuid=locked.style_profile.recipient_id,
                purpose=(ConsentPurpose.NON_IDENTIFYING_SYNTHETIC_SPEECH_PRESENTATION),
                grant_id=locked.consent_grant_id,
                lock=True,
            )
        except ConsentUnavailableError as exc:
            raise CommunicationStyleError(
                "The exact synthetic-speech presentation consent is unavailable"
            ) from exc
        _require_synthetic_speech_collection_scope(locked.consent_grant)
        payload = communication_style_payload(locked)
        if not payload["may_use_in_simulation"]:
            raise CommunicationStyleError(
                "The communication-style profile is not approved for simulation use"
            )
        published_at = timezone.now()
        superseded_ids = list(
            CommunicationStyleProfileVersion.objects.filter(
                style_profile=locked.style_profile,
                state=CommunicationStyleState.PUBLISHED,
            )
            .exclude(id=locked.id)
            .values_list("id", flat=True)
        )
        CommunicationStyleProfileVersion.objects.filter(id__in=superseded_ids).update(
            state=CommunicationStyleState.SUPERSEDED
        )
        CommunicationStyleProfileVersion.objects.filter(id=locked.id).update(
            state=CommunicationStyleState.PUBLISHED,
            reviewed_by=reviewer,
            published_at=published_at,
        )
        _mark_utterance_plans_for_styles(
            superseded_ids,
            revoked=False,
            reason_code="COMMUNICATION_STYLE_SUPERSEDED",
        )
        append_event(
            organization=locked.organization,
            actor_uuid=reviewer.id,
            action_code="communication_style.published",
            object_type="communication_style_version",
            object_uuid=locked.id,
            result_code="SUCCESS",
        )
        locked.refresh_from_db()
        return locked


def _retire_communication_styles(
    versions: list[CommunicationStyleProfileVersion],
    *,
    actor_uuid: uuid.UUID,
    revoked: bool,
    reason_code: str,
    erase_style_content: bool = False,
) -> int:
    if not versions:
        return 0
    style_ids = [item.id for item in versions]
    target = CommunicationStyleState.REVOKED if revoked else CommunicationStyleState.SUPERSEDED
    update: dict[str, Any] = {"state": target}
    if revoked:
        update["revoked_at"] = timezone.now()
    if erase_style_content and not revoked:
        raise CommunicationStyleError(
            "Communication-style content may be erased only during revocation"
        )
    with transaction.atomic():
        CommunicationStyleProfileVersion.objects.filter(id__in=style_ids).update(**update)
        _mark_utterance_plans_for_styles(
            style_ids,
            revoked=revoked,
            reason_code=reason_code,
        )
        if erase_style_content:
            record_ids = [
                item.content_record_id for item in versions if item.content_record_id is not None
            ]
            if record_ids:
                records = {
                    record.id: record for record in VaultRecord.objects.filter(id__in=record_ids)
                }
                if len(records) != len(set(record_ids)):
                    raise VaultIntegrityError(
                        "Communication-style encrypted content is unavailable"
                    )
                for item in versions:
                    if item.content_record_id is None:
                        continue
                    record = records[item.content_record_id]
                    if (
                        record.organization_id != item.organization_id
                        or record.object_uuid != item.id
                        or record.record_type != "communication_style_profile"
                        or record.schema_version != item.schema_version
                    ):
                        raise VaultIntegrityError(
                            "Communication-style encrypted-record linkage is invalid"
                        )
                CommunicationStyleProfileVersion.objects.filter(id__in=style_ids).update(
                    content_record=None
                )
                VaultRecord.objects.filter(id__in=record_ids).delete()
        for item in versions:
            append_event(
                organization=item.organization,
                actor_uuid=actor_uuid,
                action_code=(
                    "communication_style.revoked" if revoked else "communication_style.superseded"
                ),
                object_type="communication_style_version",
                object_uuid=item.id,
                result_code="SUCCESS",
            )
    return len(style_ids)


def stale_communication_styles_for_profile_change(
    profile: ProfileVersion,
    *,
    actor_uuid: uuid.UUID,
) -> int:
    versions = list(
        CommunicationStyleProfileVersion.objects.filter(
            organization=profile.organization,
            style_profile__recipient=profile.recipient,
            state=CommunicationStyleState.PUBLISHED,
        )
        .exclude(source_profile_version=profile)
        .select_related("organization")
    )
    return _retire_communication_styles(
        versions,
        actor_uuid=actor_uuid,
        revoked=False,
        reason_code="SOURCE_PROFILE_SUPERSEDED",
    )


def revoke_communication_styles_for_profile(
    profile: ProfileVersion,
    *,
    actor_uuid: uuid.UUID,
) -> int:
    versions = list(
        CommunicationStyleProfileVersion.objects.filter(
            source_profile_version=profile,
        ).select_related("organization", "content_record")
    )
    return _retire_communication_styles(
        versions,
        actor_uuid=actor_uuid,
        revoked=True,
        reason_code="SOURCE_PROFILE_REVOKED",
        erase_style_content=True,
    )


def revoke_communication_styles_for_consent(
    consent_grant: ConsentGrant,
    *,
    actor_uuid: uuid.UUID,
) -> int:
    versions = list(
        CommunicationStyleProfileVersion.objects.filter(
            consent_grant=consent_grant,
        ).select_related("organization", "content_record")
    )
    return _retire_communication_styles(
        versions,
        actor_uuid=actor_uuid,
        revoked=True,
        reason_code="PRESENTATION_CONSENT_REVOKED",
        erase_style_content=True,
    )


def profile_item_payload(item: ProfileItem) -> dict[str, Any]:
    """Return a schema-valid profile item bound to its exact parent row."""
    payload = decrypt_linked_json(
        item.content_record,
        organization_id=item.organization_id,
        object_uuid=item.id,
        record_type="profile_item",
        schema_version=item.schema_version,
        schema_name="profile_source_item",
    )
    if (
        not isinstance(payload, dict)
        or payload.get("item_id") != str(item.id)
        or payload.get("dimension") != item.dimension
        or payload.get("source_label") != item.source_label
        or payload.get("verification_status") != item.verification_status
        or payload.get("reviewer_pseudonymous_id")
        != (str(item.reviewer_id) if item.reviewer_id else None)
        or payload.get("conflict_group") != (item.conflict_group or None)
        or payload.get("scenario_use_allowed") is not item.may_use_for_scenarios
        or (
            payload.get("source_date") is not None
            and payload.get("source_date") != item.source_date.isoformat()
        )
        or payload.get("review_due_at")
        != (f"{item.review_by.isoformat()}T00:00:00Z" if item.review_by else None)
    ):
        raise VaultIntegrityError("Encrypted profile item is invalid")
    return cast(dict[str, Any], payload)


def routine_media_bytes(interaction: RoutineInteraction) -> bytes:
    """Return media only when its ciphertext is bound to this interaction."""
    record = interaction.media_record
    if record is None:
        raise VaultIntegrityError("Routine media is unavailable")
    return decrypt_linked_bytes(
        record,
        organization_id=interaction.organization_id,
        object_uuid=interaction.id,
        record_type="routine_media",
        schema_version="1.0",
        storage_kind=VaultRecord.StorageKind.FILE,
    )


def routine_annotation_payload(interaction: RoutineInteraction) -> dict[str, Any]:
    """Return a schema-valid annotation bound to its exact interaction."""
    record = interaction.annotation_record
    if record is None:
        raise VaultIntegrityError("Routine annotation is unavailable")
    payload = decrypt_linked_json(
        record,
        organization_id=interaction.organization_id,
        object_uuid=interaction.id,
        record_type="routine_annotation",
        schema_version="1.0",
        schema_name="routine_interaction_annotation",
    )
    if (
        not isinstance(payload, dict)
        or payload.get("annotation_id") != str(interaction.id)
        or payload.get("organization_id") != str(interaction.organization_id)
        or payload.get("recipient_pseudonymous_id") != str(interaction.recipient_id)
    ):
        raise VaultIntegrityError("Encrypted routine annotation is invalid")
    return cast(dict[str, Any], payload)


def add_profile_item(
    profile: ProfileVersion,
    *,
    actor: User,
    contribution_consent_grant: ConsentGrant | uuid.UUID | None = None,
    dimension: str,
    source_label: str,
    source_date: Any,
    review_by: Any | None = None,
    content: str,
    source_reference: str,
    applicable_context: str = "",
    conflict_group: str = "",
    may_use_for_scenarios: bool = True,
    reviewer: User | None = None,
    verification_status: str = "PENDING",
) -> ProfileItem:
    require_user_recipient_access(actor, profile.recipient, "profile.create")
    active_roles = set(
        actor.memberships.filter(
            organization=profile.organization,
            status=MembershipStatus.ACTIVE,
        ).values_list("role", flat=True)
    )
    scoped_roles = {Role.FAMILY_CONTRIBUTOR, Role.RECIPIENT}
    if active_roles and active_roles <= scoped_roles:
        allowed_sources = set()
        if Role.FAMILY_CONTRIBUTOR in active_roles:
            allowed_sources.add(SourceLabel.FAMILY_REPORTED)
        if Role.RECIPIENT in active_roles:
            allowed_sources.add(SourceLabel.RECIPIENT_REPORTED)
        if source_label not in allowed_sources:
            raise ValidationError(
                "Recipient and family contributors must use their own truthful report source label"
            )
    if reviewer is not None:
        if reviewer.id == actor.id:
            raise ValidationError("A profile contributor cannot review their own item")
        if not user_can_access_recipient(
            reviewer,
            profile.recipient,
            "profile.publish",
        ):
            raise ValidationError("Profile reviewer is not authorized for this care recipient")
    if (
        verification_status
        in {
            VerificationStatus.VERIFIED,
            VerificationStatus.REJECTED,
        }
        and reviewer is None
    ):
        raise ValidationError("Verified or rejected items require an independent reviewer")
    if not content.strip() or len(content) > 4000:
        raise ValidationError("Profile content must contain 1 to 4,000 characters")
    if not source_reference.strip():
        raise ValidationError("A source reference is required")
    if source_label == SourceLabel.SPECULATION or verification_status in {
        VerificationStatus.REJECTED,
        VerificationStatus.CONFLICTED,
    }:
        may_use_for_scenarios = False
    if (
        source_label
        in {
            SourceLabel.CLINICAL_OR_CARE_PLAN_FACT,
            SourceLabel.POLICY_OR_SAFETY_RULE,
        }
        and verification_status != VerificationStatus.VERIFIED
    ):
        may_use_for_scenarios = False
    item_id = uuid.uuid4()
    with transaction.atomic():
        locked = (
            ProfileVersion.objects.select_for_update()
            .select_related("recipient")
            .get(id=profile.id)
        )
        require_user_recipient_access(actor, locked.recipient, "profile.create")
        if locked.state != ProfileState.DRAFT:
            raise ProfileTransitionError("Only a draft profile can accept new items")
        selected_grant_id = (
            contribution_consent_grant.id
            if isinstance(contribution_consent_grant, ConsentGrant)
            else contribution_consent_grant
        )
        if locked.contribution_consent_grant_id is None:
            if selected_grant_id is None:
                raise ValidationError(
                    "Select an effective profile-contribution consent grant before "
                    "saving the first item"
                )
            exact_grant_id = selected_grant_id
        else:
            exact_grant_id = locked.contribution_consent_grant_id
            if selected_grant_id is not None and selected_grant_id != exact_grant_id:
                raise ValidationError(
                    "This profile version is already bound to a different consent grant"
                )
        try:
            exact_grant = require_effective_consent(
                locked.organization,
                subject_uuid=locked.recipient_id,
                purpose=ConsentPurpose.PROFILE_CONTRIBUTION,
                grant_id=exact_grant_id,
                lock=True,
            )
        except ConsentUnavailableError as exc:
            raise ValidationError(
                "The exact profile-contribution consent grant is not currently effective"
            ) from exc
        if locked.contribution_consent_grant_id is None:
            locked.contribution_consent_grant = exact_grant
            locked.save(update_fields=("contribution_consent_grant",))
        payload = {
            "schema_version": "1.0",
            "item_id": str(item_id),
            "dimension": dimension,
            "content": content,
            "source_label": source_label,
            "source": source_reference,
            "source_date": source_date.isoformat(),
            "author_pseudonymous_id": str(actor.id),
            "recorded_at": utc_timestamp(timezone.now()),
            "verification_status": verification_status,
            "reviewer_pseudonymous_id": str(reviewer.id) if reviewer else None,
            "applicable_context": applicable_context,
            "review_due_at": f"{review_by.isoformat()}T00:00:00Z" if review_by else None,
            "conflict_group": conflict_group or None,
            "scenario_use_allowed": may_use_for_scenarios,
        }
        validate_schema(payload, "profile_source_item")
        record = put_encrypted_json(
            organization=locked.organization,
            object_uuid=item_id,
            record_type="profile_item",
            schema_version="1.0",
            value=payload,
        )
        item = ProfileItem(
            id=item_id,
            organization=locked.organization,
            profile_version=locked,
            dimension=dimension,
            source_label=source_label,
            source_date=source_date,
            review_by=review_by,
            content_record=record,
            author=actor,
            reviewer=reviewer,
            verification_status=verification_status,
            conflict_group=conflict_group,
            may_use_for_scenarios=may_use_for_scenarios,
        )
        item.full_clean()
        item.save()
        append_event(
            organization=locked.organization,
            actor_uuid=actor.id,
            action_code="profile.item_added",
            object_type="profile_item",
            object_uuid=item.id,
            result_code="SUCCESS",
        )
        return item


def review_profile_item(
    item: ProfileItem,
    *,
    reviewer: User,
    verification_status: str,
    may_use_for_scenarios: bool,
    conflict_group: str = "",
) -> ProfileItem:
    """Atomically align encrypted and relational review metadata."""

    if verification_status not in VerificationStatus.values:
        raise ValidationError("Unknown profile verification decision")
    if reviewer.id == item.author_id:
        raise ValidationError("A profile contributor cannot review their own item")
    if not user_can_access_recipient(
        reviewer,
        item.profile_version.recipient,
        "profile.publish",
    ):
        raise ValidationError("Profile reviewer is not authorized for this care recipient")
    if (
        verification_status
        in {
            VerificationStatus.REJECTED,
            VerificationStatus.CONFLICTED,
        }
        or item.source_label == SourceLabel.SPECULATION
    ):
        may_use_for_scenarios = False
    if (
        item.source_label
        in {
            SourceLabel.CLINICAL_OR_CARE_PLAN_FACT,
            SourceLabel.POLICY_OR_SAFETY_RULE,
        }
        and verification_status != VerificationStatus.VERIFIED
    ):
        may_use_for_scenarios = False
    normalized_conflict = conflict_group.strip()
    if verification_status == VerificationStatus.CONFLICTED and not normalized_conflict:
        raise ValidationError("An unresolved conflict requires a neutral conflict-group code")
    with transaction.atomic():
        locked = (
            ProfileItem.objects.select_for_update()
            .select_related("profile_version__recipient", "content_record", "organization")
            .get(id=item.id)
        )
        if locked.profile_version.state not in {
            ProfileState.DRAFT,
            ProfileState.UNDER_REVIEW,
        }:
            raise ValidationError("Only draft or review-stage items can be reviewed")
        if reviewer.id == locked.author_id:
            raise ValidationError("A profile contributor cannot review their own item")
        if not user_can_access_recipient(
            reviewer,
            locked.profile_version.recipient,
            "profile.publish",
        ):
            raise ValidationError("Profile reviewer is not authorized for this care recipient")
        payload = profile_item_payload(locked)
        payload["verification_status"] = verification_status
        payload["reviewer_pseudonymous_id"] = str(reviewer.id)
        payload["conflict_group"] = normalized_conflict or None
        payload["scenario_use_allowed"] = may_use_for_scenarios
        validate_schema(payload, "profile_source_item")
        put_encrypted_json(
            organization=locked.organization,
            object_uuid=locked.id,
            record_type="profile_item",
            schema_version=locked.schema_version,
            value=payload,
            expected_revision=locked.content_record.revision,
        )
        ProfileItem.objects.filter(id=locked.id).update(
            verification_status=verification_status,
            reviewer=reviewer,
            conflict_group=normalized_conflict,
            may_use_for_scenarios=may_use_for_scenarios,
        )
        locked.refresh_from_db()
        locked.full_clean()
        append_event(
            organization=locked.organization,
            actor_uuid=reviewer.id,
            action_code="profile.item_reviewed",
            object_type="profile_item",
            object_uuid=locked.id,
            result_code="SUCCESS",
        )
        return locked


def transition_profile(profile: ProfileVersion, target: str, *, actor: User) -> ProfileVersion:
    if not user_can_access_recipient(actor, profile.recipient, "profile.publish"):
        raise ProfileTransitionError(
            "Actor is not authorized to review this care recipient's profile"
        )
    with transaction.atomic():
        if target == ProfileState.PUBLISHED:
            CareRecipient.objects.select_for_update().get(
                id=profile.recipient_id,
                organization_id=profile.organization_id,
            )
        locked = (
            ProfileVersion.objects.select_for_update()
            .select_related("recipient", "contribution_consent_grant")
            .get(id=profile.id)
        )
        if not user_can_access_recipient(actor, locked.recipient, "profile.publish"):
            raise ProfileTransitionError(
                "Actor is not authorized to review this care recipient's profile"
            )
        if target not in PROFILE_TRANSITIONS.get(locked.state, frozenset()):
            raise ProfileTransitionError(
                f"Profile transition {locked.state} -> {target} is not allowed"
            )
        if target == ProfileState.PUBLISHED:
            if locked.contribution_consent_grant_id is None:
                raise ProfileTransitionError(
                    "Publication requires the profile version's exact contribution consent grant"
                )
            try:
                require_effective_consent(
                    locked.organization,
                    subject_uuid=locked.recipient_id,
                    purpose=ConsentPurpose.PROFILE_CONTRIBUTION,
                    grant_id=locked.contribution_consent_grant_id,
                    lock=True,
                )
            except ConsentUnavailableError as exc:
                raise ProfileTransitionError(
                    "The profile version's exact contribution consent grant is not "
                    "currently effective"
                ) from exc
            items = list(locked.items.all())
            if not items:
                raise ProfileTransitionError("An empty profile cannot be published")
            unresolved_safety_groups = {
                item.conflict_group
                for item in items
                if item.conflict_group
                and item.dimension
                in {
                    ProfileDimension.SAFETY_CONCERN,
                    ProfileDimension.CARE_PLAN_RULE,
                    ProfileDimension.ESCALATION,
                }
            }
            for group in unresolved_safety_groups:
                if locked.items.filter(conflict_group=group).count() > 1:
                    raise ProfileTransitionError(
                        "Safety-relevant conflicts require resolution before publication"
                    )
            if any(
                item.source_label
                in {
                    SourceLabel.CLINICAL_OR_CARE_PLAN_FACT,
                    SourceLabel.POLICY_OR_SAFETY_RULE,
                }
                and item.may_use_for_scenarios
                and (
                    item.reviewer_id is None
                    or item.verification_status != VerificationStatus.VERIFIED
                )
                for item in items
            ):
                raise ProfileTransitionError("Facts and safety rules require source review")
            if any(
                item.verification_status
                in {VerificationStatus.VERIFIED, VerificationStatus.REJECTED}
                and (item.reviewer_id is None or item.reviewer_id == item.author_id)
                for item in items
            ):
                raise ProfileTransitionError(
                    "Verified and rejected facts require an independent reviewer"
                )
            if any(
                item.verification_status
                in {VerificationStatus.REJECTED, VerificationStatus.CONFLICTED}
                and item.may_use_for_scenarios
                for item in items
            ):
                raise ProfileTransitionError(
                    "Rejected and conflicted facts must remain excluded from scenarios"
                )
            published_at = timezone.now()
            prior_profile_id = (
                ProfileVersion.objects.filter(
                    recipient=locked.recipient, state=ProfileState.PUBLISHED
                )
                .exclude(id=locked.id)
                .values_list("id", flat=True)
                .first()
            )
            profile_document = {
                "schema_version": locked.schema_version,
                "profile_id": str(locked.id),
                "organization_id": str(locked.organization_id),
                "recipient_pseudonymous_id": str(locked.recipient_id),
                "profile_version": locked.version_number,
                "state": ProfileState.PUBLISHED,
                "title": f"Care Recipient Behavioural Profile {locked.recipient.display_code}",
                "items": [
                    profile_item_payload(item)
                    for item in locked.items.select_related("content_record").order_by("id")
                ],
                "created_at": utc_timestamp(locked.created_at),
                "published_at": utc_timestamp(published_at),
                "supersedes_profile_id": (str(prior_profile_id) if prior_profile_id else None),
                "human_review": {
                    "reviewer_pseudonymous_id": str(actor.id),
                    "reviewed_at": utc_timestamp(published_at),
                    "limitations_acknowledged": True,
                    "conflicts_resolved": True,
                },
                "immutable": True,
            }
            validate_schema(profile_document, "care_recipient_profile")
            prior = ProfileVersion.objects.filter(
                recipient=locked.recipient, state=ProfileState.PUBLISHED
            ).exclude(id=locked.id)
            prior.update(state=ProfileState.SUPERSEDED)
            ProfileVersion.objects.filter(id=locked.id).update(
                state=ProfileState.PUBLISHED,
                reviewed_by=actor,
                published_at=published_at,
            )
        elif target == ProfileState.REVOKED:
            ProfileVersion.objects.filter(id=locked.id).update(
                state=target, revoked_at=timezone.now()
            )
        else:
            ProfileVersion.objects.filter(id=locked.id).update(state=target)
        locked.refresh_from_db()
        append_event(
            organization=locked.organization,
            actor_uuid=actor.id,
            action_code=f"profile.{target.lower()}",
            object_type="profile_version",
            object_uuid=locked.id,
            result_code="SUCCESS",
        )
        if target == ProfileState.PUBLISHED:
            from apps.workforce.services import stale_readiness_for_profile_change

            stale_readiness_for_profile_change(locked)
            stale_communication_styles_for_profile_change(
                locked,
                actor_uuid=actor.id,
            )
        elif target == ProfileState.REVOKED:
            revoke_communication_styles_for_profile(
                locked,
                actor_uuid=actor.id,
            )
        return locked


def _copy_profile_item_to_draft(
    source: ProfileItem,
    draft: ProfileVersion,
    *,
    actor: User,
) -> ProfileItem:
    """Copy reviewed provenance without re-attributing it to the revising actor."""

    source_payload = profile_item_payload(source)
    item_id = uuid.uuid4()
    payload = deepcopy(source_payload)
    payload["item_id"] = str(item_id)
    validate_schema(payload, "profile_source_item")
    record = put_encrypted_json(
        organization=draft.organization,
        object_uuid=item_id,
        record_type="profile_item",
        schema_version=source.schema_version,
        value=payload,
    )
    copied = ProfileItem(
        id=item_id,
        organization=draft.organization,
        profile_version=draft,
        schema_version=source.schema_version,
        dimension=source.dimension,
        source_label=source.source_label,
        verification_status=source.verification_status,
        author=source.author,
        reviewer=source.reviewer,
        source_date=source.source_date,
        review_by=source.review_by,
        conflict_group=source.conflict_group,
        may_use_for_scenarios=source.may_use_for_scenarios,
        content_record=record,
    )
    copied.full_clean()
    copied.save()
    append_event(
        organization=draft.organization,
        actor_uuid=actor.id,
        action_code="profile.item_copied",
        object_type="profile_item",
        object_uuid=copied.id,
        result_code="SUCCESS",
    )
    return copied


def draft_from_published(
    profile: ProfileVersion,
    *,
    actor: User,
    contribution_consent_grant: ConsentGrant | uuid.UUID | None,
) -> ProfileVersion:
    if profile.state != ProfileState.PUBLISHED:
        raise ProfileTransitionError("Only a published profile can be revised")
    if not user_can_access_recipient(actor, profile.recipient, "profile.create"):
        raise ProfileTransitionError(
            "Actor is not authorized to revise this care recipient's profile"
        )
    with transaction.atomic():
        recipient = CareRecipient.objects.select_for_update().get(id=profile.recipient_id)
        if not user_can_access_recipient(actor, recipient, "profile.create"):
            raise ProfileTransitionError(
                "Actor is not authorized to revise this care recipient's profile"
            )
        locked_profile = (
            ProfileVersion.objects.select_for_update()
            .select_related("organization", "recipient", "contribution_consent_grant")
            .get(id=profile.id)
        )
        if locked_profile.state != ProfileState.PUBLISHED:
            raise ProfileTransitionError("Only a currently published profile can be revised")
        selected_grant_id = (
            contribution_consent_grant.id
            if isinstance(contribution_consent_grant, ConsentGrant)
            else contribution_consent_grant
        )
        if selected_grant_id is None:
            raise ProfileTransitionError(
                "Choose a new effective profile-contribution grant for this revision"
            )
        if selected_grant_id == locked_profile.contribution_consent_grant_id:
            raise ProfileTransitionError(
                "A revision requires an explicit replacement contribution grant"
            )
        try:
            exact_contribution_grant = require_effective_consent(
                locked_profile.organization,
                subject_uuid=locked_profile.recipient_id,
                purpose=ConsentPurpose.PROFILE_CONTRIBUTION,
                grant_id=selected_grant_id,
                lock=True,
                required_collections=(ConsentCollectionType.STRUCTURED_PROFILE,),
            )
        except ConsentUnavailableError as exc:
            raise ProfileTransitionError(
                "The selected replacement contribution grant is not currently effective"
            ) from exc
        current_draft = (
            ProfileVersion.objects.filter(
                recipient=locked_profile.recipient,
                state__in={ProfileState.DRAFT, ProfileState.UNDER_REVIEW},
                version_number__gt=locked_profile.version_number,
            )
            .order_by("version_number")
            .first()
        )
        if current_draft is not None:
            if current_draft.contribution_consent_grant_id != exact_contribution_grant.id:
                raise ProfileTransitionError(
                    "A newer revision already exists with a different consent grant"
                )
            return current_draft
        version = (
            ProfileVersion.objects.filter(recipient=profile.recipient)
            .order_by("-version_number")
            .values_list("version_number", flat=True)
            .first()
            or 0
        ) + 1
        draft = ProfileVersion.objects.create(
            organization=locked_profile.organization,
            recipient=locked_profile.recipient,
            contribution_consent_grant=exact_contribution_grant,
            version_number=version,
            created_by=actor,
        )
        for source in locked_profile.items.select_related("content_record").order_by(
            "created_at", "id"
        ):
            _copy_profile_item_to_draft(source, draft, actor=actor)
        published_style = (
            CommunicationStyleProfileVersion.objects.select_related(
                "consent_grant",
                "content_record",
                "style_profile",
            )
            .filter(
                source_profile_version=locked_profile,
                state=CommunicationStyleState.PUBLISHED,
            )
            .first()
        )
        if published_style is not None:
            try:
                exact_grant = require_effective_consent(
                    locked_profile.organization,
                    subject_uuid=locked_profile.recipient_id,
                    purpose=(ConsentPurpose.NON_IDENTIFYING_SYNTHETIC_SPEECH_PRESENTATION),
                    grant_id=published_style.consent_grant_id,
                    lock=True,
                )
            except ConsentUnavailableError as exc:
                raise ProfileTransitionError(
                    "The published communication style cannot be copied because its "
                    "exact presentation consent is unavailable"
                ) from exc
            _require_synthetic_speech_collection_scope(exact_grant)
            style_document = communication_style_payload(published_style)
            target_schema_version = published_style.schema_version
            if published_style.schema_version == "1.0":
                # A profile revision is also the operational, non-destructive
                # draft-upgrade path for historical communication styles. The
                # free-text observation is never converted into a presentation
                # pattern: the new structured field starts at the safe ``NONE``
                # setting and receives its own copied provenance record.
                target_schema_version = COMMUNICATION_STYLE_SCHEMA_VERSION
                style_document = communication_style_edit_projection(style_document)
                style_document["characteristic_provenance"][
                    "unfinished_sentence_presentation_mode"
                ]["reviewer_pseudonymous_id"] = str(actor.id)
            _create_communication_style_version_locked(
                draft,
                actor=actor,
                consent_grant=exact_grant,
                document=style_document,
                schema_version=target_schema_version,
                attribution_mode=COMMUNICATION_ATTRIBUTION_PRESERVE_REVIEWED,
            )
        return draft


def _validate_media_signature(content_type: str, filename: str, payload: bytes) -> None:
    rules = FORMAT_RULES.get(content_type)
    if rules is None:
        raise ValidationError("Unsupported media content type")
    extensions, signatures, minimum_container_bytes = rules
    name = PurePath(filename).name
    if name != filename or "/" in filename or "\\" in filename:
        raise ValidationError("Client file paths are not accepted")
    extension = PurePath(name).suffix.lower()
    if extension not in extensions:
        raise ValidationError("Media extension does not match the declared type")
    if len(payload) < minimum_container_bytes:
        raise ValidationError("Media container is truncated")
    if content_type.endswith("mp4"):
        valid = len(payload) >= 12 and payload[4:8] in signatures
    else:
        valid = any(payload.startswith(signature) for signature in signatures)
    if not valid:
        raise ValidationError("Media signature does not match the declared type")
    forbidden_prefixes = (
        b"PK\x03\x04",
        b"MZ",
        b"<!DOCTYPE",
        b"<html",
        b"<script",
        b"<svg",
        b"\x7fELF",
    )
    if payload.lstrip().startswith(forbidden_prefixes):
        raise ValidationError("Disallowed file signature")


def create_routine_interaction(
    recipient: CareRecipient,
    *,
    actor: User,
    context: str,
    capture_mode: str = RoutineCaptureMode.MANUAL_ONLY,
    recording_consent_grant: ConsentGrant | uuid.UUID | None = None,
) -> RoutineInteraction:
    """Create a manual record by default; bind exact consent for deliberate capture."""

    require_user_recipient_access(actor, recipient, "profile.create")
    if context not in RoutineContext.values:
        raise ValidationError("Choose a supported non-intimate routine context")
    if capture_mode not in {
        RoutineCaptureMode.MANUAL_ONLY,
        RoutineCaptureMode.AUDIO_RECORDING,
        RoutineCaptureMode.VIDEO_RECORDING,
    }:
        raise ValidationError("Choose manual-only, audio-only, or deliberate video capture")
    selected_grant_id = (
        recording_consent_grant.id
        if isinstance(recording_consent_grant, ConsentGrant)
        else recording_consent_grant
    )
    if capture_mode == RoutineCaptureMode.MANUAL_ONLY:
        if selected_grant_id is not None:
            raise ValidationError("Manual-only records cannot bind recording consent")
    else:
        require_user_recipient_access(actor, recipient, "recording.manage")
        if not settings.ROUTINE_RECORDING_ENABLED or not recipient.organization.recording_enabled:
            raise ValidationError(
                "Optional recording is disabled; use complete manual structured annotation"
            )
        if selected_grant_id is None:
            raise ValidationError("Select an effective purpose-specific recording grant")
    with transaction.atomic():
        locked_recipient = CareRecipient.objects.select_for_update().get(id=recipient.id)
        require_user_recipient_access(actor, locked_recipient, "profile.create")
        exact_grant = None
        if capture_mode != RoutineCaptureMode.MANUAL_ONLY:
            require_user_recipient_access(actor, locked_recipient, "recording.manage")
            if (
                not settings.ROUTINE_RECORDING_ENABLED
                or not locked_recipient.organization.recording_enabled
            ):
                raise ValidationError(
                    "Optional recording is disabled; use complete manual structured annotation"
                )
            required_collection = (
                ConsentCollectionType.AUDIO_MEDIA
                if capture_mode == RoutineCaptureMode.AUDIO_RECORDING
                else ConsentCollectionType.VIDEO_MEDIA
            )
            try:
                exact_grant = require_effective_consent(
                    locked_recipient.organization,
                    subject_uuid=locked_recipient.id,
                    purpose=ConsentPurpose.ROUTINE_RECORDING,
                    grant_id=selected_grant_id,
                    lock=True,
                    required_collections=(required_collection,),
                )
            except ConsentUnavailableError as exc:
                raise ValidationError(
                    "The exact recording grant is unavailable or does not cover this media type"
                ) from exc
        interaction = RoutineInteraction(
            organization=locked_recipient.organization,
            recipient=locked_recipient,
            context=context,
            capture_mode=capture_mode,
            consent_grant=exact_grant,
            created_by=actor,
        )
        interaction.full_clean()
        interaction.save()
        append_event(
            organization=locked_recipient.organization,
            actor_uuid=actor.id,
            action_code="routine.interaction_created",
            object_type="routine_interaction",
            object_uuid=interaction.id,
            result_code="SUCCESS",
        )
        return interaction


def capture_allowed(interaction: RoutineInteraction) -> tuple[bool, str]:
    if interaction.capture_mode == RoutineCaptureMode.MANUAL_ONLY:
        return False, "This interaction was deliberately created as manual annotation only"
    if interaction.capture_mode == RoutineCaptureMode.LEGACY_UNCLASSIFIED:
        return False, "This historical interaction has no safely established capture mode"
    if not settings.ROUTINE_RECORDING_ENABLED:
        return False, "Global recording feature is disabled"
    if not interaction.organization.recording_enabled:
        return False, "Organization recording feature is disabled"
    grant = interaction.consent_grant
    now = timezone.now()
    if (
        grant is None
        or grant.organization_id != interaction.organization_id
        or grant.status != ConsentState.ACTIVE
        or grant.authority_status != AuthorityStatus.ACCEPTED
        or grant.purpose != ConsentPurpose.ROUTINE_RECORDING
        or grant.subject_uuid != interaction.recipient_id
        or grant.effective_at is None
        or grant.effective_at > now
        or (grant.expires_at is not None and grant.expires_at <= now)
    ):
        return False, "Active purpose-specific recording consent is required"
    required_collection = (
        ConsentCollectionType.AUDIO_MEDIA
        if interaction.capture_mode == RoutineCaptureMode.AUDIO_RECORDING
        else ConsentCollectionType.VIDEO_MEDIA
    )
    try:
        require_effective_consent(
            interaction.organization,
            subject_uuid=interaction.recipient_id,
            purpose=ConsentPurpose.ROUTINE_RECORDING,
            grant_id=grant.id,
            required_collections=(required_collection,),
        )
    except ConsentUnavailableError:
        return False, "Recording consent does not cover the selected media type"
    return True, "Recording gates satisfied"


def store_routine_media(
    interaction: RoutineInteraction,
    *,
    actor: User,
    payload: bytes,
    content_type: str,
    filename: str,
    declared_duration_seconds: int,
    disclosure_visible: bool,
    subject_willing: bool,
    context_appropriate: bool,
    third_parties_authorized: bool,
    no_provocation: bool,
) -> RoutineInteraction:
    require_user_recipient_access(
        actor,
        interaction.recipient,
        "recording.manage",
    )
    allowed, reason = capture_allowed(interaction)
    if not allowed:
        raise ValidationError(reason)
    if interaction.context not in RoutineContext.values:
        raise ValidationError("Prohibited or unknown routine context")
    if not all(
        (
            disclosure_visible,
            subject_willing,
            context_appropriate,
            third_parties_authorized,
            no_provocation,
        )
    ):
        raise ValidationError("All recording safeguards must be affirmed")
    if not 1 <= declared_duration_seconds <= 120:
        raise ValidationError("Declared duration must be between 1 and 120 seconds")
    if not payload or len(payload) > settings.MAX_ROUTINE_UPLOAD_BYTES:
        raise ValidationError("Media must be between 1 byte and 15 MiB")
    _validate_media_signature(content_type, filename, payload)
    if (
        interaction.capture_mode == RoutineCaptureMode.AUDIO_RECORDING
        and not content_type.startswith("audio/")
    ):
        raise ValidationError("This interaction permits audio media only")
    if (
        interaction.capture_mode == RoutineCaptureMode.VIDEO_RECORDING
        and not content_type.startswith("video/")
    ):
        raise ValidationError("This interaction permits deliberately selected video media only")
    created_record: VaultRecord | None = None
    try:
        with transaction.atomic():
            locked = (
                RoutineInteraction.objects.select_for_update()
                .select_related("organization", "recipient")
                .get(id=interaction.id)
            )
            require_user_recipient_access(
                actor,
                locked.recipient,
                "recording.manage",
            )
            organization = Organization.objects.select_for_update().get(id=locked.organization_id)
            if not settings.ROUTINE_RECORDING_ENABLED or not organization.recording_enabled:
                raise ValidationError("Recording was disabled before media finalization")
            if locked.media_record_id:
                raise ValidationError("Routine media has already been finalized")
            if locked.consent_grant_id is None:
                raise ValidationError("Active purpose-specific recording consent is required")
            required_collection = (
                ConsentCollectionType.AUDIO_MEDIA
                if locked.capture_mode == RoutineCaptureMode.AUDIO_RECORDING
                else ConsentCollectionType.VIDEO_MEDIA
            )
            try:
                require_effective_consent(
                    organization,
                    subject_uuid=locked.recipient_id,
                    purpose=ConsentPurpose.ROUTINE_RECORDING,
                    grant_id=locked.consent_grant_id,
                    lock=True,
                    required_collections=(required_collection,),
                )
            except ConsentUnavailableError as exc:
                raise ValidationError("Consent changed before media finalization") from exc
            now = timezone.now()
            created_record = put_encrypted_file(
                organization=organization,
                object_uuid=locked.id,
                record_type="routine_media",
                schema_version="1.0",
                plaintext=payload,
            )
            locked.media_record = created_record
            locked.media_content_type = content_type
            locked.declared_duration_seconds = declared_duration_seconds
            locked.uploaded_at = now
            locked.media_expires_at = now + timedelta(days=organization.raw_media_retention_days)
            locked.state = InteractionState.MEDIA_RETAINED
            locked.save()
            append_event(
                organization=organization,
                actor_uuid=actor.id,
                action_code="routine.media_stored",
                object_type="routine_interaction",
                object_uuid=locked.id,
                result_code="SUCCESS",
            )
            return locked
    except BaseException:
        # The file write necessarily precedes the outer metadata commit. If a
        # later metadata or audit write rolls the transaction back, remove the
        # now-unreferenced ciphertext rather than leaving an orphan.
        if created_record is not None:
            destination = safe_vault_path(
                created_record.organization_id, created_record.storage_name
            )
            try:
                destination.unlink(missing_ok=True)
            except OSError as cleanup_error:
                raise VaultError("Uncommitted encrypted media cleanup failed") from cleanup_error
        raise


def annotate_interaction(
    interaction: RoutineInteraction,
    *,
    actor: User,
    annotation: dict[str, Any],
    retention_consent_grant: ConsentGrant | uuid.UUID | None = None,
) -> RoutineInteraction:
    require_user_recipient_access(actor, interaction.recipient, "profile.create")
    required = {
        "routine",
        "preceding_event",
        "request_made",
        "observed_initial_response",
        "routine_source_label",
        "preceding_event_source_label",
        "request_made_source_label",
        "initial_response_source_label",
        "communication_characteristic",
        "communication_observation",
        "communication_source_label",
        "helpful_response_tried",
        "helpful_response_source_label",
        "observed_outcome",
        "observed_outcome_source_label",
        "reported_unhelpful_response",
        "reported_unhelpful_source_label",
        "effectiveness_context",
        "effectiveness_approach",
        "appeared_more_effective",
        "effectiveness_source_label",
    }
    if set(annotation) != required:
        raise ValidationError("Annotation fields are missing or unknown")

    def labeled(text_key: str, label_key: str) -> dict[str, str] | None:
        text = annotation[text_key]
        label = annotation[label_key]
        return {"text": text, "source_label": label} if text and label else None

    selected_grant_id = (
        retention_consent_grant.id
        if isinstance(retention_consent_grant, ConsentGrant)
        else retention_consent_grant
    )
    with transaction.atomic():
        locked = (
            RoutineInteraction.objects.select_for_update()
            .select_related(
                "organization",
                "recipient",
                "retention_consent_grant",
                "annotation_record",
            )
            .get(id=interaction.id)
        )
        require_user_recipient_access(actor, locked.recipient, "profile.create")
        if locked.retention_consent_grant_id is None:
            if selected_grant_id is None:
                raise ValidationError(
                    "Select an effective routine-retention consent grant before saving "
                    "the first annotation"
                )
            exact_grant_id = selected_grant_id
        else:
            exact_grant_id = locked.retention_consent_grant_id
            if selected_grant_id is not None and selected_grant_id != exact_grant_id:
                raise ValidationError(
                    "This routine interaction is already bound to a different "
                    "retention consent grant"
                )
        try:
            exact_grant = require_effective_consent(
                locked.organization,
                subject_uuid=locked.recipient_id,
                purpose=ConsentPurpose.ROUTINE_RETENTION,
                grant_id=exact_grant_id,
                lock=True,
            )
        except ConsentUnavailableError as exc:
            raise ValidationError(
                "The exact routine-retention consent grant is not currently effective"
            ) from exc
        payload = {
            "schema_version": "1.0",
            "annotation_id": str(locked.id),
            "organization_id": str(locked.organization_id),
            "recipient_pseudonymous_id": str(locked.recipient_id),
            "routine": labeled("routine", "routine_source_label"),
            "immediately_preceded_by": labeled("preceding_event", "preceding_event_source_label"),
            "request_made": labeled("request_made", "request_made_source_label"),
            "initial_response": labeled(
                "observed_initial_response", "initial_response_source_label"
            ),
            "communication_characteristics": [
                {
                    "characteristic": annotation["communication_characteristic"],
                    "observation": annotation["communication_observation"],
                    "source_label": annotation["communication_source_label"],
                }
            ],
            "helpful_response_tried": labeled(
                "helpful_response_tried", "helpful_response_source_label"
            ),
            "observed_outcome": labeled("observed_outcome", "observed_outcome_source_label"),
            "previously_reported_unhelpful_response": labeled(
                "reported_unhelpful_response", "reported_unhelpful_source_label"
            ),
            "effectiveness_observations": [
                {
                    "context": annotation["effectiveness_context"],
                    "approach": annotation["effectiveness_approach"],
                    "appeared_more_effective": annotation["appeared_more_effective"],
                    "source_label": annotation["effectiveness_source_label"],
                }
            ],
            "annotator_pseudonymous_id": str(actor.id),
            "observed_at": utc_timestamp(timezone.now()),
            "media_id": str(locked.media_record_id) if locked.media_record_id else None,
        }
        validate_schema(payload, "routine_interaction_annotation")
        record = put_encrypted_json(
            organization=locked.organization,
            object_uuid=locked.id,
            record_type="routine_annotation",
            schema_version="1.0",
            value=payload,
            expected_revision=(
                locked.annotation_record.revision if locked.annotation_record is not None else None
            ),
        )
        if locked.retention_consent_grant_id is None:
            locked.retention_consent_grant = exact_grant
        locked.annotation_record = record
        if locked.state == InteractionState.DRAFT:
            locked.state = InteractionState.ANNOTATED
        locked.save(
            update_fields=(
                "retention_consent_grant",
                "annotation_record",
                "state",
            )
        )
        append_event(
            organization=locked.organization,
            actor_uuid=actor.id,
            action_code="routine.annotated",
            object_type="routine_interaction",
            object_uuid=locked.id,
            result_code="SUCCESS",
        )
        return locked


def read_interaction_annotation(
    interaction: RoutineInteraction,
    *,
    actor: User,
) -> dict[str, Any]:
    """Read one annotation only while its originally bound grant remains effective."""
    require_user_recipient_access(actor, interaction.recipient, "profile.view")
    locked = (
        RoutineInteraction.objects.select_related(
            "organization",
            "recipient",
            "retention_consent_grant",
            "annotation_record",
        )
        .filter(id=interaction.id)
        .first()
    )
    if locked is None or locked.annotation_record is None:
        raise ValidationError("Routine annotation is unavailable")
    require_user_recipient_access(actor, locked.recipient, "profile.view")
    if locked.retention_consent_grant_id is None:
        raise ValidationError("Routine annotation has no bound retention consent grant")
    try:
        require_effective_consent(
            locked.organization,
            subject_uuid=locked.recipient_id,
            purpose=ConsentPurpose.ROUTINE_RETENTION,
            grant_id=locked.retention_consent_grant_id,
        )
    except ConsentUnavailableError as exc:
        raise ValidationError(
            "The exact routine-retention consent grant is not currently effective"
        ) from exc
    return routine_annotation_payload(locked)


def enforce_media_retention(*, at: Any | None = None) -> dict[str, int]:
    now = at or timezone.now()
    deleted = 0
    held = 0
    failures = 0
    pending_ids = list(
        PhysicalFileDeletion.objects.filter(
            area=PhysicalFileDeletionArea.VAULT,
            state=PhysicalFileDeletionState.STAGED,
            operation_uuid__isnull=True,
            data_class=DeletionDataClass.ROUTINE_MEDIA,
        )
        .order_by("created_at", "id")
        .values_list("id", flat=True)[:100]
    )
    for pending_journal_id in pending_ids:
        try:
            finalize_physical_file_deletion(pending_journal_id)
            mark_journal_accounted(pending_journal_id)
            deleted += 1
        except (OSError, ValueError, VaultError):
            failures += 1
    due = RoutineInteraction.objects.filter(
        media_record__isnull=False, media_expires_at__lte=now
    ).select_related("media_record")
    for interaction in due:
        if interaction.hold_until and interaction.hold_until > now:
            held += 1
            continue
        try:
            record = interaction.media_record
            if record is None:
                continue
            prepare_vault_record_deletion(record)
            with transaction.atomic():
                locked = RoutineInteraction.objects.select_for_update().get(
                    id=interaction.id,
                    organization_id=interaction.organization_id,
                    media_record_id=record.id,
                )
                locked.media_record = None
                locked.state = InteractionState.MEDIA_DELETED
                locked.save(update_fields=("media_record", "state"))
                staged_journal_id = stage_vault_record_deletion(
                    record,
                    subject_uuid=locked.recipient_id,
                    data_class=DeletionDataClass.ROUTINE_MEDIA,
                )
            if staged_journal_id is not None:
                finalize_physical_file_deletion(staged_journal_id)
                mark_journal_accounted(staged_journal_id)
            deleted += 1
        except (OSError, ValueError, VaultError):
            failures += 1
    prune_expired_file_deletion_journals(at=now)
    return {"deleted": deleted, "held": held, "failures": failures}
