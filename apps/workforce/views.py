from __future__ import annotations

import uuid
from typing import Any, cast

from django import forms as django_forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.db.models import QuerySet
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.governance.models import ConsentPurpose
from apps.organizations.models import Role
from apps.organizations.policies import (
    is_allowed,
    require_action,
    tenant_object_or_404,
    user_is_allowed,
)
from apps.simulations.models import Assessment, AssessmentState, CriterionFinding
from apps.simulations.services import load_rubric
from care4.types import Care4Request

from .forms import (
    AssignmentDecisionForm,
    AssignmentReviewForm,
    FairnessAggregateImportForm,
    OutcomeFollowUpForm,
    PracticeRetestForm,
    TrainingCheckpointForm,
    TrainingModuleActionForm,
    TrainingTransitionForm,
)
from .models import (
    AssessmentComparison,
    AssignmentReview,
    CareWorker,
    FairnessStudy,
    OutcomeObservation,
    PracticeRetest,
    ReadinessRecord,
    TrainingModuleProgress,
    TrainingPlan,
)
from .records import (
    assignment_decision_details,
    assignment_matrix_details,
    fairness_aggregate_details,
)
from .services import (
    add_outcome,
    approve_training_module_completion,
    assessment_comparison_details,
    assignment_review_status,
    create_assessment_comparison,
    create_assignment_review,
    create_practice_retest,
    descriptive_outcome_metrics,
    import_fairness_aggregates,
    readiness_basis_status,
    readiness_record_details,
    record_assignment_decision,
    record_training_checkpoint,
    submit_training_module_completion,
    training_plan_details,
    training_plan_modules,
    transition_training,
)


def _assignment_presentation(
    review: AssignmentReview,
) -> tuple[dict[str, Any] | None, dict[str, str]]:
    """Add only non-sensitive, neutral currency metadata to a frozen matrix."""

    matrix = assignment_matrix_details(review, allow_erased=True)
    status = assignment_review_status(review)
    if matrix is None:
        return None, status
    worker_by_id = {
        str(worker.id): worker
        for worker in review.candidate_workers.select_related("user").order_by("display_code", "id")
    }
    final_states = (
        AssessmentState.FINALIZED,
        AssessmentState.AMENDED,
        AssessmentState.SUSTAINED,
    )
    for row in matrix["rows"]:
        worker = worker_by_id.get(str(row["worker_uuid"]))
        if worker is None or worker.user_id is None:
            row["evidence_source"] = "No current human-reviewed assessment"
            row["evidence_version"] = "Not available"
            row["freshness"] = "Missing"
            row["retest_status"] = "No linked practice retest"
            row["readiness_status"] = "Not available"
        else:
            assessment = (
                Assessment.objects.filter(
                    organization=review.organization,
                    session__recipient=review.recipient,
                    session__candidate_id=worker.user_id,
                    state__in=final_states,
                )
                .select_related("session__scenario_set")
                .order_by("-finalized_at", "-updated_at", "-id")
                .first()
            )
            if assessment is None:
                row["evidence_source"] = "No current human-reviewed assessment"
                row["evidence_version"] = "Not available"
                row["freshness"] = "Missing"
            else:
                row["evidence_source"] = "Human-reviewed structured evidence"
                row["evidence_version"] = (
                    f"Result {assessment.result_version} · rubric "
                    f"{assessment.rubric_version} · scenario set "
                    f"{assessment.session.scenario_set.scenario_set_version}"
                )
                evidence_time = assessment.finalized_at or assessment.updated_at
                row["freshness"] = evidence_time.strftime("%b %-d, %Y")
            retest = (
                PracticeRetest.objects.filter(
                    organization=review.organization,
                    worker=worker,
                    baseline_assessment__session__recipient=review.recipient,
                )
                .order_by("-updated_at", "-id")
                .first()
            )
            row["retest_status"] = (
                retest.get_state_display() if retest is not None else "No linked practice retest"
            )
            readiness = (
                ReadinessRecord.objects.filter(
                    organization=review.organization,
                    recipient=review.recipient,
                    worker=worker,
                )
                .select_related(
                    "recipient",
                    "worker",
                    "profile_version",
                    "basis_assessment__session__scenario_set",
                    "basis_retest",
                    "assessment_retention_consent_grant",
                    "training_plan",
                )
                .order_by("-updated_at", "-id")
                .first()
            )
            if readiness is None:
                row["readiness_status"] = "Not available"
            else:
                basis = readiness_basis_status(readiness)
                row["readiness_status"] = (
                    "Current reviewed basis"
                    if basis["available"]
                    else f"Unavailable: {basis['reason']}"
                )
        uncertainty_parts = []
        if row["missing_evidence"]:
            uncertainty_parts.append("missing evidence")
        if row["stale_evidence"]:
            uncertainty_parts.append("stale evidence")
        if row["explicit_conflicts"]:
            uncertainty_parts.append("unresolved conflict")
        row["uncertainty"] = (
            ", ".join(uncertainty_parts)
            if uncertainty_parts
            else "No matrix uncertainty recorded; evidence may still be incomplete"
        )
    return matrix, status


