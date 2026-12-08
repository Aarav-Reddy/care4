#!/usr/bin/env python3
"""Exercise the synthetic Care4 walkthrough without opening a network socket."""

from __future__ import annotations

import json
import os
import sys
import uuid
from pathlib import Path
from typing import Any

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "care4.settings.development")


class SmokeFailure(RuntimeError):
    """Raised when a required synthetic workflow invariant is absent."""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise SmokeFailure(message)


def _get(client: Any, path: str, *, expected: int = 200) -> Any:
    response = client.get(path)
    _require(
        response.status_code == expected,
        f"GET {path} returned {response.status_code}, expected {expected}",
    )
    return response


def run_smoke() -> dict[str, Any]:
    """Seed, traverse, and verify the local-only demonstration."""
    import django

    django.setup()

    from django.db import transaction
    from django.test import Client
    from django.urls import reverse

    from apps.care_profiles.models import (
        CareRecipient,
        CommunicationStyleProfileVersion,
        CommunicationStyleState,
    )
    from apps.care_profiles.services import communication_style_payload
    from apps.core.demo import demo_uuid, seed_demo
    from apps.governance.audit import verify_chain
    from apps.governance.models import ConsentGrant, ConsentPurpose, ConsentState, PrivacyExport
    from apps.organizations.models import Organization, User
    from apps.simulations.models import (
        Assessment,
        RecipientResultShare,
        ScenarioSet,
        SimulationSession,
        SyntheticUtterancePlan,
        SyntheticUtterancePlanState,
    )
    from apps.simulations.services import (
        synthetic_utterance_plan_payload,
        verify_signed_package,
    )
    from apps.workforce.models import (
        AssessmentComparison,
        AssignmentReview,
        OutcomeObservation,
        PracticeRetest,
        ReadinessRecord,
        TrainingPlan,
    )

    identifiers = seed_demo()
    north = Organization.objects.get(id=demo_uuid("organization:north"))
    south = Organization.objects.get(id=demo_uuid("organization:south"))
    owner = User.objects.get(id=demo_uuid("user:owner-north"))
    candidate = User.objects.get(id=demo_uuid("user:care-worker-c201"))
    family = User.objects.get(id=demo_uuid("user:family-contributor-north"))
    recipient_user = User.objects.get(id=demo_uuid("user:recipient-a104"))
    recipient = CareRecipient.objects.get(id=identifiers["recipient_uuid"])
    south_recipient = CareRecipient.objects.get(id=demo_uuid("recipient:s301"))
    scenario_set = ScenarioSet.objects.get(id=identifiers["scenario_set_uuid"])
    completed = SimulationSession.objects.get(id=identifiers["completed_session_uuid"])
    partial = SimulationSession.objects.get(id=identifiers["partial_session_uuid"])
    assessment = Assessment.objects.get(id=identifiers["assessment_uuid"])
    retest_assessment = Assessment.objects.get(id=identifiers["retest_assessment_uuid"])
    package = assessment.signed_packages.get(id=identifiers["signed_package_uuid"])
    result_share = RecipientResultShare.objects.get(id=identifiers["recipient_result_share_uuid"])
    training = TrainingPlan.objects.get(id=identifiers["retest_training_plan_uuid"])
    retest = PracticeRetest.objects.get(id=identifiers["practice_retest_uuid"])
    comparison = AssessmentComparison.objects.get(id=identifiers["retest_comparison_uuid"])
    assignment = AssignmentReview.objects.get(id=identifiers["assignment_uuid"])
    communication_style = CommunicationStyleProfileVersion.objects.get(
        id=identifiers["communication_style_version_uuid"]
    )
    utterance_plan = SyntheticUtterancePlan.objects.get(
        id=identifiers["synthetic_utterance_plan_uuid"]
    )
    speech_demo = SimulationSession.objects.get(id=identifiers["speech_demo_session_uuid"])
    speech_demo_plan = SyntheticUtterancePlan.objects.get(
        id=identifiers["speech_demo_utterance_plan_uuid"]
    )

    _require(scenario_set.instances.count() == 8, "Demo scenario set must contain eight instances")
    _require(north.synthetic_speech_enabled, "North demo synthetic speech gate is not enabled")
    _require(
        not south.synthetic_speech_enabled,
        "South demo synthetic speech gate must remain disabled",
    )
    speech_consent = ConsentGrant.objects.get(
        organization=north,
        subject_uuid=recipient.id,
        purpose=ConsentPurpose.NON_IDENTIFYING_SYNTHETIC_SPEECH_PRESENTATION,
    )
    _require(
        speech_consent.status == ConsentState.ACTIVE,
        "Demo synthetic-speech consent is not active",
    )
    _require(
        communication_style.state == CommunicationStyleState.PUBLISHED,
        "Demo communication style is not published",
    )
    style_payload = communication_style_payload(communication_style)
    _require(
        style_payload["speech_pace_category"] == "SLOW"
        and str(style_payload["playback_rate"]) == "0.85"
        and style_payload["repetition_maximum"] == 1
        and style_payload["repetition_frequency"] == "FREQUENT"
        and style_payload["conversational_turn_length"] == "BRIEF"
        and style_payload["unfinished_sentence_presentation_mode"] == "TRAILING_OFF",
        "Demo communication style does not exercise bounded presentation characteristics",
    )
    _require(
        utterance_plan.state == SyntheticUtterancePlanState.CURRENT
        and utterance_plan.session_id == partial.id,
        "Demo synthetic utterance plan is not current for the resumable session",
    )
    utterance_payload = synthetic_utterance_plan_payload(
        utterance_plan,
        actor=candidate,
    )
    _require(
        utterance_payload["disclosure_required"]
        and utterance_payload["language"] == "en"
        and str(utterance_payload["rate"]) == "0.85"
        and 1200 <= utterance_payload["response_latency_ms"] <= 1600,
        "Demo utterance plan does not preserve bounded style and disclosure controls",
    )
    _require(
        utterance_payload["repetition"]["applied_repetitions"] == 0
        and utterance_payload["repetition"]["repeated_text"] is None
        and utterance_payload["rendered_display_dialogue"]
        == utterance_payload["canonical_source_dialogue"],
        "Canonical demo utterance plan must not append profile-authored repetition",
    )
    speech_demo_payload = synthetic_utterance_plan_payload(
        speech_demo_plan,
        actor=candidate,
    )
    _require(
        speech_demo_plan.session_id == speech_demo.id
        and speech_demo_payload["schema_version"] == "2.0"
        and speech_demo_payload["selected_variant_id"] is not None
        and speech_demo_payload["fallback_reason"] is None
        and "friend" in speech_demo_payload["rendered_display_dialogue"]
        and "All right." in speech_demo_payload["rendered_display_dialogue"]
        and "please" in speech_demo_payload["rendered_display_dialogue"].lower()
        and "…" in speech_demo_payload["rendered_display_dialogue"]
        and speech_demo_payload["repetition"]["applied_repetitions"] == 1
        and speech_demo_payload["repetition"]["repeated_text"] == "Could you give me a moment?",
        "Fictional ordinary-routine speech variant does not exercise the reviewed catalog",
    )
    _require(completed.state == "COMPLETED", "Completed demo session is not complete")
    _require(partial.state in {"IN_PROGRESS", "PAUSED"}, "Partial demo session is not resumable")
    _require(assessment.reviewer_id is not None, "Assessment lacks human review")
    _require(
        assessment.second_reviewer_id is not None,
        "Critical assessment lacks an independent second review",
    )
    _require(bool(verify_signed_package(package)), "Signed assessment package did not verify")
    _require(TrainingPlan.objects.filter(assessment=assessment).exists(), "Training plan missing")
    _require(ReadinessRecord.objects.filter(recipient=recipient).exists(), "Readiness missing")
    _require(
        AssignmentReview.objects.filter(recipient=recipient).exists(),
        "Assignment discussion missing",
    )
    _require(
        OutcomeObservation.objects.filter(organization=north).count() >= 2,
        "Outcome follow-up examples missing",
    )
    _require(
        PrivacyExport.objects.filter(organization=north, subject_uuid=recipient.id).exists(),
        "Privacy export example missing",
    )

    client = Client(HTTP_HOST="127.0.0.1", enforce_csrf_checks=True)
    client.force_login(owner)
    session = client.session
    session["active_organization_uuid"] = str(north.id)
    session.save()
    owner_paths = [
        reverse("dashboard"),
        reverse("presenter_hub"),
        reverse("vision_vs_demo"),
        reverse("safety_notice"),
        reverse("capabilities"),
        reverse("system_doctor"),
        reverse("help"),
        reverse("legal_notices"),
        reverse("care_profiles:recipients"),
        reverse("care_profiles:recipient_detail", args=(recipient.id,)),
        reverse("care_profiles:profile_review", args=(identifiers["profile_uuid"],)),
        reverse("care_profiles:routine_library"),
        reverse("governance:privacy_center"),
        reverse("governance:retention_status"),
        reverse("governance:audit_status"),
        reverse("simulations:ontology"),
        reverse("simulations:scenario_sets"),
        reverse("simulations:scenario_set_detail", args=(scenario_set.id,)),
        reverse("simulations:sessions"),
        reverse("simulations:assessments"),
        reverse("simulations:assessment_review", args=(retest_assessment.id,)),
        reverse("simulations:package", args=(package.id,)),
        reverse("workforce:index"),
        reverse("workforce:workers"),
        reverse("workforce:training"),
        reverse("workforce:training_detail", args=(training.id,)),
        reverse("workforce:retest_detail", args=(retest.id,)),
        reverse("workforce:comparison_detail", args=(comparison.id,)),
        reverse("workforce:readiness"),
        reverse("workforce:assignments"),
        reverse("workforce:assignment_detail", args=(assignment.id,)),
        reverse("workforce:outcomes"),
        reverse("workforce:metrics"),
    ]
    for path in owner_paths:
        _get(client, path)

    _get(
        client,
        reverse("care_profiles:recipient_detail", args=(south_recipient.id,)),
        expected=404,
    )

    for authorized_viewer in (family, recipient_user):
        client.force_login(authorized_viewer)
        session = client.session
        session["active_organization_uuid"] = str(north.id)
        session.save()
        shared_result = _get(
            client,
            reverse("simulations:recipient_result_detail", args=(result_share.id,)),
        )
        _require(
            "Human-reviewed result" in shared_result.content.decode("utf-8"),
            "Authorized recipient/family result did not render its bounded human-reviewed view",
        )

    client.force_login(candidate)
    session = client.session
    session["active_organization_uuid"] = str(north.id)
    session.save()
    session_path = reverse("simulations:session", args=(speech_demo.id,))
    _get(client, reverse("simulations:candidate_notice", args=(speech_demo.id,)))
    paused_page = _get(client, session_path)
    _require(
        "Resume from saved place" in paused_page.content.decode("utf-8"),
        "Flagship candidate fallback is not paused and ready to resume",
    )
    # Exercise the real resume path without changing the pre-seeded recovery state.
    # The enclosing transaction rolls back the control request and its audit event.
    with transaction.atomic():
        csrf_cookie = client.cookies.get("csrftoken")
        if csrf_cookie is None:
            raise SmokeFailure("Candidate page did not issue a CSRF cookie")
        csrf_token = csrf_cookie.value
        speech_demo.refresh_from_db()
        candidate_page = client.post(
            session_path,
            {
                "action": "resume",
                "resume-expected_revision": speech_demo.revision,
                "resume-request_token": uuid.uuid4(),
                "csrfmiddlewaretoken": csrf_token,
            },
            follow=True,
            HTTP_X_CSRFTOKEN=csrf_token,
        )
        _require(
            candidate_page.status_code == 200,
            "Flagship candidate fallback did not resume through the real service path",
        )
        speech_demo.refresh_from_db()
        _require(
            speech_demo.state == "IN_PROGRESS",
            "Flagship candidate fallback did not enter the resumable practice state",
        )
        candidate_markup = candidate_page.content.decode("utf-8")
        _require(
            '<script id="care4-local-synthetic-speech-plan" type="application/json">'
            in candidate_markup,
            "Candidate page does not expose the authorized encrypted-plan presentation",
        )
        _require(
            speech_demo_payload["rendered_display_dialogue"] in candidate_markup,
            "Candidate page does not keep the complete synthetic dialogue visible",
        )
        _require(
            "This is a synthetic simulation. It is not the care recipient’s real voice "
            "and does not exactly reproduce how the person will speak or behave."
            in candidate_markup,
            "Candidate page omits the visible pre-playback disclosure",
        )
        action_controls = {"play", "pause", "resume", "stop", "replay"}
        for control in (*sorted(action_controls), "text-only", "rate"):
            attribute = "action" if control in action_controls else "control"
            _require(
                f'data-synthetic-speech-{attribute}="{control}"' in candidate_markup,
                f"Candidate page omits the {control} synthetic-speech control",
            )
        _require(
            "Use text only (default)" in candidate_markup
            and "Text-only mode is active" in candidate_markup,
            "Candidate page does not default to complete text-only operation",
        )
        _require(
            "autoplay" not in candidate_markup.lower() and "<audio" not in candidate_markup.lower(),
            "Candidate page must not autoplay or embed generated audio",
        )
        before_turns = speech_demo.turns.count()
        turn_data = {
            "action": "turn",
            "action_codes": "ACKNOWLEDGE_CONCERN",
            "question_code": "",
            "rationale": "Synthetic interview rehearsal; not automatically scored.",
            "expected_revision": speech_demo.revision,
            "request_token": uuid.uuid4(),
            "csrfmiddlewaretoken": csrf_token,
        }
        turn_page = client.post(
            session_path,
            turn_data,
            follow=True,
            HTTP_X_CSRFTOKEN=csrf_token,
        )
        _require(turn_page.status_code == 200, "Flagship adaptive turn did not submit")
        speech_demo.refresh_from_db()
        _require(
            speech_demo.turns.count() == before_turns + 1 and speech_demo.engine_state == "ENGAGED",
            "Flagship Acknowledge concern branch did not reach its repaired adaptive state",
        )
        _require(
            "Acknowledge concern" in turn_page.content.decode("utf-8"),
            "Submitted structured evidence is absent from the visible interaction history",
        )
        replay_page = client.post(
            session_path,
            turn_data,
            follow=True,
            HTTP_X_CSRFTOKEN=csrf_token,
        )
        _require(replay_page.status_code == 200, "Duplicate flagship turn was not recoverable")
        speech_demo.refresh_from_db()
        _require(
            speech_demo.turns.count() == before_turns + 1,
            "Duplicate flagship turn created a second record",
        )
        transaction.set_rollback(True)
    speech_demo.refresh_from_db()
    _require(
        speech_demo.state == "PAUSED",
        "Demo smoke did not preserve the pre-seeded paused fallback state",
    )

    audit_results = [verify_chain(organization) for organization in (north, south)]
    _require(all(result["valid"] for result in audit_results), "Audit chain verification failed")
    return {
        "schema_version": "1.0",
        "status": "PASS",
        "organizations": 2,
        "scenario_instances": scenario_set.instances.count(),
        "completed_sessions": 1,
        "resumable_sessions": 1,
        "signed_packages_verified": 1,
        "published_communication_styles": 1,
        "synthetic_utterance_plans": 1,
        "csrf_backed_candidate_posts": 3,
        "adaptive_turns_exercised": 1,
        "presenter_journey_pages": len(owner_paths),
        "audit_chains_verified": len(audit_results),
        "network_sockets_opened": 0,
    }


def main() -> int:
    try:
        result = run_smoke()
    except Exception as exc:
        print(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "status": "FAIL",
                    "error_class": type(exc).__name__,
                },
                sort_keys=True,
            ),
            file=sys.stderr,
        )
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
