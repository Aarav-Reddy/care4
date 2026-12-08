from __future__ import annotations

import uuid
from typing import Any, cast

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.care_profiles.models import ProfileVersion
from apps.governance.consent_policy import effective_consent_queryset
from apps.governance.crypto import VaultIntegrityError
from apps.governance.models import ConsentGrant, ConsentPurpose
from apps.organizations.models import MembershipStatus, Role, User
from apps.organizations.policies import (
    is_allowed,
    require_action,
    tenant_object_or_404,
    user_is_allowed,
)
from care4.types import Care4Request

from .forms import (
    AccommodationForm,
    AppealForm,
    AppealResponseForm,
    CandidateNoticeForm,
    FinalizeAssessmentForm,
    FindingForm,
    PackageExportForm,
    ReconciliationForm,
    ScenarioGenerationForm,
    SecondReviewForm,
    SimulationAssignmentForm,
    SimulationControlForm,
    SimulationTurnForm,
    SystemDraftDispositionForm,
)
from .local_voice import local_dictation_available, open_voice_available
from .models import (
    Assessment,
    AssessmentAppeal,
    AssessmentPlanSnapshot,
    AssessmentReconciliation,
    AssessmentState,
    RecipientResultShare,
    ScenarioSet,
    ScenarioSetState,
    SessionState,
    SignedAssessmentPackage,
    SimulationSession,
    SystemDraftObservation,
)
from .presentation import present_action
from .services import (
    NOTICE_TEXT,
    NOTICE_VERSION,
    RecipientResultShareUnavailableError,
    SyntheticSpeechUnavailableError,
    abandon_session,
    accept_candidate_notice,
    add_finding,
    appeal_record_details,
    apply_turn,
    assessment_finding_evidence,
    assessment_plan_payload,
    assessment_reconciliation_payload,
    assign_simulation_sessions,
    compile_scenario_set,
    create_current_utterance_plan,
    create_initial_utterance_plan,
    create_signed_package,
    current_recipient_result_shares_for_actor,
    current_utterance_plan_payload,
    decline_candidate_notice,
    dispose_system_draft_observation,
    export_signed_package_for_actor,
    finalize_assessment,
    invalidate_unavailable_session,
    load_ontology,
    load_rubric,
    package_is_current_for_export,
    pause_session,
    publish_recipient_result_share,
    publish_scenario_set,
    read_recipient_result_share,
    request_accommodation,
    resolve_assessment_reconciliation,
    respond_to_appeal,
    resume_session,
    scenario_instance_payload,
    simulation_turn_dialogue,
    simulation_turn_response,
    start_session,
    submit_appeal,
    submit_second_review,
    synthetic_utterance_browser_payload,
    system_draft_disposition_payload,
    system_draft_observation_payload,
    verify_signed_package,
)


@require_GET
@require_action("scenario.view")
def ontology_library(request: Care4Request) -> HttpResponse:
    ontology = load_ontology()
    return render(
        request,
        "simulations/ontology.html",
        {
            "ontology": ontology,
            "can_generate": user_is_allowed(
                request.user, request.active_organization, "scenario.generate"
            ),
            "can_view_sets": user_is_allowed(
                request.user, request.active_organization, "scenario.view"
            ),
        },
    )


@require_http_methods(["GET", "POST"])
@require_action("scenario.generate")
def scenario_generate(request: Care4Request) -> HttpResponse:
    profiles = ProfileVersion.objects.filter(
        organization=request.active_organization,
        state="PUBLISHED",
    ).select_related("recipient")
    eligible_grant_ids: list[uuid.UUID] = []
    for profile in profiles:
        eligible_grant_ids.extend(
            effective_consent_queryset(
                request.active_organization,
                subject_uuid=profile.recipient_id,
                purpose=ConsentPurpose.SCENARIO_USE,
            ).values_list("id", flat=True)
        )
    eligible_grants = ConsentGrant.objects.filter(id__in=eligible_grant_ids).order_by(
        "subject_uuid", "-effective_at", "id"
    )
    form = ScenarioGenerationForm(
        request.POST or None,
        profiles=profiles,
        consent_grants=eligible_grants,
    )
    if request.method == "POST" and form.is_valid():
        profile = form.cleaned_data["profile_id"]
        try:
            scenario_set = compile_scenario_set(
                profile,
                categories=form.cleaned_data["categories"],
                seed=str(form.cleaned_data["seed"]),
                mode=settings.CARE4_OPERATIONAL_MODE,
                actor=request.user,
                consent_grant=form.cleaned_data["consent_grant"],
                count=form.cleaned_data["count"],
            )
        except (ValidationError, ValueError) as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, "Deterministic scenario set generated for human review.")
            return redirect("simulations:scenario_set_detail", scenario_set_id=scenario_set.id)
    return render(
        request,
        "simulations/scenario_generate.html",
        {
            "form": form,
            "profiles": profiles,
        },
    )