def _candidate_scoped_training_query(
    request: Care4Request,
    query: QuerySet[TrainingPlan],
) -> QuerySet[TrainingPlan]:
    if _candidate_only_training_mode(request):
        return query.filter(worker__user=request.user)
    return query


def _candidate_only_training_mode(request: Care4Request) -> bool:
    staff_mode = request.user.is_superuser or any(
        membership.role != Role.CARE_WORKER and is_allowed(membership, "training.view")
        for membership in request.active_memberships
    )
    return (
        user_is_allowed(
            request.user,
            request.active_organization,
            "training.progress",
        )
        and not staff_mode
    )


def _training_plan_for_request(request: Care4Request, plan_id: uuid.UUID) -> TrainingPlan:
    plan = cast(
        TrainingPlan,
        tenant_object_or_404(
            TrainingPlan,
            organization=request.active_organization,
            object_id=plan_id,
        ),
    )
    if _candidate_only_training_mode(request) and plan.worker.user_id != request.user.id:
        raise Http404
    return plan


def _retest_for_request(request: Care4Request, retest_id: uuid.UUID) -> PracticeRetest:
    retest = cast(
        PracticeRetest,
        tenant_object_or_404(
            PracticeRetest,
            organization=request.active_organization,
            object_id=retest_id,
        ),
    )
    if _candidate_only_training_mode(request) and retest.worker.user_id != request.user.id:
        raise Http404
    return retest


def _add_service_error(
    form: django_forms.Form,
    error: Exception,
    fallback: str,
) -> None:
    if isinstance(error, ValidationError):
        message = "; ".join(error.messages)
    elif isinstance(error, IntegrityError):
        message = fallback
    else:
        message = str(error)
    form.add_error(None, message)


@require_GET
@require_action("workforce.view")
def index(request: Care4Request) -> HttpResponse:
    return render(
        request,
        "workforce/index.html",
        {
            "can_view_training": user_is_allowed(
                request.user, request.active_organization, "training.view"
            ),
            "can_view_assignment": user_is_allowed(
                request.user, request.active_organization, "assignment.view"
            ),
            "can_view_outcomes": user_is_allowed(
                request.user, request.active_organization, "outcome.view"
            ),
            "can_view_fairness": user_is_allowed(
                request.user, request.active_organization, "fairness.review"
            ),
        },
    )


@require_GET
@require_action("workforce.view")
def worker_list(request: Care4Request) -> HttpResponse:
    return render(
        request,
        "workforce/workers.html",
        {"workers": CareWorker.objects.filter(organization=request.active_organization)},
    )


@require_GET
@require_action("training.view")
def training_list(request: Care4Request) -> HttpResponse:
    plans = _candidate_scoped_training_query(
        request,
        TrainingPlan.objects.filter(organization=request.active_organization).select_related(
            "worker", "approved_by", "details_record", "consent_grant"
        ),
    )
    return render(
        request,
        "workforce/training.html",
        {
            "plans": [
                {
                    "row": plan,
                    "details": training_plan_details(plan, allow_erased=True),
                    "modules": (
                        training_plan_modules(plan) if plan.details_record_id is not None else []
                    ),
                }
                for plan in plans
            ],
            "can_review": user_is_allowed(
                request.user,
                request.active_organization,
                "training.review",
            ),
        },
    )


