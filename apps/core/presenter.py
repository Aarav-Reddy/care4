"""Read-only, bounded readiness and journey context for the local fictional demo."""

from __future__ import annotations

from typing import Any

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from apps.care_profiles.models import CareRecipient, ProfileState, ProfileVersion
from apps.core.demo import demo_uuid
from apps.governance.audit import verify_chain
from apps.governance.models import ConsentSubjectKind
from apps.organizations.models import Organization
from apps.simulations.models import (
    AssessmentPlanSnapshot,
    AssessmentPlanState,
    RecipientResultShare,
    RecipientResultShareState,
    ScenarioSet,
    SessionState,
    SignedAssessmentPackage,
    SignedPackageState,
    SimulationSession,
)
from apps.simulations.services import (
    load_ontology,
    package_is_current_for_export,
    recipient_result_share_subject_export_payload,
)
from apps.workforce.models import (
    AssessmentComparison,
    AssessmentComparisonState,
    AssignmentReview,
    ObservationWindow,
    OutcomeCategory,
    OutcomeObservation,
    PracticeRetest,
    PracticeRetestState,
    ReadinessRecord,
    ReadinessState,
    TrainingPlan,
    TrainingState,
)
from apps.workforce.services import readiness_basis_status
from care4.scenario_graph import scenario_graph_issues


def _status(ok: bool, detail: str) -> dict[str, str]:
    return {"status": "PASS" if ok else "UNAVAILABLE", "detail": detail}


def _journey_status(
    *,
    ready: bool,
    available: bool,
    ready_detail: str,
    available_detail: str,
    fallback_detail: str,
) -> dict[str, str]:
    """Describe a stage from real records without implying a synthetic check passed."""
    if ready:
        return {"status": "READY", "label": "Ready", "detail": ready_detail}
    if available:
        return {
            "status": "AVAILABLE",
            "label": "Available",
            "detail": available_detail,
        }
    return {"status": "FALLBACK", "label": "Fallback", "detail": fallback_detail}