@require_GET
@require_action("scenario.view")
def scenario_sets(request: Care4Request) -> HttpResponse:
    return render(
        request,
        "simulations/scenario_sets.html",
        {
            "scenario_sets": ScenarioSet.objects.filter(
                organization=request.active_organization
            ).select_related("profile_version__recipient"),
            "can_generate": user_is_allowed(
                request.user,
                request.active_organization,
                "scenario.generate",
            ),
        },
    )


@require_http_methods(["GET", "POST"])
@require_action("scenario.view")
def scenario_set_detail(request: Care4Request, scenario_set_id: uuid.UUID) -> HttpResponse:
    scenario_set = tenant_object_or_404(
        ScenarioSet,
        organization=request.active_organization,
        object_id=scenario_set_id,
    )
    if request.method == "POST":
        if not user_is_allowed(
            request.user,
            request.active_organization,
            "scenario.review",
        ):
            raise PermissionDenied
        try:
            publish_scenario_set(scenario_set, reviewer=request.user)
        except ValueError as exc:
            messages.error(request, f"Scenario set was not published: {exc}")
        else:
            messages.success(request, "Scenario set published for assignment.")
        return redirect("simulations:scenario_set_detail", scenario_set_id=scenario_set.id)
    instances = []
    for item in scenario_set.instances.select_related("content_record").order_by("ordinal"):
        payload = (
            scenario_instance_payload(item)
            if item.content_record is not None
            else {
                "prompt": "Content erased under an approved privacy request.",
                "safety_boundary": "Unavailable",
                "explicit_assumptions": [],
                "recorded_excluded_facts": [],
                "transition_table": [],
            }
        )
        instances.append({"row": item, "payload": payload})
    plan = AssessmentPlanSnapshot.objects.filter(scenario_set=scenario_set).first()
    plan_payload = assessment_plan_payload(plan) if plan is not None else None
    return render(
        request,
        "simulations/scenario_set_detail.html",
        {
            "scenario_set": scenario_set,
            "instances": instances,
            "assessment_plan": plan,
            "assessment_plan_payload": plan_payload,
            "can_publish": user_is_allowed(
                request.user,
                request.active_organization,
                "scenario.review",
            ),
        },
    )


@require_GET
@require_action("simulation.view")
def session_list(request: Care4Request) -> HttpResponse:
    sessions = SimulationSession.objects.filter(organization=request.active_organization)
    staff_mode = request.user.is_superuser or any(
        membership.role != Role.CARE_WORKER and is_allowed(membership, "simulation.view")
        for membership in request.active_memberships
    )
    candidate_mode = (
        user_is_allowed(
            request.user,
            request.active_organization,
            "simulation.participate",
        )
        and not staff_mode
    )
    if candidate_mode:
        sessions = sessions.filter(candidate=request.user)
    session_rows = list(
        sessions.select_related("candidate", "recipient", "scenario_set").prefetch_related(
            "scenario_set__instances"
        )
    )
    for session in session_rows:
        current_instance = next(
            (
                instance
                for instance in session.scenario_set.instances.all()
                if instance.ordinal == session.current_ordinal
            ),
            None,
        )
        category_label = (
            current_instance.category.replace("_", " ").capitalize()
            if current_instance is not None
            else "Unavailable"
        )
        session.current_scenario_label = category_label  # type: ignore[attr-defined]
    return render(
        request,
        "simulations/session_list.html",
        {
            "sessions": session_rows,
            "candidate_mode": candidate_mode,
            "can_assign": user_is_allowed(
                request.user,
                request.active_organization,
                "simulation.assign",
            ),
        },
    )


@require_http_methods(["GET", "POST"])
@require_action("simulation.assign")
def assign_session(request: Care4Request) -> HttpResponse:
    scenario_sets = ScenarioSet.objects.filter(
        organization=request.active_organization,
        state=ScenarioSetState.PUBLISHED,
    ).select_related("profile_version__recipient")
    candidates = User.objects.filter(
        memberships__organization=request.active_organization,
        memberships__role=Role.CARE_WORKER,
        memberships__status=MembershipStatus.ACTIVE,
        is_active=True,
    ).distinct()
    simulation_grant_ids: list[uuid.UUID] = []
    for recipient_id in scenario_sets.values_list(
        "profile_version__recipient_id", flat=True
    ).distinct():
        simulation_grant_ids.extend(
            effective_consent_queryset(
                request.active_organization,
                subject_uuid=recipient_id,
                purpose=ConsentPurpose.SIMULATION,
            ).values_list("id", flat=True)
        )
    simulation_consents = ConsentGrant.objects.filter(id__in=simulation_grant_ids).order_by(
        "subject_uuid", "-effective_at", "id"
    )
    form = SimulationAssignmentForm(
        request.POST or None,
        scenario_sets=scenario_sets,
        candidates=candidates,
        simulation_consents=simulation_consents,
    )
    if request.method == "POST" and form.is_valid():
        try:
            sessions = assign_simulation_sessions(
                form.cleaned_data["scenario_set"],
                candidates=list(form.cleaned_data["candidates"]),
                simulation_consent=form.cleaned_data["simulation_consent"],
                actor=request.user,
                request_token=form.cleaned_data["request_token"],
            )
        except (ValidationError, ValueError) as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(
                request,
                (
                    f"{len(sessions)} simulation attempt(s) assigned. Each candidate must review "
                    "the current notice in their own account before participation."
                ),
            )
            return redirect("simulations:sessions")
    return render(
        request,
        "simulations/assign.html",
        {
            "form": form,
            "scenario_sets": scenario_sets,
            "candidates": candidates,
        },
    )


