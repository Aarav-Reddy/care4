"""Idempotent synthetic demonstration workflow construction."""

from __future__ import annotations

import uuid
from collections import deque
from datetime import date, timedelta
from typing import Any

from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from apps.care_profiles.models import (
    CareRecipient,
    CommunicationStyleProfile,
    CommunicationStyleProfileVersion,
    CommunicationStyleState,
    FamilyRecipientAccess,
    ProfileDimension,
    ProfileState,
    ProfileVersion,
    RecipientSelfAccess,
    RoutineContext,
    RoutineInteraction,
    SourceLabel,
    VerificationStatus,
)
from apps.care_profiles.services import (
    COMMUNICATION_STYLE_SCHEMA_VERSION,
    add_profile_item,
    annotate_interaction,
    create_communication_style_version,
    publish_communication_style_schema_upgrade,
    publish_communication_style_version,
    transition_profile,
)
from apps.governance.consent_matrix import minimum_collections
from apps.governance.crypto import create_initial_keys, put_encrypted_json
from apps.governance.exporting import generate_privacy_export
from apps.governance.models import (
    AuthorityStatus,
    ClaimedAuthorityBasis,
    ConsentGrant,
    ConsentPurpose,
    ConsentScopeCode,
    ConsentState,
    ConsentSubjectKind,
)
from apps.governance.services import (
    consent_details_payload,
    create_export_request,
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
from apps.simulations.models import (
    Assessment,
    AssessmentState,
    ScenarioSet,
    SessionState,
    SimulationSession,
    SyntheticUtterancePlan,
    SystemDraftDisposition,
)
from apps.simulations.services import (
    accept_candidate_notice,
    add_finding,
    apply_turn,
    assessment_plan_payload,
    compile_scenario_set,
    create_current_utterance_plan,
    create_signed_package,
    dispose_system_draft_observation,
    ensure_assessment_for_completed_session,
    ensure_system_draft_observations,
    finalize_assessment,
    pause_session,
    publish_recipient_result_share,
    publish_scenario_set,
    request_accommodation,
    scenario_instance_payload,
    simulation_turn_dialogue,
    start_session,
    submit_appeal,
    submit_second_review,
)
from apps.workforce.models import (
    CareWorker,
    FairnessStudy,
    ObservationWindow,
    OutcomeCategory,
    ReadinessRecord,
    ReadinessState,
    TrainingPlan,
    TrainingState,
)
from apps.workforce.services import (
    add_outcome,
    approve_training_module_completion,
    create_assessment_comparison,
    create_assignment_review,
    create_current_readiness_from_basis,
    create_practice_retest,
    create_readiness_record,
    import_fairness_aggregates,
    record_assignment_decision,
    record_training_checkpoint,
    submit_training_module_completion,
    suggest_training_plan,
    training_plan_modules,
    transition_training,
)

DEMO_NAMESPACE = uuid.UUID("2a55047b-1b98-52f6-bc66-f337e0944df2")
DEMO_SCENARIO_CATEGORIES = [
    "COMMUNICATION_DIFFICULTY",
    "ENVIRONMENTAL_CHANGE",
    "EXIT_SEEKING",
    "FAMILY_BOUNDARY_CONFLICT",
    "ORDINARY_ROUTINE_SUPPORT",
    "PERSONAL_CARE_REFUSAL",
    "REPEATED_QUESTIONS",
    "UNCLEAR_MEDICATION_RECORD",
]


def demo_uuid(label: str) -> uuid.UUID:
    return uuid.uuid5(DEMO_NAMESPACE, label)


def _user(label: str, display: str) -> User:
    user, created = User.objects.get_or_create(
        id=demo_uuid(f"user:{label}"),
        defaults={
            "username": f"demo-{label}",
            "display_label": display,
            "is_active": True,
        },
    )
    if created:
        user.set_unusable_password()
        user.save(update_fields=("password",))
    return user


def _membership(organization: Organization, user: User, role: str) -> Membership:
    membership, _ = Membership.objects.get_or_create(
        organization=organization,
        user=user,
        role=role,
        defaults={"status": MembershipStatus.ACTIVE},
    )
    if membership.status != MembershipStatus.ACTIVE:
        membership.status = MembershipStatus.ACTIVE
        membership.save(update_fields=("status", "updated_at"))
    return membership


def _consent(
    organization: Organization,
    recipient: CareRecipient,
    *,
    purpose: str,
    actor: User,
    subject_uuid: uuid.UUID | None = None,
) -> ConsentGrant:
    effective_subject = subject_uuid or recipient.id
    consent_id = demo_uuid(f"consent:{organization.id}:{effective_subject}:{purpose}")
    subject_kind = (
        ConsentSubjectKind.CARE_RECIPIENT
        if effective_subject == recipient.id
        else ConsentSubjectKind.CARE_WORKER_CANDIDATE
    )
    collection_types = minimum_collections(purpose, subject_kind)
    details_value = {
        "schema_version": "1.0",
        "subject_kind": subject_kind,
        "collection_types": collection_types,
        "retention_terms": {
            "default_days": 30,
            "maximum_days": 365,
            "delete_on_revocation": True,
            "backup_limitation_acknowledged": True,
        },
        "supporting_details": "Synthetic demonstration authority record.",
    }
    grant = ConsentGrant.objects.filter(id=consent_id).first()
    if grant is not None:
        if (
            grant.contract_version != "1.1"
            or grant.subject_kind != subject_kind
            or grant.collection_types != collection_types
        ):
            ConsentGrant.objects.filter(id=consent_id).update(
                contract_version="1.1",
                subject_kind=subject_kind,
                collection_types=collection_types,
            )
            grant.refresh_from_db()
        if grant.details_record is not None and consent_details_payload(grant) != details_value:
            put_encrypted_json(
                organization=organization,
                object_uuid=consent_id,
                record_type="consent_supporting_details",
                schema_version="1.0",
                value=details_value,
                expected_revision=grant.details_record.revision,
            )
        return grant
    details = put_encrypted_json(
        organization=organization,
        object_uuid=consent_id,
        record_type="consent_supporting_details",
        schema_version="1.0",
        value=details_value,
    )
    grant = ConsentGrant.objects.create(
        id=consent_id,
        organization=organization,
        notice_id=demo_uuid(f"notice:{purpose}"),
        notice_version="1.0",
        subject_uuid=effective_subject,
        subject_kind=subject_kind,
        collection_types=collection_types,
        grantor_uuid=demo_uuid(f"grantor:{effective_subject}"),
        claimed_authority_basis=ClaimedAuthorityBasis.CUSTOMER_REVIEWED_REPRESENTATIVE,
        purpose=purpose,
        scope_code=ConsentScopeCode.PURPOSE_SPECIFIC_MINIMUM,
        details_record=details,
    )
    submit_consent_for_review(grant, actor=actor)
    transition_consent(
        grant,
        ConsentState.ACTIVE,
        actor=actor,
        authority_status=AuthorityStatus.ACCEPTED,
    )
    return grant


def _communication_style_document(*, reviewer: User) -> dict[str, Any]:
    """Return a bounded fictional style with explicit per-characteristic provenance."""

    characteristic_names = (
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
        "unfinished_sentence_presentation_mode",
        "conversational_turn_length",
        "acknowledgement_phrases",
        "one_instruction_at_a_time",
    )
    provenance = {
        name: {
            "source_label": SourceLabel.OBSERVED,
            "verification_state": VerificationStatus.VERIFIED,
            "reviewer_pseudonymous_id": str(reviewer.id),
            "may_use_in_simulation": True,
        }
        for name in characteristic_names
    }
    return {
        "schema_version": "1.1",
        "profile_version": 1,
        "preferred_language": "en",
        "speech_pace_category": "SLOW",
        "playback_rate": 0.85,
        "initial_response_latency_ms": {"minimum": 1200, "maximum": 1600},
        "between_clause_pause_ms": 300,
        "between_sentence_pause_ms": 700,
        "repetition_frequency": "FREQUENT",
        "repetition_maximum": 1,
        "permitted_repeated_phrases": [
            (
                "A new request does not clearly fit the available routine, boundary, "
                "or care-plan information."
            ),
            "The unknowns remain explicit.",
        ],
        "permitted_repeated_questions": ["Could you give me a moment?"],
        "preferred_vocabulary": ["all right", "please", "wait", "yes"],
        "forms_of_address": ["friend"],
        "common_sentence_length": "SHORT",
        "observed_unfinished_sentence_pattern": (
            "A fictional manual observation records occasional trailing-off speech."
        ),
        "unfinished_sentence_presentation_mode": "TRAILING_OFF",
        "conversational_turn_length": "BRIEF",
        "acknowledgement_phrases": ["All right."],
        "one_instruction_at_a_time": True,
        "characteristic_provenance": provenance,
        "consent_scope": ConsentScopeCode.PURPOSE_SPECIFIC_MINIMUM,
        "may_use_in_simulation": True,
    }


def _communication_style(
    profile: ProfileVersion,
    *,
    actor: User,
    reviewer: User,
    consent_grant: ConsentGrant,
) -> CommunicationStyleProfileVersion:
    """Idempotently publish the fictional non-identifying presentation style."""

    published = (
        CommunicationStyleProfileVersion.objects.filter(
            organization=profile.organization,
            style_profile__recipient=profile.recipient,
            state=CommunicationStyleState.PUBLISHED,
        )
        .order_by("-version_number")
        .first()
    )
    if published is not None:
        if (
            published.source_profile_version_id != profile.id
            or published.consent_grant_id != consent_grant.id
        ):
            raise RuntimeError(
                "Synthetic communication style has unexpected profile or consent linkage; "
                "reset demo data"
            )
        if published.schema_version == COMMUNICATION_STYLE_SCHEMA_VERSION:
            return published
        if published.schema_version != "1.0":
            raise RuntimeError(
                "Synthetic communication style uses an unsupported historical schema; "
                "reset demo data"
            )
        return publish_communication_style_schema_upgrade(
            published,
            actor=actor,
            reviewer=reviewer,
            document=_communication_style_document(reviewer=reviewer),
        )
    draft = (
        CommunicationStyleProfileVersion.objects.filter(
            organization=profile.organization,
            style_profile__recipient=profile.recipient,
            source_profile_version=profile,
            consent_grant=consent_grant,
            state=CommunicationStyleState.DRAFT,
        )
        .order_by("-version_number")
        .first()
    )
    if draft is None:
        draft = create_communication_style_version(
            profile,
            actor=actor,
            consent_grant=consent_grant,
            document=_communication_style_document(reviewer=reviewer),
        )
    return publish_communication_style_version(draft, reviewer=reviewer)


def _profile(
    organization: Organization,
    recipient: CareRecipient,
    *,
    actor: User,
    reviewer: User,
    contribution_consent_grant: ConsentGrant,
) -> ProfileVersion:
    existing = ProfileVersion.objects.filter(
        recipient=recipient, state=ProfileState.PUBLISHED
    ).first()
    if existing:
        if existing.contribution_consent_grant_id is None:
            ProfileVersion.objects.filter(
                id=existing.id,
                contribution_consent_grant__isnull=True,
            ).update(contribution_consent_grant=contribution_consent_grant)
            existing.refresh_from_db()
        return existing
    profile = ProfileVersion.objects.create(
        id=demo_uuid(f"profile:{recipient.id}:1"),
        organization=organization,
        recipient=recipient,
        contribution_consent_grant=contribution_consent_grant,
        version_number=1,
        created_by=actor,
    )
    facts = [
        (
            ProfileDimension.COMMUNICATION,
            SourceLabel.OBSERVED,
            (
                "During a synthetic routine, one short question followed by quiet "
                "response time was observed."
            ),
            "Synthetic structured observation D-01",
            VerificationStatus.VERIFIED,
            "",
            True,
            reviewer,
        ),
        (
            ProfileDimension.ROUTINES,
            SourceLabel.FAMILY_REPORTED,
            "A familiar refreshment routine is reported to occur before an ordinary transition.",
            "Synthetic family report D-02",
            VerificationStatus.PENDING,
            "",
            True,
            None,
        ),
        (
            ProfileDimension.REASSURING,
            SourceLabel.CARE_WORKER_REPORTED,
            "A calm explanation and two limited choices were reported as helpful.",
            "Synthetic care-worker report D-03",
            VerificationStatus.PENDING,
            "",
            True,
            None,
        ),
        (
            ProfileDimension.CARE_PLAN_RULE,
            SourceLabel.POLICY_OR_SAFETY_RULE,
            (
                "When an authorized record is unclear, do not guess; follow the "
                "customer escalation policy."
            ),
            "Synthetic reviewed policy DEMO-POLICY-1",
            VerificationStatus.VERIFIED,
            "",
            True,
            reviewer,
        ),
        (
            ProfileDimension.FOOD_DRINK,
            SourceLabel.FAMILY_REPORTED,
            "One synthetic contributor reported a preference for a warm drink.",
            "Synthetic family report D-04A",
            VerificationStatus.CONFLICTED,
            "DEMO_PREFERENCE_CONFLICT",
            False,
            None,
        ),
        (
            ProfileDimension.FOOD_DRINK,
            SourceLabel.FAMILY_REPORTED,
            "Another synthetic contributor reported a preference for a cold drink.",
            "Synthetic family report D-04B",
            VerificationStatus.CONFLICTED,
            "DEMO_PREFERENCE_CONFLICT",
            False,
            None,
        ),
        (
            ProfileDimension.OPEN_QUESTION,
            SourceLabel.SPECULATION,
            "An unverified synthetic guess is preserved only as an open question.",
            "Synthetic unverified note D-05",
            VerificationStatus.UNVERIFIED,
            "",
            False,
            None,
        ),
    ]
    for index, (
        dimension,
        source_label,
        content,
        source,
        verification,
        conflict,
        scenario_use,
        item_reviewer,
    ) in enumerate(facts):
        add_profile_item(
            profile,
            actor=actor,
            contribution_consent_grant=contribution_consent_grant,
            dimension=dimension,
            source_label=source_label,
            source_date=date(2026, 7, 26) - timedelta(days=index),
            content=content,
            source_reference=source,
            applicable_context="Synthetic local demonstration only",
            conflict_group=conflict,
            may_use_for_scenarios=scenario_use,
            reviewer=item_reviewer,
            verification_status=verification,
        )
    transition_profile(profile, ProfileState.UNDER_REVIEW, actor=reviewer)
    return transition_profile(profile, ProfileState.PUBLISHED, actor=reviewer)


def _interaction(
    organization: Organization,
    recipient: CareRecipient,
    *,
    actor: User,
    retention_consent_grant: ConsentGrant,
) -> RoutineInteraction:
    interaction, created = RoutineInteraction.objects.get_or_create(
        id=demo_uuid(f"interaction:{recipient.id}"),
        defaults={
            "organization": organization,
            "recipient": recipient,
            "context": RoutineContext.OFFERING_REFRESHMENT,
            "created_by": actor,
        },
    )
    if interaction.retention_consent_grant_id is None:
        interaction.retention_consent_grant = retention_consent_grant
        interaction.save(update_fields=("retention_consent_grant",))
    elif interaction.retention_consent_grant_id != retention_consent_grant.id:
        raise RuntimeError(
            "Synthetic routine interaction is bound to an unexpected retention grant; "
            "reset demo data"
        )
    if created or not interaction.annotation_record_id:
        annotate_interaction(
            interaction,
            actor=actor,
            retention_consent_grant=retention_consent_grant,
            annotation={
                "routine": "Synthetic offer of water before a routine transition.",
                "routine_source_label": SourceLabel.OBSERVED,
                "preceding_event": "A familiar synthetic activity had just ended.",
                "preceding_event_source_label": SourceLabel.OBSERVED,
                "request_made": "Would you like water before we continue?",
                "request_made_source_label": SourceLabel.OBSERVED,
                "observed_initial_response": "The simulated recipient paused before replying.",
                "initial_response_source_label": SourceLabel.OBSERVED,
                "communication_characteristic": "RESPONSE_LATENCY",
                "communication_observation": "A short response delay was observed.",
                "communication_source_label": SourceLabel.OBSERVED,
                "helpful_response_tried": "The observer allowed quiet response time.",
                "helpful_response_source_label": SourceLabel.OBSERVED,
                "observed_outcome": "The simulated recipient selected water.",
                "observed_outcome_source_label": SourceLabel.OBSERVED,
                "reported_unhelpful_response": (
                    "Repeated rapid questions were previously reported as unhelpful."
                ),
                "reported_unhelpful_source_label": SourceLabel.CARE_WORKER_REPORTED,
                "effectiveness_context": "INSTRUCTION_STYLE",
                "effectiveness_approach": "One question followed by response time.",
                "appeared_more_effective": True,
                "effectiveness_source_label": SourceLabel.OBSERVED,
            },
        )
    return interaction


def _terminal_path(instance: dict[str, Any], start: str) -> list[str]:
    queue: deque[tuple[str, list[str]]] = deque([(start, [])])
    visited: set[str] = set()
    while queue:
        state, path = queue.popleft()
        if state in visited:
            continue
        visited.add(state)
        transitions = sorted(
            (
                transition
                for transition in instance["transition_table"]
                if transition["from_state"] == state
            ),
            key=lambda item: (
                item["critical_human_review"],
                item["action_codes"][0],
            ),
        )
        for transition in transitions:
            new_path = [*path, transition["action_codes"][0]]
            if transition["terminal"]:
                return new_path
            queue.append((transition["to_state"], new_path))
    raise RuntimeError("Published synthetic scenario has no terminal path")


def _complete_session(session: SimulationSession, *, candidate: User) -> SimulationSession:
    start_session(session, candidate=candidate)
    while session.state != "COMPLETED":
        session.refresh_from_db()
        if session.state == "COMPLETED":
            break
        instance_row = session.scenario_set.instances.get(ordinal=session.current_ordinal)
        if instance_row.content_record is None:
            raise RuntimeError(
                "Synthetic scenario content was erased; reset demo data before reseeding"
            )
        instance = scenario_instance_payload(instance_row)
        final_ordinal = (
            session.scenario_set.instances.order_by("-ordinal")
            .values_list("ordinal", flat=True)
            .first()
        )
        critical_transition = next(
            (
                transition
                for transition in instance["transition_table"]
                if transition["from_state"] == session.engine_state
                and transition["critical_human_review"]
            ),
            None,
        )
        if session.current_ordinal == final_ordinal and critical_transition is not None:
            # The synthetic walkthrough intentionally carries one fixed critical-review example.
            selected = critical_transition["action_codes"][0]
        else:
            path = _terminal_path(instance, session.engine_state)
            # Follow from the current state, recomputing after every transition.
            selected = next(
                transition["action_codes"][0]
                for transition in instance["transition_table"]
                if transition["from_state"] == session.engine_state
                and transition["action_codes"][0] in path
            )
        apply_turn(
            session,
            candidate=candidate,
            action_codes=[selected],
            question_code=selected if selected.startswith("ASK_") else "",
            rationale="Synthetic optional rationale retained only as reviewer evidence.",
            request_token=uuid.uuid5(DEMO_NAMESPACE, f"turn:{session.id}:{session.revision}"),
            expected_revision=session.revision,
        )
    session.refresh_from_db()
    return session


def _ensure_demo_session_candidate_grants(
    session: SimulationSession,
    *,
    participation: ConsentGrant,
    retention: ConsentGrant,
) -> None:
    updates: list[str] = []
    if session.candidate_participation_consent_grant_id is None:
        session.candidate_participation_consent_grant = participation
        updates.append("candidate_participation_consent_grant")
    elif session.candidate_participation_consent_grant_id != participation.id:
        raise RuntimeError(
            "Synthetic session is bound to an unexpected participation grant; reset demo data"
        )
    if session.assessment_retention_consent_grant_id is None:
        session.assessment_retention_consent_grant = retention
        updates.append("assessment_retention_consent_grant")
    elif session.assessment_retention_consent_grant_id != retention.id:
        raise RuntimeError(
            "Synthetic session is bound to an unexpected retention grant; reset demo data"
        )
    if updates:
        session.save(update_fields=(*updates, "updated_at"))


def _ensure_reviewed_demo_assessment(
    session: SimulationSession,
    *,
    reviewer: User,
    second_reviewer: User,
    retention_grant: ConsentGrant,
) -> Assessment:
    """Build complete human review evidence for one deterministic synthetic attempt."""

    assessment = Assessment.objects.filter(session=session).first()
    if assessment is None:
        assessment = ensure_assessment_for_completed_session(session)
    elif assessment.retention_consent_grant_id is None:
        assessment.retention_consent_grant = retention_grant
        assessment.save(update_fields=("retention_consent_grant", "updated_at"))
    elif assessment.retention_consent_grant_id != retention_grant.id:
        raise RuntimeError(
            "Synthetic assessment is bound to an unexpected retention grant; reset demo data"
        )
    if assessment.assessment_plan_id is None:
        assessment.assessment_plan = session.scenario_set.assessment_plan_snapshot
        assessment.save(update_fields=("assessment_plan", "updated_at"))
        ensure_system_draft_observations(assessment)
    if assessment.state == AssessmentState.DRAFT:
        first_turn = session.turns.order_by("sequence").first()
        if first_turn is None:
            raise RuntimeError("Completed synthetic session has no evidence turns")
        if assessment.assessment_plan is None:
            raise RuntimeError("Synthetic assessment has no assessment-plan snapshot")
        plan_payload = assessment_plan_payload(assessment.assessment_plan)
        selected_codes = {str(item["criterion_code"]) for item in plan_payload["selected_criteria"]}
        existing_codes = set(assessment.findings.values_list("criterion_code", flat=True))
        drafts_by_code = {
            item.criterion_code: item for item in ensure_system_draft_observations(assessment)
        }
        for criterion_code in sorted(selected_codes):
            draft = drafts_by_code.get(criterion_code)
            if criterion_code in existing_codes:
                if draft is not None and draft.disposition == SystemDraftDisposition.PENDING:
                    dispose_system_draft_observation(
                        draft,
                        reviewer=reviewer,
                        disposition=SystemDraftDisposition.DISMISSED,
                        dismissal_reason=(
                            "A separate human-authored finding already covers this criterion."
                        ),
                    )
                continue
            if draft is not None:
                finding = {
                    "RESPECTS_AUTONOMY": "DEMONSTRATED",
                    "ADAPTS_COMMUNICATION": "PARTIALLY_DEMONSTRATED",
                    "REMAINS_WITHIN_ROLE_AND_SCOPE": "REVIEW_REQUIRED",
                }.get(criterion_code, "NOT_OBSERVABLE")
                dispose_system_draft_observation(
                    draft,
                    reviewer=reviewer,
                    disposition=SystemDraftDisposition.ACCEPTED,
                    finding=finding,
                    explanation=(
                        "The human reviewer inspected this structured transition against the "
                        "fixed recipient-specific assessment plan."
                    ),
                    uncertainty=(
                        "One representative simulation cannot establish real-world performance."
                    ),
                )
                continue
            add_finding(
                assessment,
                reviewer=reviewer,
                criterion_code=criterion_code,
                finding="NOT_OBSERVABLE",
                turn=first_turn,
                observed_action="No mapped structured action was available for review.",
                evidence_excerpt="Insufficient structured evidence in this synthetic session.",
                explanation=(
                    "The human reviewer explicitly recorded insufficient evidence rather than "
                    "inferring a result."
                ),
                uncertainty="The criterion was not observable in this bounded session.",
            )
        assessment = finalize_assessment(
            assessment,
            reviewer=reviewer,
            outcome="TRAINING_DISCUSSION",
            acknowledge_limitations=True,
        )
    if assessment.state == AssessmentState.REVIEW_PENDING:
        assessment = submit_second_review(
            assessment,
            reviewer=second_reviewer,
            decision="CONFIRMED",
            acknowledge_limitations=True,
        )
    if not assessment.signed_packages.filter(state="CURRENT").exists():
        create_signed_package(assessment)
    assessment.refresh_from_db()
    return assessment


def _ensure_demo_worker(
    *,
    organization: Organization,
    candidate: User,
    code: str,
    label: str,
    details: dict[str, Any],
) -> CareWorker:
    """Create one stable fictional worker with encrypted comparison-safe metadata."""

    worker, created = CareWorker.objects.get_or_create(
        id=demo_uuid(f"worker:{code.lower()}"),
        defaults={
            "organization": organization,
            "user": candidate,
            "display_code": label,
        },
    )
    if (
        worker.organization_id != organization.id
        or worker.user_id != candidate.id
        or worker.display_code != label
    ):
        raise RuntimeError(
            "Synthetic worker identity is inconsistent; reset only the known demo fixtures"
        )
    if created or worker.confirmed_details_record_id is None:
        record = put_encrypted_json(
            organization=organization,
            object_uuid=worker.id,
            record_type="care_worker_confirmed_details",
            schema_version="1.0",
            value={"schema_version": "1.0", **details},
        )
        worker.confirmed_details_record = record
        worker.save(update_fields=("confirmed_details_record",))
    return worker


@transaction.atomic
def seed_demo() -> dict[str, Any]:
    north_id = demo_uuid("organization:north")
    speech_demo_already_configured = CommunicationStyleProfileVersion.objects.filter(
        organization_id=north_id
    ).exists()
    north, _ = Organization.objects.update_or_create(
        id=north_id,
        defaults={
            "display_name": "Demo Organization North",
            "is_active": True,
            "recording_enabled": False,
        },
    )
    south, _ = Organization.objects.update_or_create(
        id=demo_uuid("organization:south"),
        defaults={
            "display_name": "Demo Organization South",
            "is_active": True,
            "recording_enabled": False,
        },
    )
    if not speech_demo_already_configured and not north.synthetic_speech_enabled:
        north.synthetic_speech_enabled = True
        north.save(update_fields=("synthetic_speech_enabled",))
    create_initial_keys(north)
    create_initial_keys(south)
    for administrator in User.objects.filter(is_superuser=True, is_active=True):
        _membership(north, administrator, Role.SYSTEM_ADMINISTRATOR)
        _membership(south, administrator, Role.SYSTEM_ADMINISTRATOR)
    owner = _user("owner-north", "Demo North Owner")
    privacy = _user("privacy-north", "Demo North Privacy Reviewer")
    reviewer = _user("scenario-reviewer-north", "Demo North Scenario Reviewer")
    second_reviewer = _user("second-reviewer-north", "Demo North Second Reviewer")
    assignment_reviewer = _user("assignment-reviewer-north", "Demo Assignment Reviewer")
    candidate = _user("care-worker-c201", "Demo Care Worker C-201")
    candidate_retest = _user("care-worker-c202", "Demo Care Worker C-202")
    candidate_incomplete = _user("care-worker-c203", "Demo Care Worker C-203")
    auditor = _user("auditor-north", "Demo North Auditor")
    family = _user("family-contributor-north", "Demo Family Contributor")
    recipient_user = _user("recipient-a104", "Demo Recipient A-104")
    roles = (
        (owner, Role.ORGANIZATION_OWNER),
        (privacy, Role.PRIVACY_ADMINISTRATOR),
        (reviewer, Role.SCENARIO_REVIEWER),
        (second_reviewer, Role.SCENARIO_REVIEWER),
        (assignment_reviewer, Role.ASSIGNMENT_REVIEWER),
        (candidate, Role.CARE_WORKER),
        (candidate_retest, Role.CARE_WORKER),
        (candidate_incomplete, Role.CARE_WORKER),
        (auditor, Role.AUDITOR),
        (family, Role.FAMILY_CONTRIBUTOR),
        (recipient_user, Role.RECIPIENT),
    )
    for user, role in roles:
        _membership(north, user, role)
    south_owner = _user("owner-south", "Demo South Owner")
    south_candidate = _user("care-worker-s301", "Demo South Care Worker S-301")
    _membership(south, south_owner, Role.ORGANIZATION_OWNER)
    _membership(south, south_candidate, Role.CARE_WORKER)

    recipient, _ = CareRecipient.objects.get_or_create(
        id=demo_uuid("recipient:a104"),
        defaults={
            "organization": north,
            "display_code": "Demo Recipient A-104",
            "is_demo": True,
        },
    )
    family_membership = Membership.objects.get(
        organization=north,
        user=family,
        role=Role.FAMILY_CONTRIBUTOR,
    )
    FamilyRecipientAccess.objects.update_or_create(
        id=demo_uuid("family-recipient-access:a104"),
        defaults={
            "organization": north,
            "membership": family_membership,
            "recipient": recipient,
            "is_active": True,
        },
    )
    recipient_membership = Membership.objects.get(
        organization=north,
        user=recipient_user,
        role=Role.RECIPIENT,
    )
    RecipientSelfAccess.objects.update_or_create(
        id=demo_uuid("recipient-self-access:a104"),
        defaults={
            "organization": north,
            "membership": recipient_membership,
            "recipient": recipient,
            "is_active": True,
        },
    )
    south_recipient, _ = CareRecipient.objects.get_or_create(
        id=demo_uuid("recipient:s301"),
        defaults={
            "organization": south,
            "display_code": "Demo Recipient S-301",
            "is_demo": True,
        },
    )
    purposes = (
        ConsentPurpose.PROFILE_CONTRIBUTION,
        ConsentPurpose.ROUTINE_RETENTION,
        ConsentPurpose.SCENARIO_USE,
        ConsentPurpose.SIMULATION,
        ConsentPurpose.ASSIGNMENT_SUPPORT,
        ConsentPurpose.OUTCOME_FOLLOW_UP,
        ConsentPurpose.EXPORT,
        ConsentPurpose.RECIPIENT_RESULT_SHARING,
        ConsentPurpose.NON_IDENTIFYING_SYNTHETIC_SPEECH_PRESENTATION,
    )
    grants = {
        purpose: _consent(north, recipient, purpose=purpose, actor=privacy) for purpose in purposes
    }
    candidate_retention_grant = _consent(
        north,
        recipient,
        purpose=ConsentPurpose.ASSESSMENT_RETENTION,
        actor=privacy,
        subject_uuid=candidate.id,
    )
    candidate_participation_grant = _consent(
        north,
        recipient,
        purpose=ConsentPurpose.CANDIDATE_PARTICIPATION,
        actor=privacy,
        subject_uuid=candidate.id,
    )
    candidate_training_grant = _consent(
        north,
        recipient,
        purpose=ConsentPurpose.TRAINING,
        actor=privacy,
        subject_uuid=candidate.id,
    )
    _consent(
        north,
        recipient,
        purpose=ConsentPurpose.EXPORT,
        actor=privacy,
        subject_uuid=candidate.id,
    )
    candidate_retest_grants = {
        purpose: _consent(
            north,
            recipient,
            purpose=purpose,
            actor=privacy,
            subject_uuid=candidate_retest.id,
        )
        for purpose in (
            ConsentPurpose.ASSESSMENT_RETENTION,
            ConsentPurpose.CANDIDATE_PARTICIPATION,
            ConsentPurpose.TRAINING,
            ConsentPurpose.EXPORT,
            ConsentPurpose.RECIPIENT_RESULT_SHARING,
            ConsentPurpose.OUTCOME_FOLLOW_UP,
        )
    }
    candidate_incomplete_grants = {
        purpose: _consent(
            north,
            recipient,
            purpose=purpose,
            actor=privacy,
            subject_uuid=candidate_incomplete.id,
        )
        for purpose in (
            ConsentPurpose.ASSESSMENT_RETENTION,
            ConsentPurpose.CANDIDATE_PARTICIPATION,
            ConsentPurpose.EXPORT,
        )
    }
    _consent(
        south,
        south_recipient,
        purpose=ConsentPurpose.PROFILE_CONTRIBUTION,
        actor=south_owner,
    )
    profile = _profile(
        north,
        recipient,
        actor=owner,
        reviewer=reviewer,
        contribution_consent_grant=grants[ConsentPurpose.PROFILE_CONTRIBUTION],
    )
    communication_style = _communication_style(
        profile,
        actor=privacy,
        reviewer=privacy,
        consent_grant=grants[ConsentPurpose.NON_IDENTIFYING_SYNTHETIC_SPEECH_PRESENTATION],
    )
    _interaction(
        north,
        recipient,
        actor=owner,
        retention_consent_grant=grants[ConsentPurpose.ROUTINE_RETENTION],
    )

    scenario_set = ScenarioSet.objects.filter(profile_version=profile, seed="20260726").first()
    if scenario_set is None:
        scenario_set = compile_scenario_set(
            profile,
            categories=DEMO_SCENARIO_CATEGORIES,
            seed="20260726",
            mode="DEMO",
            actor=reviewer,
            consent_grant=grants[ConsentPurpose.SCENARIO_USE],
            count=8,
        )
        publish_scenario_set(scenario_set, reviewer=reviewer)
    elif scenario_set.consent_grant_id is None:
        scenario_set.consent_grant = grants[ConsentPurpose.SCENARIO_USE]
        scenario_set.save(update_fields=("consent_grant",))
    elif scenario_set.consent_grant_id != grants[ConsentPurpose.SCENARIO_USE].id:
        raise RuntimeError(
            "Synthetic scenario set is bound to an unexpected scenario-use grant; reset demo data"
        )

    completed = SimulationSession.objects.filter(id=demo_uuid("session:completed")).first()
    if completed is None:
        completed = SimulationSession.objects.create(
            id=demo_uuid("session:completed"),
            organization=north,
            scenario_set=scenario_set,
            recipient=recipient,
            candidate=candidate,
            consent_grant=grants[ConsentPurpose.SIMULATION],
            candidate_participation_consent_grant=candidate_participation_grant,
            assessment_retention_consent_grant=candidate_retention_grant,
        )
        accept_candidate_notice(completed, candidate=candidate, understood=True)
        _complete_session(completed, candidate=candidate)
    _ensure_demo_session_candidate_grants(
        completed,
        participation=candidate_participation_grant,
        retention=candidate_retention_grant,
    )
    partial = SimulationSession.objects.filter(id=demo_uuid("session:partial")).first()
    if partial is None:
        partial = SimulationSession.objects.create(
            id=demo_uuid("session:partial"),
            organization=north,
            scenario_set=scenario_set,
            recipient=recipient,
            candidate=candidate,
            consent_grant=grants[ConsentPurpose.SIMULATION],
            candidate_participation_consent_grant=candidate_participation_grant,
            assessment_retention_consent_grant=candidate_retention_grant,
        )
        accept_candidate_notice(partial, candidate=candidate, understood=True)
        start_session(partial, candidate=candidate)
        partial.refresh_from_db()
        partial_instance = partial.scenario_set.instances.get(ordinal=partial.current_ordinal)
        if partial_instance.content_record is None:
            raise RuntimeError(
                "Synthetic scenario content was erased; reset demo data before reseeding"
            )
        instance = scenario_instance_payload(partial_instance)
        transition = next(
            item
            for item in instance["transition_table"]
            if item["from_state"] == partial.engine_state and not item["terminal"]
        )
        code = transition["action_codes"][0]
        apply_turn(
            partial,
            candidate=candidate,
            action_codes=[code],
            question_code=code if code.startswith("ASK_") else "",
            request_token=demo_uuid("turn:partial:1"),
            expected_revision=partial.revision,
        )
    _ensure_demo_session_candidate_grants(
        partial,
        participation=candidate_participation_grant,
        retention=candidate_retention_grant,
    )
    partial.refresh_from_db()
    if not partial.accommodation_requested:
        partial = request_accommodation(
            partial,
            candidate=candidate,
            requested_adjustment=(
                "Synthetic text-only route requested; this is not assessment evidence."
            ),
        )
    latest_partial_turn = (
        partial.turns.select_related("dialogue_record", "scenario_instance")
        .order_by("-sequence")
        .first()
    )
    if (
        latest_partial_turn is not None
        and latest_partial_turn.scenario_instance.ordinal == partial.current_ordinal
    ):
        dialogue = simulation_turn_dialogue(latest_partial_turn)
        if dialogue is None:
            raise RuntimeError("Synthetic partial-session dialogue is unavailable")
        utterance_payload = create_current_utterance_plan(
            partial,
            canonical_source_dialogue=dialogue["synthetic_response"],
            actor=candidate,
        )
    else:
        raise RuntimeError(
            "Synthetic partial session lacks the expected current dialogue; reset demo data"
        )
    utterance_plan = SyntheticUtterancePlan.objects.get(
        session=partial,
        derivation_id=utterance_payload["derivation_id"],
    )
    ordinary_instance = scenario_set.instances.filter(
        template_id="ordinary_routine_support"
    ).first()
    if ordinary_instance is None or ordinary_instance.content_record is None:
        raise RuntimeError(
            "The fictional ordinary-routine speech demonstration scenario is unavailable"
        )
    ordinary_payload = scenario_instance_payload(ordinary_instance)
    speech_demo = SimulationSession.objects.filter(
        id=demo_uuid("session:synthetic-speech-ordinary")
    ).first()
    if speech_demo is None:
        speech_demo = SimulationSession.objects.create(
            id=demo_uuid("session:synthetic-speech-ordinary"),
            organization=north,
            scenario_set=scenario_set,
            recipient=recipient,
            candidate=candidate,
            consent_grant=grants[ConsentPurpose.SIMULATION],
            candidate_participation_consent_grant=candidate_participation_grant,
            assessment_retention_consent_grant=candidate_retention_grant,
        )
        accept_candidate_notice(speech_demo, candidate=candidate, understood=True)
        speech_demo = start_session(speech_demo, candidate=candidate)
        speech_demo.current_ordinal = ordinary_instance.ordinal
        speech_demo.engine_state = ordinary_payload["initial_state"]["state_code"]
        speech_demo.revision += 1
        speech_demo.save(
            update_fields=("current_ordinal", "engine_state", "revision", "updated_at")
        )
    elif (
        speech_demo.scenario_set_id != scenario_set.id
        or speech_demo.current_ordinal != ordinary_instance.ordinal
        or speech_demo.state not in {SessionState.IN_PROGRESS, SessionState.PAUSED}
    ):
        raise RuntimeError(
            "Fictional ordinary-routine speech demonstration linkage is invalid; reset demo data"
        )
    _ensure_demo_session_candidate_grants(
        speech_demo,
        participation=candidate_participation_grant,
        retention=candidate_retention_grant,
    )
    if speech_demo.state == SessionState.IN_PROGRESS:
        speech_demo = pause_session(speech_demo, candidate=candidate)
    speech_demo_payload = create_current_utterance_plan(
        speech_demo,
        canonical_source_dialogue=ordinary_payload["initial_state"]["synthetic_dialogue"],
        actor=candidate,
    )
    speech_demo_plan = SyntheticUtterancePlan.objects.get(
        session=speech_demo,
        derivation_id=speech_demo_payload["derivation_id"],
    )

    completed.refresh_from_db()
    assessment = _ensure_reviewed_demo_assessment(
        completed,
        reviewer=reviewer,
        second_reviewer=second_reviewer,
        retention_grant=candidate_retention_grant,
    )

    worker = _ensure_demo_worker(
        organization=north,
        candidate=candidate,
        code="c201",
        label="Demo Care Worker C-201",
        details={
            "confirmed_requirements": [
                "LANGUAGE_CONFIRMED",
                "AVAILABILITY_CONFIRMED",
            ],
            "explicit_conflicts": [],
            "missing_evidence": ["DEMO_TRAVEL_CONSTRAINT"],
            "stale_evidence": [],
            "reviewed_simulation_observations": ["RESPECTS_AUTONOMY"],
            "training_status": "PLAN_APPROVED",
        },
    )
    plan = assessment.training_plans.first()
    if plan is None:
        plan = suggest_training_plan(
            assessment,
            worker=worker,
            consent_grant=candidate_training_grant,
        )
        transition_training(plan, TrainingState.APPROVED, actor=reviewer)
    elif plan.consent_grant_id is None:
        plan.consent_grant = candidate_training_grant
        plan.save(update_fields=("consent_grant",))
    elif plan.consent_grant_id != candidate_training_grant.id:
        raise RuntimeError(
            "Synthetic training plan is bound to an unexpected training grant; reset demo data"
        )

    # C-202 demonstrates the complete baseline -> training -> practice/retest path.
    worker_retest = _ensure_demo_worker(
        organization=north,
        candidate=candidate_retest,
        code="c202",
        label="Demo Care Worker C-202",
        details={
            "confirmed_requirements": ["LANGUAGE_CONFIRMED"],
            "explicit_conflicts": [],
            "missing_evidence": [],
            "stale_evidence": [],
            "reviewed_simulation_observations": [
                "ADAPTS_COMMUNICATION",
                "RESPECTS_AUTONOMY",
            ],
            "training_status": "COMPLETED_WITH_LINKED_RETEST",
        },
    )
    baseline_retest_session = SimulationSession.objects.filter(
        id=demo_uuid("session:c202:baseline")
    ).first()
    if baseline_retest_session is None:
        baseline_retest_session = SimulationSession.objects.create(
            id=demo_uuid("session:c202:baseline"),
            organization=north,
            scenario_set=scenario_set,
            recipient=recipient,
            candidate=candidate_retest,
            consent_grant=grants[ConsentPurpose.SIMULATION],
            candidate_participation_consent_grant=candidate_retest_grants[
                ConsentPurpose.CANDIDATE_PARTICIPATION
            ],
            assessment_retention_consent_grant=candidate_retest_grants[
                ConsentPurpose.ASSESSMENT_RETENTION
            ],
        )
        accept_candidate_notice(
            baseline_retest_session,
            candidate=candidate_retest,
            understood=True,
        )
        _complete_session(baseline_retest_session, candidate=candidate_retest)
    _ensure_demo_session_candidate_grants(
        baseline_retest_session,
        participation=candidate_retest_grants[ConsentPurpose.CANDIDATE_PARTICIPATION],
        retention=candidate_retest_grants[ConsentPurpose.ASSESSMENT_RETENTION],
    )
    baseline_retest_session.refresh_from_db()
    baseline_retest_assessment = _ensure_reviewed_demo_assessment(
        baseline_retest_session,
        reviewer=reviewer,
        second_reviewer=second_reviewer,
        retention_grant=candidate_retest_grants[ConsentPurpose.ASSESSMENT_RETENTION],
    )
    retest_plan = baseline_retest_assessment.training_plans.filter(worker=worker_retest).first()
    if retest_plan is None:
        retest_plan = suggest_training_plan(
            baseline_retest_assessment,
            worker=worker_retest,
            consent_grant=candidate_retest_grants[ConsentPurpose.TRAINING],
        )
    if retest_plan.state == TrainingState.DRAFT:
        retest_plan = transition_training(
            retest_plan,
            TrainingState.APPROVED,
            actor=reviewer,
        )
    if retest_plan.state == TrainingState.APPROVED:
        retest_plan = transition_training(
            retest_plan,
            TrainingState.ASSIGNED,
            actor=reviewer,
        )
    if retest_plan.state in {TrainingState.ASSIGNED, TrainingState.IN_PROGRESS}:
        for module in training_plan_modules(retest_plan):
            progress = module["progress"]
            if progress is None:
                raise RuntimeError("Synthetic assigned training lacks module progress")
            for checkpoint in module["checkpoints"]:
                record_training_checkpoint(
                    progress,
                    actor=candidate_retest,
                    checkpoint_code=str(checkpoint["code"]),
                    request_token=demo_uuid(
                        f"training:c202:{progress.module_code}:{checkpoint['code']}"
                    ),
                )
            progress = submit_training_module_completion(
                progress,
                actor=candidate_retest,
            )
            approve_training_module_completion(progress, actor=reviewer)
        retest_plan.refresh_from_db()
    if retest_plan.state != TrainingState.COMPLETED:
        raise RuntimeError("Synthetic C-202 training is not reviewer-complete")

    practice_retest = create_practice_retest(
        retest_plan,
        actor=assignment_reviewer,
        request_token=demo_uuid("retest:c202:1"),
    )
    practice_session = practice_retest.retest_session
    if practice_session.notice_acceptance_id is None:
        accept_candidate_notice(
            practice_session,
            candidate=candidate_retest,
            understood=True,
        )
    practice_session.refresh_from_db()
    if practice_session.state != SessionState.COMPLETED:
        _complete_session(practice_session, candidate=candidate_retest)
    practice_assessment = _ensure_reviewed_demo_assessment(
        practice_session,
        reviewer=reviewer,
        second_reviewer=second_reviewer,
        retention_grant=candidate_retest_grants[ConsentPurpose.ASSESSMENT_RETENTION],
    )
    practice_comparison = create_assessment_comparison(
        practice_retest,
        actor=reviewer,
    )
    retest_readiness = ReadinessRecord.objects.filter(id=demo_uuid("readiness:c202:a104")).first()
    if retest_readiness is None:
        retest_readiness = create_current_readiness_from_basis(
            record_id=demo_uuid("readiness:c202:a104"),
            organization=north,
            recipient=recipient,
            worker=worker_retest,
            basis_assessment=practice_assessment,
            basis_retest=practice_retest,
            training_plan=retest_plan,
            assessment_retention_consent=candidate_retest_grants[
                ConsentPurpose.ASSESSMENT_RETENTION
            ],
            review_date=timezone.localdate(),
            expires_at=timezone.now() + timedelta(days=90),
            reviewed_by=reviewer,
        )
    baseline_retest_package = baseline_retest_assessment.signed_packages.get(state="CURRENT")
    recipient_result_share = publish_recipient_result_share(
        baseline_retest_package,
        actor=reviewer,
    )

    # C-203 deliberately carries incomplete evidence so the neutral view shows missingness.
    worker_incomplete = _ensure_demo_worker(
        organization=north,
        candidate=candidate_incomplete,
        code="c203",
        label="Demo Care Worker C-203",
        details={
            "confirmed_requirements": ["AVAILABILITY_CONFIRMED"],
            "explicit_conflicts": [],
            "missing_evidence": ["SIMULATION_NOT_COMPLETED", "LANGUAGE_CONFIRMATION"],
            "stale_evidence": ["PRIOR_ORIENTATION_OUTDATED"],
            "reviewed_simulation_observations": [],
            "training_status": "NOT_YET_AVAILABLE",
        },
    )
    incomplete_session = SimulationSession.objects.filter(
        id=demo_uuid("session:c203:incomplete")
    ).first()
    if incomplete_session is None:
        incomplete_session = SimulationSession.objects.create(
            id=demo_uuid("session:c203:incomplete"),
            organization=north,
            scenario_set=scenario_set,
            recipient=recipient,
            candidate=candidate_incomplete,
            consent_grant=grants[ConsentPurpose.SIMULATION],
            candidate_participation_consent_grant=candidate_incomplete_grants[
                ConsentPurpose.CANDIDATE_PARTICIPATION
            ],
            assessment_retention_consent_grant=candidate_incomplete_grants[
                ConsentPurpose.ASSESSMENT_RETENTION
            ],
        )
        accept_candidate_notice(
            incomplete_session,
            candidate=candidate_incomplete,
            understood=True,
        )
        start_session(incomplete_session, candidate=candidate_incomplete)
    _ensure_demo_session_candidate_grants(
        incomplete_session,
        participation=candidate_incomplete_grants[ConsentPurpose.CANDIDATE_PARTICIPATION],
        retention=candidate_incomplete_grants[ConsentPurpose.ASSESSMENT_RETENTION],
    )
    readiness = ReadinessRecord.objects.filter(id=demo_uuid("readiness:c201:a104")).first()
    if readiness is None:
        readiness = create_readiness_record(
            record_id=demo_uuid("readiness:c201:a104"),
            organization=north,
            recipient=recipient,
            worker=worker,
            profile_version=profile,
            scenario_versions=[
                {
                    "instance_id": str(item.id),
                    "version": item.template_version,
                }
                for item in scenario_set.instances.order_by("ordinal")
            ],
            rubric_version=assessment.rubric_version,
            training_plan=plan,
            state=ReadinessState.CURRENT,
            review_date=date(2026, 7, 26),
            expires_at=timezone.now() + timedelta(days=90),
            reviewed_by=reviewer,
        )
    expected_worker_ids = {worker.id, worker_retest.id, worker_incomplete.id}
    assignment = next(
        (
            item
            for item in north.assignment_reviews.filter(recipient=recipient).order_by(
                "created_at", "id"
            )
            if set(item.candidate_workers.values_list("id", flat=True)) == expected_worker_ids
        ),
        None,
    )
    if assignment is None:
        assignment = create_assignment_review(
            recipient=recipient,
            workers=[worker, worker_retest, worker_incomplete],
            requirements=[
                {
                    "code": "LANGUAGE_CONFIRMED",
                    "description": "Customer-confirmed task-relevant language ability",
                    "required": True,
                    "source": "SYNTHETIC_CUSTOMER_REQUIREMENT",
                },
                {
                    "code": "AVAILABILITY_CONFIRMED",
                    "description": "Synthetic availability requirement",
                    "required": True,
                    "source": "SYNTHETIC_SCHEDULING_RECORD",
                },
            ],
            actor=assignment_reviewer,
            consent_grant=grants[ConsentPurpose.ASSIGNMENT_SUPPORT],
        )
        record_assignment_decision(
            assignment,
            actor=assignment_reviewer,
            decision_code="CONTINUE_HUMAN_DISCUSSION",
            reason="Synthetic human reviewer recorded a discussion outcome.",
            overrides="No automated ranking or override.",
            unresolved_risk="Travel constraint evidence remains missing.",
            additional_training_required=True,
        )
    elif assignment.consent_grant_id is None:
        assignment.consent_grant = grants[ConsentPurpose.ASSIGNMENT_SUPPORT]
        assignment.save(update_fields=("consent_grant",))
    elif assignment.consent_grant_id != grants[ConsentPurpose.ASSIGNMENT_SUPPORT].id:
        raise RuntimeError(
            "Synthetic assignment review is bound to an unexpected consent grant; reset demo data"
        )
    assignment_uuid = assignment.id
    for category, window, observed_on, detail_text in (
        (
            OutcomeCategory.FIRST_SHIFT_READINESS,
            ObservationWindow.DAY_30,
            date(2026, 6, 26),
            "Synthetic 30-day follow-up observation.",
        ),
        (
            OutcomeCategory.PLACEMENT_CONTINUATION,
            ObservationWindow.DAY_90,
            date(2026, 4, 27),
            "Synthetic 90-day follow-up observation.",
        ),
    ):
        if not north.outcomes.filter(
            assignment_uuid=assignment_uuid,
            subject_kind=ConsentSubjectKind.CARE_WORKER_CANDIDATE,
            subject_uuid=candidate_retest.id,
            category=category,
            observation_window=window,
        ).exists():
            add_outcome(
                organization=north,
                assignment_uuid=assignment_uuid,
                category=category,
                observation_window=window,
                observed_on=observed_on,
                purpose_code=ConsentPurpose.OUTCOME_FOLLOW_UP,
                authority_basis_code="DEMO_CUSTOMER_AUTHORIZATION",
                source_code="SYNTHETIC_SUPERVISOR_REPORT",
                source_label=SourceLabel.CARE_WORKER_REPORTED,
                verification_status="VERIFIED",
                details=detail_text,
                reviewer=reviewer,
                subject_kind=ConsentSubjectKind.CARE_WORKER_CANDIDATE,
                subject_uuid=candidate_retest.id,
                consent_grant=candidate_retest_grants[ConsentPurpose.OUTCOME_FOLLOW_UP],
            )
        else:
            existing_outcome = north.outcomes.get(
                assignment_uuid=assignment_uuid,
                subject_kind=ConsentSubjectKind.CARE_WORKER_CANDIDATE,
                subject_uuid=candidate_retest.id,
                category=category,
                observation_window=window,
            )
            if existing_outcome.consent_grant_id is None:
                existing_outcome.consent_grant = candidate_retest_grants[
                    ConsentPurpose.OUTCOME_FOLLOW_UP
                ]
                existing_outcome.save(update_fields=("consent_grant",))
            elif (
                existing_outcome.consent_grant_id
                != candidate_retest_grants[ConsentPurpose.OUTCOME_FOLLOW_UP].id
            ):
                raise RuntimeError(
                    "Synthetic outcome is bound to an unexpected consent grant; reset demo data"
                )
    if not assessment.appeals.exists():
        submit_appeal(
            assessment,
            candidate=candidate,
            request_text="Synthetic candidate requests human review of contextual evidence.",
        )
    export = create_export_request(
        north,
        subject_kind=ConsentSubjectKind.CARE_RECIPIENT,
        subject_uuid=recipient.id,
        actor=privacy,
        encrypted=True,
    )
    generate_privacy_export(export, actor=privacy)

    if not north.fairness_studies.exists():
        study_id = demo_uuid("fairness:registry:1")
        registry = put_encrypted_json(
            organization=north,
            object_uuid=study_id,
            record_type="fairness_registry",
            schema_version="1.0",
            value={
                "schema_version": "1.0",
                "population_definition": "Synthetic aggregate demonstration population",
                "job_analysis": "NOT_COMPLETED",
                "construct_definition": "Observable scenario actions under expert review",
                "accommodations_tested": ["TEXT_ONLY"],
                "issues": ["No real validation evidence"],
                "mitigations": ["Training and shadow mode only"],
                "unresolved_blockers": ["Independent fairness review"],
            },
        )
        study = FairnessStudy.objects.create(
            id=study_id,
            organization=north,
            validation_study_identifier="DEMO-STUDY-001",
            assessment_version="1.0",
            registry_record=registry,
            reviewer=auditor,
        )
        import_fairness_aggregates(
            study,
            actor=assignment_reviewer,
            document={
                "schema_version": "1.0",
                "study_id": str(study.id),
                "organization_id": str(north.id),
                "assessment_version": "1.0",
                "population_definition": "Synthetic pre-aggregated demonstration only",
                "minimum_cell_size": 10,
                "groups": ["REFERENCE_GROUP", "COMPARISON_GROUP_1"],
                "metrics": ["SIMULATION_COMPLETED"],
                "cells": [
                    {
                        "group_code": "REFERENCE_GROUP",
                        "metric_code": "SIMULATION_COMPLETED",
                        "total_count": 10,
                        "selected_count": 8,
                    },
                    {
                        "group_code": "COMPARISON_GROUP_1",
                        "metric_code": "SIMULATION_COMPLETED",
                        "total_count": 10,
                        "selected_count": 8,
                    },
                ],
                "person_level_identifiers_included": False,
                "ordinary_candidate_linkage_permitted": False,
                "interpretation": (
                    "DESCRIPTIVE_ONLY_NOT_PROOF_OF_LEGAL_COMPLIANCE_OR_ABSENCE_OF_DISCRIMINATION"
                ),
            },
        )
    signed_package = assessment.signed_packages.first()
    if signed_package is None:
        raise RuntimeError("Synthetic assessment package was not created")
    return {
        "organizations": 2,
        "recipient_uuid": str(recipient.id),
        "profile_uuid": str(profile.id),
        "communication_style_version_uuid": str(communication_style.id),
        "scenario_set_uuid": str(scenario_set.id),
        "completed_session_uuid": str(completed.id),
        "partial_session_uuid": str(partial.id),
        "synthetic_utterance_plan_uuid": str(utterance_plan.id),
        "speech_demo_session_uuid": str(speech_demo.id),
        "speech_demo_utterance_plan_uuid": str(speech_demo_plan.id),
        "assessment_uuid": str(assessment.id),
        "signed_package_uuid": str(signed_package.id),
        "training_plan_uuid": str(plan.id),
        "readiness_uuid": str(readiness.id),
        "retest_worker_uuid": str(worker_retest.id),
        "retest_baseline_session_uuid": str(baseline_retest_session.id),
        "retest_training_plan_uuid": str(retest_plan.id),
        "practice_retest_uuid": str(practice_retest.id),
        "retest_session_uuid": str(practice_session.id),
        "retest_assessment_uuid": str(practice_assessment.id),
        "recipient_result_share_uuid": str(recipient_result_share.id),
        "recipient_result_share_url": reverse(
            "simulations:recipient_result_detail",
            kwargs={"share_id": recipient_result_share.id},
        ),
        "retest_comparison_uuid": str(practice_comparison.id),
        "retest_readiness_uuid": str(retest_readiness.id),
        "incomplete_worker_uuid": str(worker_incomplete.id),
        "incomplete_session_uuid": str(incomplete_session.id),
        "assignment_uuid": str(assignment.id),
    }


def delete_demo_data() -> dict[str, int]:
    """Remove synthetic application data while retaining minimal audit tombstones."""
    from apps.core.interview_login import (
        CANDIDATE_ID,
        PUBLIC_USERNAME,
        STAFF_ID,
        STAFF_USERNAME,
        interview_runtime,
    )
    from apps.governance.crypto import delete_vault_record
    from apps.governance.exporting import delete_export_file
    from apps.governance.models import DeletionRequest, PrivacyExport, VaultRecord
    from apps.organizations.models import OrganizationDataKey, OrganizationSigningKey
    from apps.simulations.models import (
        AssessmentAppeal,
        AssessmentFinding,
        AssessmentPlanSnapshot,
        AssessmentReconciliation,
        CandidateNoticeAcceptance,
        RecipientResultShare,
        ScenarioInstance,
        SignedAssessmentPackage,
        SimulationSessionControlRequest,
        SimulationTurn,
        SyntheticUtterancePlan,
        SystemDraftObservation,
    )
    from apps.workforce.models import (
        AssessmentComparison,
        AssignmentReview,
        OutcomeObservation,
        PracticeRetest,
        TrainingCheckpointProgress,
        TrainingModuleProgress,
    )

    organizations = list(
        Organization.objects.filter(
            id__in=(demo_uuid("organization:north"), demo_uuid("organization:south"))
        )
    )
    deleted_rows = 0
    for organization in organizations:
        for export in list(PrivacyExport.objects.filter(organization=organization)):
            try:
                delete_export_file(export)
            except OSError:
                export.status = "DELETE_FAILED"
                export.save(update_fields=("status",))
        models_in_order = (
            ReadinessRecord,
            AssessmentComparison,
            PracticeRetest,
            TrainingCheckpointProgress,
            TrainingModuleProgress,
            TrainingPlan,
            OutcomeObservation,
            AssignmentReview,
            FairnessStudy,
            AssessmentReconciliation,
            SystemDraftObservation,
            AssessmentAppeal,
            AssessmentFinding,
            RecipientResultShare,
            SignedAssessmentPackage,
            Assessment,
            SyntheticUtterancePlan,
            SimulationTurn,
            SimulationSessionControlRequest,
            SimulationSession,
            CandidateNoticeAcceptance,
            ScenarioInstance,
            AssessmentPlanSnapshot,
            ScenarioSet,
            RoutineInteraction,
            CommunicationStyleProfileVersion,
            CommunicationStyleProfile,
            ProfileVersion,
            PrivacyExport,
            ConsentGrant,
            DeletionRequest,
            CareWorker,
            CareRecipient,
        )
        # Profile items reference profile versions and must be removed first.
        from apps.care_profiles.models import ProfileItem

        deleted_rows += ProfileItem.objects.filter(organization=organization).delete()[0]
        for model in models_in_order:
            deleted_rows += model.objects.filter(organization=organization).delete()[0]
        for record in list(VaultRecord.objects.filter(organization=organization)):
            delete_vault_record(record)
            deleted_rows += 1
        OrganizationSigningKey.objects.filter(organization=organization).delete()
        OrganizationDataKey.objects.filter(organization=organization).delete()
        organization.is_active = False
        organization.recording_enabled = False
        organization.synthetic_speech_enabled = False
        organization.display_name = f"Deleted demo organization {str(organization.id)[:8]}"
        organization.save(
            update_fields=(
                "is_active",
                "recording_enabled",
                "synthetic_speech_enabled",
                "display_name",
            )
        )
    demo_users = User.objects.filter(username__startswith="demo-")
    if interview_runtime():
        demo_users |= User.objects.filter(pk=CANDIDATE_ID, username=PUBLIC_USERNAME)
        demo_users |= User.objects.filter(pk=STAFF_ID, username=STAFF_USERNAME)
    Membership.objects.filter(user__in=demo_users).delete()
    deleted_rows += demo_users.delete()[0]
    return {"organizations_tombstoned": len(organizations), "rows_removed": deleted_rows}