@require_GET
@require_action("training.view")
def training_detail(request: Care4Request, plan_id: uuid.UUID) -> HttpResponse:
    plan = _training_plan_for_request(request, plan_id)
    form = TrainingTransitionForm(plan=plan)
    target_field = form.fields["target"]
    has_transition = isinstance(target_field, django_forms.ChoiceField) and bool(
        target_field.choices
    )
    modules = training_plan_modules(plan) if plan.details_record_id is not None else []
    for module in modules:
        progress = module["progress"]
        module["checkpoint_form"] = (
            TrainingCheckpointForm(
                progress=progress,
                checkpoints=module["checkpoints"],
            )
            if progress is not None
            else None
        )
        module["completion_form"] = TrainingModuleActionForm()
        module["approval_form"] = TrainingModuleActionForm()
    can_progress = (
        user_is_allowed(
            request.user,
            request.active_organization,
            "training.progress",
        )
        and plan.worker.user_id == request.user.id
    )
    return render(
        request,
        "workforce/training_detail.html",
        {
            "plan": plan,
            "details": training_plan_details(plan, allow_erased=True),
            "modules": modules,
            "form": form,
            "has_transition": has_transition,
            "can_review": user_is_allowed(
                request.user,
                request.active_organization,
                "training.review",
            ),
            "can_progress": can_progress,
            "can_create_retest": user_is_allowed(
                request.user,
                request.active_organization,
                "simulation.assign",
            ),
            "retest_form": PracticeRetestForm(),
            "retests": plan.practice_retests.select_related(
                "retest_session", "retest_assessment"
            ).all(),
        },
    )


@require_POST
@require_action("training.review")
def training_transition(request: Care4Request, plan_id: uuid.UUID) -> HttpResponse:
    plan = tenant_object_or_404(
        TrainingPlan,
        organization=request.active_organization,
        object_id=plan_id,
    )
    form = TrainingTransitionForm(request.POST, plan=plan)
    if form.is_valid():
        try:
            plan = transition_training(
                plan,
                form.cleaned_data["target"],
                actor=request.user,
            )
        except (ValidationError, ValueError) as exc:
            _add_service_error(form, exc, "The training state was not changed.")
        else:
            messages.success(
                request,
                f"Training plan moved to {plan.get_state_display()} after human review.",
            )
    if form.errors:
        messages.error(
            request,
            "The training state was not changed. The requested transition is unavailable "
            "or no longer authorized.",
        )
    return redirect("workforce:training_detail", plan_id=plan.id)


@require_POST
@require_action("training.progress")
def training_checkpoint(
    request: Care4Request,
    plan_id: uuid.UUID,
    progress_id: uuid.UUID,
) -> HttpResponse:
    plan = _training_plan_for_request(request, plan_id)
    progress = tenant_object_or_404(
        TrainingModuleProgress,
        organization=request.active_organization,
        object_id=progress_id,
        plan=plan,
    )
    module = next(
        (item for item in training_plan_modules(plan) if item["progress"] == progress),
        None,
    )
    if module is None:
        raise Http404
    form = TrainingCheckpointForm(
        request.POST,
        progress=progress,
        checkpoints=module["checkpoints"],
    )
    if form.is_valid():
        try:
            record_training_checkpoint(
                progress,
                actor=request.user,
                checkpoint_code=form.cleaned_data["checkpoint_code"],
                request_token=form.cleaned_data["request_token"],
            )
        except (IntegrityError, ValidationError, ValueError) as exc:
            _add_service_error(form, exc, "The checkpoint was not recorded.")
        else:
            messages.success(request, "Learning checkpoint recorded for your own plan.")
            return redirect("workforce:training_detail", plan_id=plan.id)
    messages.error(request, "The checkpoint was not recorded. Review the available objective.")
    return redirect("workforce:training_detail", plan_id=plan.id)