def _candidate_session(request: Care4Request, session_id: uuid.UUID) -> SimulationSession:
    session = tenant_object_or_404(
        SimulationSession,
        organization=request.active_organization,
        object_id=session_id,
    )
    if session.candidate_id != request.user.id:
        raise Http404
    return cast(SimulationSession, session)


@require_http_methods(["GET", "POST"])
@require_action("simulation.participate")
def candidate_notice(request: Care4Request, session_id: uuid.UUID) -> HttpResponse:
    session = _candidate_session(request, session_id)
    form = CandidateNoticeForm(request.POST or None)
    if request.method == "POST":
        if request.POST.get("action") == "decline":
            try:
                decline_candidate_notice(session, candidate=request.user)
            except ValueError as exc:
                form.add_error(None, str(exc))
            else:
                messages.info(
                    request,
                    "You declined this optional simulation and exited without a result.",
                )
                return redirect("simulations:sessions")
        elif request.POST.get("action") == "accept" and form.is_valid():
            try:
                accept_candidate_notice(
                    session,
                    candidate=request.user,
                    understood=form.cleaned_data["understood"],
                    notice_version=form.cleaned_data["notice_version"],
                    disclosure_digest=form.cleaned_data["disclosure_digest"],
                )
            except (ValidationError, ValueError) as exc:
                form.add_error(None, str(exc))
            else:
                return redirect("simulations:session", session_id=session.id)
    return render(
        request,
        "simulations/candidate_notice.html",
        {
            "session": session,
            "form": form,
            "notice_text": NOTICE_TEXT,
            "notice_version": NOTICE_VERSION,
        },
    )


