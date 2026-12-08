"""Human-reviewed workforce workflow metadata."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from typing import Any

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from apps.care_profiles.models import CareRecipient, ProfileVersion, SourceLabel
from apps.governance.models import (
    ConsentGrant,
    ConsentPurpose,
    ConsentSubjectKind,
    VaultRecord,
)
from apps.organizations.models import Membership, Organization
from apps.simulations.models import Assessment, ScenarioSet, SimulationSession


class CareWorker(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization, on_delete=models.PROTECT, related_name="care_workers"
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="care_worker_records",
    )
    display_code = models.CharField(max_length=80)
    active = models.BooleanField(default=True)
    confirmed_details_record = models.OneToOneField(
        VaultRecord,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="care_worker_details",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("display_code", "id")
        constraints = [
            models.UniqueConstraint(
                fields=("organization", "display_code"), name="unique_worker_display_code"
            ),
            models.UniqueConstraint(
                fields=("organization", "user"),
                condition=models.Q(user__isnull=False),
                name="unique_worker_user_per_organization",
            ),
        ]

    def save(self, *args: Any, **kwargs: Any) -> None:
        self.full_clean()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        if (
            self.user_id is not None
            and not Membership.objects.filter(
                user_id=self.user_id,
                organization_id=self.organization_id,
            ).exists()
        ):
            raise ValidationError(
                "A linked care-worker account must belong to the same organization"
            )


class TrainingState(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    APPROVED = "APPROVED", "Approved"
    ASSIGNED = "ASSIGNED", "Assigned"
    IN_PROGRESS = "IN_PROGRESS", "In progress"
    COMPLETED = "COMPLETED", "Completed"
    EXPIRED = "EXPIRED", "Expired"
    CANCELLED = "CANCELLED", "Cancelled"


class TrainingPlan(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization, on_delete=models.PROTECT, related_name="training_plans"
    )
    worker = models.ForeignKey(CareWorker, on_delete=models.PROTECT, related_name="training_plans")
    assessment = models.ForeignKey(
        Assessment, null=True, blank=True, on_delete=models.PROTECT, related_name="training_plans"
    )
    consent_grant = models.ForeignKey(
        ConsentGrant,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="training_plans",
    )
    schema_version = models.CharField(max_length=16, default="1.0")
    catalog_version = models.CharField(max_length=32, default="1.0")
    details_record = models.OneToOneField(
        VaultRecord,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="training_plan_details",
    )
    state = models.CharField(
        max_length=24, choices=TrainingState.choices, default=TrainingState.DRAFT
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="approved_training_plans",
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    assigned_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def save(self, *args: Any, **kwargs: Any) -> None:
        if self.pk:
            previous_grant_id = (
                TrainingPlan.objects.filter(pk=self.pk)
                .values_list("consent_grant_id", flat=True)
                .first()
            )
            if previous_grant_id is not None and previous_grant_id != self.consent_grant_id:
                raise ValidationError("A training plan's consent grant cannot be replaced")
        self.clean()
        super().save(*args, **kwargs)

    @property
    def consent_subject_uuid(self) -> uuid.UUID:
        return self.worker.user_id or self.worker_id

    def clean(self) -> None:
        if self.worker.organization_id != self.organization_id:
            raise ValidationError("Training plan must remain within one organization")
        if self.consent_grant_id is None:
            return
        grant = self.consent_grant
        if grant is None:
            raise ValidationError("Training consent linkage is unavailable")
        if (
            grant.organization_id != self.organization_id
            or grant.subject_uuid != self.consent_subject_uuid
            or grant.purpose != ConsentPurpose.TRAINING
        ):
            raise ValidationError(
                "Training consent must match the organization, worker subject, and purpose"
            )


class TrainingModuleState(models.TextChoices):
    NOT_STARTED = "NOT_STARTED", "Not started"
    IN_PROGRESS = "IN_PROGRESS", "In progress"
    WORKER_COMPLETED = "WORKER_COMPLETED", "Worker completed"
    REVIEWER_APPROVED = "REVIEWER_APPROVED", "Reviewer approved"


class TrainingModuleProgress(models.Model):
    """Structured progress for one pinned, human-authored training module."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization,
        on_delete=models.PROTECT,
        related_name="training_module_progress",
    )
    plan = models.ForeignKey(
        TrainingPlan,
        on_delete=models.PROTECT,
        related_name="module_progress",
    )
    module_code = models.CharField(max_length=80)
    module_version = models.CharField(max_length=32)
    state = models.CharField(
        max_length=24,
        choices=TrainingModuleState.choices,
        default=TrainingModuleState.NOT_STARTED,
    )
    worker_completed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="worker_completed_training_modules",
    )
    worker_completed_at = models.DateTimeField(null=True, blank=True)
    reviewer_approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="reviewer_approved_training_modules",
    )
    reviewer_approved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("module_code", "id")
        constraints = [
            models.UniqueConstraint(
                fields=("plan", "module_code", "module_version"),
                name="unique_training_plan_module_version",
            )
        ]

    def save(self, *args: Any, **kwargs: Any) -> None:
        self.full_clean()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        if self.plan.organization_id != self.organization_id:
            raise ValidationError("Training-module progress must remain within one organization")
        if not self.module_code or len(self.module_code) > 80:
            raise ValidationError("Training-module code must be bounded")
        if not self.module_version or len(self.module_version) > 32:
            raise ValidationError("Training-module version must be bounded")
        if (self.worker_completed_by_id is None) != (self.worker_completed_at is None):
            raise ValidationError("Worker completion requires both an actor and timestamp")
        if (self.reviewer_approved_by_id is None) != (self.reviewer_approved_at is None):
            raise ValidationError("Reviewer approval requires both an actor and timestamp")
        if self.worker_completed_by_id is not None:
            if self.plan.worker.user_id != self.worker_completed_by_id:
                raise ValidationError("Only the plan's care worker may complete a module")
        if self.reviewer_approved_at is not None and self.worker_completed_at is None:
            raise ValidationError("Reviewer approval requires prior worker completion")
        if (
            self.reviewer_approved_by_id is not None
            and self.reviewer_approved_by_id == self.worker_completed_by_id
        ):
            raise ValidationError("Reviewer approval must be recorded by a different actor")
        if self.state == TrainingModuleState.WORKER_COMPLETED and self.worker_completed_at is None:
            raise ValidationError("Worker-completed state requires completion evidence")
        if self.state == TrainingModuleState.REVIEWER_APPROVED and (
            self.worker_completed_at is None or self.reviewer_approved_at is None
        ):
            raise ValidationError("Reviewer-approved state requires both dispositions")


