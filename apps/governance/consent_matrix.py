"""Versioned purpose, subject, collection, and revocation contract for consent."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from django.core.exceptions import ValidationError
from django.utils import timezone

CONSENT_CONTRACT_VERSION = "1.1"

RECIPIENT = "CARE_RECIPIENT"
CANDIDATE = "CARE_WORKER_CANDIDATE"

STRUCTURED_PROFILE = "STRUCTURED_PROFILE"
SYNTHETIC_SPEECH_CHARACTERISTICS = "SYNTHETIC_SPEECH_CHARACTERISTICS"
STRUCTURED_ANNOTATION = "STRUCTURED_ANNOTATION"
AUDIO_MEDIA = "AUDIO_MEDIA"
VIDEO_MEDIA = "VIDEO_MEDIA"
SCENARIO_RECORD = "SCENARIO_RECORD"
SIMULATION_RESPONSE = "SIMULATION_RESPONSE"
ACCOMMODATION_REQUEST = "ACCOMMODATION_REQUEST"
ASSESSMENT_RECORD = "ASSESSMENT_RECORD"
TRAINING_RECORD = "TRAINING_RECORD"
ASSIGNMENT_RECORD = "ASSIGNMENT_RECORD"
OUTCOME_RECORD = "OUTCOME_RECORD"
REDACTED_RESULT_SUMMARY = "REDACTED_RESULT_SUMMARY"
EXPORT_PACKAGE = "EXPORT_PACKAGE"

ALL_COLLECTION_TYPES = frozenset(
    {
        STRUCTURED_PROFILE,
        SYNTHETIC_SPEECH_CHARACTERISTICS,
        STRUCTURED_ANNOTATION,
        AUDIO_MEDIA,
        VIDEO_MEDIA,
        SCENARIO_RECORD,
        SIMULATION_RESPONSE,
        ACCOMMODATION_REQUEST,
        ASSESSMENT_RECORD,
        TRAINING_RECORD,
        ASSIGNMENT_RECORD,
        OUTCOME_RECORD,
        REDACTED_RESULT_SUMMARY,
        EXPORT_PACKAGE,
    }
)


@dataclass(frozen=True)
class PurposeRule:
    required: frozenset[str]
    allowed: frozenset[str]
    required_any: tuple[frozenset[str], ...] = ()
    revocation_effect: str = "BLOCK_FUTURE_USE"


def _rule(
    required: Iterable[str],
    allowed: Iterable[str] | None = None,
    *,
    required_any: tuple[frozenset[str], ...] = (),
    revocation_effect: str = "BLOCK_FUTURE_USE",
) -> PurposeRule:
    required_set = frozenset(required)
    return PurposeRule(
        required=required_set,
        allowed=frozenset(allowed) if allowed is not None else required_set,
        required_any=required_any,
        revocation_effect=revocation_effect,
    )


CONSENT_MATRIX: dict[tuple[str, str], PurposeRule] = {
    ("PROFILE_CONTRIBUTION", RECIPIENT): _rule([STRUCTURED_PROFILE]),
    ("ROUTINE_RECORDING", RECIPIENT): _rule(
        [],
        [AUDIO_MEDIA, VIDEO_MEDIA],
        required_any=(frozenset({AUDIO_MEDIA, VIDEO_MEDIA}),),
        revocation_effect="STOP_CAPTURE_AND_APPLY_MEDIA_RETENTION",
    ),
    ("ROUTINE_RETENTION", RECIPIENT): _rule([STRUCTURED_ANNOTATION]),
    ("NON_IDENTIFYING_SYNTHETIC_SPEECH_PRESENTATION", RECIPIENT): _rule(
        [SYNTHETIC_SPEECH_CHARACTERISTICS],
        revocation_effect="CANCEL_PRESENTATION_PLANS",
    ),
    ("SCENARIO_USE", RECIPIENT): _rule([STRUCTURED_PROFILE, SCENARIO_RECORD]),
    ("SIMULATION", RECIPIENT): _rule([SCENARIO_RECORD]),
    ("CANDIDATE_PARTICIPATION", CANDIDATE): _rule(
        [SIMULATION_RESPONSE],
        [SIMULATION_RESPONSE, ACCOMMODATION_REQUEST],
        revocation_effect="INVALIDATE_UNFINISHED_PARTICIPATION",
    ),
    ("ASSESSMENT_RETENTION", CANDIDATE): _rule(
        [ASSESSMENT_RECORD],
        revocation_effect="BLOCK_REVIEW_EXPORT_AND_SHARING",
    ),
    ("TRAINING", CANDIDATE): _rule([TRAINING_RECORD]),
    ("ASSIGNMENT_SUPPORT", RECIPIENT): _rule(
        [ASSIGNMENT_RECORD],
        [STRUCTURED_PROFILE, ASSIGNMENT_RECORD],
    ),
    ("ASSIGNMENT_SUPPORT", CANDIDATE): _rule(
        [ASSIGNMENT_RECORD],
        [ASSESSMENT_RECORD, TRAINING_RECORD, ASSIGNMENT_RECORD],
    ),
    ("OUTCOME_FOLLOW_UP", RECIPIENT): _rule([OUTCOME_RECORD]),
    ("OUTCOME_FOLLOW_UP", CANDIDATE): _rule([OUTCOME_RECORD]),
    ("RECIPIENT_RESULT_SHARING", RECIPIENT): _rule(
        [REDACTED_RESULT_SUMMARY],
        revocation_effect="EXPIRE_RESULT_ACCESS",
    ),
    ("RECIPIENT_RESULT_SHARING", CANDIDATE): _rule(
        [REDACTED_RESULT_SUMMARY],
        revocation_effect="EXPIRE_RESULT_ACCESS",
    ),
    ("EXPORT", RECIPIENT): _rule([EXPORT_PACKAGE]),
    ("EXPORT", CANDIDATE): _rule([EXPORT_PACKAGE]),
}


def minimum_collections(purpose: str, subject_kind: str) -> list[str]:
    rule = CONSENT_MATRIX.get((purpose, subject_kind))
    if rule is None:
        raise ValidationError("This consent purpose is incompatible with the selected subject")
    selected = set(rule.required)
    for group in rule.required_any:
        selected.add(sorted(group)[0])
    return sorted(selected)


def validate_consent_contract(
    grant: Any,
    *,
    at: Any | None = None,
    expected_subject_kind: str | None = None,
    required_collections: Iterable[str] = (),
    require_effective_dates: bool = False,
) -> PurposeRule:
    """Validate relational consent metadata without decrypting sensitive details."""
    if grant.contract_version != CONSENT_CONTRACT_VERSION:
        raise ValidationError(
            "This legacy consent requires reviewed replacement before further processing"
        )
    if expected_subject_kind is not None and grant.subject_kind != expected_subject_kind:
        raise ValidationError("Consent subject type does not match this processing purpose")
    rule = CONSENT_MATRIX.get((grant.purpose, grant.subject_kind))
    if rule is None:
        raise ValidationError("Consent purpose and subject type are incompatible")
    values = grant.collection_types
    if not isinstance(values, list) or not values or len(values) != len(set(values)):
        raise ValidationError("Consent collections must be a non-empty unique list")
    collections = set(values)
    if not collections.issubset(ALL_COLLECTION_TYPES) or not collections.issubset(rule.allowed):
        raise ValidationError("Consent contains a collection outside its purpose scope")
    if not rule.required.issubset(collections):
        raise ValidationError("Consent is missing a collection required for this purpose")
    if any(not collections.intersection(group) for group in rule.required_any):
        raise ValidationError("Consent is missing a required collection choice")
    requested = set(required_collections)
    if not requested.issubset(collections):
        raise ValidationError("Consent does not authorize the required data collection")
    if grant.expires_at is not None and grant.effective_at is not None:
        if grant.expires_at <= grant.effective_at:
            raise ValidationError("Consent expiry must be later than its effective time")
    if require_effective_dates:
        now = at or timezone.now()
        if grant.effective_at is None or grant.effective_at > now:
            raise ValidationError("Consent is not yet effective")
        if grant.expires_at is not None and grant.expires_at <= now:
            raise ValidationError("Consent has expired")
    return rule