@require_http_methods(["GET", "POST"])
@require_action("simulation.participate")
def session_interaction(request: Care4Request, session_id: uuid.UUID) -> HttpResponse:
    session = _candidate_session(request, session_id)
    requested_action = request.POST.get("action") if request.method == "POST" else ""

    def control_form(action: str) -> SimulationControlForm:
        return SimulationControlForm(
            request.POST if requested_action == action else None,
            prefix=action,
            initial={
                "expected_revision": session.revision,
                "request_token": uuid.uuid4(),
            },
        )

    start_form = control_form("start")
    pause_form = control_form("pause")
    resume_form = control_form("resume")
    abandon_form = control_form("abandon")
    if requested_action in {"start", "pause", "resume", "abandon"}:
        selected_form = {
            "start": start_form,
            "pause": pause_form,
            "resume": resume_form,
            "abandon": abandon_form,
        }[requested_action]
        if selected_form.is_valid():
            controls = {
                "start": start_session,
                "pause": pause_session,
                "resume": resume_session,
                "abandon": abandon_session,
            }
            try:
                changed = controls[requested_action](
                    session,
                    candidate=request.user,
                    request_token=selected_form.cleaned_data["request_token"],
                    expected_revision=selected_form.cleaned_data["expected_revision"],
                )
            except (ValidationError, ValueError) as exc:
                messages.error(
                    request,
                    f"Session control was not changed: {exc}",
                )
            else:
                if requested_action == "start" and changed.state == SessionState.IN_PROGRESS:
                    try:
                        create_initial_utterance_plan(changed, actor=request.user)
                    except SyntheticSpeechUnavailableError:
                        # Speech is an optional derived presentation layer. The
                        # authoritative text simulation remains fully available.
                        pass
                if requested_action == "abandon":
                    messages.info(
                        request,
                        "The attempt was exited and marked abandoned, not completed.",
                    )
                    return redirect("simulations:sessions")
        else:
            messages.error(
                request,
                "This session-control request was incomplete. The current status was reloaded.",
            )
        return redirect("simulations:session", session_id=session.id)
    session.refresh_from_db()
    if session.state == SessionState.COMPLETED:
        return render(request, "simulations/completion.html", {"session": session})
    instance = None
    action_choices: list[str] = []
    if session.state in {SessionState.IN_PROGRESS, SessionState.PAUSED}:
        instance_row = session.scenario_set.instances.filter(
            ordinal=session.current_ordinal
        ).first()
        if instance_row is None or instance_row.content_record is None:
            invalidate_unavailable_session(session, actor=request.user)
            session.refresh_from_db()
            messages.error(
                request,
                "Scenario content was erased under an approved privacy request; "
                "this attempt was safely closed. Ask a coordinator for a new eligible attempt.",
            )
        else:
            instance = scenario_instance_payload(instance_row)
            action_choices = sorted(
                {
                    code
                    for transition in instance["transition_table"]
                    if transition["from_state"] == session.engine_state
                    for code in transition["action_codes"]
                }
            )
    turn_form = SimulationTurnForm(
        request.POST or None,
        actions=action_choices,
        initial={"expected_revision": session.revision, "request_token": uuid.uuid4()},
    )
    accommodation_form = AccommodationForm(
        request.POST if request.POST.get("action") == "accommodation" else None,
        prefix="accommodation",
    )
    if request.method == "POST" and request.POST.get("action") == "accommodation":
        if accommodation_form.is_valid():
            try:
                request_accommodation(
                    session,
                    candidate=request.user,
                    **accommodation_form.cleaned_data,
                )
            except (ValidationError, ValueError) as exc:
                accommodation_form.add_error(None, str(exc))
            else:
                messages.success(
                    request,
                    "Accommodation request encrypted and marked for human review.",
                )
                return redirect("simulations:session", session_id=session.id)
    if request.method == "POST" and session.state == SessionState.IN_PROGRESS:
        action = request.POST.get("action")
        if action == "turn" and turn_form.is_valid():
            try:
                turn = apply_turn(
                    session,
                    candidate=request.user,
                    **turn_form.cleaned_data,
                )
            except (ValidationError, ValueError) as exc:
                turn_form.add_error(None, str(exc))
            else:
                session.refresh_from_db()
                if session.state != SessionState.COMPLETED:
                    try:
                        if turn.scenario_instance.ordinal == session.current_ordinal:
                            dialogue = simulation_turn_dialogue(turn)
                            if dialogue is not None:
                                create_current_utterance_plan(
                                    session,
                                    canonical_source_dialogue=dialogue["synthetic_response"],
                                    actor=request.user,
                                )
                        else:
                            create_initial_utterance_plan(
                                session,
                                actor=request.user,
                            )
                    except SyntheticSpeechUnavailableError:
                        # Optional speech failures never block or alter a saved
                        # structured caregiving action.
                        pass
                return redirect("simulations:session", session_id=session.id)
    prior_turns: list[dict[str, Any]] = []
    latest_turn_dialogue: tuple[int, str] | None = None
    for turn in session.turns.select_related("dialogue_record", "response_record").order_by(
        "sequence"
    ):
        dialogue = (
            simulation_turn_dialogue(turn)
            if turn.dialogue_record is not None
            else {
                "synthetic_response": (
                    "This prior synthetic dialogue was erased under an approved privacy request."
                ),
                "revealed_context_codes": [],
            }
        )
        prior_turns.append(
            {
                "row": turn,
                "dialogue": dialogue,
                "response": simulation_turn_response(turn, allow_erased=True),
            }
        )
        response = prior_turns[-1]["response"]
        prior_turns[-1]["action_presentations"] = (
            [present_action(str(code)) for code in response.get("action_codes", [])]
            if isinstance(response, dict)
            else []
        )
        if dialogue is not None:
            latest_turn_dialogue = (
                turn.scenario_instance.ordinal,
                dialogue["synthetic_response"],
            )
    current_synthetic_dialogue = ""
    synthetic_speech_plan = None
    model_available = False
    delivery_style, character = "", ""
    synthetic_speech_status = (
        "UNAVAILABLE or disabled. The complete text simulation remains available."
    )
    if session.state == SessionState.IN_PROGRESS and instance is not None:
        current_synthetic_dialogue = instance["initial_state"]["synthetic_dialogue"]
        if latest_turn_dialogue is not None and latest_turn_dialogue[0] == session.current_ordinal:
            current_synthetic_dialogue = latest_turn_dialogue[1]
        try:
            full_synthetic_speech_plan = current_utterance_plan_payload(
                session,
                canonical_source_dialogue=current_synthetic_dialogue,
                actor=request.user,
            )
            synthetic_speech_plan = (
                synthetic_utterance_browser_payload(full_synthetic_speech_plan)
                if full_synthetic_speech_plan is not None
                else None
            )
        except SyntheticSpeechUnavailableError:
            synthetic_speech_plan = None
        if synthetic_speech_plan is not None:
            model_available = open_voice_available(request, synthetic_speech_plan["language"])
            if model_available:
                delivery_style, character = _voice_delivery(request, session, synthetic_speech_plan)
                if settings.CARE4_OPERATIONAL_MODE == "TRAINING" and not character:
                    model_available = False
            if model_available:
                synthetic_speech_status = (
                    "The local KittenTTS English voice files are ready. "
                    "Playback requires a compatible browser."
                )
            else:
                synthetic_speech_status = (
                    "AVAILABLE for an eligible browser-reported local voice. "
                    "This server cannot determine browser or device voice support."
                )
    request.candidate_dictation_allowed = bool(action_choices) and local_dictation_available(
        request, session
    )
    return render(
        request,
        "simulations/session.html",
        {
            "session": session,
            "instance": instance,
            "turn_form": turn_form,
            "accommodation_form": accommodation_form,
            "start_form": start_form,
            "pause_form": pause_form,
            "resume_form": resume_form,
            "abandon_form": abandon_form,
            "prior_turns": prior_turns,
            "current_synthetic_dialogue": current_synthetic_dialogue,
            "synthetic_speech_plan": synthetic_speech_plan,
            "synthetic_speech_status": synthetic_speech_status,
            "local_dictation_available": request.candidate_dictation_allowed,
            "open_voice_available": model_available,
            "open_voice_style": delivery_style,
            "open_voice_character": character,
            "action_presentations": [present_action(code) for code in action_choices],
            "scenario_total": session.scenario_set.instances.count(),
        },
    )