class TrainingCheckpointProgress(models.Model):
    """Idempotent completion of one objective-derived module checkpoint."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization,
        on_delete=models.PROTECT,
        related_name="training_checkpoint_progress",
    )
    module_progress = models.ForeignKey(
        TrainingModuleProgress,
        on_delete=models.PROTECT,
        related_name="checkpoints",
    )
    checkpoint_code = models.CharField(max_length=80)
    completed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="completed_training_checkpoints",
    )
    completed_at = models.DateTimeField()
    request_token = models.UUIDField()

    class Meta:
        ordering = ("checkpoint_code", "id")
        constraints = [
            models.UniqueConstraint(
                fields=("module_progress", "checkpoint_code"),
                name="unique_training_module_checkpoint",
            ),
            models.UniqueConstraint(
                fields=("module_progress", "request_token"),
                name="unique_training_checkpoint_request",
            ),
        ]

    def save(self, *args: Any, **kwargs: Any) -> None:
        self.full_clean()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        if self.module_progress.organization_id != self.organization_id:
            raise ValidationError("Training checkpoint must remain within one organization")
        if self.module_progress.plan.worker.user_id != self.completed_by_id:
            raise ValidationError("Only the plan's care worker may complete a checkpoint")
        if not self.checkpoint_code or len(self.checkpoint_code) > 80:
            raise ValidationError("Training checkpoint code must be bounded")
        if not timezone.is_aware(self.completed_at):
            raise ValidationError("Training checkpoint time must include a timezone")


class PracticeRetestState(models.TextChoices):
    PLANNED = "PLANNED", "Planned"
    IN_PROGRESS = "IN_PROGRESS", "In progress"
    ASSESSMENT_PENDING = "ASSESSMENT_PENDING", "Assessment pending"
    COMPLETED = "COMPLETED", "Completed"
    STALE = "STALE", "Stale"
    CANCELLED = "CANCELLED", "Cancelled"


class PracticeRetest(models.Model):
    """Pinned link between a baseline, training plan, and ordinary simulation attempt."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization,
        on_delete=models.PROTECT,
        related_name="practice_retests",
    )
    worker = models.ForeignKey(
        CareWorker,
        on_delete=models.PROTECT,
        related_name="practice_retests",
    )
    training_plan = models.ForeignKey(
        TrainingPlan,
        on_delete=models.PROTECT,
        related_name="practice_retests",
    )
    baseline_assessment = models.ForeignKey(
        Assessment,
        on_delete=models.PROTECT,
        related_name="practice_retests_as_baseline",
    )
    profile_version = models.ForeignKey(
        ProfileVersion,
        on_delete=models.PROTECT,
        related_name="practice_retests",
    )
    scenario_set = models.ForeignKey(
        ScenarioSet,
        on_delete=models.PROTECT,
        related_name="practice_retests",
    )
    rubric_version = models.CharField(max_length=32)
    retest_session = models.OneToOneField(
        SimulationSession,
        on_delete=models.PROTECT,
        related_name="practice_retest",
    )
    retest_assessment = models.OneToOneField(
        Assessment,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="practice_retest_result",
    )
    state = models.CharField(
        max_length=24,
        choices=PracticeRetestState.choices,
        default=PracticeRetestState.PLANNED,
    )
    request_token = models.UUIDField()
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_practice_retests",
    )
    completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at", "id")
        constraints = [
            models.UniqueConstraint(
                fields=("organization", "request_token"),
                name="unique_practice_retest_request",
            )
        ]

    def save(self, *args: Any, **kwargs: Any) -> None:
        self.full_clean()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        baseline = self.baseline_assessment
        session = self.retest_session
        if (
            self.worker.organization_id != self.organization_id
            or self.training_plan.organization_id != self.organization_id
            or baseline.organization_id != self.organization_id
            or self.profile_version.organization_id != self.organization_id
            or self.scenario_set.organization_id != self.organization_id
            or session.organization_id != self.organization_id
        ):
            raise ValidationError("Practice retest must remain within one organization")
        if (
            self.training_plan.worker_id != self.worker_id
            or self.training_plan.assessment_id != baseline.id
            or self.worker.user_id is None
            or baseline.session.candidate_id != self.worker.user_id
            or session.candidate_id != self.worker.user_id
        ):
            raise ValidationError("Practice retest must remain with one care worker and baseline")
        if (
            baseline.session.scenario_set_id != self.scenario_set_id
            or session.scenario_set_id != self.scenario_set_id
            or session.recipient_id != baseline.session.recipient_id
            or self.scenario_set.profile_version_id != self.profile_version_id
            or baseline.rubric_version != self.rubric_version
            or self.scenario_set.rubric_version != self.rubric_version
        ):
            raise ValidationError("Practice retest must preserve its pinned scenario basis")
        if self.retest_assessment_id is not None:
            result = self.retest_assessment
            if (
                result is None
                or result.organization_id != self.organization_id
                or result.session_id != self.retest_session_id
                or result.rubric_version != self.rubric_version
            ):
                raise ValidationError("Retest assessment must match the pinned retest session")
        if self.state == PracticeRetestState.COMPLETED and (
            self.retest_assessment_id is None or self.completed_at is None
        ):
            raise ValidationError("Completed retest requires a finalized assessment and time")