def demo_readiness_report() -> dict[str, dict[str, str]]:
    """Return non-sensitive readiness facts without changing application state."""
    report: dict[str, dict[str, str]] = {}
    try:
        organization = Organization.objects.get(id=demo_uuid("organization:north"))
        recipient = CareRecipient.objects.get(id=demo_uuid("recipient:a104"))
        profile = (
            ProfileVersion.objects.filter(
                organization=organization,
                recipient=recipient,
                state=ProfileState.PUBLISHED,
            )
            .order_by("-version_number")
            .first()
        )
        scenario_set = (
            ScenarioSet.objects.filter(
                organization=organization,
                profile_version=profile,
                state="PUBLISHED",
            )
            .order_by("-published_at")
            .first()
        )
        data_ok = bool(
            profile is not None
            and scenario_set is not None
            and scenario_set.instances.filter(content_record__isnull=False).count() == 8
        )
        report["data"] = _status(
            data_ok,
            "Two-tenant fictional fixtures and the eight-scenario set are ready."
            if data_ok
            else "Fictional fixtures need a safe seed repair.",
        )
        audit = verify_chain(organization)
        report["audit"] = _status(
            bool(audit["valid"]),
            "Tenant audit-chain metadata verifies."
            if audit["valid"]
            else "Tenant audit-chain review is required.",
        )
        package_ok = any(
            package_is_current_for_export(package)
            for package in SignedAssessmentPackage.objects.filter(
                organization=organization,
                state=SignedPackageState.CURRENT,
                package_record__isnull=False,
            ).select_related("assessment")
        )
        report["packages"] = _status(
            package_ok,
            "A human-reviewed signed package is available."
            if package_ok
            else "No current eligible signed package is available.",
        )
        flagship = SimulationSession.objects.filter(
            id=demo_uuid("session:synthetic-speech-ordinary"),
            organization=organization,
            scenario_set=scenario_set,
        ).first()
        text_ok = bool(
            flagship is not None
            and flagship.scenario_set.instances.filter(
                ordinal=flagship.current_ordinal,
                content_record__isnull=False,
            ).exists()
        )
        report["text_path"] = _status(
            text_ok,
            "The complete candidate route is available as authoritative text."
            if text_ok
            else "The fallback candidate text route needs repair.",
        )
        result_share = (
            RecipientResultShare.objects.filter(
                organization=organization,
                recipient=recipient,
                state=RecipientResultShareState.CURRENT,
            )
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
            .order_by("-published_at", "id")
            .first()
        )
        result_ok = bool(
            result_share is not None
            and recipient_result_share_subject_export_payload(
                result_share,
                subject_kind=ConsentSubjectKind.CARE_RECIPIENT,
                subject_uuid=recipient.id,
            )
            is not None
        )
        report["shared_result"] = _status(
            result_ok,
            "An authorized redacted recipient/family result is available in Care4."
            if result_ok
            else "The redacted recipient/family result needs a safe seed repair.",
        )
    except Exception:  # A bounded readiness page must fail closed without details.
        for code in ("data", "audit", "packages", "text_path", "shared_result"):
            report.setdefault(code, _status(False, "This readiness check is unavailable."))

    try:
        executor = MigrationExecutor(connection)
        migrations_ok = not executor.migration_plan(executor.loader.graph.leaf_nodes())
    except Exception:
        migrations_ok = False
    report["migrations"] = _status(
        migrations_ok,
        "Database migrations are current."
        if migrations_ok
        else "Database migrations are not current or could not be inspected.",
    )

    try:
        graph_errors = [
            issue
            for template in load_ontology().get("templates", [])
            for issue in scenario_graph_issues(template)
        ]
        graphs_ok = not graph_errors
    except Exception:
        graphs_ok = False
    report["scenario_graphs"] = _status(
        graphs_ok,
        "All published adaptive scenario branches have bounded terminal paths."
        if graphs_ok
        else "Scenario graph validation requires attention.",
    )
    report["optional_speech"] = {
        "status": "OPTIONAL",
        "detail": (
            "Browser-local speech is checked on this Mac at playback time; text remains complete."
        ),
    }
    return report