@require_POST
@require_action("simulation.participate")
def accommodation(request: Care4Request, session_id: uuid.UUID) -> HttpResponse:
    session = _candidate_session(request, session_id)
    form = AccommodationForm(request.POST, prefix="accommodation")
    if form.is_valid():
        try:
            request_accommodation(session, candidate=request.user, **form.cleaned_data)
        except (ValidationError, ValueError) as exc:
            messages.error(request, f"Accommodation request was not saved: {exc}")
        else:
            messages.success(
                request,
                "Accommodation request encrypted and marked for human review.",
            )
    else:
        messages.error(request, "Accommodation request was not saved.")
    return redirect("simulations:session", session_id=session.id)


@require_GET
@require_action("assessment.review")
def assessment_list(request: Care4Request) -> HttpResponse:
    return render(
        request,
        "simulations/assessment_list.html",
        {
            "assessments": Assessment.objects.filter(
                organization=request.active_organization
            ).select_related("session__candidate", "session__recipient")
        },
    )


@require_http_methods(["GET", "POST"])
@require_action("assessment.review")
def assessment_review(request: Care4Request, assessment_id: uuid.UUID) -> HttpResponse:
    assessment = tenant_object_or_404(
        Assessment, organization=request.active_organization, object_id=assessment_id
    )
    finding_form = FindingForm(
        request.POST or None,
        prefix="finding",
        assessment=assessment,
    )
    finalize_form = FinalizeAssessmentForm(request.POST or None, prefix="finalize")
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "finding" and finding_form.is_valid():
            try:
                add_finding(
                    assessment,
                    reviewer=request.user,
                    turn=finding_form.cleaned_data.pop("turn"),
                    **finding_form.cleaned_data,
                )
            except (ValidationError, ValueError) as exc:
                finding_form.add_error(None, str(exc))
            else:
                messages.success(request, "Evidence-backed criterion finding saved.")
                return redirect("simulations:assessment_review", assessment_id=assessment.id)
        elif action == "finalize" and finalize_form.is_valid():
            acknowledged = all(
                finalize_form.cleaned_data[key]
                for key in (
                    "acknowledge_scenario_limitations",
                    "acknowledge_profile_source_limitations",
                    "acknowledge_accommodation_status",
                    "acknowledge_uncertainty",
                    "acknowledge_no_employment_decision",
                )
            )
            try:
                finalize_assessment(
                    assessment,
                    reviewer=request.user,
                    outcome=finalize_form.cleaned_data["outcome"],
                    acknowledge_limitations=acknowledged,
                )
            except ValueError as exc:
                finalize_form.add_error(None, str(exc))
            else:
                messages.success(
                    request,
                    (
                        "Primary human review recorded. Critical evidence remains pending "
                        "an independent second review; other assessments are finalized."
                    ),
                )
                return redirect("simulations:assessment_review", assessment_id=assessment.id)
        elif action == "package":
            try:
                package = create_signed_package(assessment, actor=request.user)
            except (ValidationError, ValueError) as exc:
                messages.error(request, f"Package was not created: {exc}")
            else:
                return redirect("simulations:package", package_id=package.id)
    rubric = load_rubric()
    rubric_by_code = {str(item["criterion_code"]): item for item in rubric.get("criteria", [])}
    findings = [
        {
            "row": item,
            "evidence": assessment_finding_evidence(item),
            "criterion": rubric_by_code.get(item.criterion_code),
        }
        for item in assessment.findings.select_related("evidence_record").order_by("criterion_code")
    ]
    turns = []
    for turn in assessment.session.turns.select_related("response_record").order_by("sequence"):
        response = simulation_turn_response(turn, allow_erased=True)
        turns.append({"row": turn, "response": response})
    plan_payload = (
        assessment_plan_payload(assessment.assessment_plan)
        if assessment.assessment_plan_id is not None
        else None
    )
    system_drafts = [
        {
            "row": item,
            "draft": system_draft_observation_payload(item),
            "disposition": system_draft_disposition_payload(item),
            "criterion": rubric_by_code.get(item.criterion_code),
        }
        for item in assessment.system_draft_observations.select_related(
            "draft_record",
            "disposition_record",
            "disposition_actor",
            "assessment__session",
            "turn",
        ).order_by("criterion_code", "id")
    ]
    packages = list(assessment.signed_packages.order_by("-created_at", "-id"))
    return render(
        request,
        "simulations/assessment_review.html",
        {
            "assessment": assessment,
            "finding_form": finding_form,
            "finalize_form": finalize_form,
            "findings": findings,
            "turns": turns,
            "assessment_plan_payload": plan_payload,
            "rubric_by_code": rubric_by_code,
            "system_drafts": system_drafts,
            "packages": packages,
            "can_complete_second_review": (
                assessment.state == AssessmentState.REVIEW_PENDING
                and not assessment.second_review_decision
                and request.user.id not in {assessment.reviewer_id, assessment.session.candidate_id}
            ),
        },
    )


