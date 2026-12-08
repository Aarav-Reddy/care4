"""Scope spoken practice to the seeded interview and its ordinary routine."""

from django.conf import settings

from apps.care_profiles.models import ProfileState
from apps.governance.consent_policy import ConsentUnavailableError, require_effective_consent
from apps.governance.models import ConsentPurpose
from apps.simulations.models import ScenarioSetState, SessionState, SimulationSession


def is_interview_voice_session(session: SimulationSession) -> bool:
    from apps.core.demo import demo_uuid

    return (
        settings.CARE4_OPERATIONAL_MODE == "DEMO"
        and not getattr(settings, "CARE4_CUSTOMER_DEMO", False)
        and session.pk == demo_uuid("session:synthetic-speech-ordinary")
        and session.organization_id == demo_uuid("organization:north")
        and session.candidate_id == demo_uuid("user:care-worker-c201")
        and session.recipient_id == demo_uuid("recipient:a104")
    )


def has_current_practice_consent(session: SimulationSession) -> bool:
    from apps.simulations.services import (
        NOTICE_DIGEST,
        NOTICE_VERSION,
        ScenarioError,
        require_effective_scenario_set_consent,
    )

    if session.state != SessionState.IN_PROGRESS:
        return False
    notice = session.notice_acceptance
    scenario_set = session.scenario_set
    if (
        not notice
        or notice.candidate_id != session.candidate_id
        or notice.organization_id != session.organization_id
        or notice.notice_version != NOTICE_VERSION
        or notice.disclosure_digest != NOTICE_DIGEST
        or scenario_set.state != ScenarioSetState.PUBLISHED
        or scenario_set.organization_id != session.organization_id
        or scenario_set.profile_version.state != ProfileState.PUBLISHED
        or scenario_set.profile_version.recipient_id != session.recipient_id
    ):
        return False
    try:
        require_effective_scenario_set_consent(scenario_set)
        for subject, purpose, grant in (
            (session.recipient_id, ConsentPurpose.SIMULATION, session.consent_grant_id),
            (
                session.candidate_id,
                ConsentPurpose.CANDIDATE_PARTICIPATION,
                session.candidate_participation_consent_grant_id,
            ),
            (
                session.candidate_id,
                ConsentPurpose.ASSESSMENT_RETENTION,
                session.assessment_retention_consent_grant_id,
            ),
        ):
            if grant is None:
                return False
            require_effective_consent(
                session.organization, subject_uuid=subject, purpose=purpose, grant_id=grant
            )
    except (ConsentUnavailableError, ScenarioError):
        return False
    return True


def can_dictate_turn(session: SimulationSession) -> bool:
    from apps.simulations.services import scenario_instance_payload

    if (
        not is_interview_voice_session(session)
        or not session.recipient.is_demo
        or not has_current_practice_consent(session)
    ):
        return False
    instance = session.scenario_set.instances.filter(
        ordinal=session.current_ordinal,
        template_id="ordinary_routine_support",
        template_version="1.0",
        content_record__isnull=False,
    ).first()
    return bool(
        instance
        and any(
            item["from_state"] == session.engine_state and item["action_codes"]
            for item in scenario_instance_payload(instance)["transition_table"]
        )
    )


# Authored lines for the fictional practice character. Key each line to the
# exact versioned source so changed facts automatically use the original text.
_ORDINARY_REPLIES = {
    "The simulated person remains engaged and repeats the preference calmly.": (
        "Thank you for listening. I'd like to finish what I'm doing first."
    ),
    "The simulated person explains that one final step remains.": (
        "There's just one more step. Could you give me a moment to finish?"
    ),
    "The simulated person completes the step and considers the transition.": (
        "There, I've finished. Let me think about what comes next."
    ),
    "The simulated person repeats the refusal more firmly.": (
        "No, please wait. I want to finish this first."
    ),
    "The interaction pauses without claiming completion.": ("Let's pause here for a moment."),
}


def interview_reply(session: SimulationSession, template: str, version: str, dialogue: str) -> str:
    if (
        template == "ordinary_routine_support"
        and version == "1.0"
        and is_interview_voice_session(session)
    ):
        return _ORDINARY_REPLIES.get(dialogue, dialogue)
    return dialogue