@require_POST
@require_action("training.progress")
def training_module_complete(
    request: Care4Request,
    plan_id: uuid.UUID,
    progress_id: uuid.UUID,
) -> HttpResponse:
    plan = _training_plan_for_request(request, plan_id)
    progress = tenant_object_or_404(
        TrainingModuleProgress,
        organization=request.active_organization,
        object_id=progress_id,
        plan=plan,
    )
    form = TrainingModuleActionForm(request.POST)
    if form.is_valid():
        try:
            submit_training_module_completion(progress, actor=request.user)
        except (IntegrityError, ValidationError, ValueError) as exc:
            _add_service_error(form, exc, "The module was not marked complete.")
        else:
            messages.success(
                request,
                "Worker completion recorded. Reviewer approval remains separate.",
            )
            return redirect("workforce:training_detail", plan_id=plan.id)
    messages.error(request, "The module was not marked complete.")
    return redirect("workforce:training_detail", plan_id=plan.id)


@require_POST
@require_action("training.review")
def training_module_approve(
    request: Care4Request,
    plan_id: uuid.UUID,
    progress_id: uuid.UUID,
) -> HttpResponse:
    plan = _training_plan_for_request(request, plan_id)
    progress = tenant_object_or_404(
        TrainingModuleProgress,
        organization=request.active_organization,
        object_id=progress_id,
        plan=plan,
    )
    form = TrainingModuleActionForm(request.POST)
    if form.is_valid():
        try:
            approve_training_module_completion(progress, actor=request.user)
        except (IntegrityError, ValidationError, ValueError) as exc:
            _add_service_error(form, exc, "The reviewer approval was not recorded.")
        else:
            messages.success(request, "Reviewer approval recorded independently.")
            return redirect("workforce:training_detail", plan_id=plan.id)
    messages.error(request, "The reviewer approval was not recorded.")
    return redirect("workforce:training_detail", plan_id=plan.id)


@require_POST
@require_action("simulation.assign")
def practice_retest_create(request: Care4Request, plan_id: uuid.UUID) -> HttpResponse:
    plan = _training_plan_for_request(request, plan_id)
    form = PracticeRetestForm(request.POST)
    if form.is_valid():
        try:
            retest = create_practice_retest(
                plan,
                actor=request.user,
                request_token=form.cleaned_data["request_token"],
            )
        except (IntegrityError, ValidationError, ValueError) as exc:
            _add_service_error(form, exc, "The practice attempt was not created.")
        else:
            messages.success(
                request,
                "Pinned practice attempt created. The candidate participates in their own account.",
            )
            return redirect("workforce:retest_detail", retest_id=retest.id)
    messages.error(request, "The practice attempt was not created.")
    return redirect("workforce:training_detail", plan_id=plan.id)


@require_GET
@require_action("training.view")
def retest_detail(request: Care4Request, retest_id: uuid.UUID) -> HttpResponse:
    retest = _retest_for_request(request, retest_id)
    current_comparison = retest.comparisons.filter(state="CURRENT").first()
    return render(
        request,
        "workforce/retest_detail.html",
        {
            "retest": retest,
            "comparison": current_comparison,
            "can_compare": user_is_allowed(
                request.user,
                request.active_organization,
                "assessment.review",
            ),
            "candidate_mode": (
                _candidate_only_training_mode(request) and retest.worker.user_id == request.user.id
            ),
        },
    )


@require_POST
@require_action("assessment.review")
def comparison_create(request: Care4Request, retest_id: uuid.UUID) -> HttpResponse:
    retest = _retest_for_request(request, retest_id)
    try:
        comparison = create_assessment_comparison(retest, actor=request.user)
    except (IntegrityError, ValidationError, ValueError) as exc:
        if isinstance(exc, ValidationError):
            message = "; ".join(exc.messages)
        elif isinstance(exc, IntegrityError):
            message = "The comparison was not created because its state changed. Try again."
        else:
            message = str(exc)
        messages.error(request, message)
        return redirect("workforce:retest_detail", retest_id=retest.id)
    messages.success(request, "Neutral comparison of human-reviewed findings created.")
    return redirect("workforce:comparison_detail", comparison_id=comparison.id)