@require_http_methods(["GET", "POST"])
@require_action("assessment.review")
def system_draft_disposition(
    request: Care4Request,
    draft_id: uuid.UUID,
) -> HttpResponse:
    observation = tenant_object_or_404(
        SystemDraftObservation,
        organization=request.active_organization,
        object_id=draft_id,
    )
    can_submit = (
        observation.disposition == "PENDING"
        and observation.assessment.state == AssessmentState.DRAFT
        and request.user.id != observation.assessment.session.candidate_id
    )
    form = SystemDraftDispositionForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            dispose_system_draft_observation(
                observation,
                reviewer=request.user,
                **form.cleaned_data,
            )
        except (ValidationError, ValueError) as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(
                request,
                "Human disposition recorded for the system-drafted observation.",
            )
            return redirect(
                "simulations:assessment_review",
                assessment_id=observation.assessment_id,
            )
    return render(
        request,
        "simulations/system_draft_disposition.html",
        {
            "observation": observation,
            "draft": system_draft_observation_payload(observation),
            "form": form,
            "can_submit": can_submit,
        },
    )


@require_http_methods(["GET", "POST"])
@require_action("assessment.review")
def assessment_second_review(
    request: Care4Request,
    assessment_id: uuid.UUID,
) -> HttpResponse:
    assessment = tenant_object_or_404(
        Assessment,
        organization=request.active_organization,
        object_id=assessment_id,
    )
    can_submit = (
        assessment.state == AssessmentState.REVIEW_PENDING
        and assessment.reviewer_id is not None
        and not assessment.second_review_decision
        and request.user.id not in {assessment.reviewer_id, assessment.session.candidate_id}
    )
    form = SecondReviewForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        acknowledged = all(
            form.cleaned_data[key]
            for key in (
                "acknowledge_scenario_limitations",
                "acknowledge_profile_source_limitations",
                "acknowledge_accommodation_status",
                "acknowledge_uncertainty",
                "acknowledge_no_employment_decision",
            )
        )
        try:
            submit_second_review(
                assessment,
                reviewer=request.user,
                decision=form.cleaned_data["decision"],
                acknowledge_limitations=acknowledged,
            )
        except ValueError as exc:
            form.add_error(None, str(exc))
        else:
            assessment.refresh_from_db()
            messages.success(
                request,
                (
                    "Second-review disagreement recorded; reconciliation is required before "
                    "finalization or package signing."
                    if assessment.second_review_decision == "DISAGREED"
                    else "Independent second review confirmed the human-reviewed result."
                ),
            )
            if assessment.second_review_decision == "DISAGREED":
                return redirect(
                    "simulations:assessment_reconciliation",
                    assessment_id=assessment.id,
                )
            return redirect("simulations:assessment_review", assessment_id=assessment.id)
    return render(
        request,
        "simulations/assessment_second_review.html",
        {"assessment": assessment, "form": form, "can_submit": can_submit},
    )


@require_http_methods(["GET", "POST"])
@require_action("assessment.review")
def assessment_reconciliation(
    request: Care4Request,
    assessment_id: uuid.UUID,
) -> HttpResponse:
    assessment = tenant_object_or_404(
        Assessment,
        organization=request.active_organization,
        object_id=assessment_id,
    )
    try:
        reconciliation = AssessmentReconciliation.objects.get(assessment=assessment)
    except AssessmentReconciliation.DoesNotExist as exc:
        raise Http404 from exc
    form = ReconciliationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            resolve_assessment_reconciliation(
                assessment,
                reviewer=request.user,
                **form.cleaned_data,
            )
        except (ValidationError, ValueError) as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(
                request,
                "Human reconciliation completed; the result is now eligible for package signing.",
            )
            return redirect("simulations:assessment_review", assessment_id=assessment.id)
    return render(
        request,
        "simulations/assessment_reconciliation.html",
        {
            "assessment": assessment,
            "reconciliation": reconciliation,
            "resolution": assessment_reconciliation_payload(reconciliation),
            "form": form,
        },
    )