class AssessmentComparisonState(models.TextChoices):
    CURRENT = "CURRENT", "Current"
    STALE = "STALE", "Stale"
    ERASED = "ERASED", "Erased"


class AssessmentComparison(models.Model):
    """Encrypted neutral comparison of two human-reviewed assessment versions."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization,
        on_delete=models.PROTECT,
        related_name="assessment_comparisons",
    )
    retest = models.ForeignKey(
        PracticeRetest,
        on_delete=models.PROTECT,
        related_name="comparisons",
    )
    comparison_version = models.PositiveIntegerField()
    baseline_amendment_number = models.PositiveSmallIntegerField()
    retest_amendment_number = models.PositiveSmallIntegerField()
    schema_version = models.CharField(max_length=16, default="1.0")
    rule_version = models.CharField(max_length=32, default="1.0")
    basis_digest = models.CharField(max_length=64)
    details_record = models.OneToOneField(
        VaultRecord,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="assessment_comparison_details",
    )
    state = models.CharField(
        max_length=16,
        choices=AssessmentComparisonState.choices,
        default=AssessmentComparisonState.CURRENT,
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_assessment_comparisons",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("retest_id", "-comparison_version", "id")
        constraints = [
            models.UniqueConstraint(
                fields=("retest", "comparison_version"),
                name="unique_retest_comparison_version",
            ),
            models.UniqueConstraint(
                fields=("retest",),
                condition=models.Q(state="CURRENT"),
                name="unique_current_retest_comparison",
            ),
        ]

    def save(self, *args: Any, **kwargs: Any) -> None:
        self.full_clean()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        if self.retest.organization_id != self.organization_id:
            raise ValidationError("Assessment comparison must remain within one organization")
        try:
            int(self.basis_digest, 16)
        except (TypeError, ValueError) as exc:
            raise ValidationError("Assessment comparison digest is invalid") from exc
        if len(self.basis_digest) != 64:
            raise ValidationError("Assessment comparison digest is invalid")
        if self.state == AssessmentComparisonState.ERASED:
            if self.details_record_id is not None:
                raise ValidationError("An erased assessment comparison cannot retain details")
        elif self.details_record_id is None:
            raise ValidationError("A current assessment comparison requires encrypted details")
        else:
            record = self.details_record
            if (
                record is None
                or record.organization_id != self.organization_id
                or record.object_uuid != self.id
                or record.record_type != "assessment_comparison_details"
                or record.schema_version != self.schema_version
            ):
                raise ValidationError("Assessment-comparison encrypted linkage is invalid")


class ReadinessState(models.TextChoices):
    CURRENT = "CURRENT", "Current"
    STALE = "STALE", "Stale"
    REVIEW_REQUIRED = "REVIEW_REQUIRED", "Review required"
    EXPIRED = "EXPIRED", "Expired"
    REVOKED = "REVOKED", "Revoked"


class ReadinessRecord(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization, on_delete=models.PROTECT, related_name="readiness_records"
    )
    recipient = models.ForeignKey(
        CareRecipient, on_delete=models.PROTECT, related_name="readiness_records"
    )
    worker = models.ForeignKey(
        CareWorker, on_delete=models.PROTECT, related_name="readiness_records"
    )
    profile_version = models.ForeignKey(
        ProfileVersion, on_delete=models.PROTECT, related_name="readiness_records"
    )
    rubric_version = models.CharField(max_length=32)
    training_plan = models.ForeignKey(TrainingPlan, null=True, blank=True, on_delete=models.PROTECT)
    basis_assessment = models.ForeignKey(
        Assessment,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="readiness_records_as_basis",
    )
    basis_retest = models.ForeignKey(
        PracticeRetest,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="readiness_records",
    )
    basis_assessment_amendment_number = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
    )
    assessment_retention_consent_grant = models.ForeignKey(
        ConsentGrant,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="readiness_records",
    )
    state = models.CharField(
        max_length=24, choices=ReadinessState.choices, default=ReadinessState.REVIEW_REQUIRED
    )
    review_date = models.DateField()
    expires_at = models.DateTimeField()
    details_record = models.OneToOneField(
        VaultRecord,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="readiness_details",
    )
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("recipient", "worker"),
                condition=models.Q(
                    state=ReadinessState.CURRENT,
                    basis_assessment__isnull=False,
                ),
                name="unique_basis_current_recipient_worker",
            )
        ]

    def save(self, *args: Any, **kwargs: Any) -> None:
        if self.pk:
            previous_state = (
                ReadinessRecord.objects.filter(pk=self.pk).values_list("state", flat=True).first()
            )
            if previous_state is not None and previous_state != self.state:
                raise ValidationError(
                    "Readiness state changes must use the audited transition service"
                )
        self.clean()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        if self.state not in ReadinessState.values:
            raise ValidationError("Readiness state is unsupported")
        if self.recipient.organization_id != self.organization_id:
            raise ValidationError("Readiness recipient must belong to the organization")
        if self.worker.organization_id != self.organization_id:
            raise ValidationError("Readiness worker must belong to the organization")
        if self.profile_version.organization_id != self.organization_id:
            raise ValidationError("Readiness profile must belong to the organization")
        if self.profile_version.recipient_id != self.recipient_id:
            raise ValidationError("Readiness profile must belong to the care recipient")
        if self.training_plan_id is not None:
            training_plan = self.training_plan
            if (
                training_plan is None
                or training_plan.organization_id != self.organization_id
                or training_plan.worker_id != self.worker_id
            ):
                raise ValidationError(
                    "Readiness training plan must belong to the organization and worker"
                )
        has_basis = any(
            value is not None
            for value in (
                self.basis_assessment_id,
                self.basis_assessment_amendment_number,
                self.assessment_retention_consent_grant_id,
                self.basis_retest_id,
            )
        )
        if has_basis:
            if (
                self.basis_assessment_id is None
                or self.basis_assessment_amendment_number is None
                or self.assessment_retention_consent_grant_id is None
            ):
                raise ValidationError("Readiness basis metadata is incomplete")
            assessment = self.basis_assessment
            grant = self.assessment_retention_consent_grant
            if (
                assessment is None
                or assessment.organization_id != self.organization_id
                or assessment.session.recipient_id != self.recipient_id
                or assessment.session.scenario_set.profile_version_id != self.profile_version_id
                or assessment.rubric_version != self.rubric_version
                or self.worker.user_id is None
                or assessment.session.candidate_id != self.worker.user_id
            ):
                raise ValidationError("Readiness assessment basis is inconsistent")
            if (
                grant is None
                or grant.organization_id != self.organization_id
                or grant.subject_uuid != assessment.session.candidate_id
                or grant.purpose != ConsentPurpose.ASSESSMENT_RETENTION
            ):
                raise ValidationError("Readiness requires matching assessment-retention consent")
            if self.basis_retest_id is not None:
                retest = self.basis_retest
                if (
                    retest is None
                    or retest.organization_id != self.organization_id
                    or retest.worker_id != self.worker_id
                    or retest.retest_assessment_id != self.basis_assessment_id
                ):
                    raise ValidationError("Readiness retest basis is inconsistent")
        if type(self.review_date) is not date:
            raise ValidationError("Readiness review date must be an unambiguous date")
        if not isinstance(self.expires_at, datetime) or not timezone.is_aware(self.expires_at):
            raise ValidationError("Readiness expiration must include an explicit timezone")
        if self.expires_at.astimezone(UTC).date() < self.review_date:
            raise ValidationError("Readiness expiration cannot precede its review date")
        if self.details_record_id is not None:
            details = self.details_record
            if (
                details is None
                or details.organization_id != self.organization_id
                or details.object_uuid != self.id
                or details.record_type != "readiness_details"
                or details.schema_version != "1.0"
            ):
                raise ValidationError("Readiness encrypted-detail linkage is invalid")


class AssignmentReview(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization, on_delete=models.PROTECT, related_name="assignment_reviews"
    )
    recipient = models.ForeignKey(
        CareRecipient, on_delete=models.PROTECT, related_name="assignment_reviews"
    )
    consent_grant = models.ForeignKey(
        ConsentGrant,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="assignment_reviews",
    )
    schema_version = models.CharField(max_length=16, default="1.0")
    candidate_workers = models.ManyToManyField(CareWorker, related_name="assignment_reviews")
    matrix_record = models.OneToOneField(
        VaultRecord,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="assignment_matrix",
    )
    decision_code = models.CharField(max_length=80, blank=True)
    decision_record = models.OneToOneField(
        VaultRecord,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="assignment_decision",
    )
    additional_training_required = models.BooleanField(default=False)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="assignment_decisions",
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def save(self, *args: Any, **kwargs: Any) -> None:
        if self.pk:
            previous_grant_id = (
                AssignmentReview.objects.filter(pk=self.pk)
                .values_list("consent_grant_id", flat=True)
                .first()
            )
            if previous_grant_id is not None and previous_grant_id != self.consent_grant_id:
                raise ValidationError("An assignment review's consent grant cannot be replaced")
        self.clean()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        if self.recipient.organization_id != self.organization_id:
            raise ValidationError("Assignment review must remain within one organization")
        if self.consent_grant_id is None:
            return
        grant = self.consent_grant
        if grant is None:
            raise ValidationError("Assignment-support consent linkage is unavailable")
        if (
            grant.organization_id != self.organization_id
            or grant.subject_uuid != self.recipient_id
            or grant.purpose != ConsentPurpose.ASSIGNMENT_SUPPORT
        ):
            raise ValidationError(
                "Assignment-support consent must match the organization, recipient, and purpose"
            )


class ObservationWindow(models.TextChoices):
    FIRST_SHIFT = "FIRST_SHIFT", "First shift"
    DAY_30 = "DAY_30", "30 days"
    DAY_90 = "DAY_90", "90 days"
    DAY_180 = "DAY_180", "180 days"


class OutcomeCategory(models.TextChoices):
    PLACEMENT_DURATION = "PLACEMENT_DURATION", "Placement duration"
    CLIENT_COMPLAINT = "CLIENT_COMPLAINT", "Client complaint"
    FAMILY_SATISFACTION = "FAMILY_SATISFACTION", "Family satisfaction"
    CAREGIVER_SATISFACTION = "CAREGIVER_SATISFACTION", "Caregiver satisfaction"
    MISSED_SHIFT = "MISSED_SHIFT", "Missed shift"
    REASSIGNMENT = "REASSIGNMENT", "Reassignment"
    SAFETY_INCIDENT = "SAFETY_INCIDENT", "Safety incident"
    SUPERVISOR_INTERVENTION = "SUPERVISOR_INTERVENTION", "Supervisor intervention"
    RETENTION = "RETENTION", "Retention"
    TRAINING_COMPLETION = "TRAINING_COMPLETION", "Training completion"
    FIRST_SHIFT_READINESS = "FIRST_SHIFT_READINESS", "First-shift readiness"
    PLACEMENT_CONTINUATION = "PLACEMENT_CONTINUATION", "Placement continuation"


class OutcomeObservation(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization, on_delete=models.PROTECT, related_name="outcomes"
    )
    assignment_uuid = models.UUIDField()
    subject_kind = models.CharField(
        max_length=32,
        choices=ConsentSubjectKind.choices,
    )
    subject_uuid = models.UUIDField()
    category = models.CharField(max_length=40, choices=OutcomeCategory.choices)
    observation_window = models.CharField(max_length=20, choices=ObservationWindow.choices)
    observed_on = models.DateField()
    purpose_code = models.CharField(max_length=80)
    authority_basis_code = models.CharField(max_length=80)
    source_code = models.CharField(max_length=80)
    source_label = models.CharField(max_length=40, choices=SourceLabel.choices)
    verification_status = models.CharField(max_length=32)
    reviewer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    consent_grant = models.ForeignKey(
        ConsentGrant,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="outcome_observations",
    )
    details_record = models.OneToOneField(
        VaultRecord, on_delete=models.PROTECT, related_name="outcome_observation"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=(
                    "organization",
                    "assignment_uuid",
                    "subject_kind",
                    "subject_uuid",
                    "category",
                    "observation_window",
                ),
                name="unique_assignment_outcome_window",
            )
        ]

    def save(self, *args: Any, **kwargs: Any) -> None:
        if self.pk:
            previous_grant_id = (
                OutcomeObservation.objects.filter(pk=self.pk)
                .values_list("consent_grant_id", flat=True)
                .first()
            )
            if previous_grant_id is not None and previous_grant_id != self.consent_grant_id:
                raise ValidationError("An outcome observation's consent grant cannot be replaced")
        self.clean()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        assignment = (
            AssignmentReview.objects.filter(
                id=self.assignment_uuid,
                organization_id=self.organization_id,
            )
            .prefetch_related("candidate_workers")
            .first()
        )
        if assignment is None:
            raise ValidationError("Outcome assignment must remain within one organization")
        if self.subject_kind == ConsentSubjectKind.CARE_RECIPIENT:
            if self.subject_uuid != assignment.recipient_id:
                raise ValidationError("Recipient-owned outcome must name the assignment recipient")
        elif self.subject_kind == ConsentSubjectKind.CARE_WORKER_CANDIDATE:
            candidate_subjects = {
                worker.user_id or worker.id for worker in assignment.candidate_workers.all()
            }
            if self.subject_uuid not in candidate_subjects:
                raise ValidationError(
                    "Candidate-owned outcome must name a candidate in the assignment"
                )
        else:
            raise ValidationError("Outcome subject type is unsupported")
        if self.consent_grant_id is None:
            return
        grant = self.consent_grant
        if grant is None:
            raise ValidationError("Outcome-follow-up consent linkage is unavailable")
        if (
            grant.organization_id != self.organization_id
            or grant.subject_kind != self.subject_kind
            or grant.subject_uuid != self.subject_uuid
            or grant.purpose != ConsentPurpose.OUTCOME_FOLLOW_UP
        ):
            raise ValidationError(
                "Outcome-follow-up consent must match the organization, owned subject, and purpose"
            )


class FairnessStudy(models.Model):
    class ApprovalState(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        REVIEW_REQUIRED = "REVIEW_REQUIRED", "Review required"
        BLOCKED = "BLOCKED", "Blocked"
        APPROVED_FOR_STUDY = "APPROVED_FOR_STUDY", "Approved for study only"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization, on_delete=models.PROTECT, related_name="fairness_studies"
    )
    validation_study_identifier = models.CharField(max_length=80)
    assessment_version = models.CharField(max_length=32)
    approval_state = models.CharField(
        max_length=24, choices=ApprovalState.choices, default=ApprovalState.DRAFT
    )
    registry_record = models.OneToOneField(
        VaultRecord, on_delete=models.PROTECT, related_name="fairness_registry"
    )
    aggregate_record = models.OneToOneField(
        VaultRecord,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="fairness_aggregate",
    )
    reviewer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