def presenter_journey_context() -> dict[str, Any]:
    """Resolve only stable synthetic objects used by the presenter journey."""
    organization = Organization.objects.filter(id=demo_uuid("organization:north")).first()
    recipient = CareRecipient.objects.filter(id=demo_uuid("recipient:a104")).first()
    profile = None
    scenario_set = None
    assessment_plan = None
    if organization is not None and recipient is not None:
        profile = (
            ProfileVersion.objects.filter(
                organization=organization,
                recipient=recipient,
                state=ProfileState.PUBLISHED,
            )
            .order_by("-version_number")
            .first()
        )
        scenario_set = (
            ScenarioSet.objects.filter(
                organization=organization,
                profile_version=profile,
                state="PUBLISHED",
            )
            .order_by("-published_at")
            .first()
        )
        assessment_plan = (
            AssessmentPlanSnapshot.objects.filter(
                organization=organization,
                recipient=recipient,
                profile_version=profile,
                scenario_set=scenario_set,
                state=AssessmentPlanState.PUBLISHED,
                content_record__isnull=False,
            )
            .order_by("-created_at", "id")
            .first()
        )
    training = (
        TrainingPlan.objects.filter(
            organization=organization,
            worker_id=demo_uuid("worker:c202"),
            state=TrainingState.COMPLETED,
        )
        .select_related("assessment", "worker")
        .order_by("-created_at", "id")
        .first()
        if organization is not None
        else None
    )
    assessment = training.assessment if training is not None else None
    retest = (
        PracticeRetest.objects.filter(
            organization=organization,
            worker_id=demo_uuid("worker:c202"),
            training_plan=training,
            baseline_assessment=assessment,
            profile_version=profile,
            scenario_set=scenario_set,
            state=PracticeRetestState.COMPLETED,
            retest_assessment__isnull=False,
        )
        .select_related("retest_assessment", "retest_session", "training_plan", "worker")
        .order_by("-completed_at", "id")
        .first()
        if all(
            item is not None for item in (organization, training, assessment, profile, scenario_set)
        )
        else None
    )
    comparison = (
        AssessmentComparison.objects.filter(
            organization=organization,
            retest=retest,
            state=AssessmentComparisonState.CURRENT,
            details_record__isnull=False,
        )
        .order_by("-comparison_version", "id")
        .first()
        if organization is not None and retest is not None
        else None
    )
    readiness = (
        ReadinessRecord.objects.filter(
            organization=organization,
            recipient=recipient,
            worker_id=demo_uuid("worker:c202"),
            profile_version=profile,
            training_plan=training,
            basis_retest=retest,
            basis_assessment=retest.retest_assessment if retest is not None else None,
            state=ReadinessState.CURRENT,
            expires_at__gt=timezone.now(),
            details_record__isnull=False,
        )
        .select_related("basis_assessment", "basis_retest", "training_plan", "worker")
        .order_by("-created_at", "id")
        .first()
        if all(item is not None for item in (organization, recipient, profile, training, retest))
        else None
    )
    if readiness is not None and readiness_basis_status(readiness)["available"] is not True:
        readiness = None
    expected_worker_ids = {demo_uuid(f"worker:c20{number}") for number in (1, 2, 3)}
    assignment = (
        next(
            (
                review
                for review in AssignmentReview.objects.filter(
                    organization=organization,
                    recipient=recipient,
                )
                .prefetch_related("candidate_workers")
                .order_by("created_at", "id")
                if set(review.candidate_workers.values_list("id", flat=True)) == expected_worker_ids
            ),
            None,
        )
        if organization is not None and recipient is not None
        else None
    )
    result_share = (
        RecipientResultShare.objects.filter(
            organization=organization,
            recipient=recipient,
            state=RecipientResultShareState.CURRENT,
        )
        .select_related("assessment", "package__assessment", "package__package_record")
        .order_by("-published_at", "id")
        .first()
        if organization is not None and recipient is not None
        else None
    )
    current_package = None
    if result_share is not None and package_is_current_for_export(result_share.package):
        current_package = result_share.package

    synthetic_outcome = (
        OutcomeObservation.objects.filter(
            organization=organization,
            assignment_uuid=assignment.id,
            subject_kind=ConsentSubjectKind.CARE_WORKER_CANDIDATE,
            subject_uuid=training.worker.user_id,
            category=OutcomeCategory.FIRST_SHIFT_READINESS,
            observation_window=ObservationWindow.DAY_30,
            details_record__isnull=False,
        )
        .order_by("observed_on", "created_at", "id")
        .first()
        if assignment is not None and training is not None and training.worker.user_id is not None
        else None
    )
    flagship = (
        SimulationSession.objects.filter(
            id=demo_uuid("session:synthetic-speech-ordinary"),
            organization=organization,
            scenario_set=scenario_set,
        )
        .select_related("scenario_set")
        .first()
        if organization is not None and scenario_set is not None
        else None
    )
    flagship_text_available = bool(
        flagship is not None
        and flagship.scenario_set.instances.filter(
            ordinal=flagship.current_ordinal,
            content_record__isnull=False,
        ).exists()
    )
    readiness_report = demo_readiness_report()
    required_readiness = tuple(
        check for code, check in readiness_report.items() if code != "optional_speech"
    )
    exact_assignment_ready = bool(
        assignment is not None
        and assignment.matrix_record_id is not None
        and set(assignment.candidate_workers.values_list("id", flat=True)) == expected_worker_ids
    )
    review_chain_ready = bool(
        training is not None
        and assessment is not None
        and retest is not None
        and comparison is not None
        and readiness is not None
        and readiness.basis_retest_id == retest.id
        and readiness.basis_assessment_id == retest.retest_assessment_id
        and readiness.training_plan_id == training.id
    )
    journey_statuses = {
        "frame": _journey_status(
            ready=bool(required_readiness)
            and all(check["status"] == "PASS" for check in required_readiness),
            available=organization is not None,
            ready_detail="All applicable local readiness checks have current evidence.",
            available_detail=(
                "The local demo is available, but at least one readiness check needs review."
            ),
            fallback_detail=(
                "Use the product statement and vision-versus-demo page while fixtures are repaired."
            ),
        ),
        "understand": _journey_status(
            ready=recipient is not None and profile is not None,
            available=recipient is not None,
            ready_detail="Recipient A-104 has a current published, source-labelled profile.",
            available_detail=(
                "Recipient A-104 is available, but its published profile needs review."
            ),
            fallback_detail="Use the preflight explanation; do not enter new personal information.",
        ),
        "build": _journey_status(
            ready=scenario_set is not None
            and assessment_plan is not None
            and scenario_set.instances.filter(content_record__isnull=False).count() == 8,
            available=scenario_set is not None,
            ready_detail="The eight-scenario set and its published assessment plan are traceable.",
            available_detail=(
                "A scenario set exists, but its complete reviewed basis is unavailable."
            ),
            fallback_detail="Use the deterministic graph and assessment-plan explanation only.",
        ),
        "experience": _journey_status(
            ready=bool(
                flagship is not None
                and flagship.state == SessionState.PAUSED
                and flagship_text_available
            ),
            available=flagship_text_available,
            ready_detail=(
                "The candidate-owned paused attempt is ready in the separate candidate profile."
            ),
            available_detail=(
                "The authoritative text attempt exists; open it only as the assigned candidate."
            ),
            fallback_detail="Use the text-only walkthrough and do not impersonate a candidate.",
        ),
        "review": _journey_status(
            ready=review_chain_ready,
            available=assessment is not None or training is not None,
            ready_detail=(
                "C-202's baseline, completed training, retest, comparison, and readiness basis "
                "agree."
            ),
            available_detail=(
                "Some C-202 review records exist, but the linked retest chain needs review."
            ),
            fallback_detail="Use the existing human-review page without claiming retest readiness.",
        ),
        "compare": _journey_status(
            ready=exact_assignment_ready,
            available=assignment is not None,
            ready_detail="The neutral matrix contains exactly C-201, C-202, and C-203.",
            available_detail=(
                "The assignment review exists, but its complete neutral matrix needs review."
            ),
            fallback_detail="Explain neutral comparison without recording or implying a ranking.",
        ),
        "rights": _journey_status(
            ready=result_share is not None
            and current_package is not None
            and synthetic_outcome is not None
            and readiness_report["shared_result"]["status"] == "PASS",
            available=any(
                item is not None for item in (result_share, current_package, synthetic_outcome)
            ),
            ready_detail=(
                "The redacted share, current package, and source-labelled synthetic outcome are "
                "linked."
            ),
            available_detail=(
                "Some rights-stage records exist, but the complete current chain needs review."
            ),
            fallback_detail=(
                "Use privacy and audit controls; do not imply an unavailable result was shared."
            ),
        ),
    }
    return {
        "organization": organization,
        "recipient": recipient,
        "profile": profile,
        "scenario_set": scenario_set,
        "assessment_plan": assessment_plan,
        "assessment": assessment,
        "training": training,
        "retest": retest,
        "comparison": comparison,
        "readiness": readiness,
        "assignment": assignment,
        "result_share": result_share,
        "current_package": current_package,
        "synthetic_outcome": synthetic_outcome,
        "flagship": flagship,
        "journey_statuses": journey_statuses,
        "readiness_report": readiness_report,
    }