@require_http_methods(["GET", "POST"])
@require_action("simulation.participate")
def appeal(request: Care4Request, assessment_id: uuid.UUID) -> HttpResponse:
    assessment = tenant_object_or_404(
        Assessment, organization=request.active_organization, object_id=assessment_id
    )
    if assessment.session.candidate_id != request.user.id:
        raise Http404
    if assessment.state not in {AssessmentState.FINALIZED, AssessmentState.AMENDED}:
        raise Http404
    form = AppealForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            submit_appeal(assessment, candidate=request.user, **form.cleaned_data)
        except (ValidationError, ValueError) as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, "Appeal submitted for human response.")
            return redirect("simulations:sessions")
    return render(request, "simulations/appeal.html", {"form": form, "assessment": assessment})


@require_http_methods(["GET", "POST"])
@require_action("assessment.review")
def appeal_review(request: Care4Request, appeal_id: uuid.UUID) -> HttpResponse:
    appeal_record = tenant_object_or_404(
        AssessmentAppeal,
        organization=request.active_organization,
        object_id=appeal_id,
    )
    form = AppealResponseForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            respond_to_appeal(
                appeal_record,
                reviewer=request.user,
                response_text=form.cleaned_data["response_text"],
                amended=form.cleaned_data["outcome"] == "AMENDED",
            )
        except (ValidationError, ValueError) as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(
                request,
                "Human appeal response recorded. Create a new signed package if amended.",
            )
            return redirect(
                "simulations:assessment_review",
                assessment_id=appeal_record.assessment_id,
            )
    return render(
        request,
        "simulations/appeal_review.html",
        {
            "appeal": appeal_record,
            "request_details": appeal_record_details(appeal_record),
            "response_details": appeal_record_details(appeal_record, response=True),
            "form": form,
        },
    )


@require_http_methods(["GET", "POST"])
@require_action("assessment.review")
def package_view(request: Care4Request, package_id: uuid.UUID) -> HttpResponse:
    package = tenant_object_or_404(
        SignedAssessmentPackage,
        organization=request.active_organization,
        object_id=package_id,
    )
    if request.method == "POST" and not user_is_allowed(
        request.user, request.active_organization, "privacy.export"
    ):
        raise PermissionDenied
    payload = verify_signed_package(package)
    is_current_package = package_is_current_for_export(package)
    can_export_current = is_current_package and user_is_allowed(
        request.user,
        request.active_organization,
        "privacy.export",
    )
    can_publish_result = is_current_package and user_is_allowed(
        request.user,
        request.active_organization,
        "result.publish",
    )
    form = PackageExportForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        export_format = form.cleaned_data["export_format"]
        try:
            content = export_signed_package_for_actor(
                package,
                actor=request.user,
                export_format=export_format,
                passphrase=form.cleaned_data["passphrase"],
            )
        except (ValidationError, ValueError) as exc:
            form.add_error(None, str(exc))
            content = None
        if content is None:
            return render(
                request,
                "simulations/package.html",
                {
                    "package": package,
                    "payload": payload,
                    "form": form,
                    "is_current_package": is_current_package,
                    "can_export_current": can_export_current,
                    "can_publish_result": can_publish_result,
                },
            )
        if export_format == "passphrase":
            filename = "care4-sensitive-assessment.enc.json"
        else:
            filename = "care4-sensitive-signed-assessment.json"
        response = HttpResponse(content, content_type="application/json")
        response.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
        response.headers["Cache-Control"] = "no-store, private"
        return response
    return render(
        request,
        "simulations/package.html",
        {
            "package": package,
            "payload": payload,
            "form": form,
            "is_current_package": is_current_package,
            "can_export_current": can_export_current,
            "can_publish_result": can_publish_result,
        },
    )


@require_POST
@require_action("result.publish")
def publish_recipient_result(
    request: Care4Request,
    package_id: uuid.UUID,
) -> HttpResponse:
    package = tenant_object_or_404(
        SignedAssessmentPackage,
        organization=request.active_organization,
        object_id=package_id,
    )
    try:
        share = publish_recipient_result_share(package, actor=request.user)
    except VaultIntegrityError:
        messages.error(
            request,
            "Redacted result was not made available because its verified basis is unavailable.",
        )
    except (RecipientResultShareUnavailableError, ValidationError, ValueError) as exc:
        messages.error(request, f"Redacted result was not made available: {exc}")
    else:
        messages.success(
            request,
            "Redacted result is available to authorized recipient/family viewers in Care4.",
        )
        return redirect("simulations:recipient_result_detail", share_id=share.id)
    return redirect("simulations:package", package_id=package.id)


@require_GET
@require_action("result.view")
def recipient_result_list(request: Care4Request) -> HttpResponse:
    shares = current_recipient_result_shares_for_actor(
        request.active_organization,
        actor=request.user,
    )
    return render(
        request,
        "simulations/recipient_result_list.html",
        {"shares": shares},
    )


