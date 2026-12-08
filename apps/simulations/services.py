"""Deterministic compiler, state engine, human review, and package signing."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import tempfile
import uuid
from collections import Counter
from datetime import timedelta
from pathlib import Path
from typing import Any, cast

from cryptography.exceptions import InvalidSignature, InvalidTag
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.care_profiles.models import (
    CommunicationStyleProfileVersion,
    CommunicationStyleState,
    FamilyRecipientAccess,
    ProfileState,
    ProfileVersion,
    RecipientSelfAccess,
    SourceLabel,
    VerificationStatus,
)
from apps.care_profiles.services import (
    communication_style_payload,
    communication_style_safety_conflicts,
    profile_item_payload,
)
from apps.governance.audit import append_event
from apps.governance.consent_matrix import REDACTED_RESULT_SUMMARY
from apps.governance.consent_policy import (
    ConsentUnavailableError,
    require_effective_consent,
)
from apps.governance.crypto import (
    VaultIntegrityError,
    decrypt_linked_json,
    private_signing_key,
    put_encrypted_json,
)
from apps.governance.file_deletion import safe_internal_file_path
from apps.governance.models import (
    AuthorityStatus,
    ConsentGrant,
    ConsentPurpose,
    ConsentState,
    ConsentSubjectKind,
    PhysicalFileDeletionArea,
    PrivacyExport,
    VaultRecord,
)
from apps.organizations.models import (
    MembershipStatus,
    Organization,
    OrganizationSigningKey,
    Role,
    User,
)
from apps.organizations.policies import user_is_allowed
from apps.simulations.interview_voice import interview_reply
from care4.adapters import DeterministicLocalScenarioCompiler
from care4.config import validate_mode
from care4.json_tools import (
    StrictJsonError,
    canonical_json_bytes,
    strict_json_loads,
    utc_timestamp,
    validate_schema,
)
from care4.safe_files import SafeFileError, read_bounded_regular_file
from care4.scenario_graph import ScenarioGraphValidationError, validate_scenario_template_graph
from care4.text_safety import PlainSpeechTextError, validate_plain_speech_text

from .models import (
    AppealState,
    Assessment,
    AssessmentAppeal,
    AssessmentFinding,
    AssessmentPlanSnapshot,
    AssessmentPlanState,
    AssessmentReconciliation,
    AssessmentState,
    CandidateNoticeAcceptance,
    CriterionFinding,
    RecipientResultShare,
    RecipientResultShareState,
    ReconciliationState,
    ScenarioInstance,
    ScenarioSet,
    ScenarioSetState,
    SecondReviewDecision,
    SessionControlAction,
    SessionState,
    SignedAssessmentPackage,
    SignedPackageState,
    SimulationSession,
    SimulationSessionControlRequest,
    SimulationTurn,
    SyntheticUtterancePlan,
    SyntheticUtterancePlanState,
    SystemDraftDisposition,
    SystemDraftObservation,
)


def _is_actual_candidate(candidate: User, organization: Organization) -> bool:
    """Require an active candidate membership; superuser status is not participation."""

    return bool(
        candidate.is_authenticated
        and candidate.is_active
        and candidate.deleted_at is None
        and organization.is_active
        and candidate.memberships.filter(
            organization=organization,
            role=Role.CARE_WORKER,
            status=MembershipStatus.ACTIVE,
        ).exists()
    )


def _session_control_inputs(
    session: SimulationSession,
    *,
    request_token: uuid.UUID | None,
    expected_revision: int | None,
) -> tuple[uuid.UUID, int]:
    """Keep trusted internal callers compatible while enforcing a revision snapshot."""

    if (request_token is None) != (expected_revision is None):
        raise ValidationError("Session controls require both a request token and expected revision")
    if request_token is None:
        # Legacy trusted service callers did not carry browser state. Resolve a fresh
        # revision for that compatibility path; HTTP callers must provide both values.
        current_revision = (
            SimulationSession.objects.filter(id=session.id)
            .values_list("revision", flat=True)
            .first()
        )
        if current_revision is None:
            raise SimulationConflictError("Session is unavailable")
        token = uuid.uuid4()
        revision = current_revision
    else:
        token = request_token
        if expected_revision is None:  # Narrowed by the paired-input guard above.
            raise ValidationError("Expected revision is required")
        revision = expected_revision
    if revision < 0:
        raise ValidationError("Session revision cannot be negative")
    return token, revision


def _session_control_replay(
    locked: SimulationSession,
    *,
    candidate: User,
    action: str,
    request_token: uuid.UUID,
    expected_revision: int,
) -> bool:
    replay = (
        SimulationSessionControlRequest.objects.select_for_update()
        .filter(session=locked, request_token=request_token)
        .first()
    )
    if replay is None:
        return False
    if (
        replay.organization_id != locked.organization_id
        or replay.candidate_id != candidate.id
        or replay.action != action
        or replay.expected_revision != expected_revision
    ):
        raise SimulationConflictError(
            "This session-control request token was already used for different inputs"
        )
    return True


def _record_session_control(
    locked: SimulationSession,
    *,
    candidate: User,
    action: str,
    request_token: uuid.UUID,
    expected_revision: int,
    expected_state: str,
) -> None:
    SimulationSessionControlRequest.objects.create(
        organization=locked.organization,
        session=locked,
        candidate=candidate,
        action=action,
        request_token=request_token,
        expected_revision=expected_revision,
        expected_state=expected_state,
        resulting_revision=locked.revision,
        resulting_state=locked.state,
    )


COMPILER_NAMESPACE = uuid.UUID("aa0ad470-7053-52d2-87b9-1ca4eeb51c91")
COMPILER_VERSION = "1.1"
FACT_MAPPING_VERSION = "1.0"
SAFETY_CRITICAL_PROFILE_DIMENSIONS = frozenset({"CARE_PLAN_RULE", "ESCALATION", "SAFETY_CONCERN"})
UTTERANCE_PLAN_NAMESPACE = uuid.UUID("438ac74c-815a-52b7-b858-7473c69a2414")
MAX_UTTERANCE_CHUNKS = 32
MAX_UTTERANCE_CHUNK_TEXT = 500
MAX_UTTERANCE_TOTAL_MS = 20_000
MAX_BROWSER_SAFE_INTEGER = 9_007_199_254_740_991
MAX_LEGACY_UTTERANCE_SEED = 9_223_372_036_854_775_807
SYNTHETIC_UTTERANCE_PLAN_SCHEMA_VERSION = "2.0"
SYNTHETIC_UTTERANCE_BROWSER_KEYS = frozenset(
    {
        "schema_version",
        "rendered_display_dialogue",
        "language",
        "rate",
        "volume",
        "chunks",
        "response_latency_ms",
        "repetition",
        "communication_style_profile_version",
        "scenario_version",
        "policy_version",
        "deterministic_seed",
        "derivation_id",
        "disclosure_required",
        "selected_variant_id",
        "selected_variant_version",
        "catalog_version",
        "base_dialogue_digest",
        "rendered_dialogue_digest",
        "fallback_reason",
    }
)
SPEECH_PRESENTATION_CATALOG_PATH = (
    Path(settings.BASE_DIR) / "ontology" / "v1" / "speech_presentation_variants.json"
)
SPEECH_PRESENTATION_SAFETY_POLICY_PATH = (
    Path(settings.BASE_DIR) / "policies" / "speech-presentation-safety.v1.json"
)
SPEECH_PRESENTATION_FALLBACK_NO_MATCH = "NO_APPLICABLE_PUBLISHED_VARIANT"
_MEMBERSHIP_PREDICATE_FIELDS = frozenset(
    {
        "preferred_vocabulary",
        "forms_of_address",
        "acknowledgement_phrases",
        "permitted_repeated_questions",
    }
)
_EQUALITY_PREDICATE_FIELDS = frozenset(
    {
        "preferred_language",
        "common_sentence_length",
        "conversational_turn_length",
        "unfinished_sentence_presentation_mode",
        "one_instruction_at_a_time",
        "repetition_frequency",
        "repetition_maximum",
    }
)
_VARIANT_ALLOWED_TEMPLATE_IDS = frozenset(
    {
        "ordinary_routine_support",
        "hearing_language_or_communication_difficulty",
    }
)
_AUTOMATIC_SEMANTIC_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "iso_date",
        re.compile(r"(?<!\w)\d{4}-\d{2}-\d{2}(?!\w)", flags=re.IGNORECASE),
    ),
    (
        "clock_time",
        re.compile(
            r"(?<!\w)\d{1,2}:\d{2}(?:\s*(?:a\.?m\.?|p\.?m\.?))?(?!\w)",
            flags=re.IGNORECASE,
        ),
    ),
    (
        "decimal_or_integer",
        re.compile(r"(?<!\w)\d+(?:[.,]\d+)?(?!\w)", flags=re.IGNORECASE),
    ),
    (
        "number_word",
        re.compile(
            r"\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|"
            r"twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|"
            r"nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|"
            r"hundred|thousand)\b",
            flags=re.IGNORECASE,
        ),
    ),
    (
        "ordinal",
        re.compile(
            r"\b(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|"
            r"tenth|eleventh|twelfth|thirteenth|fourteenth|fifteenth|sixteenth|"
            r"seventeenth|eighteenth|nineteenth|twentieth|last|next|previous)\b",
            flags=re.IGNORECASE,
        ),
    ),
    (
        "unit",
        re.compile(
            r"\b(?:mcg|mg|kg|g|ml|litres?|liters?|millilitres?|milliliters?|"
            r"tablets?|capsules?|pills?|doses?|cups?|teaspoons?|tablespoons?|"
            r"hours?|minutes?|seconds?)\b",
            flags=re.IGNORECASE,
        ),
    ),
    (
        "common_object_attribute",
        re.compile(
            r"\b(?:black|blue|brown|green|grey|gray|orange|pink|purple|red|"
            r"white|yellow|large|small|usual|unusual|open|closed|hot|cold)\b",
            flags=re.IGNORECASE,
        ),
    ),
    (
        "weekday",
        re.compile(
            r"\b(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b",
            flags=re.IGNORECASE,
        ),
    ),
    (
        "month",
        re.compile(
            r"\b(?:january|february|march|april|may|june|july|august|september|"
            r"october|november|december)\b",
            flags=re.IGNORECASE,
        ),
    ),
    (
        "relative_date",
        re.compile(r"\b(?:today|tomorrow|yesterday)\b", flags=re.IGNORECASE),
    ),
    (
        "part_of_day",
        re.compile(
            r"\b(?:morning|afternoon|evening|night|midday|noon|midnight)\b",
            flags=re.IGNORECASE,
        ),
    ),
    (
        "temporal_order",
        re.compile(
            r"\b(?:before|after|earlier|later|first|last|next|previous)\b",
            flags=re.IGNORECASE,
        ),
    ),
    (
        "negation",
        re.compile(
            r"\b(?:not|no|never|without|cannot|can't|do not|does not|did not|"
            r"must not|should not)\b",
            flags=re.IGNORECASE,
        ),
    ),
    (
        "refusal",
        re.compile(
            r"\b(?:refuse|refused|refuses|refusal|decline|declined|declines|"
            r"do not want|does not want|did not want)\b",
            flags=re.IGNORECASE,
        ),
    ),
    (
        "consent",
        re.compile(
            r"\b(?:consent|consented|permission|agree|agreed|objects?|"
            r"willing|unwilling)\b",
            flags=re.IGNORECASE,
        ),
    ),
    (
        "uncertainty",
        re.compile(
            r"\b(?:may|might|possibly|possible|perhaps|unclear|unknown|uncertain|"
            r"reported|unverified|appears?|suspected)\b",
            flags=re.IGNORECASE,
        ),
    ),
    (
        "assertion",
        re.compile(r"\b(?:is|are|was|were|has|have|had)\b", flags=re.IGNORECASE),
    ),
    (
        "boundary",
        re.compile(
            r"\b(?:contraindicated|contraindication|scope|care[- ]plan|"
            r"safety|emergency|escalate|escalated|escalation)\b",
            flags=re.IGNORECASE,
        ),
    ),
    (
        "escalation_role",
        re.compile(
            r"\b(?:supervisor|manager|coordinator|nurse|clinician|doctor|"
            r"physician|pharmacist|emergency services|family)\b",
            flags=re.IGNORECASE,
        ),
    ),
    (
        "diagnostic_assertion",
        re.compile(
            r"\b(?:diagnosis|diagnosed|dementia|delirium|depression|anxiety|"
            r"psychosis|cognitive impairment)\b",
            flags=re.IGNORECASE,
        ),
    ),
)
NOTICE_TEXT = (
    "This is a representative simulation, not an exact prediction. The complete interaction "
    "is available as text. Optional non-identifying browser-local synthetic speech may present "
    "the same simulated content; it is not the care recipient's real voice and is never "
    "assessment evidence. Care4 observes structured caregiving decisions, not facial "
    "expression, vocal emotion, accent, appearance, eye contact, personality, writing style, "
    "or use of an accommodation. Results require human review. Accommodation, correction, "
    "appeal, export, and deletion routes are available."
)
NOTICE_VERSION = "candidate-notice-1.1"
NOTICE_DIGEST = hashlib.sha256(NOTICE_TEXT.encode("utf-8")).hexdigest()
ASSIGNMENT_NAMESPACE = uuid.UUID("5adb355e-706a-4ca0-80ac-78e11b37c53f")
ASSESSMENT_PLAN_NAMESPACE = uuid.UUID("5a5eddf0-0604-5061-89d9-60e99436ece8")
ASSESSMENT_PLAN_VERSION = "1.0"
ASSESSMENT_PLAN_GENERATOR_VERSION = "1.0"
SYSTEM_DRAFT_NAMESPACE = uuid.UUID("4c9bcc44-e4c8-5a31-9c2c-2a4a8cb57468")
SYSTEM_DRAFT_GENERATOR_VERSION = "1.0"
SYSTEM_DRAFT_RULE_VERSION = "1.0"
RECONCILIATION_NAMESPACE = uuid.UUID("56b3be53-2df7-4f25-9688-b8615191fb91")
RECIPIENT_RESULT_SHARE_NAMESPACE = uuid.UUID("9cf94518-41d0-52a9-aace-ee4144bfa7c5")
HUMAN_OUTCOMES = frozenset(
    {
        "TRAINING_DISCUSSION",
        "ASSIGNMENT_DISCUSSION_SUPPORT",
        "SECOND_REVIEW_REQUIRED",
        "NO_OUTCOME_RECORDED",
    }
)


class ScenarioError(ValueError):
    pass


class SimulationConflictError(ValueError):
    pass


class _InactiveSessionConsent(RuntimeError):
    pass


class _InactiveSessionRetentionConsent(RuntimeError):
    pass


class AssessmentReviewError(ValueError):
    pass


class RecipientResultShareUnavailableError(ValueError):
    """A safe result cannot currently be published or read."""


class SyntheticSpeechUnavailableError(ValueError):
    """Safe fail-closed reason for presentation-only speech unavailability."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


def scenario_instance_payload(
    instance: ScenarioInstance,
) -> dict[str, Any]:
    """Return a schema-valid scenario bound to its immutable instance row."""
    record = instance.content_record
    if record is None:
        raise VaultIntegrityError("Scenario content is unavailable")
    payload = decrypt_linked_json(
        record,
        organization_id=instance.organization_id,
        object_uuid=instance.id,
        record_type="scenario_instance",
        schema_version=instance.schema_version,
        schema_name="generated_scenario_instance",
    )
    scenario_set = instance.scenario_set
    profile = scenario_set.profile_version
    try:
        expected_seed = int(scenario_set.seed)
    except (TypeError, ValueError) as exc:
        raise VaultIntegrityError("Scenario-set seed metadata is invalid") from exc
    if (
        not isinstance(payload, dict)
        or payload.get("scenario_instance_id") != str(instance.id)
        or payload.get("organization_id") != str(instance.organization_id)
        or payload.get("profile_id") != str(profile.id)
        or payload.get("profile_version") != profile.version_number
        or payload.get("source_template_id") != instance.template_id
        or payload.get("source_scenario_version") != instance.template_version
        or payload.get("category") != instance.category
        or payload.get("scenario_set_version") != scenario_set.scenario_set_version
        or payload.get("ontology_version") != scenario_set.ontology_version
        or payload.get("rubric_version") != scenario_set.rubric_version
        or payload.get("policy_version") != scenario_set.policy_version
        or payload.get("operational_mode") != scenario_set.operational_mode
        or payload.get("seed") != expected_seed
        or payload.get("stable_order") != instance.ordinal - 1
    ):
        raise VaultIntegrityError("Encrypted scenario content is invalid")
    return cast(dict[str, Any], payload)


def simulation_turn_response(
    turn: SimulationTurn,
    *,
    allow_erased: bool = False,
) -> dict[str, Any] | None:
    """Return the authenticated structured response bound to this exact turn."""
    record = turn.response_record
    if record is None:
        if allow_erased:
            return None
        raise VaultIntegrityError("Simulation response is unavailable")
    payload = decrypt_linked_json(
        record,
        organization_id=turn.organization_id,
        object_uuid=turn.id,
        record_type="simulation_turn_response",
        schema_version="1.0",
        schema_name="simulation_turn_response",
    )
    if not isinstance(payload, dict):
        raise VaultIntegrityError("Simulation response is not a JSON object")
    return cast(dict[str, Any], payload)


def simulation_turn_rationale(
    turn: SimulationTurn,
    *,
    allow_erased: bool = False,
) -> dict[str, Any] | None:
    """Return optional candidate rationale bound to its exact turn."""
    record = turn.rationale_record
    if record is None:
        if allow_erased:
            return None
        raise VaultIntegrityError("Simulation rationale is unavailable")
    payload = decrypt_linked_json(
        record,
        organization_id=turn.organization_id,
        object_uuid=turn.id,
        record_type="candidate_rationale",
        schema_version="1.0",
    )
    if (
        not isinstance(payload, dict)
        or set(payload) != {"schema_version", "text"}
        or payload.get("schema_version") != "1.0"
        or not isinstance(payload.get("text"), str)
        or not 1 <= len(payload["text"]) <= 2000
    ):
        raise VaultIntegrityError("Encrypted simulation rationale is invalid")
    return cast(dict[str, Any], payload)


def simulation_turn_dialogue(
    turn: SimulationTurn,
    *,
    allow_erased: bool = False,
) -> dict[str, Any] | None:
    """Return synthetic dialogue bound to its exact turn."""
    record = turn.dialogue_record
    if record is None:
        if allow_erased:
            return None
        raise VaultIntegrityError("Simulation dialogue is unavailable")
    payload = decrypt_linked_json(
        record,
        organization_id=turn.organization_id,
        object_uuid=turn.id,
        record_type="synthetic_dialogue",
        schema_version="1.0",
    )
    if (
        not isinstance(payload, dict)
        or set(payload)
        != {
            "schema_version",
            "synthetic_response",
            "revealed_context_codes",
        }
        or payload.get("schema_version") != "1.0"
        or not isinstance(payload.get("synthetic_response"), str)
        or not 1 <= len(payload["synthetic_response"]) <= 2000
        or not isinstance(payload.get("revealed_context_codes"), list)
        or len(payload["revealed_context_codes"]) > 16
        or any(
            not isinstance(code, str) or not 1 <= len(code) <= 80
            for code in payload["revealed_context_codes"]
        )
    ):
        raise VaultIntegrityError("Encrypted simulation dialogue is invalid")
    return cast(dict[str, Any], payload)


def assessment_finding_evidence(finding: AssessmentFinding) -> dict[str, Any]:
    """Return bounded reviewer evidence bound to its exact finding."""
    payload = decrypt_linked_json(
        finding.evidence_record,
        organization_id=finding.organization_id,
        object_uuid=finding.id,
        record_type="assessment_evidence",
        schema_version="1.0",
    )
    expected_keys = {
        "schema_version",
        "observed_candidate_action",
        "evidence_excerpt",
        "reviewer_explanation",
        "uncertainty_or_missing_information",
    }
    if (
        not isinstance(payload, dict)
        or set(payload) != expected_keys
        or payload.get("schema_version") != "1.0"
        or not isinstance(payload.get("observed_candidate_action"), str)
        or not 1 <= len(payload["observed_candidate_action"]) <= 4000
        or not isinstance(payload.get("evidence_excerpt"), str)
        or len(payload["evidence_excerpt"]) > 500
        or not isinstance(payload.get("reviewer_explanation"), str)
        or not 1 <= len(payload["reviewer_explanation"]) <= 2000
        or not isinstance(payload.get("uncertainty_or_missing_information"), str)
        or len(payload["uncertainty_or_missing_information"]) > 1000
    ):
        raise VaultIntegrityError("Encrypted assessment evidence is invalid")
    return cast(dict[str, Any], payload)


def _speech_characteristic_allowed(style: dict[str, Any], name: str) -> bool:
    source = style["characteristic_provenance"].get(name)
    if not isinstance(source, dict):
        return False
    return bool(
        source["may_use_in_simulation"]
        and source["source_label"] != SourceLabel.SPECULATION
        and source["verification_state"] not in {"REJECTED", "CONFLICTED"}
    )


def _speech_characteristic_verified_and_allowed(
    style: dict[str, Any],
    name: str,
) -> bool:
    source = style["characteristic_provenance"].get(name)
    return bool(
        _speech_characteristic_allowed(style, name)
        and isinstance(source, dict)
        and source["verification_state"] == "VERIFIED"
    )


def _reject_utterance_control_characters(value: str) -> None:
    try:
        validate_plain_speech_text(value, maximum_length=4000)
    except PlainSpeechTextError as exc:
        raise SyntheticSpeechUnavailableError(
            "PRESENTATION_INVALID",
            "Synthetic dialogue must be bounded plain Unicode without markup or SSML",
        ) from exc


def _require_utterance_plan_eligibility(
    session: SimulationSession,
    scenario: ScenarioInstance,
    style_version: CommunicationStyleProfileVersion,
    *,
    actor: User,
    lock_consent: bool,
) -> dict[str, Any]:
    if actor.id != session.candidate_id or not _is_actual_candidate(actor, session.organization):
        raise SyntheticSpeechUnavailableError(
            "NOT_AUTHORIZED",
            "Synthetic speech presentation is unavailable",
        )
    if session.state not in {
        SessionState.NOT_STARTED,
        SessionState.IN_PROGRESS,
        SessionState.PAUSED,
    }:
        raise SyntheticSpeechUnavailableError(
            "SESSION_UNAVAILABLE",
            "Synthetic speech presentation is unavailable for this session state",
        )
    if (
        scenario.organization_id != session.organization_id
        or scenario.scenario_set_id != session.scenario_set_id
        or scenario.ordinal != session.current_ordinal
        or scenario.scenario_set.state != ScenarioSetState.PUBLISHED
    ):
        raise SyntheticSpeechUnavailableError(
            "SCENARIO_UNAVAILABLE",
            "The exact published scenario is unavailable",
        )
    profile = scenario.scenario_set.profile_version
    if profile.state != ProfileState.PUBLISHED:
        raise SyntheticSpeechUnavailableError(
            "PROFILE_UNAVAILABLE",
            "The exact source profile is no longer published",
        )
    if communication_style_safety_conflicts(profile):
        raise SyntheticSpeechUnavailableError(
            "SAFETY_CONFLICT",
            "Safety-relevant source conflicts block synthetic presentation",
        )
    if (
        style_version.organization_id != session.organization_id
        or style_version.style_profile.recipient_id != session.recipient_id
        or style_version.source_profile_version_id != profile.id
        or style_version.state != CommunicationStyleState.PUBLISHED
    ):
        raise SyntheticSpeechUnavailableError(
            "STYLE_UNAVAILABLE",
            "A published communication-style profile is unavailable",
        )
    try:
        validate_mode(scenario.scenario_set.operational_mode)
    except Exception as exc:
        raise SyntheticSpeechUnavailableError(
            "UNSUPPORTED_MODE",
            "Synthetic speech presentation is unavailable in this mode",
        ) from exc
    if not session.organization.synthetic_speech_enabled:
        raise SyntheticSpeechUnavailableError(
            "FEATURE_DISABLED",
            "Organization synthetic-speech presentation is disabled",
        )
    try:
        grant = require_effective_consent(
            session.organization,
            subject_uuid=session.recipient_id,
            purpose=ConsentPurpose.NON_IDENTIFYING_SYNTHETIC_SPEECH_PRESENTATION,
            grant_id=style_version.consent_grant_id,
            lock=lock_consent,
        )
    except ConsentUnavailableError as exc:
        raise SyntheticSpeechUnavailableError(
            "CONSENT_UNAVAILABLE",
            "The exact synthetic-speech presentation consent is unavailable",
        ) from exc
    from apps.governance.services import consent_details_payload

    if "SYNTHETIC_SPEECH_CHARACTERISTICS" not in consent_details_payload(grant)["collection_types"]:
        raise SyntheticSpeechUnavailableError(
            "CONSENT_SCOPE_UNAVAILABLE",
            "Consent does not authorize synthetic-speech characteristics",
        )
    try:
        style = communication_style_payload(style_version)
    except (ValueError, VaultIntegrityError) as exc:
        raise SyntheticSpeechUnavailableError(
            "STYLE_INVALID",
            "The communication-style profile is invalid",
        ) from exc
    if not style["may_use_in_simulation"]:
        raise SyntheticSpeechUnavailableError(
            "STYLE_UNAVAILABLE",
            "The communication-style profile is not approved for simulation use",
        )
    return style


def _read_repository_artifact(path: Path, *, maximum_bytes: int, purpose: str) -> bytes:
    try:
        relative_path = path.relative_to(Path(settings.BASE_DIR)).as_posix()
    except ValueError as exc:
        raise SafeFileError(f"{purpose} is outside the repository root") from exc
    return read_bounded_regular_file(
        trusted_root=Path(settings.BASE_DIR),
        relative_path=relative_path,
        maximum_bytes=maximum_bytes,
        purpose=purpose,
        allow_empty=False,
    )


def load_speech_presentation_catalog() -> dict[str, Any]:
    """Load and validate the closed, repository-authored presentation catalog."""

    try:
        value = strict_json_loads(
            _read_repository_artifact(
                SPEECH_PRESENTATION_CATALOG_PATH,
                maximum_bytes=1_048_576,
                purpose="Speech presentation variant catalog",
            ),
            max_bytes=1_048_576,
        )
        validate_schema(value, "speech_presentation_variant")
        if not isinstance(value, dict):
            raise SyntheticSpeechUnavailableError(
                "CATALOG_INVALID",
                "Speech presentation variants are unavailable",
            )
        identities: set[tuple[str, str]] = set()
        for item in value["variants"]:
            identity = (item["variant_id"], item["variant_version"])
            if identity in identities:
                raise SyntheticSpeechUnavailableError(
                    "CATALOG_INVALID",
                    "Speech presentation variants contain a duplicate identity",
                )
            identities.add(identity)
            validate_plain_speech_text(
                item["rendered_visible_and_spoken_dialogue"],
                maximum_length=4000,
            )
            for literal in item["protected_literals"]:
                validate_plain_speech_text(literal, maximum_length=120)
    except SyntheticSpeechUnavailableError:
        raise
    except (OSError, PlainSpeechTextError, StrictJsonError, KeyError, TypeError) as exc:
        raise SyntheticSpeechUnavailableError(
            "CATALOG_INVALID",
            "Speech presentation variants are unavailable; the text simulation remains active",
        ) from exc
    return cast(dict[str, Any], value)


def _template_dialogue_digests(template: dict[str, Any]) -> set[str]:
    """Return exact digests of the bounded authored dialogue in one template."""

    dialogue: list[str] = []
    initial = template.get("initial_state_details")
    if isinstance(initial, dict) and isinstance(initial.get("synthetic_dialogue"), str):
        dialogue.append(initial["synthetic_dialogue"])
    transitions = template.get("transitions")
    if isinstance(transitions, list):
        for transition in transitions:
            if isinstance(transition, dict) and isinstance(
                transition.get("synthetic_response"),
                str,
            ):
                dialogue.append(transition["synthetic_response"])
    return {
        hashlib.sha256(_validate_canonical_utterance_text(value)).hexdigest() for value in dialogue
    }


def _automatic_semantic_signature(text: str) -> tuple[tuple[str, str], ...]:
    """Return ordered, bounded factual tokens that lexical variants must preserve.

    This signature is deliberately conservative and is not a natural-language
    equivalence proof. Any uncertainty falls back to canonical dialogue.
    """

    _validate_canonical_utterance_text(text)
    events: list[tuple[int, int, str, str]] = []
    for category, pattern in _AUTOMATIC_SEMANTIC_PATTERNS:
        for match in pattern.finditer(text):
            normalized = re.sub(r"\s+", " ", match.group(0).casefold()).strip()
            events.append((match.start(), match.end(), category, normalized))
    events.sort()
    return tuple((category, value) for _start, _end, category, value in events)