@require_GET
@require_action("training.view")
def comparison_detail(request: Care4Request, comparison_id: uuid.UUID) -> HttpResponse:
    comparison = tenant_object_or_404(
        AssessmentComparison,
        organization=request.active_organization,
        object_id=comparison_id,
    )
    _retest_for_request(request, comparison.retest_id)
    details = assessment_comparison_details(comparison, allow_erased=True)
    if details is not None:
        difference_labels = {
            "BASELINE_NOT_OBSERVED": "Not observed in the baseline",
            "RETEST_NOT_OBSERVED": "Not observed in the practice retest",
            "SAME_REVIEWED_FINDING": "Same reviewed finding",
            "DIFFERENT_REVIEWED_FINDING": "Different reviewed finding",
        }
        titles = {
            str(item["criterion_code"]): str(item["title"]) for item in load_rubric()["criteria"]
        }
        finding_labels = dict(CriterionFinding.choices)
        for item in details["criteria"]:
            item["criterion_title"] = titles.get(
                str(item["criterion_code"]),
                str(item["criterion_code"]).replace("_", " ").title(),
            )
            item["difference_label"] = difference_labels[str(item["difference_code"])]
            item["baseline_label"] = finding_labels.get(
                item["baseline_finding"],
                "Not included in reviewed findings",
            )
            item["retest_label"] = finding_labels.get(
                item["retest_finding"],
                "Not included in reviewed findings",
            )
    return render(
        request,
        "workforce/comparison_detail.html",
        {
            "comparison": comparison,
            "details": details,
        },
    )


@require_GET
@require_action("workforce.view")
def readiness_list(request: Care4Request) -> HttpResponse:
    records = ReadinessRecord.objects.filter(
        organization=request.active_organization
    ).select_related(
        "recipient",
        "worker",
        "profile_version",
        "details_record",
        "training_plan",
        "basis_assessment__session__scenario_set",
        "basis_retest",
    )
    return render(
        request,
        "workforce/readiness.html",
        {
            "records": [
                {
                    "row": record,
                    "details": readiness_record_details(record, allow_erased=True),
                    "basis_status": readiness_basis_status(record),
                }
                for record in records
            ]
        },
    )


@require_GET
@require_action("assignment.view")
def assignment_list(request: Care4Request) -> HttpResponse:
    return render(
        request,
        "workforce/assignments.html",
        {
            "reviews": AssignmentReview.objects.filter(organization=request.active_organization)
            .select_related("recipient")
            .prefetch_related("candidate_workers"),
            "can_create": user_is_allowed(
                request.user,
                request.active_organization,
                "assignment.review",
            ),
        },
    )


@require_http_methods(["GET", "POST"])
@require_action("assignment.review")
def assignment_create(request: Care4Request) -> HttpResponse:
    form = AssignmentReviewForm(
        request.POST or None,
        organization=request.active_organization,
    )
    if request.method == "POST" and form.is_valid():
        try:
            review = create_assignment_review(
                recipient=form.cleaned_data["recipient"],
                workers=list(form.cleaned_data["workers"]),
                requirements=[form.requirement()],
                actor=request.user,
                consent_grant=form.cleaned_data["consent_grant"],
            )
        except (IntegrityError, ValidationError, ValueError) as exc:
            _add_service_error(
                form,
                exc,
                "The assignment discussion could not be created because of a conflict.",
            )
        else:
            messages.success(
                request,
                "Neutrally ordered Assignment Discussion Support created for human review.",
            )
            return redirect("workforce:assignment_detail", review_id=review.id)
    return render(request, "workforce/assignment_create.html", {"form": form})


@require_GET
@require_action("assignment.view")
def assignment_detail(request: Care4Request, review_id: uuid.UUID) -> HttpResponse:
    review = tenant_object_or_404(
        AssignmentReview,
        organization=request.active_organization,
        object_id=review_id,
    )
    matrix, matrix_status = _assignment_presentation(review)
    return render(
        request,
        "workforce/assignment_detail.html",
        {
            "review": review,
            "matrix": matrix,
            "matrix_status": matrix_status,
            "decision": assignment_decision_details(review, allow_erased=True),
            "decision_form": AssignmentDecisionForm(),
            "can_decide": user_is_allowed(
                request.user,
                request.active_organization,
                "assignment.review",
            ),
        },
    )


