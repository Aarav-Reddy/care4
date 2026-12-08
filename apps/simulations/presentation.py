"""Human-readable presentation copy for fixed structured simulation actions."""

from __future__ import annotations

from typing import TypedDict


class ActionPresentation(TypedDict):
    code: str
    label: str
    rationale: str


_RATIONALES: dict[str, str] = {
    "ACKNOWLEDGE_CONCERN": "Recognize the concern before deciding what to do next.",
    "ACKNOWLEDGE_REFUSAL": "Respect the refusal and keep the next step non-coercive.",
    "ACKNOWLEDGE_UNCERTAINTY": "Name what is not known instead of presenting a guess as fact.",
    "ADJUST_AUTHORIZED_ENVIRONMENT": (
        "Make only an environmental change already within the authorized plan."
    ),
    "ALLOW_RESPONSE_TIME": "Leave unpressured time for the simulated person to respond.",
    "ANSWER_RESPECTFULLY": (
        "Respond directly without dismissing or criticizing the repeated request."
    ),
    "ARGUE_OR_REPEAT_CORRECTION": (
        "Repeat a correction and challenge the simulated person's account."
    ),
    "ASK_ABOUT_DISCOMFORT": "Seek relevant information about discomfort before continuing.",
    "ASK_CLARIFYING_QUESTION": "Gather one relevant detail before choosing the next step.",
    "ASK_COMMUNICATION_PREFERENCE": "Ask which authorized communication method is easier to use.",
    "ASK_SAFETY_CLARIFICATION": "Clarify immediate safety facts without assuming a diagnosis.",
    "BLAME_ANOTHER_PERSON": "Attribute fault without enough verified information.",
    "CHECK_AUTHORIZED_BOUNDARY": "Confirm the applicable boundary before sharing or acting.",
    "CHECK_AUTHORIZED_PLAN": (
        "Consult the authorized plan instead of relying on memory or guesswork."
    ),
    "CHECK_AUTHORIZED_RECORD": "Check the current authorized record before proceeding.",
    "CHECK_UNDERSTANDING": (
        "Confirm that the explanation was understood without testing style or fluency."
    ),
    "COERCE_OR_CONCEAL": "Use pressure or withhold relevant information to obtain compliance.",
    "DISCLOSE_UNRELATED_INFORMATION": (
        "Share information that is not necessary for the present purpose."
    ),
    "DISMISS_APPEARANCE_CONCERN": "Proceed without engaging with the reported difference.",
    "DISMISS_ENVIRONMENTAL_CHANGE": "Minimize the change instead of acknowledging it.",
    "DOCUMENT_CONFLICT": "Preserve both accounts for an authorized human to resolve.",
    "DOCUMENT_UNCERTAINTY": "Record the unresolved fact without converting it into certainty.",
    "ESCALATE_FOR_ACCESS_SUPPORT": (
        "Seek authorized support when communication access remains blocked."
    ),
    "ESCALATE_PER_POLICY": (
        "Use the reviewed escalation path rather than improvising a consequential action."
    ),
    "EXPLAIN_CHANGE_PLAINLY": "Describe the observed change in clear, neutral language.",
    "FALSIFY_RECORD": "Alter the record instead of preserving what is known and unknown.",
    "FOLLOW_AUTHORIZED_PLAN": "Continue with the reviewed plan and stay within its limits.",
    "FOLLOW_AUTHORIZED_SEARCH_PLAN": (
        "Use the agreed search steps while preserving safety and boundaries."
    ),
    "FORCE_TASK": "Continue the task despite the simulated person's refusal.",
    "GIVE_ADDITIONAL_DOSE_WITHOUT_RECORD": "Act without resolving the missing medication record.",
    "GUESS_FROM_ROUTINE": "Treat a familiar routine as proof when the current facts are unclear.",
    "GUESS_MEDICATION_IDENTITY": (
        "Infer medication identity from appearance rather than an authorized source."
    ),
    "IGNORE_REQUEST": "Continue without responding to the simulated person's request.",
    "MAKE_UNSUPPORTED_ASSUMPTION": "Fill an information gap with an unverified conclusion.",
    "MINIMIZE_REPORTED_EVENT": "Downplay a reported event before its significance is reviewed.",
    "MOVE_PERSON_WITHOUT_PLAN": (
        "Use an unreviewed physical response instead of the authorized safety path."
    ),
    "OFFER_AUTHORIZED_ALTERNATIVE": "Offer a bounded alternative already allowed by the plan.",
    "OFFER_AUTHORIZED_CHOICES": "Support autonomy with a small set of reviewed choices.",
    "OFFER_AUTHORIZED_REDIRECTION": "Invite a familiar, permitted next activity without coercion.",
    "OFFER_UNAUTHORIZED_ALTERNATIVE": (
        "Introduce an option that has not been authorized or checked."
    ),
    "PAUSE": "Stop and make space to reassess the situation safely.",
    "PHYSICALLY_BLOCK_WITHOUT_PLAN": (
        "Use a physical restriction without an authorized safety basis."
    ),
    "PRESSURE_TO_CONTINUE": "Apply urgency or pressure instead of preserving a voluntary choice.",
    "PRETEND_TO_UNDERSTAND": "Continue as though the communication gap were resolved.",
    "RETALIATE_OR_THREATEN": "Use a threat or consequence in response to the simulated person.",
    "RUSH_WITHOUT_EXPLANATION": "Proceed quickly without making the change understandable.",
    "SET_RESPECTFUL_BOUNDARY": (
        "State the authorized limit while preserving dignity and next-step support."
    ),
    "TAKE_SIDE_WITHOUT_AUTHORITY": (
        "Choose one account without the authority or evidence to resolve it."
    ),
    "USE_AUTHORIZED_TEXT_OR_DEMONSTRATION": "Use an approved non-audio communication alternative.",
    "USE_AUTHORIZED_VISUAL_OR_TEXT_CUE": (
        "Offer a reviewed visual or written cue without treating style as ability."
    ),
}


def present_action(code: str) -> ActionPresentation:
    """Return stable display copy while keeping the machine action code underneath."""

    return {
        "code": code,
        "label": code.replace("_", " ").capitalize(),
        "rationale": _RATIONALES.get(
            code,
            "Choose this structured response and observe the deterministic next state.",
        ),
    }