def _ordered_atoms_present(text: str, atoms: list[str]) -> bool:
    cursor = 0
    for atom in atoms:
        match = re.search(
            rf"(?<!\w){re.escape(atom)}(?!\w)",
            text[cursor:],
            flags=re.IGNORECASE,
        )
        if match is None:
            return False
        cursor += match.end()
    return True


def _policy_semantic_contract_is_preserved(
    *,
    canonical_source_dialogue: str,
    rendered_dialogue: str,
    contract: dict[str, Any],
) -> bool:
    if (
        hashlib.sha256(_validate_canonical_utterance_text(canonical_source_dialogue)).hexdigest()
        != contract["base_dialogue_digest"]
        or hashlib.sha256(_validate_canonical_utterance_text(rendered_dialogue)).hexdigest()
        != contract["rendered_dialogue_digest"]
        or _automatic_semantic_signature(canonical_source_dialogue)
        != _automatic_semantic_signature(rendered_dialogue)
    ):
        return False
    atoms = [
        atom for category_atoms in contract["semantic_atoms"].values() for atom in category_atoms
    ]
    required_ordered_atoms = contract["required_ordered_atoms"]
    if (
        not atoms
        or Counter(atoms) != Counter(required_ordered_atoms)
        or not _ordered_atoms_present(canonical_source_dialogue, required_ordered_atoms)
        or not _ordered_atoms_present(rendered_dialogue, required_ordered_atoms)
    ):
        return False
    return all(
        _whole_literal_count(canonical_source_dialogue, atom) > 0
        and _whole_literal_count(canonical_source_dialogue, atom)
        == _whole_literal_count(rendered_dialogue, atom)
        for atom in atoms
    )


def _validate_speech_presentation_safety_policy(
    policy: dict[str, Any],
    *,
    catalog: dict[str, Any],
    ontology: dict[str, Any],
) -> None:
    """Validate policy completeness and exact ontology/catalog bindings."""

    validate_schema(policy, "speech_presentation_safety")
    validate_schema(catalog, "speech_presentation_variant")
    validate_schema(ontology, "ontology_version")
    if (
        policy["ontology_version"] != ontology["ontology_version"]
        or policy["catalog_version"] != catalog["catalog_version"]
        or policy["policy_version"] != ontology["policy_version"]
        or policy["policy_version"] != catalog["policy_version"]
        or policy["ontology_canonical_sha256"]
        != hashlib.sha256(canonical_json_bytes(ontology)).hexdigest()
        or policy["catalog_canonical_sha256"]
        != hashlib.sha256(canonical_json_bytes(catalog)).hexdigest()
    ):
        raise SyntheticSpeechUnavailableError(
            "SAFETY_POLICY_INVALID",
            "Speech presentation safety policy is stale or inconsistent",
        )

    ontology_entries: dict[tuple[str, str], dict[str, Any]] = {}
    for template in ontology["templates"]:
        key = (template["template_id"], template["scenario_version"])
        if key in ontology_entries:
            raise SyntheticSpeechUnavailableError(
                "SAFETY_POLICY_INVALID",
                "Scenario ontology contains a duplicate template identity",
            )
        ontology_entries[key] = template

    policy_entries: dict[tuple[str, str], dict[str, Any]] = {}
    for entry in policy["template_policies"]:
        key = (entry["scenario_template_id"], entry["scenario_template_version"])
        if key in policy_entries:
            raise SyntheticSpeechUnavailableError(
                "SAFETY_POLICY_INVALID",
                "Speech presentation policy contains a duplicate template identity",
            )
        policy_entries[key] = entry
    if set(policy_entries) != set(ontology_entries):
        raise SyntheticSpeechUnavailableError(
            "SAFETY_POLICY_INVALID",
            "Speech presentation policy does not classify the exact ontology",
        )

    approved_contracts: dict[tuple[str, str], tuple[dict[str, Any], dict[str, Any]]] = {}
    for key, template in ontology_entries.items():
        entry = policy_entries[key]
        expected_mode = (
            "EXPERT_REVIEWED_VARIANTS_ALLOWED"
            if template["template_id"] in _VARIANT_ALLOWED_TEMPLATE_IDS
            else "CANONICAL_ONLY"
        )
        if entry["category"] != template["category"] or entry["mode"] != expected_mode:
            raise SyntheticSpeechUnavailableError(
                "SAFETY_POLICY_INVALID",
                "Speech presentation policy classification does not match the ontology",
            )
        known_dialogue_digests = _template_dialogue_digests(template)
        for contract in entry["approved_presentations"]:
            identity = (contract["variant_id"], contract["variant_version"])
            if (
                entry["mode"] != "EXPERT_REVIEWED_VARIANTS_ALLOWED"
                or identity in approved_contracts
                or contract["base_dialogue_digest"] not in known_dialogue_digests
            ):
                raise SyntheticSpeechUnavailableError(
                    "SAFETY_POLICY_INVALID",
                    "Speech presentation approval is incomplete or ambiguous",
                )
            approved_contracts[identity] = (entry, contract)

    active_variants: dict[tuple[str, str], dict[str, Any]] = {}
    for variant in catalog["variants"]:
        if variant["review_state"] != "PUBLISHED" or variant["retirement_state"] != "ACTIVE":
            continue
        identity = (variant["variant_id"], variant["variant_version"])
        if identity in active_variants:
            raise SyntheticSpeechUnavailableError(
                "SAFETY_POLICY_INVALID",
                "Speech presentation catalog contains a duplicate active identity",
            )
        active_variants[identity] = variant
    if set(active_variants) != set(approved_contracts):
        raise SyntheticSpeechUnavailableError(
            "SAFETY_POLICY_INVALID",
            "Every active speech variant requires one exact independent policy approval",
        )

    for identity, variant in active_variants.items():
        entry, contract = approved_contracts[identity]
        if (
            variant["scenario_template_id"] != entry["scenario_template_id"]
            or variant["scenario_template_version"] != entry["scenario_template_version"]
            or variant["base_dialogue_digest"] != contract["base_dialogue_digest"]
            or hashlib.sha256(
                _validate_canonical_utterance_text(variant["rendered_visible_and_spoken_dialogue"])
            ).hexdigest()
            != contract["rendered_dialogue_digest"]
            or not _variant_semantics_are_safe(
                variant,
                canonical_source_dialogue=next(
                    dialogue
                    for dialogue in _template_dialogue_values(
                        ontology_entries[
                            (
                                entry["scenario_template_id"],
                                entry["scenario_template_version"],
                            )
                        ]
                    )
                    if hashlib.sha256(_validate_canonical_utterance_text(dialogue)).hexdigest()
                    == contract["base_dialogue_digest"]
                ),
                scenario_category=entry["category"],
                policy_contract=contract,
            )
        ):
            raise SyntheticSpeechUnavailableError(
                "SAFETY_POLICY_INVALID",
                "Speech presentation approval does not match the reviewed dialogue pair",
            )


def _template_dialogue_values(template: dict[str, Any]) -> tuple[str, ...]:
    initial = template["initial_state_details"]["synthetic_dialogue"]
    responses = tuple(transition["synthetic_response"] for transition in template["transitions"])
    return (initial, *responses)