@require_POST
@require_action("assignment.review")
def assignment_decision(request: Care4Request, review_id: uuid.UUID) -> HttpResponse:
    review = tenant_object_or_404(
        AssignmentReview,
        organization=request.active_organization,
        object_id=review_id,
    )
    form = AssignmentDecisionForm(request.POST)
    if form.is_valid():
        try:
            record_assignment_decision(
                review,
                actor=request.user,
                **form.cleaned_data,
            )
        except (IntegrityError, ValidationError, ValueError) as exc:
            _add_service_error(
                form,
                exc,
                "The human assignment decision could not be recorded because of a conflict.",
            )
        else:
            messages.success(
                request,
                "Human assignment-discussion decision recorded; no automatic action was taken.",
            )
            return redirect("workforce:assignment_detail", review_id=review.id)
    messages.error(
        request,
        "The human assignment decision was not saved. Review every bounded field and try again.",
    )
    matrix, matrix_status = _assignment_presentation(review)
    return render(
        request,
        "workforce/assignment_detail.html",
        {
            "review": review,
            "matrix": matrix,
            "matrix_status": matrix_status,
            "decision": assignment_decision_details(review, allow_erased=True),
            "decision_form": form,
            "can_decide": True,
        },
    )


@require_GET
@require_action("outcome.view")
def outcome_list(request: Care4Request) -> HttpResponse:
    return render(
        request,
        "workforce/outcomes.html",
        {
            "outcomes": OutcomeObservation.objects.filter(organization=request.active_organization),
            "can_create": user_is_allowed(
                request.user,
                request.active_organization,
                "outcome.review",
            ),
        },
    )


@require_http_methods(["GET", "POST"])
@require_action("outcome.review")
def outcome_create(request: Care4Request) -> HttpResponse:
    form = OutcomeFollowUpForm(
        request.POST or None,
        organization=request.active_organization,
    )
    if request.method == "POST" and form.is_valid():
        assignment = form.cleaned_data.pop("assignment")
        consent_grant = form.cleaned_data.pop("consent_grant")
        subject_kind, subject_uuid = cast(
            str,
            form.cleaned_data.pop("outcome_subject"),
        ).split("|", 1)
        try:
            add_outcome(
                organization=request.active_organization,
                assignment_uuid=assignment.id,
                purpose_code=ConsentPurpose.OUTCOME_FOLLOW_UP,
                reviewer=request.user,
                consent_grant=consent_grant,
                subject_kind=subject_kind,
                subject_uuid=uuid.UUID(subject_uuid),
                **form.cleaned_data,
            )
        except (IntegrityError, ValidationError, ValueError) as exc:
            _add_service_error(
                form,
                exc,
                "That assignment, category, and observation window already has an outcome.",
            )
        else:
            messages.success(
                request,
                "Encrypted descriptive outcome recorded without a causal claim.",
            )
            return redirect("workforce:outcomes")
    return render(request, "workforce/outcome_create.html", {"form": form})


@require_GET
@require_action("outcome.view")
def metrics(request: Care4Request) -> HttpResponse:
    return render(
        request,
        "workforce/metrics.html",
        {"metrics": descriptive_outcome_metrics(request.active_organization)},
    )


@require_GET
@require_action("fairness.review")
def fairness_registry(request: Care4Request) -> HttpResponse:
    studies = FairnessStudy.objects.filter(organization=request.active_organization).select_related(
        "aggregate_record"
    )
    return render(
        request,
        "workforce/fairness.html",
        {
            "studies": [
                {
                    "row": study,
                    "aggregate": fairness_aggregate_details(study, allow_erased=True),
                }
                for study in studies
            ],
            "can_import": user_is_allowed(
                request.user,
                request.active_organization,
                "fairness.import",
            ),
        },
    )


@require_http_methods(["GET", "POST"])
@require_action("fairness.import")
def fairness_import(request: Care4Request) -> HttpResponse:
    form = FairnessAggregateImportForm(
        request.POST or None,
        organization=request.active_organization,
    )
    if request.method == "POST" and form.is_valid():
        try:
            import_fairness_aggregates(
                form.cleaned_data["study"],
                document=form.cleaned_data["document"],
                actor=request.user,
            )
        except (IntegrityError, ValidationError, ValueError) as exc:
            _add_service_error(
                form,
                exc,
                "The aggregate fairness document could not be imported.",
            )
        else:
            messages.success(
                request,
                "Pre-aggregated descriptive counts imported for controlled human review.",
            )
            return redirect("workforce:fairness")
    return render(request, "workforce/fairness_import.html", {"form": form})