@require_GET
def recipient_result_detail(
    request: Care4Request,
    share_id: uuid.UUID,
) -> HttpResponse:
    share = tenant_object_or_404(
        RecipientResultShare,
        organization=request.active_organization,
        object_id=share_id,
    )
    publisher_preview = False
    try:
        try:
            summary = read_recipient_result_share(share, actor=request.user)
        except PermissionDenied as exc:
            if not user_is_allowed(
                request.user,
                request.active_organization,
                "result.publish",
            ):
                raise Http404 from exc
            publisher_preview = True
            summary = read_recipient_result_share(
                share,
                actor=request.user,
                publisher_preview=True,
            )
    except RecipientResultShareUnavailableError:
        messages.warning(
            request,
            "That result is no longer available. An authorized reviewer can check its "
            "permissions and current version.",
        )
        if publisher_preview:
            return redirect("simulations:package", package_id=share.package_id)
        return redirect("simulations:recipient_results")
    return render(
        request,
        "simulations/recipient_result_detail.html",
        {
            "share": share,
            "summary": summary,
            "publisher_preview": publisher_preview,
        },
    )


def _voice_delivery(
    request: Care4Request, session: SimulationSession, plan: dict[str, Any]
) -> tuple[str, str]:
    from apps.care_profiles.models import CommunicationStyleProfileVersion
    from apps.care_profiles.sample_speech import (
        CLEAR_STYLE,
        FICTION_STYLE,
        approved_sample_style,
        sample_review_surface,
        sample_training_enabled,
    )
    from apps.core.demo import demo_uuid
    from apps.simulations.interview_voice import has_current_practice_consent

    if (
        not has_current_practice_consent(session)
        or session.scenario_set.operational_mode != settings.CARE4_OPERATIONAL_MODE
        or not (
            (settings.CARE4_OPERATIONAL_MODE == "DEMO" and session.recipient.is_demo)
            or sample_training_enabled()
        )
        or not session.scenario_set.instances.filter(
            ordinal=session.current_ordinal,
            template_id="ordinary_routine_support",
            template_version="1.0",
            category="ORDINARY_ROUTINE_SUPPORT",
        ).exists()
    ):
        return CLEAR_STYLE, ""
    style = CommunicationStyleProfileVersion.objects.filter(
        organization_id=session.organization_id,
        style_profile__recipient_id=session.recipient_id,
        source_profile_version_id=session.scenario_set.profile_version_id,
        state="PUBLISHED",
        version_number=plan["communication_style_profile_version"],
    ).first()
    if style is None:
        return CLEAR_STYLE, ""
    approved = approved_sample_style(style) if sample_review_surface(request) else None
    if approved is not None:
        return (
            approved,
            "This stock voice uses the pronunciation, pauses and endings approved for the sample.",
        )
    if (
        settings.CARE4_OPERATIONAL_MODE == "DEMO"
        and session.recipient.is_demo
        and session.id == demo_uuid("session:synthetic-speech-ordinary")
        and session.organization_id == demo_uuid("organization:north")
        and session.recipient_id == demo_uuid("recipient:a104")
        and session.candidate_id == demo_uuid("user:care-worker-c201")
    ):
        return FICTION_STYLE, (
            "Rowan is a fictional older adult. This character uses a soft ending on some phrases, "
            "pauses to finish a thought, and leaves the final R unvoiced in selected words."
        )
    return CLEAR_STYLE, ""


@require_GET
@require_action("simulation.participate")
def voice_delivery(request: Care4Request, session_id: uuid.UUID) -> HttpResponse:
    from django.http import JsonResponse

    from apps.care_profiles.sample_speech import sample_training_enabled
    from apps.simulations.interview_voice import has_current_practice_consent
    from care4.types import is_loopback_request

    session = _candidate_session(request, session_id)
    if not (
        is_loopback_request(request)
        and has_current_practice_consent(session)
        and (
            (settings.CARE4_OPERATIONAL_MODE == "DEMO" and session.recipient.is_demo)
            or sample_training_enabled()
        )
    ) or request.META.get("QUERY_STRING"):
        raise Http404
    scene = session.scenario_set.instances.filter(ordinal=session.current_ordinal).first()
    if scene is None or scene.content_record_id is None:
        raise Http404
    latest = session.turns.filter(scenario_instance=scene).order_by("-sequence").first()
    if latest is None:
        text = scenario_instance_payload(scene)["initial_state"]["synthetic_dialogue"]
    else:
        response = simulation_turn_dialogue(latest, allow_erased=True)
        if response is None:
            raise Http404
        text = response["synthetic_response"]
    try:
        plan = current_utterance_plan_payload(
            session, actor=request.user, canonical_source_dialogue=text
        )
    except SyntheticSpeechUnavailableError as exc:
        raise Http404 from exc
    if plan is None:
        raise Http404
    style, description = _voice_delivery(request, session, plan)
    if sample_training_enabled() and not description:
        raise Http404
    result = JsonResponse({"style": style, "plan": plan["derivation_id"]})
    result.headers["Cache-Control"] = "private, no-store"
    return result