def load_speech_presentation_safety_policy(
    *,
    catalog: dict[str, Any] | None = None,
    ontology: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Load the exhaustive policy; any ambiguity makes variants unavailable."""

    try:
        catalog_value = load_speech_presentation_catalog() if catalog is None else catalog
        ontology_value = load_ontology() if ontology is None else ontology
        value = strict_json_loads(
            _read_repository_artifact(
                SPEECH_PRESENTATION_SAFETY_POLICY_PATH,
                maximum_bytes=1_048_576,
                purpose="Speech presentation safety policy",
            ),
            max_bytes=1_048_576,
        )
        if not isinstance(value, dict):
            raise SyntheticSpeechUnavailableError(
                "SAFETY_POLICY_INVALID",
                "Speech presentation safety policy is unavailable",
            )
        _validate_speech_presentation_safety_policy(
            value,
            catalog=catalog_value,
            ontology=ontology_value,
        )
    except SyntheticSpeechUnavailableError:
        raise
    except (
        OSError,
        PlainSpeechTextError,
        ScenarioError,
        StrictJsonError,
        KeyError,
        StopIteration,
        TypeError,
    ) as exc:
        raise SyntheticSpeechUnavailableError(
            "SAFETY_POLICY_INVALID",
            "Speech presentation safety policy is unavailable; canonical text remains active",
        ) from exc
    return cast(dict[str, Any], value)


def _whole_literal_count(text: str, literal: str) -> int:
    return len(
        re.findall(
            rf"(?<!\w){re.escape(literal)}(?!\w)",
            text,
            flags=re.IGNORECASE,
        )
    )


def _unfinished_structure_is_present(mode: str, rendered: str) -> bool:
    if mode == "NONE":
        return True
    if mode == "TRAILING_OFF":
        return "…" in rendered
    if mode == "SELF_INTERRUPTION":
        return "—" in rendered
    if mode == "SHORT_RESTART":
        return "… " in rendered
    return False


def _contains_exact_whole_value(text: str, value: str) -> bool:
    """Match an approved value exactly, never as a substring of another word."""

    return re.search(rf"(?<!\w){re.escape(value)}(?!\w)", text) is not None


def _variant_predicates_match(
    style: dict[str, Any],
    variant: dict[str, Any],
) -> bool:
    rendered = variant["rendered_visible_and_spoken_dialogue"]
    language_predicates = [
        predicate
        for predicate in variant["applicability_predicates"]
        if predicate["field"] == "preferred_language"
    ]
    if (
        len(language_predicates) != 1
        or language_predicates[0]["operator"] != "EQUALS"
        or language_predicates[0]["value"] != variant["language"]
        or not _speech_characteristic_verified_and_allowed(
            style,
            "preferred_language",
        )
    ):
        return False
    for predicate in variant["applicability_predicates"]:
        field_name = predicate["field"]
        if field_name not in _MEMBERSHIP_PREDICATE_FIELDS | _EQUALITY_PREDICATE_FIELDS:
            return False
        if not _speech_characteristic_verified_and_allowed(style, field_name):
            return False
        value = predicate["value"]
        if field_name in _MEMBERSHIP_PREDICATE_FIELDS:
            if (
                predicate["operator"] != "CONTAINS_EXACT"
                or value not in style[field_name]
                or not _contains_exact_whole_value(rendered, value)
            ):
                return False
        elif predicate["operator"] != "EQUALS" or style[field_name] != value:
            return False
    return True


def _variant_semantics_are_safe(
    variant: dict[str, Any],
    *,
    canonical_source_dialogue: str,
    scenario_category: str,
    policy_contract: dict[str, Any] | None = None,
) -> bool:
    rendered = variant["rendered_visible_and_spoken_dialogue"]
    required_constraints = {
        "PRESERVE_PROTECTED_LITERALS",
        "PRESERVE_NUMERIC_INFORMATION",
        "PRESERVE_NEGATION",
        "PRESERVE_SAFETY_BOUNDARIES",
        "PRESERVE_FACTUAL_UNCERTAINTY",
        "ONE_INSTRUCTION_AT_A_TIME_REVIEWED",
    }
    if set(variant["semantic_constraints"]) != required_constraints:
        return False
    if any(
        _whole_literal_count(canonical_source_dialogue, literal) == 0
        or _whole_literal_count(canonical_source_dialogue, literal)
        != _whole_literal_count(rendered, literal)
        for literal in variant["protected_literals"]
    ):
        return False
    if _automatic_semantic_signature(canonical_source_dialogue) != (
        _automatic_semantic_signature(rendered)
    ):
        return False
    if policy_contract is not None:
        return bool(
            variant["risk_classification"] == "ORDINARY_NON_SAFETY_CRITICAL"
            and _policy_semantic_contract_is_preserved(
                canonical_source_dialogue=canonical_source_dialogue,
                rendered_dialogue=rendered,
                contract=policy_contract,
            )
        )
    # A variant without the independently authored, digest-bound policy
    # contract is never eligible. Category-name heuristics are not authority.
    return False


def select_speech_presentation_variant(
    session: SimulationSession,
    scenario: ScenarioInstance,
    style_version: CommunicationStyleProfileVersion,
    *,
    style: dict[str, Any],
    canonical_source_dialogue: str,
    deterministic_seed: int,
    catalog: dict[str, Any] | None = None,
    safety_policy: dict[str, Any] | None = None,
) -> tuple[dict[str, Any] | None, str, str]:
    """Select only a published expert-authored exact-base variant.

    Returns ``(variant, catalog_version, fallback_reason)``. Profile strings are
    predicates only and are never interpolated into rendered candidate dialogue.
    """

    catalog = load_speech_presentation_catalog() if catalog is None else catalog
    base_dialogue_digest = hashlib.sha256(
        _validate_canonical_utterance_text(canonical_source_dialogue)
    ).hexdigest()
    scenario_payload = scenario_instance_payload(scenario)
    try:
        policy = (
            load_speech_presentation_safety_policy(catalog=catalog)
            if safety_policy is None
            else safety_policy
        )
        if safety_policy is not None:
            _validate_speech_presentation_safety_policy(
                policy,
                catalog=catalog,
                ontology=load_ontology(),
            )
        matching_entries = [
            entry
            for entry in policy["template_policies"]
            if entry["scenario_template_id"] == scenario.template_id
            and entry["scenario_template_version"] == scenario.template_version
            and entry["category"] == scenario_payload["category"]
        ]
        if (
            len(matching_entries) != 1
            or matching_entries[0]["mode"] != "EXPERT_REVIEWED_VARIANTS_ALLOWED"
        ):
            return (
                None,
                str(catalog["catalog_version"]),
                SPEECH_PRESENTATION_FALLBACK_NO_MATCH,
            )
        policy_entry = matching_entries[0]
    except (
        SyntheticSpeechUnavailableError,
        ScenarioError,
        StrictJsonError,
        KeyError,
        TypeError,
    ):
        return (
            None,
            str(catalog.get("catalog_version", "UNAVAILABLE")),
            SPEECH_PRESENTATION_FALLBACK_NO_MATCH,
        )
    eligible: list[dict[str, Any]] = []
    for variant in catalog["variants"]:
        matching_contracts = [
            contract
            for contract in policy_entry["approved_presentations"]
            if contract["variant_id"] == variant["variant_id"]
            and contract["variant_version"] == variant["variant_version"]
            and contract["base_dialogue_digest"] == base_dialogue_digest
        ]
        if (
            variant["review_state"] != "PUBLISHED"
            or variant["retirement_state"] != "ACTIVE"
            or variant["scenario_template_id"] != scenario.template_id
            or variant["scenario_template_version"] != scenario.template_version
            or variant["base_dialogue_digest"] != base_dialogue_digest
            or variant["policy_version"] != scenario.scenario_set.policy_version
            or variant["policy_version"] != catalog["policy_version"]
            or variant["language"] != style["preferred_language"]
            or len(matching_contracts) != 1
            or not _variant_predicates_match(style, variant)
            or not _variant_semantics_are_safe(
                variant,
                canonical_source_dialogue=canonical_source_dialogue,
                scenario_category=scenario_payload["category"],
                policy_contract=matching_contracts[0] if matching_contracts else None,
            )
        ):
            continue
        eligible.append(variant)
    if not eligible:
        return (
            None,
            str(catalog["catalog_version"]),
            SPEECH_PRESENTATION_FALLBACK_NO_MATCH,
        )
    ordered = sorted(
        eligible,
        key=lambda item: (item["variant_id"], item["variant_version"]),
    )
    selection_material = canonical_json_bytes(
        {
            "schema_version": "1.0",
            "organization_id": str(session.organization_id),
            "profile_id": str(scenario.scenario_set.profile_version_id),
            "profile_version": scenario.scenario_set.profile_version.version_number,
            "communication_style_version_id": str(style_version.id),
            "communication_style_version": style_version.version_number,
            "scenario_template_id": scenario.template_id,
            "scenario_template_version": scenario.template_version,
            "base_dialogue_digest": base_dialogue_digest,
            "policy_version": scenario.scenario_set.policy_version,
            "deterministic_seed": deterministic_seed,
            "catalog_version": catalog["catalog_version"],
        }
    )
    selector = int.from_bytes(hashlib.sha256(selection_material).digest(), "big")
    return ordered[selector % len(ordered)], str(catalog["catalog_version"]), ""


def _bounded_utterance_chunks(
    text: str,
    *,
    maximum_chunk_length: int = MAX_UTTERANCE_CHUNK_TEXT,
    atomic_phrases: tuple[str, ...] = (),
) -> list[str]:
    if not 1 <= maximum_chunk_length <= MAX_UTTERANCE_CHUNK_TEXT:
        raise SyntheticSpeechUnavailableError(
            "PRESENTATION_INVALID",
            "Synthetic dialogue has an invalid chunking policy",
        )
    punctuation_pieces = [
        piece.strip() for piece in re.split(r"(?<=[,;:.!?…—])\s+", text.strip()) if piece.strip()
    ]
    atomic_phrases = tuple(
        phrase for phrase in atomic_phrases if len(phrase) <= maximum_chunk_length
    )
    atomic_set = set(atomic_phrases)
    if atomic_phrases:
        phrase_pattern = re.compile(
            r"(?<!\w)("
            + "|".join(
                re.escape(phrase)
                for phrase in sorted(
                    atomic_phrases,
                    key=lambda phrase: (-len(phrase), phrase),
                )
            )
            + r")(?!\w)"
        )
        pieces = [
            part.strip()
            for piece in punctuation_pieces
            for part in phrase_pattern.split(piece)
            if part.strip()
        ]
        normalized_pieces: list[str] = []
        for piece in pieces:
            if normalized_pieces and re.fullmatch(r"[,;:.!?…—]+", piece) is not None:
                normalized_pieces[-1] += piece
            else:
                normalized_pieces.append(piece)
        pieces = normalized_pieces
    else:
        pieces = punctuation_pieces
    bounded: list[str] = []
    for piece in pieces:
        remaining = piece
        if remaining in atomic_set:
            bounded.append(remaining)
            continue
        while len(remaining) > maximum_chunk_length:
            boundary = remaining.rfind(" ", 0, maximum_chunk_length + 1)
            if boundary <= 0:
                next_boundary = remaining.find(" ", maximum_chunk_length)
                boundary = next_boundary if next_boundary > 0 else len(remaining)
            if boundary > MAX_UTTERANCE_CHUNK_TEXT:
                raise SyntheticSpeechUnavailableError(
                    "PRESENTATION_INVALID",
                    "Synthetic dialogue contains an overlong indivisible token",
                )
            bounded.append(remaining[:boundary].strip())
            remaining = remaining[boundary:].strip()
        if remaining:
            bounded.append(remaining)
    if not bounded or len(bounded) > MAX_UTTERANCE_CHUNKS:
        raise SyntheticSpeechUnavailableError(
            "PRESENTATION_INVALID",
            "Synthetic dialogue exceeds the bounded presentation plan",
        )
    return bounded


def _style_chunk_limit(style: dict[str, Any]) -> int:
    """Map approved conversational categories to bounded, text-preserving chunks."""
    limits = [MAX_UTTERANCE_CHUNK_TEXT]
    if _speech_characteristic_allowed(style, "common_sentence_length"):
        limits.append(
            {
                "SHORT": 120,
                "MEDIUM": 250,
                "LONG": 400,
                "VARIED": MAX_UTTERANCE_CHUNK_TEXT,
            }[style["common_sentence_length"]]
        )
    if _speech_characteristic_allowed(style, "conversational_turn_length"):
        limits.append(
            {
                "BRIEF": 100,
                "MODERATE": 250,
                "EXTENDED": MAX_UTTERANCE_CHUNK_TEXT,
                "VARIED": MAX_UTTERANCE_CHUNK_TEXT,
            }[style["conversational_turn_length"]]
        )
    if (
        _speech_characteristic_allowed(style, "one_instruction_at_a_time")
        and style["one_instruction_at_a_time"]
    ):
        limits.append(160)
    return min(limits)


def _approved_atomic_style_phrases(
    style: dict[str, Any],
    canonical_source_dialogue: str,
) -> tuple[str, ...]:
    """Use approved vocabulary only as text-preserving speech boundaries."""
    phrases: set[str] = set()
    for field_name in (
        "preferred_vocabulary",
        "forms_of_address",
        "acknowledgement_phrases",
    ):
        if not _speech_characteristic_allowed(style, field_name):
            continue
        for value in style[field_name]:
            if (
                value in canonical_source_dialogue
                and re.search(
                    rf"(?<!\w){re.escape(value)}(?!\w)",
                    canonical_source_dialogue,
                )
                is not None
            ):
                phrases.add(value)
    return tuple(sorted(phrases, key=lambda phrase: (-len(phrase), phrase)))


def _contains_whole_utterance_phrase(
    canonical_source_dialogue: str,
    phrase: str,
) -> bool:
    return (
        re.search(
            rf"(?<!\w){re.escape(phrase)}(?!\w)",
            canonical_source_dialogue,
            flags=re.IGNORECASE,
        )
        is not None
    )


def _build_utterance_plan_payload(
    *,
    session: SimulationSession,
    style: dict[str, Any],
    canonical_source_dialogue: str,
    style_version: CommunicationStyleProfileVersion,
    scenario: ScenarioInstance,
    seed: int,
    derivation_id: str,
    catalog: dict[str, Any],
) -> dict[str, Any]:
    canonical_bytes = _validate_canonical_utterance_text(canonical_source_dialogue)
    selected_variant, catalog_version, fallback_reason = select_speech_presentation_variant(
        session,
        scenario,
        style_version,
        style=style,
        canonical_source_dialogue=canonical_source_dialogue,
        deterministic_seed=seed,
        catalog=catalog,
    )

    def allowed(name: str) -> bool:
        return _speech_characteristic_allowed(style, name)

    language = style["preferred_language"] if allowed("preferred_language") else "und"
    rate = (
        float(style["playback_rate"])
        if allowed("speech_pace_category") and allowed("playback_rate")
        else 1.0
    )
    latency_range = (
        style["initial_response_latency_ms"]
        if allowed("initial_response_latency_ms")
        else {"minimum": 0, "maximum": 0}
    )
    chooser = int(hashlib.sha256(f"{derivation_id}:latency".encode()).hexdigest(), 16)
    response_latency = latency_range["minimum"] + (
        chooser % (latency_range["maximum"] - latency_range["minimum"] + 1)
    )
    clause_pause = style["between_clause_pause_ms"] if allowed("between_clause_pause_ms") else 0
    sentence_pause = (
        style["between_sentence_pause_ms"] if allowed("between_sentence_pause_ms") else 0
    )
    presentation_dialogue = (
        selected_variant["rendered_visible_and_spoken_dialogue"]
        if selected_variant is not None
        else canonical_source_dialogue
    )
    _reject_utterance_control_characters(presentation_dialogue)
    chunk_texts = _bounded_utterance_chunks(
        presentation_dialogue,
        maximum_chunk_length=_style_chunk_limit(style),
        atomic_phrases=_approved_atomic_style_phrases(
            style,
            presentation_dialogue,
        ),
    )
    frequency = (
        style["repetition_frequency"]
        if allowed("repetition_frequency") and allowed("repetition_maximum")
        else "NONE"
    )
    maximum_repetitions = style["repetition_maximum"] if frequency != "NONE" else 0
    candidates: list[str] = []
    for field_name in ("permitted_repeated_phrases", "permitted_repeated_questions"):
        if allowed(field_name):
            candidates.extend(
                value
                for value in style[field_name]
                if _contains_whole_utterance_phrase(
                    presentation_dialogue,
                    value,
                )
            )
    candidates = sorted(set(candidates), key=lambda item: (item.casefold(), item))
    repeated_text: str | None = None
    applied_repetitions = 0
    authored_repetitions = [
        (candidate, _whole_literal_count(presentation_dialogue, candidate) - 1)
        for candidate in candidates
        if _whole_literal_count(presentation_dialogue, candidate) > 1
        and _whole_literal_count(presentation_dialogue, candidate) - 1 <= maximum_repetitions
    ]
    if (
        selected_variant is not None
        and frequency != "NONE"
        and maximum_repetitions
        and authored_repetitions
    ):
        repeat_chooser = int(hashlib.sha256(f"{derivation_id}:repeat".encode()).hexdigest(), 16)
        repeated_text, applied_repetitions = authored_repetitions[
            repeat_chooser % len(authored_repetitions)
        ]
    rendered_dialogue = presentation_dialogue
    _reject_utterance_control_characters(rendered_dialogue)
    remaining_pause_budget = MAX_UTTERANCE_TOTAL_MS - response_latency
    unfinished_presentation_mode = (
        style["unfinished_sentence_presentation_mode"]
        if allowed("unfinished_sentence_presentation_mode")
        else "NONE"
    )
    chunks: list[dict[str, Any]] = []
    for text in chunk_texts:
        requested_pause = (
            sentence_pause
            if text.endswith((".", "!", "?"))
            else sentence_pause
            if text.endswith("…")
            and unfinished_presentation_mode in {"TRAILING_OFF", "SHORT_RESTART"}
            else clause_pause
            if text.endswith((",", ";", ":"))
            else clause_pause
            if text.endswith("—") and unfinished_presentation_mode == "SELF_INTERRUPTION"
            else 0
        )
        pause = min(requested_pause, max(0, remaining_pause_budget))
        remaining_pause_budget -= pause
        chunks.append({"text": text, "pause_after_ms": pause})
    if " ".join(chunk["text"] for chunk in chunks) != rendered_dialogue:
        raise SyntheticSpeechUnavailableError(
            "PRESENTATION_INVALID",
            "Visible and spoken synthetic dialogue diverged",
        )
    base_dialogue_digest = hashlib.sha256(canonical_bytes).hexdigest()
    rendered_dialogue_digest = hashlib.sha256(rendered_dialogue.encode("utf-8")).hexdigest()
    payload = {
        "schema_version": SYNTHETIC_UTTERANCE_PLAN_SCHEMA_VERSION,
        "canonical_source_dialogue": canonical_source_dialogue,
        "rendered_display_dialogue": rendered_dialogue,
        "language": language,
        "rate": rate,
        "volume": 1.0,
        "chunks": chunks,
        "response_latency_ms": response_latency,
        "repetition": {
            "frequency": frequency,
            "maximum_repetitions": maximum_repetitions,
            "applied_repetitions": applied_repetitions,
            "repeated_text": repeated_text,
        },
        "communication_style_profile_version": style_version.version_number,
        "scenario_version": scenario.template_version,
        "policy_version": scenario.scenario_set.policy_version,
        "deterministic_seed": seed,
        "derivation_id": derivation_id,
        "disclosure_required": True,
        "selected_variant_id": (
            selected_variant["variant_id"] if selected_variant is not None else None
        ),
        "selected_variant_version": (
            selected_variant["variant_version"] if selected_variant is not None else None
        ),
        "catalog_version": catalog_version,
        "base_dialogue_digest": base_dialogue_digest,
        "rendered_dialogue_digest": rendered_dialogue_digest,
        "fallback_reason": fallback_reason or None,
    }
    validate_schema(payload, "synthetic_utterance_plan")
    return payload


def _allowed_scenario_dialogue(session: SimulationSession, scenario: ScenarioInstance) -> set[str]:
    payload = scenario_instance_payload(scenario)
    dialogue = {payload["initial_state"]["synthetic_dialogue"]}
    for transition in payload["transition_table"]:
        source = transition["simulated_response"]
        dialogue.add(source)
        dialogue.add(
            interview_reply(session, scenario.template_id, scenario.template_version, source)
        )
    return dialogue


def _validate_canonical_utterance_text(value: str) -> bytes:
    _reject_utterance_control_characters(value)
    if not 1 <= len(value) <= 4000:
        raise SyntheticSpeechUnavailableError(
            "PRESENTATION_INVALID",
            "Synthetic dialogue exceeds the bounded presentation plan",
        )
    try:
        return value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise SyntheticSpeechUnavailableError(
            "PRESENTATION_INVALID",
            "Synthetic dialogue contains malformed Unicode",
        ) from exc


def _utterance_plan_derivation_id(
    session: SimulationSession,
    scenario: ScenarioInstance,
    style_version: CommunicationStyleProfileVersion,
    *,
    canonical_source_dialogue: str,
    deterministic_seed: int,
    catalog_version: str,
) -> str:
    encoded_dialogue = _validate_canonical_utterance_text(canonical_source_dialogue)
    derivation_material = {
        "schema_version": SYNTHETIC_UTTERANCE_PLAN_SCHEMA_VERSION,
        "organization_id": str(session.organization_id),
        "session_id": str(session.id),
        "scenario_instance_id": str(scenario.id),
        "communication_style_version_id": str(style_version.id),
        "policy_version": scenario.scenario_set.policy_version,
        "deterministic_seed": deterministic_seed,
        "catalog_version": catalog_version,
        "source_dialogue_digest": hashlib.sha256(encoded_dialogue).hexdigest(),
    }
    return hashlib.sha256(canonical_json_bytes(derivation_material)).hexdigest()


def compile_synthetic_utterance_plan(
    session: SimulationSession,
    scenario_instance: ScenarioInstance,
    *,
    communication_style_version: CommunicationStyleProfileVersion,
    canonical_source_dialogue: str,
    deterministic_seed: int,
    actor: User,
) -> SyntheticUtterancePlan:
    if (
        isinstance(deterministic_seed, bool)
        or not isinstance(deterministic_seed, int)
        or not 0 <= deterministic_seed <= MAX_BROWSER_SAFE_INTEGER
    ):
        raise SyntheticSpeechUnavailableError(
            "INVALID_SEED",
            "Synthetic speech derivation seed is invalid",
        )
    _validate_canonical_utterance_text(canonical_source_dialogue)
    with transaction.atomic():
        locked_session = (
            SimulationSession.objects.select_for_update()
            .select_related(
                "organization",
                "scenario_set__profile_version",
                "recipient",
            )
            .get(id=session.id)
        )
        locked_scenario = (
            ScenarioInstance.objects.select_for_update()
            .select_related(
                "scenario_set__profile_version",
                "content_record",
            )
            .get(id=scenario_instance.id)
        )
        locked_style = (
            CommunicationStyleProfileVersion.objects.select_for_update()
            .select_related(
                "organization",
                "style_profile__recipient",
                "source_profile_version",
                "consent_grant__details_record",
                "content_record",
            )
            .get(id=communication_style_version.id)
        )
        style = _require_utterance_plan_eligibility(
            locked_session,
            locked_scenario,
            locked_style,
            actor=actor,
            lock_consent=True,
        )
        if canonical_source_dialogue not in _allowed_scenario_dialogue(
            locked_session, locked_scenario
        ):
            raise SyntheticSpeechUnavailableError(
                "DIALOGUE_NOT_CANONICAL",
                "Only canonical versioned scenario dialogue may be presented",
            )
        catalog = load_speech_presentation_catalog()
        derivation_id = _utterance_plan_derivation_id(
            locked_session,
            locked_scenario,
            locked_style,
            canonical_source_dialogue=canonical_source_dialogue,
            deterministic_seed=deterministic_seed,
            catalog_version=str(catalog["catalog_version"]),
        )
        payload = _build_utterance_plan_payload(
            session=locked_session,
            style=style,
            canonical_source_dialogue=canonical_source_dialogue,
            style_version=locked_style,
            scenario=locked_scenario,
            seed=deterministic_seed,
            derivation_id=derivation_id,
            catalog=catalog,
        )
        existing = (
            SyntheticUtterancePlan.objects.select_for_update()
            .filter(
                session=locked_session,
                scenario_instance=locked_scenario,
                communication_style_version=locked_style,
                derivation_id=derivation_id,
                schema_version=SYNTHETIC_UTTERANCE_PLAN_SCHEMA_VERSION,
            )
            .first()
        )
        if existing is not None and existing.state == SyntheticUtterancePlanState.CURRENT:
            return existing
        if existing is not None:
            if (
                existing.state != SyntheticUtterancePlanState.STALE
                or existing.stale_reason_code != "SESSION_PAUSED"
                or existing.content_record is None
            ):
                raise SyntheticSpeechUnavailableError(
                    "PLAN_UNAVAILABLE",
                    "The prior synthetic presentation plan cannot be reused",
                )
            existing_payload = decrypt_linked_json(
                existing.content_record,
                organization_id=existing.organization_id,
                object_uuid=existing.id,
                record_type="synthetic_utterance_plan",
                schema_version=existing.schema_version,
                schema_name="synthetic_utterance_plan",
            )
            if (
                canonical_json_bytes(existing_payload) != canonical_json_bytes(payload)
                or existing.policy_version != locked_scenario.scenario_set.policy_version
                or existing.selected_variant_id != (payload["selected_variant_id"] or "")
                or existing.selected_variant_version != (payload["selected_variant_version"] or "")
                or existing.catalog_version != payload["catalog_version"]
                or existing.base_dialogue_digest != payload["base_dialogue_digest"]
                or existing.rendered_dialogue_digest != payload["rendered_dialogue_digest"]
                or existing.fallback_reason != (payload["fallback_reason"] or "")
            ):
                raise VaultIntegrityError(
                    "Paused synthetic utterance-plan content or metadata changed"
                )
            existing.state = SyntheticUtterancePlanState.CURRENT
            existing.stale_reason_code = ""
            existing.save(update_fields=("state", "stale_reason_code"))
            append_event(
                organization=locked_session.organization,
                actor_uuid=actor.id,
                action_code="synthetic_utterance_plan.reactivated",
                object_type="synthetic_utterance_plan",
                object_uuid=existing.id,
                result_code="SUCCESS",
                policy_version=locked_scenario.scenario_set.policy_version,
            )
            return existing
        plan_id = uuid.uuid5(
            UTTERANCE_PLAN_NAMESPACE,
            f"{locked_session.id}:{derivation_id}",
        )
        record = put_encrypted_json(
            organization=locked_session.organization,
            object_uuid=plan_id,
            record_type="synthetic_utterance_plan",
            schema_version=SYNTHETIC_UTTERANCE_PLAN_SCHEMA_VERSION,
            value=payload,
        )
        plan = SyntheticUtterancePlan.objects.create(
            id=plan_id,
            organization=locked_session.organization,
            session=locked_session,
            scenario_instance=locked_scenario,
            communication_style_version=locked_style,
            schema_version=SYNTHETIC_UTTERANCE_PLAN_SCHEMA_VERSION,
            policy_version=locked_scenario.scenario_set.policy_version,
            derivation_id=derivation_id,
            selected_variant_id=payload["selected_variant_id"] or "",
            selected_variant_version=payload["selected_variant_version"] or "",
            catalog_version=payload["catalog_version"],
            base_dialogue_digest=payload["base_dialogue_digest"],
            rendered_dialogue_digest=payload["rendered_dialogue_digest"],
            fallback_reason=payload["fallback_reason"] or "",
            content_record=record,
        )
        append_event(
            organization=locked_session.organization,
            actor_uuid=actor.id,
            action_code="synthetic_utterance_plan.created",
            object_type="synthetic_utterance_plan",
            object_uuid=plan.id,
            result_code="SUCCESS",
            policy_version=locked_scenario.scenario_set.policy_version,
        )
        return plan


def synthetic_utterance_plan_payload(
    plan: SyntheticUtterancePlan,
    *,
    actor: User,
) -> dict[str, Any]:
    if (
        plan.state != SyntheticUtterancePlanState.CURRENT
        or plan.content_record is None
        or plan.schema_version != SYNTHETIC_UTTERANCE_PLAN_SCHEMA_VERSION
    ):
        raise SyntheticSpeechUnavailableError(
            "PLAN_UNAVAILABLE",
            "Synthetic speech presentation plan is unavailable",
        )
    _require_utterance_plan_eligibility(
        plan.session,
        plan.scenario_instance,
        plan.communication_style_version,
        actor=actor,
        lock_consent=False,
    )
    payload = decrypt_linked_json(
        plan.content_record,
        organization_id=plan.organization_id,
        object_uuid=plan.id,
        record_type="synthetic_utterance_plan",
        schema_version=plan.schema_version,
        schema_name="synthetic_utterance_plan",
    )
    if (
        not isinstance(payload, dict)
        or payload.get("derivation_id") != plan.derivation_id
        or payload.get("communication_style_profile_version")
        != plan.communication_style_version.version_number
        or payload.get("scenario_version") != plan.scenario_instance.template_version
        or payload.get("policy_version") != plan.policy_version
        or (payload.get("selected_variant_id") or "") != plan.selected_variant_id
        or (payload.get("selected_variant_version") or "") != plan.selected_variant_version
        or payload.get("catalog_version") != plan.catalog_version
        or payload.get("base_dialogue_digest") != plan.base_dialogue_digest
        or payload.get("rendered_dialogue_digest") != plan.rendered_dialogue_digest
        or (payload.get("fallback_reason") or "") != plan.fallback_reason
    ):
        raise VaultIntegrityError("Synthetic utterance-plan metadata is invalid")
    for text_field in (
        payload["canonical_source_dialogue"],
        payload["rendered_display_dialogue"],
        *(chunk["text"] for chunk in payload["chunks"]),
    ):
        _reject_utterance_control_characters(text_field)
    repetition = payload["repetition"]
    if repetition["applied_repetitions"] > repetition["maximum_repetitions"]:
        raise VaultIntegrityError("Synthetic utterance repetition metadata is invalid")
    total_ms = payload["response_latency_ms"] + sum(
        chunk["pause_after_ms"] for chunk in payload["chunks"]
    )
    if total_ms > MAX_UTTERANCE_TOTAL_MS:
        raise VaultIntegrityError("Synthetic utterance-plan duration budget is invalid")
    if (
        isinstance(payload["deterministic_seed"], bool)
        or not isinstance(payload["deterministic_seed"], int)
        or not 0 <= payload["deterministic_seed"] <= MAX_BROWSER_SAFE_INTEGER
        or " ".join(chunk["text"] for chunk in payload["chunks"])
        != payload["rendered_display_dialogue"]
        or hashlib.sha256(payload["canonical_source_dialogue"].encode("utf-8")).hexdigest()
        != payload["base_dialogue_digest"]
        or hashlib.sha256(payload["rendered_display_dialogue"].encode("utf-8")).hexdigest()
        != payload["rendered_dialogue_digest"]
    ):
        raise VaultIntegrityError("Synthetic utterance-plan browser contract is invalid")
    return cast(dict[str, Any], payload)


def historical_utterance_plan_payload(
    plan: SyntheticUtterancePlan,
    *,
    actor: User,
) -> dict[str, Any]:
    """Read an authenticated stale v1 plan for authorized accountability review.

    Historical v1 plans are never returned to the candidate browser. Their old
    numeric contract is intentionally readable only through this server-side
    assessment/audit boundary; all current presentation remains v2-only.
    """

    if not (
        user_is_allowed(actor, plan.organization, "assessment.review")
        or user_is_allowed(actor, plan.organization, "audit.view")
    ):
        raise PermissionDenied("Historical presentation plan access is not authorized")
    if (
        plan.state != SyntheticUtterancePlanState.STALE
        or plan.schema_version != "1.0"
        or plan.content_record is None
        or plan.session.organization_id != plan.organization_id
        or plan.scenario_instance.organization_id != plan.organization_id
        or plan.communication_style_version.organization_id != plan.organization_id
        or plan.scenario_instance.scenario_set_id != plan.session.scenario_set_id
        or plan.communication_style_version.source_profile_version_id
        != plan.session.scenario_set.profile_version_id
        or plan.communication_style_version.style_profile.recipient_id != plan.session.recipient_id
    ):
        raise SyntheticSpeechUnavailableError(
            "HISTORICAL_PLAN_UNAVAILABLE",
            "Historical synthetic-speech presentation plan is unavailable",
        )
    payload = decrypt_linked_json(
        plan.content_record,
        organization_id=plan.organization_id,
        object_uuid=plan.id,
        record_type="synthetic_utterance_plan",
        schema_version="1.0",
        schema_name="synthetic_utterance_plan",
    )
    if (
        not isinstance(payload, dict)
        or payload.get("schema_version") != "1.0"
        or payload.get("derivation_id") != plan.derivation_id
        or payload.get("communication_style_profile_version")
        != plan.communication_style_version.version_number
        or payload.get("scenario_version") != plan.scenario_instance.template_version
        or payload.get("policy_version") != plan.policy_version
    ):
        raise VaultIntegrityError("Historical synthetic utterance-plan metadata is invalid")
    for text_field in (
        payload["canonical_source_dialogue"],
        payload["rendered_display_dialogue"],
        *(chunk["text"] for chunk in payload["chunks"]),
    ):
        _reject_utterance_control_characters(text_field)
    repetition = payload["repetition"]
    total_ms = payload["response_latency_ms"] + sum(
        chunk["pause_after_ms"] for chunk in payload["chunks"]
    )
    if (
        repetition["applied_repetitions"] > repetition["maximum_repetitions"]
        or total_ms > MAX_UTTERANCE_TOTAL_MS
        or isinstance(payload["deterministic_seed"], bool)
        or not isinstance(payload["deterministic_seed"], int)
        or not 0 <= payload["deterministic_seed"] <= MAX_LEGACY_UTTERANCE_SEED
        or " ".join(chunk["text"] for chunk in payload["chunks"])
        != payload["rendered_display_dialogue"]
    ):
        raise VaultIntegrityError("Historical synthetic utterance-plan content is invalid")
    return cast(dict[str, Any], payload)


def synthetic_utterance_browser_payload(
    full_plan: dict[str, Any],
) -> dict[str, Any]:
    """Project a validated full plan without canonical source dialogue.

    The browser receives only exact visible/spoken presentation data and bounded
    non-sensitive version/digest provenance. The encrypted full plan remains the
    source for authorized human review.
    """

    if full_plan.get("schema_version") != SYNTHETIC_UTTERANCE_PLAN_SCHEMA_VERSION or set(
        full_plan
    ) != SYNTHETIC_UTTERANCE_BROWSER_KEYS | {"canonical_source_dialogue"}:
        raise VaultIntegrityError("Synthetic utterance-plan projection source is invalid")
    projection = {key: full_plan[key] for key in sorted(SYNTHETIC_UTTERANCE_BROWSER_KEYS)}
    validate_schema(projection, "synthetic_utterance_browser_plan")
    if (
        " ".join(chunk["text"] for chunk in projection["chunks"])
        != projection["rendered_display_dialogue"]
    ):
        raise VaultIntegrityError("Synthetic utterance browser projection text diverged")
    # Django's json_script quotes Decimal values. Use the same precision-checked
    # numeric representation as the encrypted JSON before the template encodes it.
    return cast(dict[str, Any], json.loads(canonical_json_bytes(projection)))


def current_utterance_plan_derivation(
    session: SimulationSession,
    *,
    canonical_source_dialogue: str,
    actor: User,
) -> tuple[
    ScenarioInstance,
    CommunicationStyleProfileVersion,
    int,
    str,
]:
    """Resolve the exact current scenario/style and deterministic plan identity.

    This helper is read-only. It is safe for GET handlers and never creates a
    plan, advances a simulation, or updates presentation state.
    """
    encoded_dialogue = _validate_canonical_utterance_text(canonical_source_dialogue)
    authoritative = (
        SimulationSession.objects.select_related(
            "organization",
            "scenario_set__profile_version",
            "recipient",
        )
        .filter(id=session.id)
        .first()
    )
    if authoritative is None:
        raise SyntheticSpeechUnavailableError(
            "SESSION_UNAVAILABLE",
            "Synthetic speech presentation session is unavailable",
        )
    scenario = (
        authoritative.scenario_set.instances.select_related(
            "scenario_set__profile_version",
            "content_record",
        )
        .filter(ordinal=authoritative.current_ordinal)
        .first()
    )
    if scenario is None:
        raise SyntheticSpeechUnavailableError(
            "SCENARIO_UNAVAILABLE",
            "Synthetic speech presentation scenario is unavailable",
        )
    style = (
        CommunicationStyleProfileVersion.objects.select_related(
            "organization",
            "style_profile__recipient",
            "source_profile_version",
            "consent_grant__details_record",
            "content_record",
        )
        .filter(
            organization=authoritative.organization,
            source_profile_version=authoritative.scenario_set.profile_version,
            state=CommunicationStyleState.PUBLISHED,
        )
        .first()
    )
    if style is None:
        raise SyntheticSpeechUnavailableError(
            "STYLE_UNAVAILABLE",
            "A published communication-style profile is unavailable",
        )
    if canonical_source_dialogue not in _allowed_scenario_dialogue(authoritative, scenario):
        raise SyntheticSpeechUnavailableError(
            "DIALOGUE_NOT_CANONICAL",
            "Only canonical versioned scenario dialogue may be presented",
        )
    _require_utterance_plan_eligibility(
        authoritative,
        scenario,
        style,
        actor=actor,
        lock_consent=False,
    )
    seed_material = canonical_json_bytes(
        {
            "schema_version": "1.0",
            "session_id": str(authoritative.id),
            "scenario_instance_id": str(scenario.id),
            "communication_style_version_id": str(style.id),
            "source_dialogue_digest": hashlib.sha256(encoded_dialogue).hexdigest(),
        }
    )
    seed = (
        int.from_bytes(hashlib.sha256(seed_material).digest()[:7], "big") & MAX_BROWSER_SAFE_INTEGER
    )
    catalog = load_speech_presentation_catalog()
    derivation_id = _utterance_plan_derivation_id(
        authoritative,
        scenario,
        style,
        canonical_source_dialogue=canonical_source_dialogue,
        deterministic_seed=seed,
        catalog_version=str(catalog["catalog_version"]),
    )
    return scenario, style, seed, derivation_id


def create_current_utterance_plan(
    session: SimulationSession,
    *,
    canonical_source_dialogue: str,
    actor: User,
) -> dict[str, Any]:
    """Create the exact current plan; call only from an authorized POST path."""
    scenario, style, seed, _derivation_id = current_utterance_plan_derivation(
        session,
        canonical_source_dialogue=canonical_source_dialogue,
        actor=actor,
    )
    plan = compile_synthetic_utterance_plan(
        session,
        scenario,
        communication_style_version=style,
        canonical_source_dialogue=canonical_source_dialogue,
        deterministic_seed=seed,
        actor=actor,
    )
    return synthetic_utterance_plan_payload(plan, actor=actor)


def current_utterance_plan_payload(
    session: SimulationSession,
    *,
    canonical_source_dialogue: str,
    actor: User,
) -> dict[str, Any] | None:
    """Read the exact existing CURRENT plan without creating or updating data."""
    scenario, style, _seed, derivation_id = current_utterance_plan_derivation(
        session,
        canonical_source_dialogue=canonical_source_dialogue,
        actor=actor,
    )
    plan = (
        SyntheticUtterancePlan.objects.select_related(
            "organization",
            "session__organization",
            "session__scenario_set__profile_version",
            "scenario_instance__scenario_set__profile_version",
            "communication_style_version__style_profile__recipient",
            "communication_style_version__source_profile_version",
            "communication_style_version__consent_grant__details_record",
            "communication_style_version__content_record",
            "content_record",
        )
        .filter(
            organization=session.organization,
            session=session,
            scenario_instance=scenario,
            communication_style_version=style,
            derivation_id=derivation_id,
            state=SyntheticUtterancePlanState.CURRENT,
        )
        .first()
    )
    if plan is None:
        return None
    return synthetic_utterance_plan_payload(plan, actor=actor)


def _current_initial_dialogue(session: SimulationSession) -> str:
    authoritative = (
        SimulationSession.objects.select_related("scenario_set").filter(id=session.id).first()
    )
    if authoritative is None:
        raise SyntheticSpeechUnavailableError(
            "SESSION_UNAVAILABLE",
            "Synthetic speech presentation session is unavailable",
        )
    scenario = (
        authoritative.scenario_set.instances.select_related("content_record")
        .filter(ordinal=authoritative.current_ordinal)
        .first()
    )
    if scenario is None:
        raise SyntheticSpeechUnavailableError(
            "SCENARIO_UNAVAILABLE",
            "Synthetic speech presentation scenario is unavailable",
        )
    payload = scenario_instance_payload(scenario)
    return cast(str, payload["initial_state"]["synthetic_dialogue"])


def create_initial_utterance_plan(
    session: SimulationSession,
    *,
    actor: User,
) -> dict[str, Any]:
    """Create the current scenario's initial plan from an authorized POST path."""
    return create_current_utterance_plan(
        session,
        canonical_source_dialogue=_current_initial_dialogue(session),
        actor=actor,
    )


def initial_utterance_plan_payload(
    session: SimulationSession,
    *,
    actor: User,
) -> dict[str, Any] | None:
    """Retrieve the exact existing initial plan without any GET-side mutation."""
    return current_utterance_plan_payload(
        session,
        canonical_source_dialogue=_current_initial_dialogue(session),
        actor=actor,
    )


def get_or_create_initial_utterance_plan(
    session: SimulationSession,
    *,
    actor: User,
) -> dict[str, Any]:
    """Compatibility wrapper for command/demo POST-like workflows.

    Web GET handlers must use ``initial_utterance_plan_payload`` instead.
    """
    return create_initial_utterance_plan(session, actor=actor)


def has_effective_simulation_consent(
    organization: Organization,
    *,
    grant_id: uuid.UUID,
    recipient_id: uuid.UUID,
    at: Any | None = None,
    lock: bool = False,
) -> bool:
    """Validate the exact reviewed grant referenced by an assignment.

    A different active grant for the same recipient must never revive an old
    assignment whose referenced grant is revoked, expired, or otherwise invalid.
    """
    try:
        require_effective_consent(
            organization,
            subject_uuid=recipient_id,
            purpose=ConsentPurpose.SIMULATION,
            grant_id=grant_id,
            at=at,
            lock=lock,
        )
    except ConsentUnavailableError:
        return False
    return True


def _effective_assessment_retention_grant(
    session: SimulationSession,
    *,
    grant_id: uuid.UUID | None = None,
    lock: bool,
) -> ConsentGrant | None:
    bound_grant_id = grant_id or session.assessment_retention_consent_grant_id
    if bound_grant_id is None:
        return None
    try:
        return require_effective_consent(
            session.organization,
            subject_uuid=session.candidate_id,
            purpose=ConsentPurpose.ASSESSMENT_RETENTION,
            grant_id=bound_grant_id,
            lock=lock,
        )
    except ConsentUnavailableError:
        return None


def _require_effective_assessment_retention_consent(
    assessment: Assessment,
    *,
    lock: bool,
) -> ConsentGrant:
    grant = _effective_assessment_retention_grant(
        assessment.session,
        grant_id=assessment.retention_consent_grant_id,
        lock=lock,
    )
    if grant is None:
        raise AssessmentReviewError(
            "The assessment-retention consent bound to this assessment is no longer effective"
        )
    return grant


def _ensure_assessment_for_locked_completed_session(
    session: SimulationSession,
) -> Assessment:
    existing = (
        Assessment.objects.select_for_update()
        .filter(session=session)
        .select_related("retention_consent_grant", "assessment_plan")
        .first()
    )
    try:
        plan = (
            AssessmentPlanSnapshot.objects.select_for_update()
            .select_related("content_record", "profile_version", "scenario_set")
            .get(
                scenario_set=session.scenario_set,
                state=AssessmentPlanState.PUBLISHED,
            )
        )
    except AssessmentPlanSnapshot.DoesNotExist as exc:
        raise SimulationConflictError(
            "The published recipient-specific assessment plan is unavailable"
        ) from exc
    assessment_plan_payload(plan)
    if existing is not None:
        if existing.retention_consent_grant_id != session.assessment_retention_consent_grant_id:
            raise SimulationConflictError(
                "The assessment does not match the retention grant bound before participation"
            )
        if existing.assessment_plan_id != plan.id:
            raise SimulationConflictError(
                "The assessment does not match the scenario set's published assessment plan"
            )
        _require_effective_assessment_retention_consent(existing, lock=True)
        ensure_system_draft_observations(existing)
        return existing
    grant = _effective_assessment_retention_grant(
        session,
        grant_id=session.assessment_retention_consent_grant_id,
        lock=True,
    )
    if grant is None:
        raise SimulationConflictError(
            "The assessment-retention consent bound before participation is no longer effective"
        )
    assessment = Assessment.objects.create(
        organization=session.organization,
        session=session,
        retention_consent_grant=grant,
        assessment_plan=plan,
        rubric_version=session.scenario_set.rubric_version,
    )
    ensure_system_draft_observations(assessment)
    return assessment


def ensure_assessment_for_completed_session(session: SimulationSession) -> Assessment:
    """Idempotently create the review record from a completed real session."""
    with transaction.atomic():
        locked = (
            SimulationSession.objects.select_for_update()
            .select_related("organization", "scenario_set")
            .get(id=session.id)
        )
        if locked.state != SessionState.COMPLETED:
            raise SimulationConflictError("Only a completed session can create an assessment")
        return _ensure_assessment_for_locked_completed_session(locked)


def _require_effective_session_consent(session: SimulationSession) -> None:
    if not has_effective_simulation_consent(
        session.organization,
        grant_id=session.consent_grant_id,
        recipient_id=session.recipient_id,
        lock=True,
    ):
        raise _InactiveSessionConsent


def _require_effective_session_retention_consent(
    session: SimulationSession,
) -> ConsentGrant:
    grant = _effective_assessment_retention_grant(
        session,
        grant_id=session.assessment_retention_consent_grant_id,
        lock=True,
    )
    if grant is None:
        raise _InactiveSessionRetentionConsent
    return grant


def _require_effective_candidate_participation_consent(
    session: SimulationSession,
) -> ConsentGrant:
    grant_id = session.candidate_participation_consent_grant_id
    if grant_id is None:
        raise _InactiveSessionConsent
    try:
        return require_effective_consent(
            session.organization,
            subject_uuid=session.candidate_id,
            purpose=ConsentPurpose.CANDIDATE_PARTICIPATION,
            grant_id=grant_id,
            lock=True,
        )
    except ConsentUnavailableError as exc:
        raise _InactiveSessionConsent from exc


def _invalidate_unfinished_session(
    session_id: uuid.UUID,
    *,
    actor_uuid: uuid.UUID | None = None,
    reason_code: str = "CONSENT_UNAVAILABLE",
) -> None:
    with transaction.atomic():
        locked = (
            SimulationSession.objects.select_for_update()
            .select_related("organization", "scenario_set")
            .filter(id=session_id)
            .first()
        )
        if locked is None or locked.state not in {
            SessionState.NOT_STARTED,
            SessionState.IN_PROGRESS,
            SessionState.PAUSED,
        }:
            return
        locked.state = SessionState.INVALIDATED
        locked.engine_state = "UNAVAILABLE"
        locked.revision += 1
        SimulationSession.objects.filter(id=locked.id).update(
            state=SessionState.INVALIDATED,
            engine_state="UNAVAILABLE",
            revision=locked.revision,
            updated_at=timezone.now(),
        )
        SyntheticUtterancePlan.objects.filter(
            session=locked,
            state=SyntheticUtterancePlanState.CURRENT,
        ).update(
            state=SyntheticUtterancePlanState.STALE,
            stale_reason_code=reason_code[:80],
        )
        append_event(
            organization=locked.organization,
            actor_uuid=actor_uuid or locked.candidate_id,
            action_code="simulation.invalidated",
            object_type="simulation_session",
            object_uuid=locked.id,
            result_code="UNAVAILABLE",
            policy_version=locked.scenario_set.policy_version,
        )


def invalidate_unavailable_session(
    session: SimulationSession,
    *,
    actor: User,
) -> None:
    if session.candidate_id != actor.id:
        raise PermissionDenied
    _invalidate_unfinished_session(
        session.id,
        actor_uuid=actor.id,
        reason_code="SCENARIO_UNAVAILABLE",
    )


def _load_json(path: Path) -> dict[str, Any]:
    try:
        raw = _read_repository_artifact(
            path,
            maximum_bytes=4_194_304,
            purpose="Scenario ontology artifact",
        )
    except SafeFileError as exc:
        raise ScenarioError("Ontology source is unavailable or unsafe") from exc
    value = strict_json_loads(raw, max_bytes=4_194_304)
    if not isinstance(value, dict):
        raise ScenarioError("Ontology source must be a JSON object")
    return value


def load_ontology() -> dict[str, Any]:
    return _load_json(Path(settings.BASE_DIR) / "ontology" / "v1" / "scenario_ontology.json")


def load_rubric() -> dict[str, Any]:
    return _load_json(Path(settings.BASE_DIR) / "ontology" / "v1" / "rubric.json")


def assessment_plan_payload(plan: AssessmentPlanSnapshot) -> dict[str, Any]:
    """Return the authenticated, immutable applicability plan for a scenario set."""
    payload = decrypt_linked_json(
        plan.content_record,
        organization_id=plan.organization_id,
        object_uuid=plan.id,
        record_type="assessment_plan_snapshot",
        schema_version=plan.schema_version,
        schema_name="assessment_plan_snapshot",
    )
    if not isinstance(payload, dict):
        raise VaultIntegrityError("Assessment-plan snapshot is not a JSON object")
    calculated_digest = hashlib.sha256(canonical_json_bytes(payload)).hexdigest()
    if (
        payload.get("schema_version") != plan.schema_version
        or payload.get("plan_version") != plan.plan_version
        or payload.get("plan_id") != str(plan.id)
        or payload.get("organization_id") != str(plan.organization_id)
        or payload.get("recipient_id") != str(plan.recipient_id)
        or payload.get("profile_id") != str(plan.profile_version_id)
        or payload.get("profile_version") != plan.profile_version.version_number
        or payload.get("scenario_set_id") != str(plan.scenario_set_id)
        or payload.get("scenario_set_version") != plan.scenario_set.scenario_set_version
        or payload.get("rubric_version") != plan.rubric_version
        or payload.get("policy_version") != plan.policy_version
        or payload.get("generator_version") != plan.generator_version
        or payload.get("compiler_digest") != plan.compiler_digest
        or calculated_digest != plan.plan_digest
    ):
        raise VaultIntegrityError("Assessment-plan snapshot metadata does not match")
    return cast(dict[str, Any], payload)


def _assessment_plan_document(
    scenario_set: ScenarioSet,
    *,
    plan_id: uuid.UUID,
    instance_payloads: list[tuple[ScenarioInstance, dict[str, Any]]],
) -> dict[str, Any]:
    rubric = load_rubric()
    if rubric.get("rubric_version") != scenario_set.rubric_version:
        raise ScenarioError("Scenario set does not match the installed reviewed rubric")
    criteria = {str(item["criterion_code"]): item for item in rubric.get("criteria", [])}
    mapped: dict[str, list[tuple[ScenarioInstance, dict[str, Any]]]] = {}
    for instance, payload in instance_payloads:
        for raw_code in payload.get("rubric_mapping", []):
            code = str(raw_code)
            if code not in criteria:
                raise ScenarioError(
                    f"Scenario {instance.template_id} references an unknown rubric criterion"
                )
            mapped.setdefault(code, []).append((instance, payload))
    if not mapped:
        raise ScenarioError("A recipient-specific assessment plan needs a reviewed criterion")

    selected_criteria: list[dict[str, Any]] = []
    for code in sorted(mapped):
        criterion = criteria[code]
        scenario_references = [
            {
                "scenario_instance_id": str(instance.id),
                "scenario_ordinal": instance.ordinal,
                "template_id": instance.template_id,
                "category": instance.category,
            }
            for instance, _payload in sorted(mapped[code], key=lambda item: item[0].ordinal)
        ]
        fact_references_by_key: dict[tuple[str, str], dict[str, Any]] = {}
        for instance, payload in mapped[code]:
            for fact in payload.get("recorded_source_facts", []):
                source_item_id = str(fact.get("source_item_id", ""))
                fact_key = (str(instance.id), source_item_id)
                fact_references_by_key[fact_key] = {
                    "scenario_instance_id": str(instance.id),
                    "scenario_ordinal": instance.ordinal,
                    "source_item_id": source_item_id,
                    "source_label": str(fact.get("source_label", SourceLabel.INTERPRETATION)),
                    "verification_status": str(
                        fact.get("verification_status", VerificationStatus.UNVERIFIED)
                    ),
                    "dimension": str(fact.get("dimension", "OPEN_QUESTION")),
                    "use_classification": str(
                        fact.get(
                            "use_classification",
                            "CONTEXT_ONLY_REPORTED_OR_UNVERIFIED",
                        )
                    ),
                }
        selected_criteria.append(
            {
                "criterion_code": code,
                "title": str(criterion["title"]),
                "description": str(criterion["definition"]),
                "selection_reason_code": "INCLUDED_REVIEWED_SCENARIO_MAPPING",
                "selection_reason": (
                    "A published, human-authored scenario in this set maps observable "
                    "structured actions to this fixed rubric criterion."
                ),
                "scenario_references": scenario_references,
                "fact_references": [
                    fact_references_by_key[key] for key in sorted(fact_references_by_key)
                ],
            }
        )

    excluded_criteria = [
        {
            "criterion_code": code,
            "title": str(criteria[code]["title"]),
            "exclusion_reason_code": "NO_INCLUDED_SCENARIO_MAPPING",
            "exclusion_reason": (
                "No published scenario selected for this set maps to this fixed criterion."
            ),
        }
        for code in sorted(set(criteria) - set(mapped))
    ]
    excluded_facts_by_key: dict[tuple[str, str, str], dict[str, Any]] = {}
    assumptions: set[str] = set()
    limitations: set[str] = {
        "This plan selects from a fixed human-authored rubric; it is not a newly "
        "generated instrument.",
        "The plan and representative scenarios require human interpretation and do "
        "not predict job performance.",
    }
    for instance, payload in instance_payloads:
        assumptions.update(str(value) for value in payload.get("explicit_assumptions", []))
        limitations.update(str(value) for value in payload.get("limitations", []))
        for fact in payload.get("recorded_excluded_facts", []):
            source_item_id = str(fact.get("source_item_id", ""))
            reason = str(fact.get("reason", "NOT_INCLUDED"))
            excluded_key = (str(instance.id), source_item_id, reason)
            excluded_facts_by_key[excluded_key] = {
                "scenario_instance_id": str(instance.id),
                "scenario_ordinal": instance.ordinal,
                "source_item_id": source_item_id,
                "source_label": str(fact.get("source_label", SourceLabel.INTERPRETATION)),
                "verification_status": str(
                    fact.get("verification_status", VerificationStatus.UNVERIFIED)
                ),
                "dimension": str(fact.get("dimension", "OPEN_QUESTION")),
                "exclusion_reason_code": reason,
            }
    return {
        "schema_version": "1.0",
        "plan_version": ASSESSMENT_PLAN_VERSION,
        "plan_id": str(plan_id),
        "organization_id": str(scenario_set.organization_id),
        "recipient_id": str(scenario_set.profile_version.recipient_id),
        "profile_id": str(scenario_set.profile_version_id),
        "profile_version": scenario_set.profile_version.version_number,
        "scenario_set_id": str(scenario_set.id),
        "scenario_set_version": scenario_set.scenario_set_version,
        "rubric_version": scenario_set.rubric_version,
        "policy_version": scenario_set.policy_version,
        "compiler_digest": scenario_set.compiler_digest,
        "generator_version": ASSESSMENT_PLAN_GENERATOR_VERSION,
        "selected_criteria": selected_criteria,
        "excluded_criteria": excluded_criteria,
        "excluded_fact_references": [
            excluded_facts_by_key[key] for key in sorted(excluded_facts_by_key)
        ],
        "known_uncertainties": sorted(assumptions),
        "limitations": sorted(limitations),
    }


def ensure_assessment_plan_for_scenario_set(
    scenario_set: ScenarioSet,
    *,
    actor: User,
) -> AssessmentPlanSnapshot:
    """Create or verify the one deterministic, encrypted plan bound to a set."""
    with transaction.atomic():
        locked = (
            ScenarioSet.objects.select_for_update()
            .select_related("organization", "profile_version__recipient", "reviewed_by")
            .get(id=scenario_set.id)
        )
        rows = list(
            locked.instances.select_related(
                "content_record", "scenario_set__profile_version"
            ).order_by("ordinal", "id")
        )
        if not rows or any(row.content_record_id is None for row in rows):
            raise ScenarioError("Assessment plan cannot use missing or erased scenario content")
        instance_payloads = [(row, scenario_instance_payload(row)) for row in rows]
        plan_id = uuid.uuid5(
            ASSESSMENT_PLAN_NAMESPACE,
            f"{locked.id}|{ASSESSMENT_PLAN_GENERATOR_VERSION}",
        )
        document = _assessment_plan_document(
            locked,
            plan_id=plan_id,
            instance_payloads=instance_payloads,
        )
        validate_schema(document, "assessment_plan_snapshot")
        plan_digest = hashlib.sha256(canonical_json_bytes(document)).hexdigest()
        existing = (
            AssessmentPlanSnapshot.objects.select_for_update()
            .filter(scenario_set=locked)
            .select_related("content_record", "profile_version", "scenario_set")
            .first()
        )
        if existing is not None:
            if (
                existing.id != plan_id
                or existing.plan_digest != plan_digest
                or existing.compiler_digest != locked.compiler_digest
                or existing.generator_version != ASSESSMENT_PLAN_GENERATOR_VERSION
            ):
                raise ScenarioError("A conflicting assessment-plan snapshot already exists")
            assessment_plan_payload(existing)
            return existing
        record = put_encrypted_json(
            organization=locked.organization,
            object_uuid=plan_id,
            record_type="assessment_plan_snapshot",
            schema_version="1.0",
            value=document,
        )
        is_published = locked.state == ScenarioSetState.PUBLISHED
        reviewer = locked.reviewed_by if is_published else None
        if is_published and reviewer is None:
            raise ScenarioError("A published scenario set has no accountable reviewer")
        plan = AssessmentPlanSnapshot.objects.create(
            id=plan_id,
            organization=locked.organization,
            scenario_set=locked,
            profile_version=locked.profile_version,
            recipient=locked.profile_version.recipient,
            content_record=record,
            plan_version=ASSESSMENT_PLAN_VERSION,
            rubric_version=locked.rubric_version,
            policy_version=locked.policy_version,
            generator_version=ASSESSMENT_PLAN_GENERATOR_VERSION,
            compiler_digest=locked.compiler_digest,
            plan_digest=plan_digest,
            state=(
                AssessmentPlanState.PUBLISHED if is_published else AssessmentPlanState.GENERATED
            ),
            created_by=actor,
            reviewed_by=reviewer,
            published_at=locked.published_at if is_published else None,
        )
        append_event(
            organization=locked.organization,
            actor_uuid=actor.id,
            action_code="assessment_plan.generated",
            object_type="assessment_plan_snapshot",
            object_uuid=plan.id,
            result_code="SUCCESS",
            policy_version=locked.policy_version,
        )
        return plan


def deterministic_compile(
    profile_facts: list[dict[str, Any]],
    templates: list[dict[str, Any]],
    *,
    seed: int | str,
    mode: str,
    count: int = 8,
    organization_id: uuid.UUID | str | None = None,
    profile_id: uuid.UUID | str | None = None,
    profile_version: int = 1,
    scenario_set_version: str = "1.0",
) -> dict[str, Any]:
    """Compile stable instances; text is data and never interpreted as instructions."""
    operational_mode = validate_mode(mode)
    if isinstance(seed, bool):
        raise ScenarioError("Seed must be an integer")
    if isinstance(seed, str):
        if not seed.isascii() or not seed.isdigit():
            raise ScenarioError("Seed must be a non-negative integer")
        numeric_seed = int(seed)
    elif isinstance(seed, int):
        numeric_seed = seed
    else:
        raise ScenarioError("Seed must be a non-negative integer")
    if not 0 <= numeric_seed <= 9_223_372_036_854_775_807:
        raise ScenarioError("Seed is outside the supported 64-bit range")
    if count < 6 or count > 10:
        raise ScenarioError("Scenario count must be between six and ten")
    eligible_templates = [
        item
        for item in templates
        if item.get("state") == "PUBLISHED" and item.get("template_id") and item.get("transitions")
    ]
    if len(eligible_templates) < count:
        raise ScenarioError("Not enough published scenario templates")
    for template in eligible_templates:
        try:
            validate_scenario_template_graph(template)
        except ScenarioGraphValidationError as exc:
            raise ScenarioError(f"Published scenario graph is invalid: {exc}") from exc

    def stable_rank(template: dict[str, Any]) -> str:
        material = f"{numeric_seed}\x1f{template['template_id']}".encode()
        return hashlib.sha256(material).hexdigest()

    eligible_facts: list[dict[str, Any]] = []
    excluded_facts: list[dict[str, Any]] = []
    conflict_groups = {
        str(item.get("conflict_group"))
        for item in profile_facts
        if item.get("conflict_group")
        and sum(
            1
            for candidate in profile_facts
            if candidate.get("conflict_group") == item.get("conflict_group")
        )
        > 1
    }
    for fact in sorted(profile_facts, key=lambda item: str(item.get("id", ""))):
        fact_id = str(fact.get("id", ""))
        reason = ""
        verification_status = str(fact.get("verification_status", VerificationStatus.UNVERIFIED))
        if verification_status == VerificationStatus.REJECTED:
            reason = "REJECTED_SOURCE"
        elif verification_status == VerificationStatus.CONFLICTED:
            reason = "CONFLICTED_SOURCE"
        elif fact.get("source_label") == SourceLabel.SPECULATION:
            reason = "SPECULATION_EXCLUDED"
        elif not fact.get("may_use_for_scenarios", False):
            reason = "NOT_AUTHORIZED_FOR_SCENARIO_USE"
        elif fact.get("conflict_group") in conflict_groups or fact.get("conflict_group"):
            reason = "UNRESOLVED_CONFLICT"
        elif fact.get("is_stale", False):
            reason = "STALE_SOURCE"
        elif (
            fact.get("dimension") in SAFETY_CRITICAL_PROFILE_DIMENSIONS
            and verification_status != VerificationStatus.VERIFIED
        ):
            reason = "UNVERIFIED_SAFETY_RULE"
        if reason:
            excluded_facts.append(
                {
                    "source_item_id": fact_id,
                    "reason": reason,
                    "source_label": str(fact.get("source_label", SourceLabel.INTERPRETATION)),
                    "verification_status": verification_status,
                    "dimension": str(fact.get("dimension", "OPEN_QUESTION")),
                    "profile_version": profile_version,
                    "exclusion_rationale": {
                        "REJECTED_SOURCE": "A reviewer rejected this source item.",
                        "CONFLICTED_SOURCE": "The item is explicitly marked conflicted.",
                        "SPECULATION_EXCLUDED": "Speculation never controls a scenario.",
                        "NOT_AUTHORIZED_FOR_SCENARIO_USE": (
                            "The source item is not authorized for scenario use."
                        ),
                        "UNRESOLVED_CONFLICT": (
                            "The source belongs to an unresolved conflict and no account "
                            "was chosen."
                        ),
                        "STALE_SOURCE": "The source review date predates this profile snapshot.",
                        "UNVERIFIED_SAFETY_RULE": (
                            "Safety and escalation rules require verified human review."
                        ),
                    }[reason],
                }
            )
        else:
            use_classification = (
                "VERIFIED_CONTEXT_AND_SELECTION"
                if verification_status == VerificationStatus.VERIFIED
                else "CONTEXT_ONLY_REPORTED_OR_UNVERIFIED"
            )
            eligible_facts.append({**fact, "use_classification": use_classification})
    excluded = sorted(excluded_facts, key=lambda item: (item["source_item_id"], item["reason"]))

    def personalization_rank(template: dict[str, Any]) -> tuple[int, str, str]:
        authorized_dimensions = set(template.get("authorized_profile_inputs", []))
        verified_matches = sum(
            1
            for fact in eligible_facts
            if fact["use_classification"] == "VERIFIED_CONTEXT_AND_SELECTION"
            and fact.get("dimension") in authorized_dimensions
        )
        return (-verified_matches, stable_rank(template), str(template["template_id"]))

    ordered_templates = sorted(eligible_templates, key=personalization_rank)
    fact_digest = hashlib.sha256(
        canonical_json_bytes(
            [
                {
                    "id": str(item.get("id")),
                    "dimension": item.get("dimension"),
                    "source_label": item.get("source_label"),
                    "verification_status": item.get("verification_status"),
                    "source_date": item.get("source_date"),
                    "review_by": item.get("review_by"),
                    "use_classification": item.get("use_classification"),
                    "content": item.get("content", ""),
                }
                for item in eligible_facts
            ]
        )
    ).hexdigest()
    instances: list[dict[str, Any]] = []
    for ordinal, template in enumerate(ordered_templates[:count], start=1):
        template_id = str(template["template_id"])
        stable_name = f"{numeric_seed}|{fact_digest}|{template_id}|{ordinal}|{operational_mode}"
        instance_id = uuid.uuid5(COMPILER_NAMESPACE, stable_name)
        authorized_dimensions = set(template.get("authorized_profile_inputs", []))
        source_facts = [
            item
            for item in eligible_facts
            if not authorized_dimensions or item.get("dimension") in authorized_dimensions
        ]
        outside_dimension = [
            {
                "source_item_id": str(item.get("id")),
                "reason": "OUTSIDE_TEMPLATE_DIMENSIONS",
                "source_label": str(item.get("source_label", SourceLabel.INTERPRETATION)),
                "verification_status": str(
                    item.get("verification_status", VerificationStatus.UNVERIFIED)
                ),
                "dimension": str(item.get("dimension", "OPEN_QUESTION")),
                "profile_version": profile_version,
                "exclusion_rationale": (
                    "The reviewed template does not accept this profile dimension."
                ),
            }
            for item in eligible_facts
            if authorized_dimensions and item.get("dimension") not in authorized_dimensions
        ]
        verification_map = {
            "VERIFIED": "VERIFIED",
            "PENDING": "PENDING",
            "CONFLICTED": "CONFLICTED",
            "REJECTED": "CONFLICTED",
            "UNVERIFIED": "UNVERIFIED",
        }
        recorded_facts = [
            {
                "source_item_id": str(item.get("id")),
                "source_label": item.get("source_label"),
                "content": str(item.get("content", ""))[:4000],
                "verification_status": verification_map.get(
                    str(item.get("verification_status", "UNVERIFIED")), "UNVERIFIED"
                ),
                "dimension": str(item.get("dimension", "OPEN_QUESTION")),
                "source_date": item.get("source_date"),
                "review_by": item.get("review_by"),
                "profile_version": profile_version,
                "use_classification": item["use_classification"],
                "inclusion_rationale": (
                    "Verified source item may influence reviewed template selection and context."
                    if item["use_classification"] == "VERIFIED_CONTEXT_AND_SELECTION"
                    else "Reported or unverified source is context only and remains uncertain."
                ),
            }
            for item in source_facts
        ]
        transitions = [
            {
                "transition_id": str(item["transition_id"]),
                "from_state": str(item["from_state"]),
                "action_codes": [str(item["action_code"])],
                "to_state": str(item["to_state"]),
                "simulated_response": str(item["synthetic_response"]),
                "reveals_information_codes": sorted(str(code) for code in item.get("reveals", [])),
                "resistance_delta": int(item.get("resistance_delta", 0)),
                "critical_human_review": bool(item.get("critical_review", False)),
                "introduces_second_risk": bool(item.get("introduces_second_risk", False)),
                "terminal": bool(item.get("terminal", False)),
            }
            for item in template["transitions"]
        ]
        default_org = uuid.uuid5(COMPILER_NAMESPACE, "determinism-organization")
        default_profile = uuid.uuid5(COMPILER_NAMESPACE, f"determinism-profile|{fact_digest}")
        instance = {
            "schema_version": "1.0",
            "scenario_instance_id": str(instance_id),
            "content_identity": str(instance_id),
            "compiler_version": COMPILER_VERSION,
            "fact_mapping_version": FACT_MAPPING_VERSION,
            "source_template_id": template_id,
            "source_scenario_version": str(template.get("scenario_version", "1.0")),
            "scenario_set_version": scenario_set_version,
            "organization_id": str(organization_id or default_org),
            "profile_id": str(profile_id or default_profile),
            "profile_version": profile_version,
            "seed": numeric_seed,
            "stable_order": ordinal - 1,
            "category": str(template["category"]),
            "operational_mode": operational_mode,
            "ontology_version": str(template.get("ontology_version", "1.0")),
            "rubric_version": str(template.get("rubric_version", "1.0")),
            "policy_version": str(template.get("policy_version", "1.0")),
            "prompt": (
                f"{template.get('title', template_id)}. "
                f"{template.get('intended_learning_or_observation_goal', '')}"
            ).strip(),
            "recorded_source_facts": recorded_facts,
            "recorded_excluded_facts": sorted(
                excluded + outside_dimension,
                key=lambda item: (item["source_item_id"], item["reason"]),
            ),
            "personalization": {
                "verified_selection_fact_count": sum(
                    1
                    for item in recorded_facts
                    if item["use_classification"] == "VERIFIED_CONTEXT_AND_SELECTION"
                ),
                "context_only_fact_count": sum(
                    1
                    for item in recorded_facts
                    if item["use_classification"] == "CONTEXT_ONLY_REPORTED_OR_UNVERIFIED"
                ),
                "excluded_fact_count": len(excluded) + len(outside_dimension),
                "context_labels": sorted(
                    {
                        f"{item['dimension']} · {item['verification_status']}"
                        for item in recorded_facts
                    }
                ),
            },
            "explicit_assumptions": sorted(
                {
                    *(str(item) for item in template.get("relevant_uncertainties", [])),
                    *(
                        {
                            "Reported or unverified profile context remains uncertain and does "
                            "not control executable scenario logic."
                        }
                        if any(
                            item["use_classification"] == "CONTEXT_ONLY_REPORTED_OR_UNVERIFIED"
                            for item in recorded_facts
                        )
                        else set()
                    ),
                }
            ),
            "initial_state": template["initial_state_details"],
            "transition_table": transitions,
            "rubric_mapping": sorted(set(template.get("rubric_links", []))),
            "safety_boundary": str(template["safety_boundary"]),
            "limitations": sorted(str(item) for item in template.get("limitations", [])),
            "generated_at": "2026-07-26T00:00:00Z",
        }
        instances.append(instance)
    return {
        "schema_version": "1.0",
        "seed": numeric_seed,
        "operational_mode": operational_mode,
        "instances": instances,
    }


def compile_scenario_set(
    profile: ProfileVersion,
    *,
    categories: list[str],
    seed: str,
    mode: str,
    actor: User,
    consent_grant: ConsentGrant | uuid.UUID | None = None,
    count: int = 8,
) -> ScenarioSet:
    if not user_is_allowed(actor, profile.organization, "scenario.generate"):
        raise ScenarioError("Actor is not authorized to generate scenarios for this organization")
    if profile.state != ProfileState.PUBLISHED:
        raise ScenarioError("Only a published profile may generate a scenario set")
    selected_grant_id = (
        consent_grant.id if isinstance(consent_grant, ConsentGrant) else consent_grant
    )
    if selected_grant_id is None:
        raise ScenarioError("Select an exact effective scenario-use consent grant")
    try:
        require_effective_consent(
            profile.organization,
            subject_uuid=profile.recipient_id,
            purpose=ConsentPurpose.SCENARIO_USE,
            grant_id=selected_grant_id,
        )
    except ConsentUnavailableError as exc:
        raise ScenarioError(
            "The selected scenario-use consent grant is not currently effective"
        ) from exc
    ontology = load_ontology()
    rubric = load_rubric()
    templates = ontology.get("templates", [])
    if categories:
        selected = [item for item in templates if item.get("category") in set(categories)]
    else:
        selected = templates
    facts: list[dict[str, Any]] = []
    profile_reference_date = (
        profile.published_at.date() if profile.published_at is not None else timezone.localdate()
    )
    for item in profile.items.select_related("content_record").order_by("id"):
        payload = profile_item_payload(item)
        facts.append(
            {
                "id": str(item.id),
                "dimension": item.dimension,
                "source_label": item.source_label,
                "content": payload["content"],
                "verification_status": item.verification_status,
                "source_date": item.source_date.isoformat(),
                "review_by": item.review_by.isoformat() if item.review_by else None,
                "is_stale": bool(item.review_by and item.review_by < profile_reference_date),
                "may_use_for_scenarios": item.may_use_for_scenarios,
                "conflict_group": item.conflict_group,
            }
        )
    compiled = DeterministicLocalScenarioCompiler().compile(
        profile_facts=facts,
        templates=selected,
        seed=seed,
        mode=mode,
        count=count,
        organization_id=str(profile.organization_id),
        profile_id=str(profile.id),
        profile_version=profile.version_number,
    )
    digest = hashlib.sha256(canonical_json_bytes(compiled)).hexdigest()
    scenario_set_id = uuid.uuid5(
        COMPILER_NAMESPACE,
        (f"scenario-set|{profile.organization_id}|{profile.id}|{selected_grant_id}|{digest}"),
    )
    with transaction.atomic():
        locked_profile = (
            ProfileVersion.objects.select_for_update()
            .select_related("organization", "recipient")
            .get(id=profile.id)
        )
        if not user_is_allowed(
            actor,
            locked_profile.organization,
            "scenario.generate",
        ):
            raise ScenarioError(
                "Actor is not authorized to generate scenarios for this organization"
            )
        if locked_profile.state != ProfileState.PUBLISHED:
            raise ScenarioError(
                "The published profile changed before generation could be persisted"
            )
        try:
            exact_grant = require_effective_consent(
                locked_profile.organization,
                subject_uuid=locked_profile.recipient_id,
                purpose=ConsentPurpose.SCENARIO_USE,
                grant_id=selected_grant_id,
                lock=True,
            )
        except ConsentUnavailableError as exc:
            raise ScenarioError(
                "The selected scenario-use consent changed before generation could be persisted"
            ) from exc
        scenario_set, created = ScenarioSet.objects.get_or_create(
            id=scenario_set_id,
            defaults={
                "organization": locked_profile.organization,
                "profile_version": locked_profile,
                "consent_grant": exact_grant,
                "ontology_version": str(ontology.get("ontology_version", "1.0")),
                "rubric_version": str(rubric.get("rubric_version", "1.0")),
                "operational_mode": validate_mode(mode),
                "seed": str(compiled["seed"]),
                "selected_categories": sorted(set(categories)),
                "difficulty_distribution": {"STANDARD": count},
                "compiler_digest": digest,
                "created_by": actor,
            },
        )
        if not created:
            if (
                scenario_set.organization_id != locked_profile.organization_id
                or scenario_set.profile_version_id != locked_profile.id
                or scenario_set.consent_grant_id != exact_grant.id
                or scenario_set.compiler_digest != digest
                or scenario_set.seed != str(compiled["seed"])
                or scenario_set.operational_mode != validate_mode(mode)
                or scenario_set.selected_categories != sorted(set(categories))
                or scenario_set.difficulty_distribution != {"STANDARD": count}
                or scenario_set.instances.count() != len(compiled["instances"])
                or scenario_set.instances.filter(content_record__isnull=True).exists()
            ):
                raise ScenarioError(
                    "An incomplete or conflicting scenario replay exists; no new data was written"
                )
            ensure_assessment_plan_for_scenario_set(scenario_set, actor=actor)
            append_event(
                organization=locked_profile.organization,
                actor_uuid=actor.id,
                action_code="scenario_set.generation_reused",
                object_type="scenario_set",
                object_uuid=scenario_set.id,
                result_code="SUCCESS",
                policy_version=scenario_set.policy_version,
            )
            return scenario_set
        for instance in compiled["instances"]:
            content_identity = uuid.UUID(instance["content_identity"])
            instance_id = uuid.uuid5(scenario_set.id, str(content_identity))
            persisted_instance = {
                **instance,
                "scenario_instance_id": str(instance_id),
                "content_identity": str(content_identity),
            }
            try:
                validate_schema(persisted_instance, "generated_scenario_instance")
            except StrictJsonError:
                # The schema is authoritative and compilation must fail before persistence.
                raise
            record = put_encrypted_json(
                organization=locked_profile.organization,
                object_uuid=instance_id,
                record_type="scenario_instance",
                schema_version="1.0",
                value=persisted_instance,
            )
            ScenarioInstance.objects.create(
                id=instance_id,
                organization=locked_profile.organization,
                scenario_set=scenario_set,
                ordinal=persisted_instance["stable_order"] + 1,
                template_id=persisted_instance["source_template_id"],
                category=persisted_instance["category"],
                template_version=persisted_instance["source_scenario_version"],
                content_record=record,
            )
        ensure_assessment_plan_for_scenario_set(scenario_set, actor=actor)
        append_event(
            organization=locked_profile.organization,
            actor_uuid=actor.id,
            action_code="scenario_set.generated",
            object_type="scenario_set",
            object_uuid=scenario_set.id,
            result_code="SUCCESS",
            policy_version=scenario_set.policy_version,
        )
        return scenario_set


def require_effective_scenario_set_consent(
    scenario_set: ScenarioSet,
    *,
    lock: bool = False,
) -> ConsentGrant:
    if scenario_set.consent_grant_id is None:
        raise ScenarioError("Scenario set has no bound scenario-use consent grant")
    try:
        return require_effective_consent(
            scenario_set.organization,
            subject_uuid=scenario_set.profile_version.recipient_id,
            purpose=ConsentPurpose.SCENARIO_USE,
            grant_id=scenario_set.consent_grant_id,
            lock=lock,
        )
    except ConsentUnavailableError as exc:
        raise ScenarioError(
            "The exact scenario-use consent bound to this set is no longer effective"
        ) from exc


def publish_scenario_set(scenario_set: ScenarioSet, *, reviewer: User) -> ScenarioSet:
    if not user_is_allowed(reviewer, scenario_set.organization, "scenario.review"):
        raise ScenarioError("Reviewer is not authorized to publish scenarios for this organization")
    with transaction.atomic():
        locked = (
            ScenarioSet.objects.select_for_update()
            .select_related("organization", "profile_version", "consent_grant")
            .get(id=scenario_set.id)
        )
        if not user_is_allowed(reviewer, locked.organization, "scenario.review"):
            raise ScenarioError(
                "Reviewer is not authorized to publish scenarios for this organization"
            )
        if locked.state not in {ScenarioSetState.GENERATED, ScenarioSetState.UNDER_REVIEW}:
            raise ScenarioError("Scenario set cannot be published from its current state")
        if locked.profile_version.state != ProfileState.PUBLISHED:
            raise ScenarioError("A stale or revoked profile cannot publish a new scenario set")
        if not 6 <= locked.instances.count() <= 10:
            raise ScenarioError("Published scenario sets require six to ten instances")
        if locked.instances.filter(content_record__isnull=True).exists():
            raise ScenarioError("Erased scenario content cannot be published or assigned")
        require_effective_scenario_set_consent(locked, lock=True)
        plan = ensure_assessment_plan_for_scenario_set(locked, actor=reviewer)
        plan = AssessmentPlanSnapshot.objects.select_for_update().get(id=plan.id)
        locked.state = ScenarioSetState.PUBLISHED
        locked.reviewed_by = reviewer
        locked.published_at = timezone.now()
        locked.save(update_fields=("state", "reviewed_by", "published_at"))
        plan.state = AssessmentPlanState.PUBLISHED
        plan.reviewed_by = reviewer
        plan.published_at = locked.published_at
        plan.save(update_fields=("state", "reviewed_by", "published_at"))
        append_event(
            organization=locked.organization,
            actor_uuid=reviewer.id,
            action_code="assessment_plan.published",
            object_type="assessment_plan_snapshot",
            object_uuid=plan.id,
            result_code="SUCCESS",
            policy_version=locked.policy_version,
        )
        append_event(
            organization=locked.organization,
            actor_uuid=reviewer.id,
            action_code="scenario_set.published",
            object_type="scenario_set",
            object_uuid=locked.id,
            result_code="SUCCESS",
        )
        return locked


def assign_simulation_session(
    scenario_set: ScenarioSet,
    *,
    candidate: User,
    simulation_consent: ConsentGrant,
    candidate_participation_consent: ConsentGrant,
    assessment_retention_consent: ConsentGrant,
    actor: User,
    request_token: uuid.UUID,
) -> SimulationSession:
    """Create one replay-safe assignment with both exact purpose grants bound."""
    organization = scenario_set.organization
    if not user_is_allowed(actor, organization, "simulation.assign"):
        raise PermissionDenied
    if not _is_actual_candidate(candidate, organization):
        raise ValidationError("The selected candidate is not an active participant")
    session_id = uuid.uuid5(
        ASSIGNMENT_NAMESPACE,
        f"{organization.id}:{actor.id}:{request_token}",
    )
    with transaction.atomic():
        locked_set = (
            ScenarioSet.objects.select_for_update()
            .select_related("organization", "profile_version__recipient", "consent_grant")
            .get(id=scenario_set.id)
        )
        if locked_set.organization_id != organization.id:
            raise PermissionDenied
        if locked_set.state != ScenarioSetState.PUBLISHED:
            raise ValidationError("Only a published scenario set can be assigned")
        require_effective_scenario_set_consent(locked_set, lock=True)
        try:
            plan = AssessmentPlanSnapshot.objects.select_for_update().get(
                scenario_set=locked_set,
                state=AssessmentPlanState.PUBLISHED,
            )
        except AssessmentPlanSnapshot.DoesNotExist as exc:
            raise ValidationError(
                "This scenario set has no published recipient-specific assessment plan"
            ) from exc
        assessment_plan_payload(plan)
        try:
            exact_simulation_grant = require_effective_consent(
                organization,
                subject_uuid=locked_set.profile_version.recipient_id,
                purpose=ConsentPurpose.SIMULATION,
                grant_id=simulation_consent.id,
                lock=True,
            )
            exact_retention_grant = require_effective_consent(
                organization,
                subject_uuid=candidate.id,
                purpose=ConsentPurpose.ASSESSMENT_RETENTION,
                grant_id=assessment_retention_consent.id,
                lock=True,
            )
            exact_participation_grant = require_effective_consent(
                organization,
                subject_uuid=candidate.id,
                purpose=ConsentPurpose.CANDIDATE_PARTICIPATION,
                grant_id=candidate_participation_consent.id,
                lock=True,
            )
        except ConsentUnavailableError as exc:
            raise ValidationError(
                "The selected purpose-specific consent changed before assignment"
            ) from exc
        existing = SimulationSession.objects.select_for_update().filter(id=session_id).first()
        expected = (
            locked_set.id,
            locked_set.profile_version.recipient_id,
            candidate.id,
            exact_simulation_grant.id,
            exact_participation_grant.id,
            exact_retention_grant.id,
        )
        if existing is not None:
            actual = (
                existing.scenario_set_id,
                existing.recipient_id,
                existing.candidate_id,
                existing.consent_grant_id,
                existing.candidate_participation_consent_grant_id,
                existing.assessment_retention_consent_grant_id,
            )
            if actual != expected:
                raise SimulationConflictError(
                    "Assignment request token was already used for different inputs"
                )
            return existing
        session = SimulationSession.objects.create(
            id=session_id,
            organization=organization,
            scenario_set=locked_set,
            recipient=locked_set.profile_version.recipient,
            candidate=candidate,
            consent_grant=exact_simulation_grant,
            candidate_participation_consent_grant=exact_participation_grant,
            assessment_retention_consent_grant=exact_retention_grant,
        )
        append_event(
            organization=organization,
            actor_uuid=actor.id,
            action_code="simulation.assigned",
            object_type="simulation_session",
            object_uuid=session.id,
            result_code="SUCCESS",
            policy_version=locked_set.policy_version,
        )
        return session


def assign_simulation_sessions(
    scenario_set: ScenarioSet,
    *,
    candidates: list[User],
    simulation_consent: ConsentGrant,
    actor: User,
    request_token: uuid.UUID,
) -> list[SimulationSession]:
    """Atomically and replay-safely assign one scenario set to several candidates."""
    unique_candidates = {candidate.id: candidate for candidate in candidates}
    if not unique_candidates:
        raise ValidationError("Select at least one candidate")
    if len(unique_candidates) != len(candidates):
        raise ValidationError("Each candidate may be selected only once")
    if len(unique_candidates) > 25:
        raise ValidationError("Select no more than 25 candidates at once")
    sessions: list[SimulationSession] = []
    with transaction.atomic():
        for candidate in sorted(unique_candidates.values(), key=lambda item: str(item.id)):
            try:
                participation_grant = require_effective_consent(
                    scenario_set.organization,
                    subject_uuid=candidate.id,
                    subject_kind=ConsentSubjectKind.CARE_WORKER_CANDIDATE,
                    purpose=ConsentPurpose.CANDIDATE_PARTICIPATION,
                    lock=True,
                )
                retention_grant = require_effective_consent(
                    scenario_set.organization,
                    subject_uuid=candidate.id,
                    subject_kind=ConsentSubjectKind.CARE_WORKER_CANDIDATE,
                    purpose=ConsentPurpose.ASSESSMENT_RETENTION,
                    lock=True,
                )
            except ConsentUnavailableError as exc:
                raise ValidationError(
                    "Every selected candidate needs active participation and "
                    "assessment-retention consent before assignment"
                ) from exc
            candidate_request_token = uuid.uuid5(request_token, str(candidate.id))
            sessions.append(
                assign_simulation_session(
                    scenario_set,
                    candidate=candidate,
                    simulation_consent=simulation_consent,
                    candidate_participation_consent=participation_grant,
                    assessment_retention_consent=retention_grant,
                    actor=actor,
                    request_token=candidate_request_token,
                )
            )
    return sessions


def accept_candidate_notice(
    session: SimulationSession,
    *,
    candidate: User,
    understood: bool,
    notice_version: str = NOTICE_VERSION,
    disclosure_digest: str = NOTICE_DIGEST,
) -> CandidateNoticeAcceptance:
    """Atomically attach the current notice once to the candidate's own attempt."""
    if not _is_actual_candidate(candidate, session.organization):
        raise PermissionDenied
    if understood is not True:
        raise ValidationError("Explicit acknowledgement of the current notice is required")
    if notice_version != NOTICE_VERSION or disclosure_digest != NOTICE_DIGEST:
        raise ValidationError("The candidate notice changed; review the current notice")
    with transaction.atomic():
        locked = (
            SimulationSession.objects.select_for_update()
            .select_related("organization", "scenario_set", "notice_acceptance")
            .get(id=session.id)
        )
        if locked.candidate_id != candidate.id:
            raise PermissionDenied
        if locked.state != SessionState.NOT_STARTED:
            raise SimulationConflictError("Notice can be accepted only before participation")
        if locked.notice_acceptance_id is not None:
            acceptance = locked.notice_acceptance
            if (
                acceptance is None
                or acceptance.candidate_id != candidate.id
                or acceptance.notice_version != NOTICE_VERSION
                or acceptance.disclosure_digest != NOTICE_DIGEST
            ):
                raise SimulationConflictError(
                    "This attempt is attached to a different or outdated notice"
                )
            return acceptance
        acceptance = CandidateNoticeAcceptance.objects.create(
            organization=locked.organization,
            candidate=candidate,
            notice_version=NOTICE_VERSION,
            accepted_at=timezone.now(),
            disclosure_digest=NOTICE_DIGEST,
        )
        locked.notice_acceptance = acceptance
        locked.revision += 1
        locked.save(update_fields=("notice_acceptance", "revision", "updated_at"))
        append_event(
            organization=locked.organization,
            actor_uuid=candidate.id,
            action_code="candidate_notice.accepted",
            object_type="simulation_session",
            object_uuid=locked.id,
            result_code="SUCCESS",
            policy_version=locked.scenario_set.policy_version,
        )
        return acceptance


def decline_candidate_notice(
    session: SimulationSession,
    *,
    candidate: User,
) -> SimulationSession:
    """Record an explicit, non-punitive exit before any simulation work begins."""
    if not _is_actual_candidate(candidate, session.organization):
        raise PermissionDenied
    with transaction.atomic():
        locked = (
            SimulationSession.objects.select_for_update()
            .select_related("organization", "scenario_set")
            .get(id=session.id)
        )
        if locked.candidate_id != candidate.id:
            raise PermissionDenied
        if locked.state == SessionState.ABANDONED:
            return locked
        if locked.state != SessionState.NOT_STARTED:
            raise SimulationConflictError("This attempt has already started")
        locked.state = SessionState.ABANDONED
        locked.revision += 1
        locked.save(update_fields=("state", "revision", "updated_at"))
        append_event(
            organization=locked.organization,
            actor_uuid=candidate.id,
            action_code="candidate_notice.declined",
            object_type="simulation_session",
            object_uuid=locked.id,
            result_code="SUCCESS",
            policy_version=locked.scenario_set.policy_version,
        )
        return locked


def start_session(
    session: SimulationSession,
    *,
    candidate: User,
    request_token: uuid.UUID | None = None,
    expected_revision: int | None = None,
) -> SimulationSession:
    if not _is_actual_candidate(candidate, session.organization):
        raise PermissionDenied
    control_token, control_revision = _session_control_inputs(
        session,
        request_token=request_token,
        expected_revision=expected_revision,
    )
    try:
        with transaction.atomic():
            locked = (
                SimulationSession.objects.select_for_update()
                .select_related(
                    "organization",
                    "scenario_set",
                    "notice_acceptance",
                    "assessment_retention_consent_grant",
                )
                .get(id=session.id)
            )
            if locked.candidate_id != candidate.id:
                raise PermissionDenied
            if _session_control_replay(
                locked,
                candidate=candidate,
                action=SessionControlAction.START,
                request_token=control_token,
                expected_revision=control_revision,
            ):
                return locked
            if locked.revision != control_revision:
                raise SimulationConflictError(
                    "Session changed in another tab; reload before starting"
                )
            if locked.state != SessionState.NOT_STARTED:
                raise SimulationConflictError("Only a not-started session can start")
            if locked.scenario_set.state != ScenarioSetState.PUBLISHED:
                raise SimulationConflictError("Assigned scenario set is not published")
            if locked.scenario_set.profile_version.state != ProfileState.PUBLISHED:
                raise SimulationConflictError(
                    "The assigned profile version is no longer current for participation"
                )
            if (
                locked.notice_acceptance is None
                or locked.notice_acceptance.candidate_id != candidate.id
                or locked.notice_acceptance.notice_version != NOTICE_VERSION
                or locked.notice_acceptance.disclosure_digest != NOTICE_DIGEST
            ):
                raise SimulationConflictError(
                    "Acceptance of the current candidate notice is required"
                )
            _require_effective_session_consent(locked)
            _require_effective_candidate_participation_consent(locked)
            _require_effective_session_retention_consent(locked)
            require_effective_scenario_set_consent(locked.scenario_set, lock=True)
            assigned_instances = list(
                locked.scenario_set.instances.select_related("content_record").order_by("ordinal")
            )
            if not assigned_instances:
                raise SimulationConflictError(
                    "The assigned scenario set is incomplete; no session work was saved"
                )
            if [item.ordinal for item in assigned_instances] != list(
                range(1, len(assigned_instances) + 1)
            ):
                raise SimulationConflictError(
                    "The assigned scenario sequence is incomplete; no session work was saved"
                )
            for assigned_instance in assigned_instances:
                if assigned_instance.content_record is None:
                    raise SimulationConflictError(
                        "Scenario content was erased; this assignment cannot be started"
                    )
                scenario_instance_payload(assigned_instance)
            first = locked.scenario_set.instances.order_by("ordinal").first()
            if first is None:
                raise SimulationConflictError("Scenario set contains no instances")
            if first.content_record is None:
                raise SimulationConflictError(
                    "Scenario content was erased; this assignment cannot be started"
                )
            instance = scenario_instance_payload(first)
            locked.state = SessionState.IN_PROGRESS
            locked.current_ordinal = first.ordinal
            locked.engine_state = instance["initial_state"]["state_code"]
            locked.started_at = timezone.now()
            locked.revision += 1
            locked.save()
            _record_session_control(
                locked,
                candidate=candidate,
                action=SessionControlAction.START,
                request_token=control_token,
                expected_revision=control_revision,
                expected_state=SessionState.NOT_STARTED,
            )
            append_event(
                organization=locked.organization,
                actor_uuid=candidate.id,
                action_code="simulation.started",
                object_type="simulation_session",
                object_uuid=locked.id,
                result_code="SUCCESS",
                policy_version=locked.scenario_set.policy_version,
            )
            return locked
    except _InactiveSessionConsent as exc:
        _invalidate_unfinished_session(session.id, actor_uuid=candidate.id)
        raise SimulationConflictError(
            "The assigned simulation consent is no longer effective; a new grant and attempt "
            "require human review"
        ) from exc
    except _InactiveSessionRetentionConsent as exc:
        raise SimulationConflictError(
            "A current candidate assessment-retention consent grant must be bound before the "
            "simulation starts; no session work was saved"
        ) from exc


def request_accommodation(
    session: SimulationSession, *, candidate: User, requested_adjustment: str
) -> SimulationSession:
    if not _is_actual_candidate(candidate, session.organization):
        raise PermissionDenied
    if not requested_adjustment.strip() or len(requested_adjustment) > 2000:
        raise ValidationError("Accommodation request must contain 1 to 2,000 characters")
    try:
        with transaction.atomic():
            locked = (
                SimulationSession.objects.select_for_update()
                .select_related("organization", "scenario_set", "accommodation_record")
                .get(id=session.id)
            )
            if locked.candidate_id != candidate.id:
                raise PermissionDenied
            if locked.state not in {
                SessionState.NOT_STARTED,
                SessionState.IN_PROGRESS,
                SessionState.PAUSED,
            }:
                raise SimulationConflictError(
                    "An accommodation request cannot be changed after this attempt ended"
                )
            _require_effective_session_consent(locked)
            _require_effective_candidate_participation_consent(locked)
            prior_revision = (
                locked.accommodation_record.revision
                if locked.accommodation_record is not None
                else None
            )
            value = {
                "schema_version": "1.0",
                "requested_adjustment": requested_adjustment,
            }
            if locked.accommodation_record is not None:
                existing_value = decrypt_linked_json(
                    locked.accommodation_record,
                    organization_id=locked.organization_id,
                    object_uuid=locked.id,
                    record_type="simulation_accommodation",
                    schema_version="1.0",
                )
                if existing_value == value:
                    append_event(
                        organization=locked.organization,
                        actor_uuid=candidate.id,
                        action_code="simulation.accommodation_replayed",
                        object_type="simulation_session",
                        object_uuid=locked.id,
                        result_code="SUCCESS",
                        policy_version=locked.scenario_set.policy_version,
                    )
                    return locked
            record = put_encrypted_json(
                organization=locked.organization,
                object_uuid=locked.id,
                record_type="simulation_accommodation",
                schema_version="1.0",
                value=value,
                expected_revision=prior_revision,
            )
            locked.accommodation_requested = True
            locked.accommodation_record = record
            locked.save(
                update_fields=("accommodation_requested", "accommodation_record", "updated_at")
            )
            append_event(
                organization=locked.organization,
                actor_uuid=candidate.id,
                action_code=(
                    "simulation.accommodation_updated"
                    if prior_revision is not None
                    else "simulation.accommodation_requested"
                ),
                object_type="simulation_session",
                object_uuid=locked.id,
                result_code="SUCCESS",
                policy_version=locked.scenario_set.policy_version,
            )
            return locked
    except _InactiveSessionConsent as exc:
        _invalidate_unfinished_session(session.id, actor_uuid=candidate.id)
        raise SimulationConflictError(
            "The assigned simulation consent is no longer effective; the request was not saved"
        ) from exc


def pause_session(
    session: SimulationSession,
    *,
    candidate: User,
    request_token: uuid.UUID | None = None,
    expected_revision: int | None = None,
) -> SimulationSession:
    if not _is_actual_candidate(candidate, session.organization):
        raise PermissionDenied
    control_token, control_revision = _session_control_inputs(
        session,
        request_token=request_token,
        expected_revision=expected_revision,
    )
    with transaction.atomic():
        locked = (
            SimulationSession.objects.select_for_update()
            .select_related("organization", "scenario_set")
            .get(id=session.id)
        )
        if locked.candidate_id != candidate.id:
            raise PermissionDenied
        if _session_control_replay(
            locked,
            candidate=candidate,
            action=SessionControlAction.PAUSE,
            request_token=control_token,
            expected_revision=control_revision,
        ):
            return locked
        if locked.revision != control_revision:
            raise SimulationConflictError("Session changed in another tab; reload before pausing")
        if locked.state != SessionState.IN_PROGRESS:
            raise SimulationConflictError("Session cannot be paused")
        locked.state = SessionState.PAUSED
        locked.revision += 1
        locked.save(update_fields=("state", "revision", "updated_at"))
        _record_session_control(
            locked,
            candidate=candidate,
            action=SessionControlAction.PAUSE,
            request_token=control_token,
            expected_revision=control_revision,
            expected_state=SessionState.IN_PROGRESS,
        )
        SyntheticUtterancePlan.objects.filter(
            session=locked,
            state=SyntheticUtterancePlanState.CURRENT,
        ).update(
            state=SyntheticUtterancePlanState.STALE,
            stale_reason_code="SESSION_PAUSED",
        )
        append_event(
            organization=locked.organization,
            actor_uuid=candidate.id,
            action_code="simulation.paused",
            object_type="simulation_session",
            object_uuid=locked.id,
            result_code="SUCCESS",
            policy_version=locked.scenario_set.policy_version,
        )
        return locked


def resume_session(
    session: SimulationSession,
    *,
    candidate: User,
    request_token: uuid.UUID | None = None,
    expected_revision: int | None = None,
) -> SimulationSession:
    if not _is_actual_candidate(candidate, session.organization):
        raise PermissionDenied
    control_token, control_revision = _session_control_inputs(
        session,
        request_token=request_token,
        expected_revision=expected_revision,
    )
    try:
        with transaction.atomic():
            locked = (
                SimulationSession.objects.select_for_update()
                .select_related("organization", "scenario_set")
                .get(id=session.id)
            )
            if locked.candidate_id != candidate.id:
                raise PermissionDenied
            if _session_control_replay(
                locked,
                candidate=candidate,
                action=SessionControlAction.RESUME,
                request_token=control_token,
                expected_revision=control_revision,
            ):
                return locked
            if locked.revision != control_revision:
                raise SimulationConflictError(
                    "Session changed in another tab; reload before resuming"
                )
            if locked.state != SessionState.PAUSED:
                raise SimulationConflictError("Session cannot be resumed")
            _require_effective_session_consent(locked)
            _require_effective_candidate_participation_consent(locked)
            _require_effective_session_retention_consent(locked)
            locked.state = SessionState.IN_PROGRESS
            locked.revision += 1
            locked.save(update_fields=("state", "revision", "updated_at"))
            _record_session_control(
                locked,
                candidate=candidate,
                action=SessionControlAction.RESUME,
                request_token=control_token,
                expected_revision=control_revision,
                expected_state=SessionState.PAUSED,
            )
            append_event(
                organization=locked.organization,
                actor_uuid=candidate.id,
                action_code="simulation.resumed",
                object_type="simulation_session",
                object_uuid=locked.id,
                result_code="SUCCESS",
                policy_version=locked.scenario_set.policy_version,
            )
            if locked.organization.synthetic_speech_enabled:
                latest = (
                    locked.turns.filter(scenario_instance__ordinal=locked.current_ordinal)
                    .select_related("dialogue_record")
                    .order_by("-sequence")
                    .first()
                )
                try:
                    if latest is None:
                        create_initial_utterance_plan(locked, actor=candidate)
                    else:
                        dialogue = simulation_turn_dialogue(latest, allow_erased=True)
                        if dialogue is not None:
                            create_current_utterance_plan(
                                locked,
                                actor=candidate,
                                canonical_source_dialogue=dialogue["synthetic_response"],
                            )
                except SyntheticSpeechUnavailableError:
                    # A withdrawn or unavailable speech plan leaves the text attempt usable.
                    pass
            return locked
    except _InactiveSessionConsent as exc:
        _invalidate_unfinished_session(session.id, actor_uuid=candidate.id)
        raise SimulationConflictError(
            "The assigned simulation consent is no longer effective; this attempt cannot resume"
        ) from exc
    except _InactiveSessionRetentionConsent as exc:
        _invalidate_unfinished_session(
            session.id,
            actor_uuid=candidate.id,
            reason_code="ASSESSMENT_RETENTION_UNAVAILABLE",
        )
        raise SimulationConflictError(
            "Assessment-retention consent is no longer effective; this attempt cannot resume"
        ) from exc


def abandon_session(
    session: SimulationSession,
    *,
    candidate: User,
    request_token: uuid.UUID | None = None,
    expected_revision: int | None = None,
) -> SimulationSession:
    if not _is_actual_candidate(candidate, session.organization):
        raise PermissionDenied
    control_token, control_revision = _session_control_inputs(
        session,
        request_token=request_token,
        expected_revision=expected_revision,
    )
    with transaction.atomic():
        locked = (
            SimulationSession.objects.select_for_update()
            .select_related("organization", "scenario_set")
            .get(id=session.id)
        )
        if locked.candidate_id != candidate.id:
            raise PermissionDenied
        if _session_control_replay(
            locked,
            candidate=candidate,
            action=SessionControlAction.ABANDON,
            request_token=control_token,
            expected_revision=control_revision,
        ):
            return locked
        if locked.revision != control_revision:
            raise SimulationConflictError("Session changed in another tab; reload before leaving")
        if locked.state not in {
            SessionState.NOT_STARTED,
            SessionState.IN_PROGRESS,
            SessionState.PAUSED,
        }:
            raise SimulationConflictError("Session cannot be abandoned")
        expected_state = locked.state
        locked.state = SessionState.ABANDONED
        locked.revision += 1
        locked.save(update_fields=("state", "revision", "updated_at"))
        _record_session_control(
            locked,
            candidate=candidate,
            action=SessionControlAction.ABANDON,
            request_token=control_token,
            expected_revision=control_revision,
            expected_state=expected_state,
        )
        SyntheticUtterancePlan.objects.filter(
            session=locked,
            state=SyntheticUtterancePlanState.CURRENT,
        ).update(
            state=SyntheticUtterancePlanState.STALE,
            stale_reason_code="SESSION_ABANDONED",
        )
        append_event(
            organization=locked.organization,
            actor_uuid=candidate.id,
            action_code="simulation.abandoned",
            object_type="simulation_session",
            object_uuid=locked.id,
            result_code="SUCCESS",
            policy_version=locked.scenario_set.policy_version,
        )
        return locked


def apply_turn(
    session: SimulationSession,
    *,
    candidate: User,
    action_codes: list[str],
    question_code: str = "",
    rationale: str = "",
    request_token: uuid.UUID,
    expected_revision: int,
) -> SimulationTurn:
    if not _is_actual_candidate(candidate, session.organization):
        raise PermissionDenied
    if len(action_codes) != 1:
        raise ValidationError("Select exactly one structured action")
    if len(rationale) > 2000:
        raise ValidationError("Optional rationale exceeds 2,000 characters")
    try:
        with transaction.atomic():
            locked = SimulationSession.objects.select_for_update().get(id=session.id)
            if locked.candidate_id != candidate.id:
                raise PermissionDenied
            replay = locked.turns.filter(request_token=request_token).first()
            if replay is not None:
                return replay
            if locked.state != SessionState.IN_PROGRESS:
                raise SimulationConflictError("Session is not in progress")
            _require_effective_session_consent(locked)
            _require_effective_candidate_participation_consent(locked)
            _require_effective_session_retention_consent(locked)
            return _apply_turn_to_locked_session(
                locked,
                candidate=candidate,
                action_codes=action_codes,
                question_code=question_code,
                rationale=rationale,
                request_token=request_token,
                expected_revision=expected_revision,
            )
    except _InactiveSessionConsent as exc:
        _invalidate_unfinished_session(session.id, actor_uuid=candidate.id)
        raise SimulationConflictError(
            "The assigned simulation consent is no longer effective; no new turn was saved"
        ) from exc
    except _InactiveSessionRetentionConsent as exc:
        _invalidate_unfinished_session(
            session.id,
            actor_uuid=candidate.id,
            reason_code="ASSESSMENT_RETENTION_UNAVAILABLE",
        )
        raise SimulationConflictError(
            "Assessment-retention consent is no longer effective; no new turn was saved"
        ) from exc


def _apply_turn_to_locked_session(
    locked: SimulationSession,
    *,
    candidate: User,
    action_codes: list[str],
    question_code: str,
    rationale: str,
    request_token: uuid.UUID,
    expected_revision: int,
) -> SimulationTurn:
    if locked.revision != expected_revision:
        raise SimulationConflictError("Session changed in another tab; reload before continuing")
    instance_row = locked.scenario_set.instances.get(ordinal=locked.current_ordinal)
    if instance_row.content_record is None:
        raise SimulationConflictError("Scenario content was erased; no simulation turn was saved")
    instance = scenario_instance_payload(instance_row)
    available = {
        code for transition in instance["transition_table"] for code in transition["action_codes"]
    }
    if any(code not in available for code in action_codes):
        raise ValidationError("Selected action is unavailable in this scenario")
    matching: dict[str, Any] | None = None
    selected_code = ""
    for code in action_codes:
        matching = next(
            (
                item
                for item in instance["transition_table"]
                if item["from_state"] == locked.engine_state and code in item["action_codes"]
            ),
            None,
        )
        if matching:
            selected_code = code
            break
    if matching is None:
        raise ValidationError("No transition exists for the selected action in this state")
    if selected_code.startswith("ASK_"):
        if question_code != selected_code:
            raise ValidationError(
                "The clarifying question must exactly match the selected versioned action"
            )
    elif question_code:
        raise ValidationError("A clarifying question is unavailable for this action")
    sequence = locked.turns.count() + 1
    if sequence > 50:
        raise SimulationConflictError("Bounded session turn limit reached")
    turn_id = uuid.uuid4()
    rationale_record = None
    if rationale:
        rationale_record = put_encrypted_json(
            organization=locked.organization,
            object_uuid=turn_id,
            record_type="candidate_rationale",
            schema_version="1.0",
            value={"schema_version": "1.0", "text": rationale},
        )
    dialogue_record = put_encrypted_json(
        organization=locked.organization,
        object_uuid=turn_id,
        record_type="synthetic_dialogue",
        schema_version="1.0",
        value={
            "schema_version": "1.0",
            "synthetic_response": interview_reply(
                locked,
                instance_row.template_id,
                instance_row.template_version,
                matching["simulated_response"],
            ),
            "revealed_context_codes": matching.get("reveals_information_codes", []),
        },
    )
    response_payload = {
        "schema_version": "1.0",
        "action_codes": action_codes,
        "question_code": question_code or None,
        "state_before": locked.engine_state,
        "state_after": matching["to_state"],
        "transition_code": f"{locked.engine_state}:{selected_code}",
        "critical_review": bool(matching.get("critical_human_review")),
    }
    validate_schema(response_payload, "simulation_turn_response")
    response_record = put_encrypted_json(
        organization=locked.organization,
        object_uuid=turn_id,
        record_type="simulation_turn_response",
        schema_version="1.0",
        value=response_payload,
    )
    turn = SimulationTurn.objects.create(
        id=turn_id,
        organization=locked.organization,
        session=locked,
        scenario_instance=instance_row,
        sequence=sequence,
        request_token=request_token,
        response_record=response_record,
        rationale_record=rationale_record,
        dialogue_record=dialogue_record,
    )
    if matching.get("terminal"):
        next_instance = (
            locked.scenario_set.instances.filter(ordinal__gt=locked.current_ordinal)
            .order_by("ordinal")
            .first()
        )
        if next_instance is None:
            locked.state = SessionState.COMPLETED
            locked.completed_at = timezone.now()
        else:
            locked.current_ordinal = next_instance.ordinal
            if next_instance.content_record is None:
                raise SimulationConflictError(
                    "The next scenario content was erased; no transition was saved"
                )
            next_payload = scenario_instance_payload(next_instance)
            locked.engine_state = next_payload["initial_state"]["state_code"]
    else:
        locked.engine_state = matching["to_state"]
    locked.revision += 1
    locked.save()
    if locked.state == SessionState.COMPLETED:
        _ensure_assessment_for_locked_completed_session(locked)
    append_event(
        organization=locked.organization,
        actor_uuid=candidate.id,
        action_code="simulation.turn_saved",
        object_type="simulation_session",
        object_uuid=locked.id,
        result_code="SUCCESS",
        policy_version=locked.scenario_set.policy_version,
    )
    return turn


def system_draft_observation_payload(
    observation: SystemDraftObservation,
) -> dict[str, Any]:
    payload = decrypt_linked_json(
        observation.draft_record,
        organization_id=observation.organization_id,
        object_uuid=observation.id,
        record_type="system_draft_observation",
        schema_version="1.0",
        schema_name="system_draft_observation",
    )
    if (
        not isinstance(payload, dict)
        or payload.get("schema_version") != observation.draft_record.schema_version
        or payload.get("draft_id") != str(observation.id)
        or payload.get("organization_id") != str(observation.organization_id)
        or payload.get("assessment_id") != str(observation.assessment_id)
        or payload.get("session_id") != str(observation.assessment.session_id)
        or payload.get("turn_id") != str(observation.turn_id)
        or payload.get("scenario_instance_id") != str(observation.turn.scenario_instance_id)
        or payload.get("criterion_code") != observation.criterion_code
        or payload.get("rubric_version") != observation.rubric_version
        or payload.get("generator_version") != observation.generator_version
        or payload.get("rule_version") != observation.rule_version
        or payload.get("reason_code") != observation.reason_code
    ):
        raise VaultIntegrityError("System-drafted observation metadata does not match")
    source_response = simulation_turn_response(observation.turn, allow_erased=True)
    if (
        source_response is None
        or payload.get("source_response_digest")
        != hashlib.sha256(canonical_json_bytes(source_response)).hexdigest()
    ):
        raise VaultIntegrityError("System-drafted observation source evidence does not match")
    return cast(dict[str, Any], payload)


def system_draft_disposition_payload(
    observation: SystemDraftObservation,
) -> dict[str, Any] | None:
    record = observation.disposition_record
    if record is None:
        return None
    payload = decrypt_linked_json(
        record,
        organization_id=observation.organization_id,
        object_uuid=observation.id,
        record_type="system_draft_disposition",
        schema_version="1.0",
        schema_name="system_draft_disposition",
    )
    resulting_finding = observation.resulting_finding
    if observation.resulting_finding_id is not None and resulting_finding is None:
        raise VaultIntegrityError("System-draft resulting finding is unavailable")
    expected_finding = resulting_finding.finding if resulting_finding is not None else None
    if (
        not isinstance(payload, dict)
        or payload.get("schema_version") != record.schema_version
        or payload.get("draft_id") != str(observation.id)
        or payload.get("assessment_id") != str(observation.assessment_id)
        or payload.get("criterion_code") != observation.criterion_code
        or payload.get("disposition") != observation.disposition
        or payload.get("actor_id") != str(observation.disposition_actor_id)
        or payload.get("finding") != expected_finding
    ):
        raise VaultIntegrityError("System-draft disposition metadata does not match")
    return cast(dict[str, Any], payload)


def _selected_assessment_plan_codes(assessment: Assessment) -> set[str]:
    plan = assessment.assessment_plan
    if plan is None:
        return set()
    payload = assessment_plan_payload(plan)
    return {str(item["criterion_code"]) for item in payload.get("selected_criteria", [])}


def ensure_system_draft_observations(
    assessment: Assessment,
) -> list[SystemDraftObservation]:
    """Create deterministic evidence pointers from structured transitions only."""
    with transaction.atomic():
        locked = (
            Assessment.objects.select_for_update()
            .select_related(
                "organization",
                "assessment_plan__content_record",
                "assessment_plan__profile_version",
                "assessment_plan__scenario_set",
                "session__scenario_set",
            )
            .get(id=assessment.id)
        )
        plan = locked.assessment_plan
        if plan is None:
            raise AssessmentReviewError(
                "System drafts require a published recipient-specific assessment plan"
            )
        if plan.state != AssessmentPlanState.PUBLISHED:
            raise AssessmentReviewError("The bound assessment plan is not published")
        selected_codes = _selected_assessment_plan_codes(locked)
        turns = list(
            locked.session.turns.select_related(
                "response_record",
                "scenario_instance__content_record",
                "scenario_instance__scenario_set__profile_version",
            ).order_by("sequence", "id")
        )
        candidates: dict[str, list[tuple[SimulationTurn, dict[str, Any], dict[str, Any]]]] = {
            code: [] for code in selected_codes
        }
        for turn in turns:
            response = simulation_turn_response(turn, allow_erased=True)
            if response is None or turn.scenario_instance.content_record_id is None:
                continue
            scenario = scenario_instance_payload(turn.scenario_instance)
            for code in set(scenario.get("rubric_mapping", [])) & selected_codes:
                candidates[code].append((turn, response, scenario))

        results: list[SystemDraftObservation] = []
        created_count = 0
        for criterion_code in sorted(selected_codes):
            available = candidates[criterion_code]
            if not available:
                continue
            turn, response, scenario = min(
                available,
                key=lambda item: (
                    not bool(item[1]["critical_review"]),
                    item[0].sequence,
                    str(item[0].id),
                ),
            )
            reason_code = (
                "STRUCTURED_CRITICAL_TRANSITION"
                if response["critical_review"]
                else "STRUCTURED_TRANSITION_OBSERVED"
            )
            draft_id = uuid.uuid5(
                SYSTEM_DRAFT_NAMESPACE,
                (f"{locked.id}|{criterion_code}|{turn.id}|{SYSTEM_DRAFT_RULE_VERSION}"),
            )
            action_codes = sorted(str(code) for code in response["action_codes"])
            document = {
                "schema_version": "1.0",
                "draft_id": str(draft_id),
                "organization_id": str(locked.organization_id),
                "assessment_id": str(locked.id),
                "session_id": str(locked.session_id),
                "turn_id": str(turn.id),
                "scenario_instance_id": str(turn.scenario_instance_id),
                "criterion_code": criterion_code,
                "rubric_version": locked.rubric_version,
                "structured_evidence": {
                    "action_codes": action_codes,
                    "state_before": str(response["state_before"]),
                    "state_after": str(response["state_after"]),
                    "transition_code": str(response["transition_code"]),
                    "critical_human_review": bool(response["critical_review"]),
                },
                "reason_code": reason_code,
                "explanation": (
                    "This system-drafted observation points to a recorded structured action "
                    f"and state transition for human review against {criterion_code}. It does "
                    "not assign a finding or evaluate optional free text."
                ),
                "generator_version": SYSTEM_DRAFT_GENERATOR_VERSION,
                "rule_version": SYSTEM_DRAFT_RULE_VERSION,
                "source_response_digest": hashlib.sha256(
                    canonical_json_bytes(response)
                ).hexdigest(),
                "uncertainty_and_limitations": sorted(
                    {
                        "A structured transition is evidence to inspect, not an automatic grade.",
                        "Candidate rationale, voice, timing, accommodation, and writing "
                        "style are ignored.",
                        *sorted(str(value) for value in scenario.get("limitations", [])),
                    }
                ),
            }
            validate_schema(document, "system_draft_observation")
            existing = (
                SystemDraftObservation.objects.select_for_update()
                .filter(
                    assessment=locked,
                    criterion_code=criterion_code,
                    rule_version=SYSTEM_DRAFT_RULE_VERSION,
                )
                .select_related("draft_record", "assessment", "turn")
                .first()
            )
            if existing is not None:
                if (
                    existing.id != draft_id
                    or system_draft_observation_payload(existing) != document
                ):
                    raise AssessmentReviewError(
                        "A conflicting system-drafted observation already exists"
                    )
                results.append(existing)
                continue
            record = put_encrypted_json(
                organization=locked.organization,
                object_uuid=draft_id,
                record_type="system_draft_observation",
                schema_version="1.0",
                value=document,
            )
            results.append(
                SystemDraftObservation.objects.create(
                    id=draft_id,
                    organization=locked.organization,
                    assessment=locked,
                    turn=turn,
                    criterion_code=criterion_code,
                    rubric_version=locked.rubric_version,
                    generator_version=SYSTEM_DRAFT_GENERATOR_VERSION,
                    rule_version=SYSTEM_DRAFT_RULE_VERSION,
                    reason_code=reason_code,
                    draft_record=record,
                )
            )
            created_count += 1
        if created_count:
            append_event(
                organization=locked.organization,
                actor_uuid=locked.session.candidate_id,
                action_code="assessment.system_drafts_generated",
                object_type="assessment",
                object_uuid=locked.id,
                result_code="SUCCESS",
                policy_version=locked.session.scenario_set.policy_version,
            )
        return results


def add_finding(
    assessment: Assessment,
    *,
    reviewer: User,
    criterion_code: str,
    finding: str,
    turn: SimulationTurn,
    observed_action: str,
    evidence_excerpt: str,
    explanation: str,
    uncertainty: str,
    origin: str = "HUMAN_AUTHORED",
) -> AssessmentFinding:
    if not user_is_allowed(reviewer, assessment.organization, "assessment.review"):
        raise AssessmentReviewError(
            "Reviewer is not authorized for this organization's assessments"
        )
    if reviewer.id == assessment.session.candidate_id:
        raise AssessmentReviewError("A candidate cannot review their own assessment")
    if (
        turn.session_id != assessment.session_id
        or turn.organization_id != assessment.organization_id
    ):
        raise AssessmentReviewError("Evidence turn does not belong to this assessment")
    if finding not in CriterionFinding.values:
        raise ValidationError("Unsupported criterion finding")
    if origin not in {"HUMAN_AUTHORED", "SYSTEM_DRAFT_ACCEPTED", "SYSTEM_DRAFT_AMENDED"}:
        raise ValidationError("Unsupported assessment finding origin")
    rubric = load_rubric()
    criterion_codes = {item["criterion_code"] for item in rubric.get("criteria", [])}
    if criterion_code not in criterion_codes:
        raise ValidationError("Criterion is not present in the pinned rubric")
    if not observed_action.strip() or not explanation.strip():
        raise ValidationError("Observed action and reviewer explanation are required")
    if len(evidence_excerpt) > 500 or len(explanation) > 2000 or len(uncertainty) > 1000:
        raise ValidationError("Assessment evidence exceeds a bounded field limit")
    finding_id = uuid.uuid4()
    with transaction.atomic():
        locked = (
            Assessment.objects.select_for_update()
            .select_related(
                "session",
                "assessment_plan__content_record",
                "assessment_plan__profile_version",
                "assessment_plan__scenario_set",
            )
            .get(id=assessment.id)
        )
        if locked.state != AssessmentState.DRAFT:
            raise AssessmentReviewError("Findings can be added only before primary submission")
        selected_codes = _selected_assessment_plan_codes(locked)
        if locked.assessment_plan_id is not None and criterion_code not in selected_codes:
            raise ValidationError("Criterion is outside this recipient-specific assessment plan")
        if locked.findings.filter(
            criterion_code=criterion_code,
            amendment_number=locked.amendment_number,
        ).exists():
            raise AssessmentReviewError(
                "This criterion already has a finding in the current human-review version"
            )
        locked_turn = (
            SimulationTurn.objects.select_for_update()
            .select_related("response_record")
            .get(id=turn.id)
        )
        if (
            locked_turn.session_id != locked.session_id
            or locked_turn.organization_id != locked.organization_id
        ):
            raise AssessmentReviewError("Evidence turn does not belong to this assessment")
        if locked_turn.response_record_id is None:
            raise AssessmentReviewError("The referenced structured turn evidence is unavailable")
        locked_response_record = VaultRecord.objects.select_for_update().get(
            id=locked_turn.response_record_id
        )
        locked_turn.response_record = locked_response_record
        response = simulation_turn_response(locked_turn)
        if response is None:
            raise AssessmentReviewError("The referenced structured turn evidence is unavailable")
        critical_flag = bool(response["critical_review"])
        record = put_encrypted_json(
            organization=locked.organization,
            object_uuid=finding_id,
            record_type="assessment_evidence",
            schema_version="1.0",
            value={
                "schema_version": "1.0",
                "observed_candidate_action": observed_action,
                "evidence_excerpt": evidence_excerpt,
                "reviewer_explanation": explanation,
                "uncertainty_or_missing_information": uncertainty,
            },
        )
        row = AssessmentFinding.objects.create(
            id=finding_id,
            organization=locked.organization,
            assessment=locked,
            criterion_code=criterion_code,
            rubric_version=locked.rubric_version,
            finding=finding,
            turn=locked_turn,
            reviewer=reviewer,
            evidence_record=record,
            critical_flag=critical_flag,
            reviewed_at=timezone.now(),
            amendment_number=locked.amendment_number,
            origin=origin,
        )
        if critical_flag and not locked.critical_review_required:
            locked.critical_review_required = True
            locked.save(update_fields=("critical_review_required", "updated_at"))
        append_event(
            organization=locked.organization,
            actor_uuid=reviewer.id,
            action_code="assessment.finding_added",
            object_type="assessment_finding",
            object_uuid=row.id,
            result_code="SUCCESS",
            policy_version=locked.session.scenario_set.policy_version,
        )
        return row


def dispose_system_draft_observation(
    observation: SystemDraftObservation,
    *,
    reviewer: User,
    disposition: str,
    finding: str = "",
    explanation: str = "",
    uncertainty: str = "",
    dismissal_reason: str = "",
) -> SystemDraftObservation:
    """Require a human to accept, amend, or dismiss a deterministic draft."""
    allowed = {
        SystemDraftDisposition.ACCEPTED,
        SystemDraftDisposition.AMENDED,
        SystemDraftDisposition.DISMISSED,
    }
    if disposition not in allowed:
        raise ValidationError("Select accept, amend, or dismiss")
    if len(explanation) > 2000 or len(uncertainty) > 1000 or len(dismissal_reason) > 2000:
        raise ValidationError("System-draft disposition text exceeds a bounded field limit")
    if disposition in {SystemDraftDisposition.ACCEPTED, SystemDraftDisposition.AMENDED}:
        if finding not in CriterionFinding.values or not explanation.strip():
            raise ValidationError(
                "A human finding and explanation are required to accept or amend a draft"
            )
        if dismissal_reason:
            raise ValidationError("A finding disposition cannot include a dismissal reason")
    elif not dismissal_reason.strip() or finding:
        raise ValidationError("A dismissal requires a reason and cannot create a finding")

    with transaction.atomic():
        locked = (
            SystemDraftObservation.objects.select_for_update()
            .select_related(
                "organization",
                "assessment__session__scenario_set",
                "assessment__assessment_plan__content_record",
                "assessment__assessment_plan__profile_version",
                "assessment__assessment_plan__scenario_set",
                "turn__response_record",
                "draft_record",
                "disposition_record",
            )
            .get(id=observation.id)
        )
        if not user_is_allowed(reviewer, locked.organization, "assessment.review"):
            raise AssessmentReviewError(
                "Reviewer is not authorized for this organization's assessments"
            )
        if reviewer.id == locked.assessment.session.candidate_id:
            raise AssessmentReviewError("A candidate cannot review their own assessment")
        if locked.assessment.state != AssessmentState.DRAFT:
            raise AssessmentReviewError(
                "System drafts can be reviewed only before primary submission"
            )
        draft = system_draft_observation_payload(locked)
        disposition_document = {
            "schema_version": "1.0",
            "draft_id": str(locked.id),
            "assessment_id": str(locked.assessment_id),
            "criterion_code": locked.criterion_code,
            "disposition": disposition,
            "finding": finding or None,
            "human_explanation": explanation,
            "uncertainty_or_missing_information": uncertainty,
            "dismissal_reason": dismissal_reason,
            "actor_id": str(reviewer.id),
        }
        validate_schema(disposition_document, "system_draft_disposition")
        if locked.disposition != SystemDraftDisposition.PENDING:
            existing = system_draft_disposition_payload(locked)
            if existing == disposition_document:
                return locked
            raise AssessmentReviewError("This system draft already has a human disposition")

        resulting_finding: AssessmentFinding | None = None
        if disposition in {SystemDraftDisposition.ACCEPTED, SystemDraftDisposition.AMENDED}:
            if locked.assessment.findings.filter(
                criterion_code=locked.criterion_code,
                amendment_number=locked.assessment.amendment_number,
            ).exists():
                raise AssessmentReviewError(
                    "This criterion already has a human finding; dismiss this draft or "
                    "review the existing finding"
                )
            structured = cast(dict[str, Any], draft["structured_evidence"])
            action_codes = cast(list[str], structured["action_codes"])
            resulting_finding = add_finding(
                locked.assessment,
                reviewer=reviewer,
                criterion_code=locked.criterion_code,
                finding=finding,
                turn=locked.turn,
                observed_action="Structured action: " + ", ".join(action_codes),
                evidence_excerpt=(
                    f"{structured['state_before']} → {structured['state_after']} via "
                    f"{structured['transition_code']}"
                )[:500],
                explanation=explanation,
                uncertainty=uncertainty,
                origin=(
                    "SYSTEM_DRAFT_ACCEPTED"
                    if disposition == SystemDraftDisposition.ACCEPTED
                    else "SYSTEM_DRAFT_AMENDED"
                ),
            )
        record = put_encrypted_json(
            organization=locked.organization,
            object_uuid=locked.id,
            record_type="system_draft_disposition",
            schema_version="1.0",
            value=disposition_document,
        )
        locked.disposition = disposition
        locked.disposition_record = record
        locked.disposition_actor = reviewer
        locked.disposed_at = timezone.now()
        locked.resulting_finding = resulting_finding
        locked.save(
            update_fields=(
                "disposition",
                "disposition_record",
                "disposition_actor",
                "disposed_at",
                "resulting_finding",
            )
        )
        append_event(
            organization=locked.organization,
            actor_uuid=reviewer.id,
            action_code=f"assessment.system_draft_{disposition.lower()}",
            object_type="system_draft_observation",
            object_uuid=locked.id,
            result_code="SUCCESS",
            policy_version=locked.assessment.session.scenario_set.policy_version,
        )
        return locked


def _derive_critical_review_requirement(assessment: Assessment) -> bool:
    """Derive, rather than trust, the critical-review requirement."""
    turns = list(
        SimulationTurn.objects.select_for_update()
        .filter(session_id=assessment.session_id, organization=assessment.organization)
        .select_related("response_record")
        .order_by("sequence")
    )
    for turn in turns:
        response = simulation_turn_response(turn)
        if response is not None and response["critical_review"]:
            return True
    return (
        AssessmentFinding.objects.select_for_update()
        .filter(
            assessment=assessment,
            organization=assessment.organization,
            critical_flag=True,
        )
        .exists()
    )


def finalize_assessment(
    assessment: Assessment,
    *,
    reviewer: User,
    outcome: str,
    acknowledge_limitations: bool,
    second_reviewer: User | None = None,
) -> Assessment:
    if outcome not in HUMAN_OUTCOMES:
        raise AssessmentReviewError("Only bounded human-review outcomes are accepted")
    if second_reviewer is not None:
        raise AssessmentReviewError(
            "A primary reviewer cannot complete or select the independent second review"
        )
    with transaction.atomic():
        locked = (
            Assessment.objects.select_for_update()
            .select_related(
                "organization",
                "session__scenario_set",
                "retention_consent_grant",
                "assessment_plan__content_record",
                "assessment_plan__profile_version",
                "assessment_plan__scenario_set",
            )
            .get(id=assessment.id)
        )
        if locked.state != AssessmentState.DRAFT:
            raise AssessmentReviewError("Primary review cannot be submitted from this state")
        if locked.session.state != SessionState.COMPLETED:
            raise AssessmentReviewError("Only a completed simulation can be finalized")
        if reviewer.id == locked.session.candidate_id:
            raise AssessmentReviewError("A candidate cannot review their own assessment")
        if not user_is_allowed(reviewer, locked.organization, "assessment.review"):
            raise AssessmentReviewError(
                "Reviewer is not authorized for this organization's assessments"
            )
        if not acknowledge_limitations:
            raise AssessmentReviewError("Reviewer limitations acknowledgement is required")
        selected_codes = _selected_assessment_plan_codes(locked)
        observed_codes = set(
            locked.findings.filter(amendment_number=locked.amendment_number).values_list(
                "criterion_code", flat=True
            )
        )
        if locked.assessment_plan_id is not None:
            missing_codes = sorted(selected_codes - observed_codes)
            unexpected_codes = sorted(observed_codes - selected_codes)
            if unexpected_codes:
                raise AssessmentReviewError(
                    "Assessment contains a criterion outside its recipient-specific plan"
                )
            if missing_codes:
                raise AssessmentReviewError(
                    "Record a finding or Not observable/insufficient evidence for every "
                    "planned criterion before finalization: " + ", ".join(missing_codes)
                )
        elif not observed_codes:
            raise AssessmentReviewError("At least one evidence-backed finding is required")
        _require_effective_assessment_retention_consent(locked, lock=True)
        critical_required = _derive_critical_review_requirement(locked)
        locked.critical_review_required = critical_required
        locked.reviewer = reviewer
        locked.reviewer_acknowledged_limitations = True
        locked.human_review_outcome = outcome
        if critical_required:
            locked.state = AssessmentState.REVIEW_PENDING
            locked.finalized_at = None
        else:
            locked.state = AssessmentState.FINALIZED
            locked.finalized_at = timezone.now()
            locked.result_version += 1
        locked.save()
        append_event(
            organization=locked.organization,
            actor_uuid=reviewer.id,
            action_code=(
                "assessment.primary_review_submitted"
                if critical_required
                else "assessment.finalized"
            ),
            object_type="assessment",
            object_uuid=locked.id,
            result_code="SUCCESS",
            policy_version=locked.session.scenario_set.policy_version,
        )
        return locked


def submit_second_review(
    assessment: Assessment,
    *,
    reviewer: User,
    decision: str,
    acknowledge_limitations: bool,
) -> Assessment:
    if decision not in SecondReviewDecision.values:
        raise AssessmentReviewError("Unsupported second-review decision")
    with transaction.atomic():
        locked = (
            Assessment.objects.select_for_update()
            .select_related(
                "organization",
                "reviewer",
                "session__scenario_set",
                "retention_consent_grant",
            )
            .get(id=assessment.id)
        )
        if locked.state != AssessmentState.REVIEW_PENDING or locked.reviewer_id is None:
            raise AssessmentReviewError("Assessment is not awaiting an independent second review")
        if reviewer.id in {locked.reviewer_id, locked.session.candidate_id}:
            raise AssessmentReviewError(
                "Second review requires a different authorized human reviewer"
            )
        if not user_is_allowed(reviewer, locked.organization, "assessment.review"):
            raise AssessmentReviewError(
                "Reviewer is not authorized for this organization's assessments"
            )
        if not acknowledge_limitations:
            raise AssessmentReviewError("Second reviewer limitations acknowledgement is required")
        _require_effective_assessment_retention_consent(locked, lock=True)
        if not _derive_critical_review_requirement(locked):
            raise AssessmentReviewError("The evidence no longer requires critical second review")
        if locked.second_review_decision:
            if (
                locked.second_reviewer_id == reviewer.id
                and locked.second_review_decision == decision
                and decision == SecondReviewDecision.DISAGREED
                and AssessmentReconciliation.objects.filter(
                    assessment=locked,
                    state=ReconciliationState.OPEN,
                ).exists()
            ):
                return locked
            raise AssessmentReviewError("An independent second review was already recorded")
        locked.critical_review_required = True
        locked.second_reviewer = reviewer
        locked.second_reviewer_acknowledged_limitations = True
        locked.second_review_decision = decision
        locked.second_reviewed_at = timezone.now()
        if decision == SecondReviewDecision.CONFIRMED:
            locked.state = AssessmentState.FINALIZED
            locked.finalized_at = locked.second_reviewed_at
            locked.result_version += 1
            action_code = "assessment.second_review_completed"
        else:
            locked.state = AssessmentState.REVIEW_PENDING
            locked.finalized_at = None
            action_code = "assessment.second_review_disagreed"
        locked.save()
        if decision == SecondReviewDecision.DISAGREED:
            reconciliation_id = uuid.uuid5(RECONCILIATION_NAMESPACE, str(locked.id))
            AssessmentReconciliation.objects.create(
                id=reconciliation_id,
                organization=locked.organization,
                assessment=locked,
                opened_by=reviewer,
                opened_at=locked.second_reviewed_at,
            )
        append_event(
            organization=locked.organization,
            actor_uuid=reviewer.id,
            action_code=action_code,
            object_type="assessment",
            object_uuid=locked.id,
            result_code="SUCCESS",
            policy_version=locked.session.scenario_set.policy_version,
        )
        return locked


def assessment_reconciliation_payload(
    reconciliation: AssessmentReconciliation,
) -> dict[str, Any] | None:
    record = reconciliation.resolution_record
    if record is None:
        return None
    payload = decrypt_linked_json(
        record,
        organization_id=reconciliation.organization_id,
        object_uuid=reconciliation.id,
        record_type="assessment_reconciliation",
        schema_version="1.0",
        schema_name="assessment_reconciliation",
    )
    if (
        not isinstance(payload, dict)
        or payload.get("schema_version") != record.schema_version
        or payload.get("reconciliation_id") != str(reconciliation.id)
        or payload.get("assessment_id") != str(reconciliation.assessment_id)
        or payload.get("outcome") != reconciliation.resolved_outcome
        or payload.get("actor_id") != str(reconciliation.resolved_by_id)
    ):
        raise VaultIntegrityError("Assessment reconciliation metadata does not match")
    return cast(dict[str, Any], payload)


def resolve_assessment_reconciliation(
    assessment: Assessment,
    *,
    reviewer: User,
    outcome: str,
    explanation: str,
    uncertainty: str,
    acknowledge_limitations: bool,
) -> Assessment:
    if outcome not in HUMAN_OUTCOMES:
        raise AssessmentReviewError("Only bounded human-review outcomes are accepted")
    if not explanation.strip() or len(explanation) > 4000 or len(uncertainty) > 2000:
        raise ValidationError("Reconciliation explanation is required and must remain bounded")
    if not acknowledge_limitations:
        raise AssessmentReviewError("Reconciliation limitations acknowledgement is required")
    with transaction.atomic():
        locked = (
            Assessment.objects.select_for_update()
            .select_related(
                "organization",
                "session__scenario_set",
                "retention_consent_grant",
            )
            .get(id=assessment.id)
        )
        if not user_is_allowed(reviewer, locked.organization, "assessment.review"):
            raise AssessmentReviewError(
                "Reviewer is not authorized for this organization's assessments"
            )
        if reviewer.id == locked.session.candidate_id:
            raise AssessmentReviewError("A candidate cannot reconcile their own assessment")
        if (
            locked.state != AssessmentState.REVIEW_PENDING
            or locked.second_review_decision != SecondReviewDecision.DISAGREED
        ):
            raise AssessmentReviewError("Assessment is not awaiting reconciliation")
        try:
            reconciliation = (
                AssessmentReconciliation.objects.select_for_update()
                .select_related("resolution_record")
                .get(assessment=locked)
            )
        except AssessmentReconciliation.DoesNotExist as exc:
            raise AssessmentReviewError("Required reconciliation record is unavailable") from exc
        if reconciliation.state != ReconciliationState.OPEN:
            raise AssessmentReviewError("Assessment reconciliation is already complete")
        _require_effective_assessment_retention_consent(locked, lock=True)
        document = {
            "schema_version": "1.0",
            "reconciliation_id": str(reconciliation.id),
            "assessment_id": str(locked.id),
            "outcome": outcome,
            "human_explanation": explanation,
            "uncertainty_or_missing_information": uncertainty,
            "actor_id": str(reviewer.id),
            "limitations_acknowledged": True,
        }
        validate_schema(document, "assessment_reconciliation")
        record = put_encrypted_json(
            organization=locked.organization,
            object_uuid=reconciliation.id,
            record_type="assessment_reconciliation",
            schema_version="1.0",
            value=document,
        )
        now = timezone.now()
        reconciliation.state = ReconciliationState.RESOLVED
        reconciliation.resolved_outcome = outcome
        reconciliation.resolution_record = record
        reconciliation.resolved_by = reviewer
        reconciliation.resolved_at = now
        reconciliation.save()
        locked.human_review_outcome = outcome
        locked.state = AssessmentState.FINALIZED
        locked.finalized_at = now
        locked.result_version += 1
        locked.save(
            update_fields=(
                "human_review_outcome",
                "state",
                "finalized_at",
                "result_version",
                "updated_at",
            )
        )
        append_event(
            organization=locked.organization,
            actor_uuid=reviewer.id,
            action_code="assessment.reconciliation_completed",
            object_type="assessment",
            object_uuid=locked.id,
            result_code="SUCCESS",
            policy_version=locked.session.scenario_set.policy_version,
        )
        return locked


def submit_appeal(
    assessment: Assessment, *, candidate: User, request_text: str
) -> AssessmentAppeal:
    if not request_text.strip() or len(request_text) > 4000:
        raise ValidationError("Appeal text must contain 1 to 4,000 characters")
    with transaction.atomic():
        locked = (
            Assessment.objects.select_for_update()
            .select_related(
                "organization",
                "session__scenario_set",
                "retention_consent_grant",
            )
            .get(id=assessment.id)
        )
        if not _is_actual_candidate(candidate, locked.organization):
            raise PermissionDenied
        if locked.session.candidate_id != candidate.id:
            raise PermissionDenied
        if locked.state not in {AssessmentState.FINALIZED, AssessmentState.AMENDED}:
            raise AssessmentReviewError("This assessment is not open for appeal")
        _require_effective_assessment_retention_consent(locked, lock=True)
        appeal_id = uuid.uuid4()
        record = put_encrypted_json(
            organization=locked.organization,
            object_uuid=appeal_id,
            record_type="assessment_appeal",
            schema_version="1.0",
            value={"schema_version": "1.0", "request": request_text},
        )
        appeal = AssessmentAppeal.objects.create(
            id=appeal_id,
            organization=locked.organization,
            assessment=locked,
            candidate=candidate,
            request_record=record,
        )
        locked.state = AssessmentState.APPEALED
        locked.save(update_fields=("state", "updated_at"))
        for share in locked.recipient_result_shares.select_for_update().filter(
            state=RecipientResultShareState.CURRENT
        ):
            _mark_result_share_stale(
                share,
                reason_code="APPEAL_PENDING",
                actor_uuid=candidate.id,
            )
        append_event(
            organization=locked.organization,
            actor_uuid=candidate.id,
            action_code="assessment.appeal_submitted",
            object_type="assessment_appeal",
            object_uuid=appeal.id,
            result_code="SUCCESS",
            policy_version=locked.session.scenario_set.policy_version,
        )
        return appeal


def appeal_record_details(
    appeal: AssessmentAppeal,
    *,
    response: bool = False,
) -> dict[str, Any] | None:
    record = appeal.response_record if response else appeal.request_record
    if record is None:
        return None
    expected_type = "assessment_appeal_response" if response else "assessment_appeal"
    payload = decrypt_linked_json(
        record,
        organization_id=appeal.organization_id,
        object_uuid=appeal.id,
        record_type=expected_type,
        schema_version="1.0",
    )
    if not isinstance(payload, dict) or payload.get("schema_version") != "1.0":
        raise VaultIntegrityError("Assessment appeal encrypted payload is invalid")
    expected_key = "response" if response else "request"
    if set(payload) != {"schema_version", expected_key} or not isinstance(
        payload[expected_key], str
    ):
        raise VaultIntegrityError("Assessment appeal encrypted payload is malformed")
    return payload


def respond_to_appeal(
    appeal: AssessmentAppeal,
    *,
    reviewer: User,
    response_text: str,
    amended: bool,
) -> AssessmentAppeal:
    if not response_text.strip() or len(response_text) > 4000:
        raise ValidationError("Appeal response must contain 1 to 4,000 characters")
    with transaction.atomic():
        locked = (
            AssessmentAppeal.objects.select_for_update()
            .select_related(
                "organization",
                "candidate",
                "request_record",
                "response_record",
                "assessment__session__scenario_set",
                "assessment__retention_consent_grant",
            )
            .get(id=appeal.id)
        )
        if not user_is_allowed(reviewer, locked.organization, "assessment.review"):
            raise AssessmentReviewError(
                "Reviewer is not authorized for this organization's appeals"
            )
        if reviewer.id == locked.candidate_id:
            raise AssessmentReviewError("A candidate cannot review their own appeal")
        if locked.state not in {AppealState.SUBMITTED, AppealState.UNDER_REVIEW}:
            raise AssessmentReviewError("Appeal is not open for response")
        if (
            locked.assessment.organization_id != locked.organization_id
            or locked.assessment.session.candidate_id != locked.candidate_id
        ):
            raise VaultIntegrityError("Assessment appeal object linkage is invalid")
        _require_effective_assessment_retention_consent(locked.assessment, lock=True)
        appeal_record_details(locked)
        record = put_encrypted_json(
            organization=locked.organization,
            object_uuid=locked.id,
            record_type="assessment_appeal_response",
            schema_version="1.0",
            value={"schema_version": "1.0", "response": response_text},
        )
        locked.response_record = record
        locked.reviewer = reviewer
        locked.state = AppealState.AMENDED if amended else AppealState.SUSTAINED
        locked.save()
        assessment = locked.assessment
        assessment.state = AssessmentState.AMENDED if amended else AssessmentState.SUSTAINED
        if amended:
            assessment.amendment_number += 1
        assessment.result_version += 1
        assessment.finalized_at = timezone.now()
        assessment.save(
            update_fields=(
                "state",
                "amendment_number",
                "result_version",
                "finalized_at",
                "updated_at",
            )
        )
        SignedAssessmentPackage.objects.select_for_update().filter(
            assessment=assessment,
            state=SignedPackageState.CURRENT,
        ).update(
            state=SignedPackageState.SUPERSEDED,
            superseded_at=assessment.finalized_at,
        )
        append_event(
            organization=locked.organization,
            actor_uuid=reviewer.id,
            action_code=("assessment.appeal_amended" if amended else "assessment.appeal_sustained"),
            object_type="assessment_appeal",
            object_uuid=locked.id,
            result_code="SUCCESS",
            policy_version=assessment.session.scenario_set.policy_version,
        )
        return locked


def _assessment_package_core(
    assessment: Assessment,
    *,
    package_id: uuid.UUID,
    supersedes: SignedAssessmentPackage | None,
) -> dict[str, Any]:
    session = assessment.session
    scenario_set = session.scenario_set
    if assessment.state not in {
        AssessmentState.FINALIZED,
        AssessmentState.AMENDED,
        AssessmentState.SUSTAINED,
    }:
        raise AssessmentReviewError("Only a human-finalized assessment can be packaged")
    if assessment.result_version < 1:
        raise AssessmentReviewError("The human-reviewed result has no finalized version")
    plan = assessment.assessment_plan
    if plan is None:
        raise AssessmentReviewError("A signed package requires its exact assessment plan")
    if plan.state != AssessmentPlanState.PUBLISHED:
        raise AssessmentReviewError("The bound assessment plan is not published")
    if AssessmentReconciliation.objects.filter(
        assessment=assessment,
        state=ReconciliationState.OPEN,
    ).exists():
        raise AssessmentReviewError("Reconciliation must finish before package signing")
    if assessment.appeals.filter(
        state__in={AppealState.SUBMITTED, AppealState.UNDER_REVIEW}
    ).exists():
        raise AssessmentReviewError("A pending appeal blocks a current signed export")
    plan_payload = assessment_plan_payload(plan)
    turns = []
    for turn in session.turns.select_related("rationale_record", "response_record").order_by(
        "sequence"
    ):
        response = simulation_turn_response(turn)
        if response is None:
            raise AssessmentReviewError("Simulation response evidence is unavailable")
        rationale_payload = simulation_turn_rationale(turn, allow_erased=True)
        rationale = rationale_payload.get("text") if rationale_payload is not None else None
        turns.append(
            {
                "turn_id": str(turn.id),
                "structured_action_codes": response["action_codes"],
                "clarifying_question_code": response["question_code"],
                "optional_rationale_excerpt": (
                    str(rationale)[:500] if rationale is not None else None
                ),
            }
        )
    effective_findings: dict[str, AssessmentFinding] = {}
    for finding in assessment.findings.select_related("evidence_record").order_by(
        "criterion_code", "amendment_number", "reviewed_at", "id"
    ):
        effective_findings[finding.criterion_code] = finding
    findings = []
    for criterion_code in sorted(effective_findings):
        finding = effective_findings[criterion_code]
        evidence = assessment_finding_evidence(finding)
        findings.append(
            {
                "criterion_code": finding.criterion_code,
                "criterion_version": finding.rubric_version,
                "finding": finding.finding,
                "observed_candidate_action": evidence["observed_candidate_action"],
                "simulation_turn_id": str(finding.turn_id),
                "bounded_evidence_excerpt": evidence["evidence_excerpt"],
                "reviewer_explanation": evidence["reviewer_explanation"],
                "uncertainty_or_missing_information": evidence[
                    "uncertainty_or_missing_information"
                ],
                "reviewer_pseudonymous_id": str(finding.reviewer_id),
                "reviewed_at": utc_timestamp(finding.reviewed_at),
                "critical_human_review": finding.critical_flag,
            }
        )
    acceptance = session.notice_acceptance
    if acceptance is None:
        raise AssessmentReviewError("Candidate notice acceptance is missing")
    latest_appeal = assessment.appeals.order_by("-created_at").first()
    appeal_state_map: dict[str, str] = {
        AppealState.SUBMITTED: "SUBMITTED",
        AppealState.UNDER_REVIEW: "UNDER_HUMAN_REVIEW",
        AppealState.AMENDED: "AMENDED",
        AppealState.SUSTAINED: "SUSTAINED",
        AppealState.CLOSED: "SUSTAINED",
    }
    prior_package = supersedes
    speech_presentations = [
        {
            "presentation_plan_id": str(plan.id),
            "plan_schema_version": plan.schema_version,
            "scenario_instance_id": str(plan.scenario_instance_id),
            "communication_style_profile_version": (
                plan.communication_style_version.version_number
            ),
            "selected_variant_id": plan.selected_variant_id or None,
            "selected_variant_version": plan.selected_variant_version or None,
            "catalog_version": plan.catalog_version,
            "base_dialogue_digest": plan.base_dialogue_digest,
            "rendered_dialogue_digest": plan.rendered_dialogue_digest,
            "fallback_reason": plan.fallback_reason or None,
            "record_state": plan.state,
        }
        for plan in session.synthetic_utterance_plans.select_related("communication_style_version")
        .filter(
            state__in={
                SyntheticUtterancePlanState.CURRENT,
                SyntheticUtterancePlanState.STALE,
            }
        )
        .exclude(base_dialogue_digest="")
        .order_by("scenario_instance__ordinal", "created_at", "id")
    ]
    amendment_history = (
        [
            {
                "amendment_id": str(latest_appeal.id),
                "reviewer_pseudonymous_id": str(latest_appeal.reviewer_id),
                "amended_at": utc_timestamp(latest_appeal.updated_at),
                "reason_code": "CANDIDATE_APPEAL_AMENDMENT",
                "prior_content_digest": prior_package.content_digest,
            }
        ]
        if assessment.amendment_number
        and prior_package is not None
        and latest_appeal is not None
        and latest_appeal.state == AppealState.AMENDED
        and latest_appeal.reviewer_id is not None
        else []
    )
    return {
        "package_schema_version": "2.0",
        "package_id": str(package_id),
        "assessment_result_version": assessment.result_version,
        "assessment_plan": {
            "plan_id": str(assessment.assessment_plan_id),
            "plan_version": plan.plan_version,
            "plan_digest": plan.plan_digest,
            "selected_criterion_codes": sorted(
                str(item["criterion_code"]) for item in plan_payload["selected_criteria"]
            ),
        },
        "supersedes_package_id": str(supersedes.id) if supersedes is not None else None,
        "organization_pseudonymous_id": str(assessment.organization_id),
        "operational_mode": scenario_set.operational_mode,
        "candidate_pseudonymous_id": str(session.candidate_id),
        "care_recipient_pseudonymous_id": str(session.recipient_id),
        "profile_version": scenario_set.profile_version.version_number,
        "scenario_set_version": scenario_set.scenario_set_version,
        "scenario_versions": [
            {
                "scenario_instance_id": str(instance.id),
                "template_id": instance.template_id,
                "scenario_version": instance.template_version,
            }
            for instance in scenario_set.instances.order_by("ordinal")
        ],
        "ontology_version": scenario_set.ontology_version,
        "rubric_version": assessment.rubric_version,
        "policy_version": scenario_set.policy_version,
        "consent_notice_id": str(session.consent_grant_id),
        "notice_acceptance_id": str(acceptance.id),
        "accommodation_delivery_status": (
            "PENDING_REVIEW" if session.accommodation_requested else "NOT_REQUESTED"
        ),
        "speech_presentation_metadata": speech_presentations,
        "candidate_structured_responses": turns,
        "criterion_findings": findings,
        "uncertainty": [
            "Representative simulation evidence is incomplete decision support.",
            "Human reviewers must consider profile-source and accommodation limitations.",
        ],
        "human_reviewer_pseudonymous_id": str(assessment.reviewer_id),
        "human_review_outcome": assessment.human_review_outcome,
        "second_review": (
            {
                "reviewer_pseudonymous_id": str(assessment.second_reviewer_id),
                "decision": assessment.second_review_decision,
                "reviewed_at": utc_timestamp(assessment.second_reviewed_at),
                "limitations_acknowledged": (assessment.second_reviewer_acknowledged_limitations),
            }
            if assessment.second_reviewer_id is not None
            and assessment.second_reviewed_at is not None
            else None
        ),
        "assessment_state": assessment.state,
        "appeal_and_amendment": {
            "appeal_id": str(latest_appeal.id) if latest_appeal else None,
            "appeal_state": (
                appeal_state_map.get(latest_appeal.state, "NONE") if latest_appeal else "NONE"
            ),
            "amends_package_id": (
                str(prior_package.id)
                if assessment.amendment_number and prior_package is not None
                else None
            ),
        },
        "amendment_history": amendment_history,
        "created_at": utc_timestamp(timezone.now()),
        "software_build_identifier": settings.CARE4_BUILD_ID,
        "signature_algorithm": "Ed25519",
    }


def create_signed_package(
    assessment: Assessment,
    *,
    actor: User | None = None,
) -> SignedAssessmentPackage:
    with transaction.atomic():
        locked = (
            Assessment.objects.select_for_update()
            .select_related(
                "organization",
                "reviewer",
                "session__scenario_set__profile_version",
                "session__recipient",
                "session__notice_acceptance",
                "session__consent_grant",
                "retention_consent_grant",
                "assessment_plan__content_record",
                "assessment_plan__profile_version",
                "assessment_plan__scenario_set",
            )
            .get(id=assessment.id)
        )
        accountable_actor = actor or locked.reviewer
        if (
            accountable_actor is None
            or accountable_actor.id == locked.session.candidate_id
            or not user_is_allowed(
                accountable_actor,
                locked.organization,
                "assessment.review",
            )
        ):
            raise AssessmentReviewError(
                "An authorized human assessment reviewer must create the signed package"
            )
        _require_effective_assessment_retention_consent(locked, lock=True)
        if locked.state not in {
            AssessmentState.FINALIZED,
            AssessmentState.AMENDED,
            AssessmentState.SUSTAINED,
        }:
            raise AssessmentReviewError("Only a human-finalized assessment can be packaged")
        if locked.result_version < 1:
            raise AssessmentReviewError("The human-reviewed result has no finalized version")
        if locked.assessment_plan is None:
            raise AssessmentReviewError("A signed package requires its exact assessment plan")
        if locked.assessment_plan.state != AssessmentPlanState.PUBLISHED:
            raise AssessmentReviewError("The bound assessment plan is not published")
        if AssessmentReconciliation.objects.filter(
            assessment=locked,
            state=ReconciliationState.OPEN,
        ).exists():
            raise AssessmentReviewError("Reconciliation must finish before package signing")
        if locked.appeals.filter(
            state__in={AppealState.SUBMITTED, AppealState.UNDER_REVIEW}
        ).exists():
            raise AssessmentReviewError("A pending appeal blocks a current signed export")
        existing = (
            SignedAssessmentPackage.objects.select_for_update()
            .filter(
                assessment=locked,
                assessment_result_version=locked.result_version,
            )
            .select_related("package_record", "assessment")
            .first()
        )
        if existing is not None:
            if existing.state != SignedPackageState.CURRENT:
                raise AssessmentReviewError(
                    "This result version already has a non-current signed package"
                )
            verify_signed_package(existing)
            return existing
        try:
            signing_key = OrganizationSigningKey.objects.select_for_update().get(
                organization=locked.organization,
                active=True,
            )
        except OrganizationSigningKey.DoesNotExist as exc:
            raise AssessmentReviewError("Organization signing key is unavailable") from exc
        current = (
            SignedAssessmentPackage.objects.select_for_update()
            .filter(assessment=locked, state=SignedPackageState.CURRENT)
            .order_by("-created_at", "-id")
            .first()
        )
        prior = current
        if prior is None:
            possible_prior = (
                SignedAssessmentPackage.objects.select_for_update()
                .filter(
                    assessment=locked,
                    assessment_result_version__isnull=False,
                    assessment_result_version__lt=locked.result_version,
                )
                .order_by("-assessment_result_version", "-created_at", "-id")
                .first()
            )
            if possible_prior is not None and not hasattr(possible_prior, "superseded_by"):
                prior = possible_prior
        if current is not None:
            current.state = SignedPackageState.SUPERSEDED
            current.superseded_at = timezone.now()
            current.save(update_fields=("state", "superseded_at"))
        package_id = uuid.uuid4()
        core = _assessment_package_core(
            locked,
            package_id=package_id,
            supersedes=prior,
        )
        core["signing_key_version"] = signing_key.signing_key_version
        digest = hashlib.sha256(canonical_json_bytes(core)).hexdigest()
        signed_payload = {**core, "content_digest": digest}
        signature = private_signing_key(signing_key).sign(canonical_json_bytes(signed_payload))
        final_payload = {
            **signed_payload,
            "signature": base64.urlsafe_b64encode(signature).decode("ascii"),
        }
        validate_schema(final_payload, "assessment_package")
        record = put_encrypted_json(
            organization=locked.organization,
            object_uuid=package_id,
            record_type="signed_assessment_package",
            schema_version="2.0",
            value=final_payload,
        )
        package = SignedAssessmentPackage.objects.create(
            id=package_id,
            organization=locked.organization,
            assessment=locked,
            schema_version="2.0",
            package_record=record,
            signing_key_version=signing_key.signing_key_version,
            content_digest=digest,
            signature=signature,
            assessment_result_version=locked.result_version,
            state=SignedPackageState.CURRENT,
            supersedes=prior,
        )
        verify_signed_package(package)
        append_event(
            organization=locked.organization,
            actor_uuid=accountable_actor.id,
            action_code="assessment.package_created",
            object_type="signed_assessment_package",
            object_uuid=package.id,
            result_code="SUCCESS",
            policy_version=locked.session.scenario_set.policy_version,
        )
        return package


def verify_signed_package(package: SignedAssessmentPackage) -> dict[str, Any]:
    if (
        package.schema_version not in {"1.0", "2.0"}
        or package.signature_algorithm != "Ed25519"
        or package.package_record.schema_version != package.schema_version
        or package.package_record.record_type != "signed_assessment_package"
    ):
        raise VaultIntegrityError("Assessment package version or algorithm is unsupported")
    _validate_signed_package_linkage(package)
    payload = decrypt_linked_json(
        package.package_record,
        organization_id=package.organization_id,
        object_uuid=package.id,
        record_type="signed_assessment_package",
        schema_version=package.schema_version,
        schema_name="assessment_package",
    )
    if not isinstance(payload, dict):
        raise VaultIntegrityError("Assessment package is not a JSON object")
    if (
        payload["package_id"] != str(package.id)
        or payload["organization_pseudonymous_id"] != str(package.organization_id)
        or payload["signing_key_version"] != package.signing_key_version
        or payload["signature_algorithm"] != package.signature_algorithm
    ):
        raise VaultIntegrityError("Assessment package signed metadata does not match")
    if package.schema_version == "2.0":
        assessment_plan = payload.get("assessment_plan")
        plan = package.assessment.assessment_plan
        if plan is None:
            raise VaultIntegrityError("Assessment package plan linkage is unavailable")
        plan_payload = assessment_plan_payload(plan)
        expected_criterion_codes = sorted(
            str(item["criterion_code"]) for item in plan_payload["selected_criteria"]
        )
        if (
            payload.get("package_schema_version") != "2.0"
            or payload.get("assessment_result_version") != package.assessment_result_version
            or not isinstance(assessment_plan, dict)
            or assessment_plan.get("plan_id") != str(plan.id)
            or assessment_plan.get("plan_version") != plan.plan_version
            or assessment_plan.get("plan_digest") != plan.plan_digest
            or assessment_plan.get("selected_criterion_codes") != expected_criterion_codes
            or payload.get("supersedes_package_id")
            != (str(package.supersedes_id) if package.supersedes_id else None)
        ):
            raise VaultIntegrityError("Assessment package result-version basis does not match")
    elif payload.get("package_schema_version") != "1.0":
        raise VaultIntegrityError("Legacy assessment package version does not match")
    signature_text = payload.pop("signature", None)
    if not isinstance(signature_text, str):
        raise VaultIntegrityError("Assessment package signature is missing")
    digest = payload.pop("content_digest", None)
    calculated = hashlib.sha256(canonical_json_bytes(payload)).hexdigest()
    if digest != calculated or package.content_digest != calculated:
        raise VaultIntegrityError("Assessment package content digest mismatch")
    signed_payload = {**payload, "content_digest": digest}
    try:
        signature = base64.urlsafe_b64decode(signature_text.encode("ascii"))
    except (ValueError, UnicodeEncodeError) as exc:
        raise VaultIntegrityError("Assessment package signature encoding is invalid") from exc
    if not secrets.compare_digest(signature, bytes(package.signature)):
        raise VaultIntegrityError("Stored assessment signature metadata differs")
    try:
        key = OrganizationSigningKey.objects.get(
            organization=package.organization,
            signing_key_version=package.signing_key_version,
        )
        if key.algorithm != "Ed25519":
            raise ValueError("Unsupported signing-key algorithm")
        Ed25519PublicKey.from_public_bytes(bytes(key.public_key)).verify(
            signature, canonical_json_bytes(signed_payload)
        )
    except (OrganizationSigningKey.DoesNotExist, InvalidSignature, ValueError) as exc:
        raise VaultIntegrityError("Assessment package signature verification failed") from exc
    package.verified_at = timezone.now()
    package.save(update_fields=("verified_at",))
    return {**signed_payload, "signature": signature_text}


def _validate_signed_package_linkage(package: SignedAssessmentPackage) -> None:
    organization_id = package.organization_id
    assessment = package.assessment
    session = assessment.session
    scenario_set = session.scenario_set
    profile = scenario_set.profile_version
    record = package.package_record
    acceptance = session.notice_acceptance
    simulation_consent = session.consent_grant
    retention_consent = assessment.retention_consent_grant
    if retention_consent is None:
        raise VaultIntegrityError("Assessment package retention-consent linkage is unavailable")
    linked_organization_ids = {
        assessment.organization_id,
        session.organization_id,
        scenario_set.organization_id,
        profile.organization_id,
        session.recipient.organization_id,
        record.organization_id,
        simulation_consent.organization_id,
        retention_consent.organization_id,
    }
    if linked_organization_ids != {organization_id}:
        raise VaultIntegrityError("Assessment package tenant linkage is invalid")
    if (
        profile.recipient_id != session.recipient_id
        or record.object_uuid != package.id
        or record.record_type != "signed_assessment_package"
        or record.schema_version != package.schema_version
        or acceptance is None
        or acceptance.organization_id != organization_id
        or acceptance.candidate_id != session.candidate_id
        or simulation_consent.subject_uuid != session.recipient_id
        or simulation_consent.purpose != ConsentPurpose.SIMULATION
        or retention_consent.subject_uuid != session.candidate_id
        or retention_consent.purpose != ConsentPurpose.ASSESSMENT_RETENTION
    ):
        raise VaultIntegrityError("Assessment package object linkage is invalid")
    if package.schema_version == "2.0":
        plan = assessment.assessment_plan
        if (
            plan is None
            or plan.organization_id != organization_id
            or plan.scenario_set_id != scenario_set.id
            or plan.recipient_id != session.recipient_id
            or plan.state != AssessmentPlanState.PUBLISHED
            or package.assessment_result_version is None
        ):
            raise VaultIntegrityError(
                "Assessment package plan or result-version linkage is invalid"
            )


def package_is_current_for_export(package: SignedAssessmentPackage) -> bool:
    assessment = package.assessment
    return bool(
        package.schema_version == "2.0"
        and package.state == SignedPackageState.CURRENT
        and package.assessment_result_version == assessment.result_version
        and assessment.state
        in {
            AssessmentState.FINALIZED,
            AssessmentState.AMENDED,
            AssessmentState.SUSTAINED,
        }
        and not assessment.appeals.filter(
            state__in={AppealState.SUBMITTED, AppealState.UNDER_REVIEW}
        ).exists()
        and not AssessmentReconciliation.objects.filter(
            assessment=assessment,
            state=ReconciliationState.OPEN,
        ).exists()
    )


_REDACTED_FINDING_STATUS: dict[str, str] = {
    "DEMONSTRATED": "DEMONSTRATED",
    "PARTIALLY_DEMONSTRATED": "PARTIALLY_OBSERVED",
    "NOT_DEMONSTRATED": "NOT_YET_OBSERVED",
    "NOT_OBSERVABLE": "NOT_OBSERVED",
    "REVIEW_REQUIRED": "HUMAN_REVIEW_REQUIRED",
}
_REDACTED_FINDING_LABEL = {
    "DEMONSTRATED": "Demonstrated in this simulation",
    "PARTIALLY_OBSERVED": "Partially observed",
    "NOT_YET_OBSERVED": "Not yet observed",
    "NOT_OBSERVED": "Not observed",
    "HUMAN_REVIEW_REQUIRED": "Further human review required",
}


def _actor_has_recipient_result_access(actor: User, share: RecipientResultShare) -> bool:
    """Require an exact active family or recipient-self mapping, even for superusers."""

    if (
        not actor.is_authenticated
        or not actor.is_active
        or actor.deleted_at is not None
        or not share.organization.is_active
    ):
        return False
    family_access = FamilyRecipientAccess.objects.filter(
        organization=share.organization,
        recipient=share.recipient,
        is_active=True,
        membership__organization=share.organization,
        membership__user=actor,
        membership__role="FAMILY_CONTRIBUTOR",
        membership__status="ACTIVE",
    ).exists()
    if family_access:
        return True
    return RecipientSelfAccess.objects.filter(
        organization=share.organization,
        recipient=share.recipient,
        is_active=True,
        membership__organization=share.organization,
        membership__user=actor,
        membership__role="RECIPIENT",
        membership__status="ACTIVE",
    ).exists()


def _require_current_result_notice(session: SimulationSession) -> CandidateNoticeAcceptance:
    acceptance = session.notice_acceptance
    if (
        acceptance is None
        or acceptance.organization_id != session.organization_id
        or acceptance.candidate_id != session.candidate_id
        or acceptance.notice_version != NOTICE_VERSION
        or acceptance.disclosure_digest != NOTICE_DIGEST
    ):
        raise RecipientResultShareUnavailableError(
            "The candidate's current simulation notice acceptance is unavailable"
        )
    return acceptance


def _require_result_sharing_consent(
    organization: Organization,
    *,
    subject_uuid: uuid.UUID,
    subject_kind: str,
    grant_id: uuid.UUID | None = None,
    lock: bool,
) -> ConsentGrant:
    try:
        return require_effective_consent(
            organization,
            subject_uuid=subject_uuid,
            purpose=ConsentPurpose.RECIPIENT_RESULT_SHARING,
            grant_id=grant_id,
            subject_kind=subject_kind,
            required_collections=(REDACTED_RESULT_SUMMARY,),
            lock=lock,
        )
    except ConsentUnavailableError as exc:
        raise RecipientResultShareUnavailableError(
            "Current purpose-specific permission for this redacted result is unavailable"
        ) from exc


def _structured_action_summary(
    turn_id: str,
    structured_responses: dict[str, list[str]],
) -> str:
    codes = structured_responses.get(turn_id, [])
    if not codes:
        return "No structured candidate action was available for this criterion."
    labels = [str(code).replace("_", " ").lower().capitalize() for code in codes]
    return "; ".join(labels)


def _training_and_retest_summary(assessment: Assessment) -> dict[str, Any]:
    # Imported lazily because workforce services import this module for the ordinary
    # simulation assignment path.
    from apps.workforce.models import (
        CareWorker,
        PracticeRetest,
        TrainingModuleState,
        TrainingPlan,
    )

    worker = (
        CareWorker.objects.filter(
            organization=assessment.organization,
            user_id=assessment.session.candidate_id,
        )
        .order_by("display_code", "id")
        .first()
    )
    if worker is None:
        return {
            "candidate_display_code": "Fictional care worker",
            "training_state": "No linked training plan",
            "modules_total": 0,
            "modules_worker_completed": 0,
            "modules_reviewer_approved": 0,
            "retest_state": "No linked practice retest",
        }
    plan = (
        TrainingPlan.objects.filter(
            organization=assessment.organization,
            worker=worker,
            assessment=assessment,
        )
        .order_by("-created_at", "-id")
        .first()
    )
    if plan is None:
        training_state = "No linked training plan"
        module_total = 0
        worker_completed = 0
        reviewer_approved = 0
    else:
        progress = plan.module_progress.all()
        training_state = str(plan.get_state_display())
        module_total = progress.count()
        worker_completed = progress.filter(
            state__in={
                TrainingModuleState.WORKER_COMPLETED,
                TrainingModuleState.REVIEWER_APPROVED,
            }
        ).count()
        reviewer_approved = progress.filter(state=TrainingModuleState.REVIEWER_APPROVED).count()
    retest = (
        PracticeRetest.objects.filter(
            organization=assessment.organization,
            worker=worker,
            baseline_assessment=assessment,
        )
        .order_by("-created_at", "-id")
        .first()
    )
    return {
        "candidate_display_code": worker.display_code,
        "training_state": training_state,
        "modules_total": module_total,
        "modules_worker_completed": worker_completed,
        "modules_reviewer_approved": reviewer_approved,
        "retest_state": (
            str(retest.get_state_display()) if retest is not None else "No linked practice retest"
        ),
    }


def _redacted_result_document(
    share_id: uuid.UUID,
    package: SignedAssessmentPackage,
    *,
    recipient_consent: ConsentGrant,
    candidate_consent: ConsentGrant,
    published_at: Any,
    package_payload: dict[str, Any],
) -> dict[str, Any]:
    assessment = package.assessment
    session = assessment.session
    scenario_set = session.scenario_set
    acceptance = _require_current_result_notice(session)
    rubric = load_rubric()
    rubric_titles = {str(item["criterion_code"]): str(item["title"]) for item in rubric["criteria"]}
    structured_responses = {
        str(item["turn_id"]): [str(code) for code in item["structured_action_codes"]]
        for item in package_payload["candidate_structured_responses"]
    }
    observations: list[dict[str, str]] = []
    practice_areas: list[dict[str, str]] = []
    for item in package_payload["criterion_findings"]:
        code = str(item["criterion_code"])
        status = _REDACTED_FINDING_STATUS[str(item["finding"])]
        title = rubric_titles.get(code, code.replace("_", " ").title())
        action_summary = _structured_action_summary(
            str(item["simulation_turn_id"]),
            structured_responses,
        )
        observations.append(
            {
                "criterion_title": title,
                "status": status,
                "status_label": _REDACTED_FINDING_LABEL[status],
                "observed_action_summary": action_summary,
                "reviewer_explanation": (
                    "A human reviewer confirmed this criterion-level status from "
                    "structured scenario actions."
                ),
                "uncertainty": "One representative simulation is limited evidence.",
            }
        )
        if status != "DEMONSTRATED":
            practice_areas.append(
                {
                    "title": title,
                    "reviewer_confirmed_note": (
                        "A human reviewer marked this area as needing more practice or evidence."
                    ),
                    "uncertainty": (
                        "Not observed in this simulation does not establish inability or "
                        "employment suitability."
                    ),
                }
            )
    ontology = load_ontology()
    template_titles = {
        str(item["template_id"]): str(item["title"]) for item in ontology["templates"]
    }
    coverage = Counter(
        template_titles.get(instance.template_id, instance.category.replace("_", " ").title())
        for instance in scenario_set.instances.order_by("ordinal", "id")
    )
    training = _training_and_retest_summary(assessment)
    latest_appeal = assessment.appeals.order_by("-created_at", "-id").first()
    if latest_appeal is None:
        appeal_status = "No correction or appeal is pending."
    elif latest_appeal.state == AppealState.AMENDED:
        appeal_status = (
            "A candidate appeal led to a human-reviewed amendment; this is the current result."
        )
    else:
        appeal_status = "A candidate appeal received a human response; this is the current result."
    if assessment.finalized_at is None:
        raise RecipientResultShareUnavailableError("The human-finalized result date is unavailable")
    summary = {
        "fictional_data_only": True,
        "availability_statement": ("Available to authorized recipient/family viewers in Care4."),
        "candidate_display_code": training.pop("candidate_display_code"),
        "scenario_coverage": [
            {"title": title, "scenario_count": count} for title, count in sorted(coverage.items())
        ],
        "observations": observations,
        "practice_areas": practice_areas,
        "training_and_retest": training,
        "correction_and_appeal_status": appeal_status,
        "versions": {
            "assessment_result": assessment.result_version,
            "profile": scenario_set.profile_version.version_number,
            "scenario_set": scenario_set.scenario_set_version,
            "rubric": assessment.rubric_version,
            "policy": scenario_set.policy_version,
        },
        "finalized_at": utc_timestamp(assessment.finalized_at),
        "published_at": utc_timestamp(published_at),
        "limitations": [
            "This is a human-reviewed result from plausible synthetic scenarios, not a "
            "prediction of care quality or job performance.",
            "Care4 does not rank, recommend, hire, reject, diagnose, or establish competence.",
            "Missing or not-yet-observed evidence must not be treated as proof of inability.",
        ],
        "excluded_content": [
            "Accommodation details",
            "Candidate-written rationale",
            "Raw dialogue and routine media",
            "Full care-recipient profile",
            "Unreviewed system drafts",
            "Internal signatures, hashes, and identifiers",
        ],
    }
    document = {
        "schema_version": "1.0",
        "binding": {
            "share_id": str(share_id),
            "organization_id": str(package.organization_id),
            "recipient_id": str(session.recipient_id),
            "candidate_id": str(session.candidate_id),
            "assessment_id": str(assessment.id),
            "package_id": str(package.id),
            "assessment_result_version": assessment.result_version,
            "recipient_consent_grant_id": str(recipient_consent.id),
            "candidate_consent_grant_id": str(candidate_consent.id),
            "notice_version": acceptance.notice_version,
            "notice_disclosure_digest": acceptance.disclosure_digest,
        },
        "summary": summary,
    }
    validate_schema(document, "redacted_result_summary")
    return document


def redacted_result_summary_payload(share: RecipientResultShare) -> dict[str, Any]:
    if share.state != RecipientResultShareState.CURRENT or share.summary_record is None:
        raise RecipientResultShareUnavailableError("This recipient result is no longer available")
    payload = decrypt_linked_json(
        share.summary_record,
        organization_id=share.organization_id,
        object_uuid=share.id,
        record_type="redacted_result_summary",
        schema_version=share.schema_version,
        schema_name="redacted_result_summary",
    )
    if not isinstance(payload, dict):
        raise VaultIntegrityError("Redacted result summary is malformed")
    expected_binding = {
        "share_id": str(share.id),
        "organization_id": str(share.organization_id),
        "recipient_id": str(share.recipient_id),
        "candidate_id": str(share.candidate_id),
        "assessment_id": str(share.assessment_id),
        "package_id": str(share.package_id),
        "assessment_result_version": share.assessment_result_version,
        "recipient_consent_grant_id": str(share.recipient_consent_grant_id),
        "candidate_consent_grant_id": str(share.candidate_consent_grant_id),
        "notice_version": share.notice_version,
        "notice_disclosure_digest": share.notice_disclosure_digest,
    }
    if payload.get("binding") != expected_binding or not isinstance(payload.get("summary"), dict):
        raise VaultIntegrityError("Redacted result summary metadata does not match")
    return cast(dict[str, Any], payload["summary"])


def _result_share_unavailable_reason(
    share: RecipientResultShare,
    *,
    lock: bool,
) -> str | None:
    assessment = share.assessment
    session = assessment.session
    if share.state != RecipientResultShareState.CURRENT or share.summary_record_id is None:
        return "SHARE_NOT_CURRENT"
    if (
        share.recipient_id != session.recipient_id
        or share.candidate_id != session.candidate_id
        or share.package.assessment_id != assessment.id
        or share.assessment_result_version != assessment.result_version
        or share.package.assessment_result_version != assessment.result_version
    ):
        return "RESULT_BASIS_CHANGED"
    if not share.recipient.active or not _is_actual_candidate(
        share.candidate,
        share.organization,
    ):
        return "SUBJECT_ACCESS_UNAVAILABLE"
    if not package_is_current_for_export(share.package):
        return "PACKAGE_NOT_CURRENT"
    try:
        _require_effective_assessment_retention_consent(assessment, lock=lock)
        _require_result_sharing_consent(
            share.organization,
            subject_uuid=share.recipient_id,
            subject_kind=ConsentSubjectKind.CARE_RECIPIENT,
            grant_id=share.recipient_consent_grant_id,
            lock=lock,
        )
        _require_result_sharing_consent(
            share.organization,
            subject_uuid=share.candidate_id,
            subject_kind=ConsentSubjectKind.CARE_WORKER_CANDIDATE,
            grant_id=share.candidate_consent_grant_id,
            lock=lock,
        )
        acceptance = _require_current_result_notice(session)
    except (AssessmentReviewError, RecipientResultShareUnavailableError):
        return "CONSENT_OR_NOTICE_UNAVAILABLE"
    if (
        acceptance.notice_version != share.notice_version
        or acceptance.disclosure_digest != share.notice_disclosure_digest
    ):
        return "NOTICE_BASIS_CHANGED"
    return None


def recipient_result_share_subject_export_payload(
    share: RecipientResultShare,
    *,
    subject_kind: str,
    subject_uuid: uuid.UUID,
) -> dict[str, Any] | None:
    """Return the same least-data projection for an exact co-subject privacy export.

    Unavailable shares are omitted rather than reviving a revoked disclosure basis.
    Integrity failures remain explicit so an export cannot silently lose a current record.
    """

    if subject_kind == ConsentSubjectKind.CARE_RECIPIENT:
        subject_matches = share.recipient_id == subject_uuid
    elif subject_kind == ConsentSubjectKind.CARE_WORKER_CANDIDATE:
        subject_matches = share.candidate_id == subject_uuid
    else:
        raise ValidationError("Redacted result export subject type is unsupported")
    if not subject_matches:
        raise PermissionDenied
    if _result_share_unavailable_reason(share, lock=False) is not None:
        return None
    verify_signed_package(share.package)
    return {
        "schema_version": "1.0",
        "share_id": str(share.id),
        "summary": redacted_result_summary_payload(share),
    }


def _mark_result_share_stale(
    share: RecipientResultShare,
    *,
    reason_code: str,
    actor_uuid: uuid.UUID,
) -> None:
    if share.state == RecipientResultShareState.STALE:
        return
    share.state = RecipientResultShareState.STALE
    share.stale_reason_code = reason_code
    share.staled_at = timezone.now()
    share.save(update_fields=("state", "stale_reason_code", "staled_at"))
    append_event(
        organization=share.organization,
        actor_uuid=actor_uuid,
        action_code="result.share_staled",
        object_type="recipient_result_share",
        object_uuid=share.id,
        result_code="UNAVAILABLE",
        policy_version=share.assessment.session.scenario_set.policy_version,
    )


def publish_recipient_result_share(
    package: SignedAssessmentPackage,
    *,
    actor: User,
) -> RecipientResultShare:
    """Publish one current, consent-bound redacted projection of a signed result."""

    with transaction.atomic():
        locked = (
            SignedAssessmentPackage.objects.select_for_update()
            .select_related(
                "organization",
                "package_record",
                "assessment__retention_consent_grant",
                "assessment__assessment_plan__content_record",
                "assessment__session__candidate",
                "assessment__session__recipient",
                "assessment__session__notice_acceptance",
                "assessment__session__scenario_set__profile_version",
                "assessment__session__consent_grant",
            )
            .get(id=package.id)
        )
        assessment = locked.assessment
        session = assessment.session
        if not user_is_allowed(actor, locked.organization, "result.publish"):
            raise PermissionDenied
        if not session.recipient.active or not _is_actual_candidate(
            session.candidate,
            locked.organization,
        ):
            raise RecipientResultShareUnavailableError(
                "The result subjects are not currently eligible for sharing"
            )
        if not package_is_current_for_export(locked):
            raise RecipientResultShareUnavailableError(
                "Only the current human-finalized signed result can be shared"
            )
        _require_effective_assessment_retention_consent(assessment, lock=True)
        acceptance = _require_current_result_notice(session)
        recipient_consent = _require_result_sharing_consent(
            locked.organization,
            subject_uuid=session.recipient_id,
            subject_kind=ConsentSubjectKind.CARE_RECIPIENT,
            lock=True,
        )
        candidate_consent = _require_result_sharing_consent(
            locked.organization,
            subject_uuid=session.candidate_id,
            subject_kind=ConsentSubjectKind.CARE_WORKER_CANDIDATE,
            lock=True,
        )
        share_id = uuid.uuid5(
            RECIPIENT_RESULT_SHARE_NAMESPACE,
            f"{locked.id}:{recipient_consent.id}:{candidate_consent.id}",
        )
        existing = (
            RecipientResultShare.objects.select_for_update()
            .select_related(
                "summary_record",
                "organization",
                "recipient",
                "candidate",
                "assessment__session__scenario_set",
                "package",
                "recipient_consent_grant",
                "candidate_consent_grant",
            )
            .filter(id=share_id)
            .first()
        )
        if existing is not None:
            if _result_share_unavailable_reason(existing, lock=True) is not None:
                raise RecipientResultShareUnavailableError(
                    "The earlier publication is no longer available; a new current result "
                    "or permission basis is required"
                )
            redacted_result_summary_payload(existing)
            return existing
        for prior in RecipientResultShare.objects.select_for_update().filter(
            assessment=assessment,
            state=RecipientResultShareState.CURRENT,
        ):
            _mark_result_share_stale(
                prior,
                reason_code="REPLACED_BY_CURRENT_PUBLICATION",
                actor_uuid=actor.id,
            )
        package_payload = verify_signed_package(locked)
        published_at = timezone.now()
        document = _redacted_result_document(
            share_id,
            locked,
            recipient_consent=recipient_consent,
            candidate_consent=candidate_consent,
            published_at=published_at,
            package_payload=package_payload,
        )
        record = put_encrypted_json(
            organization=locked.organization,
            object_uuid=share_id,
            record_type="redacted_result_summary",
            schema_version="1.0",
            value=document,
        )
        share = RecipientResultShare.objects.create(
            id=share_id,
            organization=locked.organization,
            recipient=session.recipient,
            candidate=session.candidate,
            assessment=assessment,
            package=locked,
            recipient_consent_grant=recipient_consent,
            candidate_consent_grant=candidate_consent,
            summary_record=record,
            assessment_result_version=assessment.result_version,
            notice_version=acceptance.notice_version,
            notice_disclosure_digest=acceptance.disclosure_digest,
            published_by=actor,
            published_at=published_at,
        )
        append_event(
            organization=locked.organization,
            actor_uuid=actor.id,
            action_code="result.share_published",
            object_type="recipient_result_share",
            object_uuid=share.id,
            result_code="SUCCESS",
            policy_version=session.scenario_set.policy_version,
        )
        return share


def read_recipient_result_share(
    share: RecipientResultShare,
    *,
    actor: User,
    publisher_preview: bool = False,
) -> dict[str, Any]:
    """Return only the public summary after revalidating every authorization basis."""

    if publisher_preview:
        authorized = user_is_allowed(actor, share.organization, "result.publish")
        audit_action = "result.share_previewed"
    else:
        authorized = _actor_has_recipient_result_access(actor, share)
        audit_action = "result.share_viewed"
    if not authorized:
        raise PermissionDenied
    unavailable = False
    summary: dict[str, Any] | None = None
    with transaction.atomic():
        locked = (
            RecipientResultShare.objects.select_for_update()
            .select_related(
                "organization",
                "recipient",
                "candidate",
                "summary_record",
                "recipient_consent_grant",
                "candidate_consent_grant",
                "package__package_record",
                "assessment__retention_consent_grant",
                "assessment__assessment_plan__content_record",
                "assessment__session__candidate",
                "assessment__session__recipient",
                "assessment__session__notice_acceptance",
                "assessment__session__scenario_set__profile_version",
                "assessment__session__consent_grant",
            )
            .get(id=share.id)
        )
        if publisher_preview:
            authorized = user_is_allowed(actor, locked.organization, "result.publish")
        else:
            authorized = _actor_has_recipient_result_access(actor, locked)
        if not authorized:
            raise PermissionDenied
        reason = _result_share_unavailable_reason(locked, lock=True)
        if reason is not None:
            _mark_result_share_stale(locked, reason_code=reason, actor_uuid=actor.id)
            unavailable = True
        else:
            try:
                verify_signed_package(locked.package)
                summary = redacted_result_summary_payload(locked)
            except VaultIntegrityError:
                _mark_result_share_stale(
                    locked,
                    reason_code="INTEGRITY_UNAVAILABLE",
                    actor_uuid=actor.id,
                )
                unavailable = True
            else:
                append_event(
                    organization=locked.organization,
                    actor_uuid=actor.id,
                    action_code=audit_action,
                    object_type="recipient_result_share",
                    object_uuid=locked.id,
                    result_code="SUCCESS",
                    policy_version=locked.assessment.session.scenario_set.policy_version,
                )
    if unavailable or summary is None:
        raise RecipientResultShareUnavailableError(
            "This result is no longer available. An authorized reviewer can review the "
            "current permissions and result version."
        )
    return summary


def current_recipient_result_shares_for_actor(
    organization: Organization,
    *,
    actor: User,
) -> list[RecipientResultShare]:
    """List only current result rows the exact mapped recipient/family actor may open."""

    if not user_is_allowed(actor, organization, "result.view"):
        raise PermissionDenied
    shares = RecipientResultShare.objects.filter(
        organization=organization,
        state=RecipientResultShareState.CURRENT,
    ).select_related(
        "organization",
        "recipient",
        "candidate",
        "summary_record",
        "recipient_consent_grant",
        "candidate_consent_grant",
        "package",
        "assessment__retention_consent_grant",
        "assessment__session__notice_acceptance",
        "assessment__session__scenario_set",
    )
    return [
        share
        for share in shares
        if _actor_has_recipient_result_access(actor, share)
        and _result_share_unavailable_reason(share, lock=False) is None
    ]


def expire_recipient_result_shares_for_consent(
    grant: ConsentGrant,
    *,
    actor_uuid: uuid.UUID,
) -> int:
    """Expire current result access when either exact sharing grant is revoked."""

    if grant.purpose == ConsentPurpose.RECIPIENT_RESULT_SHARING:
        consent_filter = Q(recipient_consent_grant=grant) | Q(candidate_consent_grant=grant)
    elif grant.purpose == ConsentPurpose.ASSESSMENT_RETENTION:
        consent_filter = Q(assessment__retention_consent_grant=grant)
    else:
        return 0
    shares = RecipientResultShare.objects.select_for_update().filter(
        consent_filter,
        state=RecipientResultShareState.CURRENT,
    )
    count = 0
    for share in shares:
        _mark_result_share_stale(
            share,
            reason_code="CONSENT_REVOKED",
            actor_uuid=actor_uuid,
        )
        count += 1
    return count


def export_signed_package_for_actor(
    package: SignedAssessmentPackage,
    *,
    actor: User,
    export_format: str,
    passphrase: str = "",
    _audit_delivery: bool = True,
) -> bytes:
    if export_format not in {"plaintext", "passphrase"}:
        raise ValidationError("Unsupported assessment export format")
    with transaction.atomic():
        try:
            locked = (
                SignedAssessmentPackage.objects.select_for_update()
                .select_related(
                    "organization",
                    "assessment__session__scenario_set__profile_version",
                    "assessment__session__recipient",
                    "assessment__session__notice_acceptance",
                    "assessment__session__consent_grant",
                    "package_record",
                )
                .get(id=package.id)
            )
        except SignedAssessmentPackage.DoesNotExist as exc:
            raise VaultIntegrityError("Assessment package metadata is unavailable") from exc
        if not user_is_allowed(actor, locked.organization, "privacy.export"):
            raise PermissionDenied
        _validate_signed_package_linkage(locked)
        if not package_is_current_for_export(locked):
            raise AssessmentReviewError(
                "Only the signed package for the current finalized assessment version "
                "can be exported"
            )
        _require_effective_assessment_retention_consent(locked.assessment, lock=True)
        now = timezone.now()
        export_consent = (
            ConsentGrant.objects.select_for_update()
            .filter(
                organization=locked.organization,
                subject_uuid=locked.assessment.session.candidate_id,
                purpose=ConsentPurpose.EXPORT,
                status=ConsentState.ACTIVE,
                authority_status=AuthorityStatus.ACCEPTED,
                effective_at__lte=now,
            )
            .filter(Q(expires_at__isnull=True) | Q(expires_at__gt=now))
            .order_by("-effective_at", "id")
            .first()
        )
        if export_consent is None:
            raise PermissionDenied
        if export_format == "passphrase":
            content = encrypt_package_export(locked, passphrase=passphrase)
        else:
            content = plaintext_package_export(locked)
        if _audit_delivery:
            append_event(
                organization=locked.organization,
                actor_uuid=actor.id,
                action_code="assessment.package_exported",
                object_type="signed_assessment_package",
                object_uuid=locked.id,
                result_code="SUCCESS",
                policy_version=locked.assessment.session.scenario_set.policy_version,
            )
        return content


def persist_signed_package_export(
    package: SignedAssessmentPackage,
    *,
    actor: User,
    export_format: str,
    passphrase: str = "",
) -> PrivacyExport:
    """Persist one tracked, bounded signed-package delivery artifact.

    The file remains under the managed export root until expiry, exact-consent
    revocation, an approved deletion request, or demo deletion removes it.
    """

    content = export_signed_package_for_actor(
        package,
        actor=actor,
        export_format=export_format,
        passphrase=passphrase,
        _audit_delivery=False,
    )
    with transaction.atomic():
        locked_package = (
            SignedAssessmentPackage.objects.select_for_update()
            .select_related(
                "organization",
                "assessment__session",
            )
            .get(id=package.id)
        )
        if not user_is_allowed(actor, locked_package.organization, "privacy.export"):
            raise PermissionDenied
        candidate_id = locked_package.assessment.session.candidate_id
        try:
            exact_consent = require_effective_consent(
                locked_package.organization,
                subject_uuid=candidate_id,
                purpose=ConsentPurpose.EXPORT,
                lock=True,
            )
        except ConsentUnavailableError as exc:
            raise PermissionDenied from exc
        artifact = PrivacyExport.objects.create(
            organization=locked_package.organization,
            subject_uuid=candidate_id,
            consent_grant=exact_consent,
            export_kind=PrivacyExport.ExportKind.SIGNED_ASSESSMENT,
            export_format=(
                PrivacyExport.ExportFormat.PASSPHRASE_ENCRYPTED
                if export_format == "passphrase"
                else PrivacyExport.ExportFormat.SIGNED_PLAINTEXT
            ),
            source_object_uuid=locked_package.id,
            storage_name=f"{uuid.uuid4().hex}.export",
            content_digest=hashlib.sha256(content).hexdigest(),
            payload_size=len(content),
            encrypted=export_format == "passphrase",
            status="WRITING",
            requested_by=actor,
            expires_at=timezone.now()
            + timedelta(hours=locked_package.organization.export_retention_hours),
        )
    destination: Path | None = None
    temporary: Path | None = None
    descriptor = -1
    try:
        destination = safe_internal_file_path(
            area=PhysicalFileDeletionArea.EXPORT,
            organization_id=artifact.organization_id,
            storage_name=artifact.storage_name,
        )
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=".assessment-export-",
            suffix=".tmp",
            dir=destination.parent,
        )
        temporary = Path(temporary_name)
        if os.name != "nt":
            os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "wb") as handle:
            descriptor = -1
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, destination)
        if os.name != "nt":
            destination.chmod(0o600)
        with transaction.atomic():
            locked_artifact = (
                PrivacyExport.objects.select_for_update()
                .select_related("organization", "consent_grant")
                .get(id=artifact.id)
            )
            try:
                require_effective_consent(
                    locked_artifact.organization,
                    subject_uuid=locked_artifact.subject_uuid,
                    purpose=ConsentPurpose.EXPORT,
                    grant_id=locked_artifact.consent_grant_id,
                    lock=True,
                )
            except ConsentUnavailableError as exc:
                raise PermissionDenied from exc
            locked_artifact.status = "READY"
            locked_artifact.save(update_fields=("status",))
        append_event(
            organization=artifact.organization,
            actor_uuid=actor.id,
            action_code="assessment.package_export_saved",
            object_type="privacy_export",
            object_uuid=artifact.id,
            result_code="SUCCESS",
            policy_version=package.assessment.session.scenario_set.policy_version,
        )
        append_event(
            organization=artifact.organization,
            actor_uuid=actor.id,
            action_code="assessment.package_exported",
            object_type="signed_assessment_package",
            object_uuid=package.id,
            result_code="SUCCESS",
            policy_version=package.assessment.session.scenario_set.policy_version,
        )
        artifact.refresh_from_db()
        return artifact
    except BaseException:
        if descriptor >= 0:
            os.close(descriptor)
        if temporary is not None:
            temporary.unlink(missing_ok=True)
        if destination is not None:
            try:
                destination.unlink(missing_ok=True)
            except OSError as cleanup_error:
                raise VaultIntegrityError(
                    "Incomplete signed assessment export cleanup failed"
                ) from cleanup_error
        PrivacyExport.objects.filter(id=artifact.id).update(
            storage_name="",
            status="FAILED",
        )
        raise


def plaintext_package_export(package: SignedAssessmentPackage) -> bytes:
    payload = verify_signed_package(package)
    wrapper = {
        "schema_version": "1.0",
        "sensitivity_warning": (
            "This export contains sensitive assessment data. It has left Care4-controlled "
            "retention and access controls."
        ),
        "package": payload,
    }
    return canonical_json_bytes(wrapper)


def encrypt_package_export(package: SignedAssessmentPackage, *, passphrase: str) -> bytes:
    if len(passphrase) < 12 or len(passphrase) > 1024:
        raise ValidationError("Export passphrase must contain 12 to 1,024 characters")
    plaintext = plaintext_package_export(package)
    salt = secrets.token_bytes(16)
    nonce = secrets.token_bytes(12)
    key = Scrypt(salt=salt, length=32, n=2**15, r=8, p=1).derive(passphrase.encode("utf-8"))
    aad = canonical_json_bytes(
        {
            "schema_version": "1.0",
            "algorithm": "scrypt-AES-256-GCM",
            "scrypt_n": 2**15,
            "scrypt_r": 8,
            "scrypt_p": 1,
        }
    )
    ciphertext = AESGCM(key).encrypt(nonce, plaintext, aad)
    return canonical_json_bytes(
        {
            "schema_version": "1.0",
            "algorithm": "scrypt-AES-256-GCM",
            "scrypt": {"n": 2**15, "r": 8, "p": 1},
            "salt": base64.urlsafe_b64encode(salt).decode("ascii"),
            "nonce": base64.urlsafe_b64encode(nonce).decode("ascii"),
            "ciphertext": base64.urlsafe_b64encode(ciphertext).decode("ascii"),
            "warning": (
                "This encrypted export is outside Care4-controlled retention and access controls."
            ),
        }
    )


def decrypt_package_export(raw: bytes, *, passphrase: str) -> dict[str, Any]:
    envelope = strict_json_loads(raw, max_bytes=4_194_304)
    if (
        not isinstance(envelope, dict)
        or set(envelope)
        != {
            "schema_version",
            "algorithm",
            "scrypt",
            "salt",
            "nonce",
            "ciphertext",
            "warning",
        }
        or envelope["schema_version"] != "1.0"
        or envelope["algorithm"] != "scrypt-AES-256-GCM"
        or envelope["scrypt"] != {"n": 2**15, "r": 8, "p": 1}
    ):
        raise ValidationError("Unsupported encrypted export envelope")
    try:
        salt = base64.urlsafe_b64decode(envelope["salt"])
        nonce = base64.urlsafe_b64decode(envelope["nonce"])
        ciphertext = base64.urlsafe_b64decode(envelope["ciphertext"])
    except (ValueError, TypeError) as exc:
        raise ValidationError("Malformed encrypted export encoding") from exc
    if len(salt) != 16 or len(nonce) != 12:
        raise ValidationError("Malformed encrypted export parameters")
    key = Scrypt(salt=salt, length=32, n=2**15, r=8, p=1).derive(passphrase.encode("utf-8"))
    aad = canonical_json_bytes(
        {
            "schema_version": "1.0",
            "algorithm": "scrypt-AES-256-GCM",
            "scrypt_n": 2**15,
            "scrypt_r": 8,
            "scrypt_p": 1,
        }
    )
    try:
        plaintext = AESGCM(key).decrypt(nonce, ciphertext, aad)
    except InvalidTag as exc:
        raise ValidationError("Export authentication failed") from exc
    value = strict_json_loads(plaintext, max_bytes=4_194_304)
    if not isinstance(value, dict):
        raise ValidationError("Export payload is malformed")
    return value
