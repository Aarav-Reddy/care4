"""Version-pinned scenario, simulation, assessment, and package metadata."""

from __future__ import annotations

import uuid
from typing import Any, cast

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from apps.care_profiles.models import (
    CareRecipient,
    CommunicationStyleProfileVersion,
    ProfileVersion,
)
from apps.governance.models import (
    ConsentCollectionType,
    ConsentGrant,
    ConsentPurpose,
    ConsentSubjectKind,
    VaultRecord,
)
from apps.organizations.models import Organization


class ScenarioSetState(models.TextChoices):
    GENERATED = "GENERATED", "Generated"
    UNDER_REVIEW = "UNDER_REVIEW", "Under review"
    PUBLISHED = "PUBLISHED", "Published"
    RETIRED = "RETIRED", "Retired"


class ScenarioSet(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization, on_delete=models.PROTECT, related_name="scenario_sets"
    )
    profile_version = models.ForeignKey(
        ProfileVersion, on_delete=models.PROTECT, related_name="scenario_sets"
    )
    consent_grant = models.ForeignKey(
        ConsentGrant,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="scenario_sets",
    )
    schema_version = models.CharField(max_length=16, default="1.0")
    ontology_version = models.CharField(max_length=32)
    rubric_version = models.CharField(max_length=32)
    policy_version = models.CharField(max_length=32, default="1.0")
    scenario_set_version = models.CharField(max_length=32, default="1.0")
    operational_mode = models.CharField(max_length=16)
    seed = models.CharField(max_length=128)
    selected_categories = models.JSONField(default=list)
    difficulty_distribution = models.JSONField(default=dict)
    state = models.CharField(
        max_length=24, choices=ScenarioSetState.choices, default=ScenarioSetState.GENERATED
    )
    compiler_digest = models.CharField(max_length=64)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="scenario_sets"
    )
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="reviewed_scenario_sets",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    published_at = models.DateTimeField(null=True, blank=True)

    def save(self, *args: Any, **kwargs: Any) -> None:
        if self.pk:
            previous_grant_id = (
                ScenarioSet.objects.filter(pk=self.pk)
                .values_list("consent_grant_id", flat=True)
                .first()
            )
            if previous_grant_id is not None and previous_grant_id != self.consent_grant_id:
                raise ValidationError("A scenario set's consent grant cannot be replaced")
        self.clean()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        if self.profile_version.organization_id != self.organization_id:
            raise ValidationError("Scenario set must remain within one organization")
        if self.consent_grant_id is None:
            return
        grant = self.consent_grant
        if grant is None:
            raise ValidationError("Scenario-use consent linkage is unavailable")
        if (
            grant.organization_id != self.organization_id
            or grant.subject_uuid != self.profile_version.recipient_id
            or grant.purpose != ConsentPurpose.SCENARIO_USE
        ):
            raise ValidationError(
                "Scenario-use consent must match the organization, recipient, and purpose"
            )


class ScenarioInstance(models.Model):
    id = models.UUIDField(primary_key=True, editable=False)
    organization = models.ForeignKey(
        Organization, on_delete=models.PROTECT, related_name="scenario_instances"
    )
    scenario_set = models.ForeignKey(
        ScenarioSet, on_delete=models.PROTECT, related_name="instances"
    )
    ordinal = models.PositiveSmallIntegerField()
    template_id = models.CharField(max_length=80)
    category = models.CharField(max_length=80)
    template_version = models.CharField(max_length=32)
    schema_version = models.CharField(max_length=16, default="1.0")
    content_record = models.OneToOneField(
        VaultRecord,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="scenario_instance",
    )

    class Meta:
        ordering = ("ordinal", "id")
        constraints = [
            models.UniqueConstraint(
                fields=("scenario_set", "ordinal"), name="unique_scenario_ordinal"
            )
        ]

    def save(self, *args: Any, **kwargs: Any) -> None:
        self.full_clean()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        if self.scenario_set.organization_id != self.organization_id:
            raise ValidationError("Scenario instance must remain within its scenario-set tenant")
        if self.content_record_id is not None:
            record = self.content_record
            if (
                record is None
                or record.organization_id != self.organization_id
                or record.object_uuid != self.id
                or record.record_type != "scenario_instance"
                or record.schema_version != self.schema_version
            ):
                raise ValidationError("Scenario instance encrypted-record linkage is invalid")


class AssessmentPlanState(models.TextChoices):
    GENERATED = "GENERATED", "Generated for review"
    PUBLISHED = "PUBLISHED", "Published"
    RETIRED = "RETIRED", "Retired"


class AssessmentPlanSnapshot(models.Model):
    """Encrypted, immutable criterion applicability snapshot for one scenario set."""

    id = models.UUIDField(primary_key=True, editable=False)
    organization = models.ForeignKey(
        Organization, on_delete=models.PROTECT, related_name="assessment_plan_snapshots"
    )
    scenario_set = models.OneToOneField(
        ScenarioSet, on_delete=models.PROTECT, related_name="assessment_plan_snapshot"
    )
    profile_version = models.ForeignKey(
        ProfileVersion, on_delete=models.PROTECT, related_name="assessment_plan_snapshots"
    )
    recipient = models.ForeignKey(
        CareRecipient, on_delete=models.PROTECT, related_name="assessment_plan_snapshots"
    )
    content_record = models.OneToOneField(
        VaultRecord, on_delete=models.PROTECT, related_name="assessment_plan_snapshot"
    )
    schema_version = models.CharField(max_length=16, default="1.0")
    plan_version = models.CharField(max_length=32, default="1.0")
    rubric_version = models.CharField(max_length=32)
    policy_version = models.CharField(max_length=32)
    generator_version = models.CharField(max_length=32)
    compiler_digest = models.CharField(max_length=64)
    plan_digest = models.CharField(max_length=64)
    state = models.CharField(
        max_length=16,
        choices=AssessmentPlanState.choices,
        default=AssessmentPlanState.GENERATED,
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="assessment_plans_created",
    )
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="assessment_plans_reviewed",
    )
    published_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def save(self, *args: Any, **kwargs: Any) -> None:
        if self.pk:
            previous = (
                AssessmentPlanSnapshot.objects.filter(pk=self.pk)
                .values(
                    "organization_id",
                    "scenario_set_id",
                    "profile_version_id",
                    "recipient_id",
                    "content_record_id",
                    "schema_version",
                    "plan_version",
                    "rubric_version",
                    "policy_version",
                    "generator_version",
                    "compiler_digest",
                    "plan_digest",
                    "created_by_id",
                )
                .first()
            )
            current = {
                "organization_id": self.organization_id,
                "scenario_set_id": self.scenario_set_id,
                "profile_version_id": self.profile_version_id,
                "recipient_id": self.recipient_id,
                "content_record_id": self.content_record_id,
                "schema_version": self.schema_version,
                "plan_version": self.plan_version,
                "rubric_version": self.rubric_version,
                "policy_version": self.policy_version,
                "generator_version": self.generator_version,
                "compiler_digest": self.compiler_digest,
                "plan_digest": self.plan_digest,
                "created_by_id": self.created_by_id,
            }
            if previous is not None and previous != current:
                raise ValidationError(
                    "Assessment-plan snapshot content and provenance are immutable"
                )
        self.full_clean()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        if (
            self.scenario_set.organization_id != self.organization_id
            or self.profile_version.organization_id != self.organization_id
            or self.recipient.organization_id != self.organization_id
            or self.scenario_set.profile_version_id != self.profile_version_id
            or self.profile_version.recipient_id != self.recipient_id
            or self.rubric_version != self.scenario_set.rubric_version
            or self.policy_version != self.scenario_set.policy_version
        ):
            raise ValidationError(
                "Assessment plan must remain within its exact tenant, recipient, profile, and set"
            )
        record = self.content_record
        if (
            record.organization_id != self.organization_id
            or record.object_uuid != self.id
            or record.record_type != "assessment_plan_snapshot"
            or record.schema_version != self.schema_version
        ):
            raise ValidationError("Assessment-plan encrypted-record linkage is invalid")
        if self.state == AssessmentPlanState.PUBLISHED:
            if self.reviewed_by_id is None or self.published_at is None:
                raise ValidationError("A published assessment plan requires accountable review")
        elif self.published_at is not None:
            raise ValidationError("Only a published assessment plan may have a publication time")


class SessionState(models.TextChoices):
    NOT_STARTED = "NOT_STARTED", "Not started"
    IN_PROGRESS = "IN_PROGRESS", "In progress"
    PAUSED = "PAUSED", "Paused"
    COMPLETED = "COMPLETED", "Completed"
    ABANDONED = "ABANDONED", "Abandoned"
    INVALIDATED = "INVALIDATED", "Invalidated"


class SessionControlAction(models.TextChoices):
    START = "START", "Start"
    PAUSE = "PAUSE", "Pause"
    RESUME = "RESUME", "Resume"
    ABANDON = "ABANDON", "Abandon"


class CandidateNoticeAcceptance(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization, on_delete=models.PROTECT, related_name="notice_acceptances"
    )
    candidate = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="notice_acceptances"
    )
    notice_version = models.CharField(max_length=32)
    accepted_at = models.DateTimeField()
    disclosure_digest = models.CharField(max_length=64)

    def save(self, *args: Any, **kwargs: Any) -> None:
        if self.pk:
            previous = (
                CandidateNoticeAcceptance.objects.filter(pk=self.pk)
                .values(
                    "organization_id",
                    "candidate_id",
                    "notice_version",
                    "accepted_at",
                    "disclosure_digest",
                )
                .first()
            )
            current = {
                "organization_id": self.organization_id,
                "candidate_id": self.candidate_id,
                "notice_version": self.notice_version,
                "accepted_at": self.accepted_at,
                "disclosure_digest": self.disclosure_digest,
            }
            if previous is not None and previous != current:
                raise ValidationError("Candidate notice acceptance is immutable")
        self.full_clean()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        if not self.candidate.memberships.filter(
            organization_id=self.organization_id,
            status="ACTIVE",
            role="CARE_WORKER",
        ).exists():
            raise ValidationError(
                "Candidate notice acceptance requires active tenant participation"
            )


class SimulationSession(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization, on_delete=models.PROTECT, related_name="simulation_sessions"
    )
    scenario_set = models.ForeignKey(ScenarioSet, on_delete=models.PROTECT, related_name="sessions")
    recipient = models.ForeignKey(
        CareRecipient, on_delete=models.PROTECT, related_name="simulation_sessions"
    )
    candidate = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="simulation_sessions"
    )
    notice_acceptance = models.ForeignKey(
        CandidateNoticeAcceptance, null=True, blank=True, on_delete=models.PROTECT
    )
    consent_grant = models.ForeignKey(ConsentGrant, on_delete=models.PROTECT)
    candidate_participation_consent_grant = models.ForeignKey(
        ConsentGrant,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="simulation_participation_bindings",
    )
    assessment_retention_consent_grant = models.ForeignKey(
        ConsentGrant,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="simulation_retention_bindings",
    )
    state = models.CharField(
        max_length=24, choices=SessionState.choices, default=SessionState.NOT_STARTED
    )
    current_ordinal = models.PositiveSmallIntegerField(default=1)
    engine_state = models.CharField(max_length=80, default="")
    revision = models.PositiveIntegerField(default=0)
    accommodation_requested = models.BooleanField(default=False)
    accommodation_record = models.OneToOneField(
        VaultRecord,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="simulation_accommodation",
    )
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("notice_acceptance",),
                condition=models.Q(notice_acceptance__isnull=False),
                name="unique_notice_acceptance_session",
            )
        ]

    def save(self, *args: Any, **kwargs: Any) -> None:
        if self.pk:
            previous = (
                SimulationSession.objects.filter(pk=self.pk)
                .values(
                    "consent_grant_id",
                    "candidate_participation_consent_grant_id",
                    "assessment_retention_consent_grant_id",
                )
                .first()
            )
            if previous is not None and previous["consent_grant_id"] != self.consent_grant_id:
                raise ValidationError("A simulation session's consent grant cannot be replaced")
            if (
                previous is not None
                and previous["candidate_participation_consent_grant_id"] is not None
                and previous["candidate_participation_consent_grant_id"]
                != self.candidate_participation_consent_grant_id
            ):
                raise ValidationError(
                    "A simulation session's candidate-participation grant cannot be replaced"
                )
            if (
                previous is not None
                and previous["assessment_retention_consent_grant_id"] is not None
                and previous["assessment_retention_consent_grant_id"]
                != self.assessment_retention_consent_grant_id
            ):
                raise ValidationError(
                    "A simulation session's assessment-retention grant cannot be replaced"
                )
        self.clean()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        if (
            self.scenario_set.organization_id != self.organization_id
            or self.recipient.organization_id != self.organization_id
            or self.scenario_set.profile_version.recipient_id != self.recipient_id
        ):
            raise ValidationError("Simulation session must remain within one tenant and recipient")
        grant = self.consent_grant
        if (
            grant.organization_id != self.organization_id
            or grant.subject_uuid != self.recipient_id
            or grant.purpose != ConsentPurpose.SIMULATION
        ):
            raise ValidationError(
                "Simulation consent must match the organization, recipient, and purpose"
            )
        if self.notice_acceptance_id is not None:
            acceptance = self.notice_acceptance
            if (
                acceptance is None
                or acceptance.organization_id != self.organization_id
                or acceptance.candidate_id != self.candidate_id
            ):
                raise ValidationError("Candidate notice acceptance linkage is invalid")
        if self.candidate_participation_consent_grant_id is not None:
            participation_grant = self.candidate_participation_consent_grant
            if (
                participation_grant is None
                or participation_grant.organization_id != self.organization_id
                or participation_grant.subject_uuid != self.candidate_id
                or participation_grant.purpose != ConsentPurpose.CANDIDATE_PARTICIPATION
            ):
                raise ValidationError(
                    "Candidate-participation consent must match the candidate and organization"
                )
        if self.assessment_retention_consent_grant_id is not None:
            retention_grant = self.assessment_retention_consent_grant
            if (
                retention_grant is None
                or retention_grant.organization_id != self.organization_id
                or retention_grant.subject_uuid != self.candidate_id
                or retention_grant.purpose != ConsentPurpose.ASSESSMENT_RETENTION
            ):
                raise ValidationError(
                    "Assessment-retention consent must match the candidate and organization"
                )
        if self.accommodation_record_id is not None:
            record = self.accommodation_record
            if (
                record is None
                or record.organization_id != self.organization_id
                or record.object_uuid != self.id
                or record.record_type != "simulation_accommodation"
                or record.schema_version != "1.0"
            ):
                raise ValidationError("Simulation accommodation linkage is invalid")


class SimulationSessionControlRequest(models.Model):
    """Immutable idempotency evidence for candidate-controlled session transitions."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization,
        on_delete=models.PROTECT,
        related_name="simulation_control_requests",
    )
    session = models.ForeignKey(
        SimulationSession,
        on_delete=models.PROTECT,
        related_name="control_requests",
    )
    candidate = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="simulation_control_requests",
    )
    action = models.CharField(max_length=16, choices=SessionControlAction.choices)
    request_token = models.UUIDField()
    expected_revision = models.PositiveIntegerField()
    expected_state = models.CharField(max_length=24, choices=SessionState.choices)
    resulting_revision = models.PositiveIntegerField()
    resulting_state = models.CharField(max_length=24, choices=SessionState.choices)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("session_id", "resulting_revision", "id")
        constraints = [
            models.UniqueConstraint(
                fields=("session", "request_token"),
                name="unique_session_control_request_token",
            ),
            models.UniqueConstraint(
                fields=("session", "resulting_revision"),
                name="unique_session_control_result_revision",
            ),
            models.CheckConstraint(
                condition=models.Q(
                    resulting_revision=models.F("expected_revision") + 1,
                ),
                name="session_control_advances_one_revision",
            ),
        ]

    def save(self, *args: Any, **kwargs: Any) -> None:
        if self.pk:
            previous = (
                SimulationSessionControlRequest.objects.filter(pk=self.pk)
                .values(
                    "organization_id",
                    "session_id",
                    "candidate_id",
                    "action",
                    "request_token",
                    "expected_revision",
                    "expected_state",
                    "resulting_revision",
                    "resulting_state",
                )
                .first()
            )
            current = {
                "organization_id": self.organization_id,
                "session_id": self.session_id,
                "candidate_id": self.candidate_id,
                "action": self.action,
                "request_token": self.request_token,
                "expected_revision": self.expected_revision,
                "expected_state": self.expected_state,
                "resulting_revision": self.resulting_revision,
                "resulting_state": self.resulting_state,
            }
            if previous is not None and previous != current:
                raise ValidationError("Simulation control request metadata is immutable")
        self.full_clean()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        if (
            self.session.organization_id != self.organization_id
            or self.session.candidate_id != self.candidate_id
        ):
            raise ValidationError(
                "Simulation control request must match its exact tenant and candidate"
            )
        if self.resulting_revision != self.expected_revision + 1:
            raise ValidationError("Simulation control request must advance exactly one revision")
        allowed_state_pairs: dict[str, frozenset[tuple[str, str]]] = {
            SessionControlAction.START: frozenset(
                {
                    (SessionState.NOT_STARTED, SessionState.IN_PROGRESS),
                }
            ),
            SessionControlAction.PAUSE: frozenset(
                {
                    (SessionState.IN_PROGRESS, SessionState.PAUSED),
                }
            ),
            SessionControlAction.RESUME: frozenset(
                {
                    (SessionState.PAUSED, SessionState.IN_PROGRESS),
                }
            ),
            SessionControlAction.ABANDON: frozenset(
                {
                    (SessionState.NOT_STARTED, SessionState.ABANDONED),
                    (SessionState.IN_PROGRESS, SessionState.ABANDONED),
                    (SessionState.PAUSED, SessionState.ABANDONED),
                }
            ),
        }
        if (self.expected_state, self.resulting_state) not in allowed_state_pairs.get(
            self.action,
            frozenset(),
        ):
            raise ValidationError("Simulation control request state transition is invalid")


class SyntheticUtterancePlanState(models.TextChoices):
    CURRENT = "CURRENT", "Current"
    STALE = "STALE", "Stale"
    REVOKED = "REVOKED", "Revoked"


class SyntheticUtterancePlan(models.Model):
    """Encrypted deterministic presentation artifact with no assessment authority."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization,
        on_delete=models.PROTECT,
        related_name="synthetic_utterance_plans",
    )
    session = models.ForeignKey(
        SimulationSession,
        on_delete=models.PROTECT,
        related_name="synthetic_utterance_plans",
    )
    scenario_instance = models.ForeignKey(
        ScenarioInstance,
        on_delete=models.PROTECT,
        related_name="synthetic_utterance_plans",
    )
    communication_style_version = models.ForeignKey(
        CommunicationStyleProfileVersion,
        on_delete=models.PROTECT,
        related_name="synthetic_utterance_plans",
    )
    schema_version = models.CharField(max_length=16, default="2.0")
    policy_version = models.CharField(max_length=32)
    derivation_id = models.CharField(max_length=64)
    selected_variant_id = models.CharField(max_length=80, blank=True, default="")
    selected_variant_version = models.CharField(max_length=32, blank=True, default="")
    catalog_version = models.CharField(max_length=32, blank=True)
    base_dialogue_digest = models.CharField(max_length=64, blank=True)
    rendered_dialogue_digest = models.CharField(max_length=64, blank=True)
    fallback_reason = models.CharField(max_length=80, blank=True)
    content_record = models.OneToOneField(
        VaultRecord,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="synthetic_utterance_plan",
    )
    state = models.CharField(
        max_length=16,
        choices=SyntheticUtterancePlanState.choices,
        default=SyntheticUtterancePlanState.CURRENT,
    )
    stale_reason_code = models.CharField(max_length=80, blank=True)
    presentation_only = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("session_id", "scenario_instance_id", "created_at")
        constraints = [
            models.UniqueConstraint(
                fields=("session", "scenario_instance", "derivation_id"),
                name="unique_session_utterance_derivation",
            )
        ]

    def save(self, *args: Any, **kwargs: Any) -> None:
        if self.pk:
            previous = (
                SyntheticUtterancePlan.objects.filter(pk=self.pk)
                .values(
                    "organization_id",
                    "session_id",
                    "scenario_instance_id",
                    "communication_style_version_id",
                    "content_record_id",
                    "derivation_id",
                    "policy_version",
                    "selected_variant_id",
                    "selected_variant_version",
                    "catalog_version",
                    "base_dialogue_digest",
                    "rendered_dialogue_digest",
                    "fallback_reason",
                )
                .first()
            )
            if previous is not None:
                if (
                    previous["organization_id"] != self.organization_id
                    or previous["session_id"] != self.session_id
                    or previous["scenario_instance_id"] != self.scenario_instance_id
                    or previous["communication_style_version_id"]
                    != self.communication_style_version_id
                    or previous["content_record_id"] != self.content_record_id
                    or previous["derivation_id"] != self.derivation_id
                    or previous["policy_version"] != self.policy_version
                    or previous["selected_variant_id"] != self.selected_variant_id
                    or previous["selected_variant_version"] != self.selected_variant_version
                    or previous["catalog_version"] != self.catalog_version
                    or previous["base_dialogue_digest"] != self.base_dialogue_digest
                    or previous["rendered_dialogue_digest"] != self.rendered_dialogue_digest
                    or previous["fallback_reason"] != self.fallback_reason
                ):
                    raise ValidationError(
                        "Synthetic utterance-plan derivation metadata is immutable"
                    )
        self.full_clean()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        style = self.communication_style_version
        if (
            self.session.organization_id != self.organization_id
            or self.scenario_instance.organization_id != self.organization_id
            or style.organization_id != self.organization_id
            or self.scenario_instance.scenario_set_id != self.session.scenario_set_id
            or style.source_profile_version_id != self.session.scenario_set.profile_version_id
            or style.style_profile.recipient_id != self.session.recipient_id
        ):
            raise ValidationError(
                "Synthetic utterance plan must remain within its exact tenant, "
                "session, recipient, profile, and scenario"
            )
        if not self.presentation_only:
            raise ValidationError("Synthetic utterance plans are presentation-only")
        if self.schema_version == "2.0":
            has_variant = bool(self.selected_variant_id and self.selected_variant_version)
            has_partial_variant = bool(self.selected_variant_id) != bool(
                self.selected_variant_version
            )
            if (
                has_partial_variant
                or not self.catalog_version
                or len(self.base_dialogue_digest) != 64
                or len(self.rendered_dialogue_digest) != 64
                or (has_variant and self.fallback_reason)
                or (not has_variant and not self.fallback_reason)
            ):
                raise ValidationError(
                    "Synthetic utterance-plan version 2 presentation metadata is invalid"
                )
        if self.content_record_id is None:
            if self.state != SyntheticUtterancePlanState.REVOKED:
                raise ValidationError(
                    "Only a revoked synthetic utterance plan may have erased content"
                )
        elif self.state == SyntheticUtterancePlanState.REVOKED:
            raise ValidationError("A revoked synthetic utterance plan must not retain content")
        else:
            record = self.content_record
            if (
                record is None
                or record.organization_id != self.organization_id
                or record.object_uuid != self.id
                or record.record_type != "synthetic_utterance_plan"
                or record.schema_version != self.schema_version
            ):
                raise ValidationError(
                    "Synthetic utterance-plan encrypted-record linkage is invalid"
                )


class SimulationTurn(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization, on_delete=models.PROTECT, related_name="simulation_turns"
    )
    session = models.ForeignKey(SimulationSession, on_delete=models.PROTECT, related_name="turns")
    scenario_instance = models.ForeignKey(
        ScenarioInstance, on_delete=models.PROTECT, related_name="turns"
    )
    sequence = models.PositiveSmallIntegerField()
    request_token = models.UUIDField()
    response_record = models.OneToOneField(
        VaultRecord,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="simulation_response",
    )
    rationale_record = models.OneToOneField(
        VaultRecord,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="simulation_rationale",
    )
    dialogue_record = models.OneToOneField(
        VaultRecord,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="simulation_dialogue",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("sequence", "id")
        constraints = [
            models.UniqueConstraint(fields=("session", "sequence"), name="unique_turn_sequence"),
            models.UniqueConstraint(
                fields=("session", "request_token"), name="unique_turn_request_token"
            ),
        ]

    def save(self, *args: Any, **kwargs: Any) -> None:
        self.full_clean()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        if (
            self.session.organization_id != self.organization_id
            or self.scenario_instance.organization_id != self.organization_id
            or self.scenario_instance.scenario_set_id != self.session.scenario_set_id
        ):
            raise ValidationError(
                "Simulation turn must remain within its exact tenant, session, and scenario set"
            )
        for record, record_type in (
            (self.response_record, "simulation_turn_response"),
            (self.rationale_record, "candidate_rationale"),
            (self.dialogue_record, "synthetic_dialogue"),
        ):
            if record is not None and (
                record.organization_id != self.organization_id
                or record.object_uuid != self.id
                or record.record_type != record_type
                or record.schema_version != "1.0"
            ):
                raise ValidationError("Simulation turn encrypted-record linkage is invalid")


class AssessmentState(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    REVIEW_PENDING = "REVIEW_PENDING", "Review pending"
    FINALIZED = "FINALIZED", "Finalized"
    APPEALED = "APPEALED", "Appealed"
    AMENDED = "AMENDED", "Amended"
    SUSTAINED = "SUSTAINED", "Sustained"
    VOIDED = "VOIDED", "Voided"


class SecondReviewDecision(models.TextChoices):
    CONFIRMED = "CONFIRMED", "Confirmed"
    DISAGREED = "DISAGREED", "Disagreed"


class Assessment(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization, on_delete=models.PROTECT, related_name="assessments"
    )
    session = models.OneToOneField(
        SimulationSession, on_delete=models.PROTECT, related_name="assessment"
    )
    retention_consent_grant = models.ForeignKey(
        ConsentGrant,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="retained_assessments",
    )
    assessment_plan = models.ForeignKey(
        AssessmentPlanSnapshot,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="assessments",
    )
    rubric_version = models.CharField(max_length=32)
    state = models.CharField(
        max_length=24, choices=AssessmentState.choices, default=AssessmentState.DRAFT
    )
    critical_review_required = models.BooleanField(default=False)
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="assessments_reviewed",
    )
    second_reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="second_assessments_reviewed",
    )
    reviewer_acknowledged_limitations = models.BooleanField(default=False)
    second_reviewer_acknowledged_limitations = models.BooleanField(default=False)
    second_review_decision = models.CharField(
        max_length=16,
        choices=SecondReviewDecision.choices,
        blank=True,
    )
    second_reviewed_at = models.DateTimeField(null=True, blank=True)
    human_review_outcome = models.CharField(max_length=80, blank=True)
    finalized_at = models.DateTimeField(null=True, blank=True)
    amendment_number = models.PositiveSmallIntegerField(default=0)
    result_version = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def save(self, *args: Any, **kwargs: Any) -> None:
        if self.pk:
            previous_grant_id = (
                Assessment.objects.filter(pk=self.pk)
                .values_list("retention_consent_grant_id", flat=True)
                .first()
            )
            if (
                previous_grant_id is not None
                and previous_grant_id != self.retention_consent_grant_id
            ):
                raise ValidationError("An assessment's retention consent grant cannot be replaced")
        self.clean()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        if self.session.organization_id != self.organization_id:
            raise ValidationError("Assessment and simulation must remain in one organization")
        if self.retention_consent_grant_id is not None:
            grant = self.retention_consent_grant
            if (
                grant is None
                or grant.organization_id != self.organization_id
                or grant.subject_uuid != self.session.candidate_id
                or grant.purpose != ConsentPurpose.ASSESSMENT_RETENTION
            ):
                raise ValidationError(
                    "Assessment-retention consent must match the tenant, candidate, and purpose"
                )
        if self.assessment_plan_id is not None:
            plan = self.assessment_plan
            if (
                plan is None
                or plan.organization_id != self.organization_id
                or plan.scenario_set_id != self.session.scenario_set_id
                or plan.recipient_id != self.session.recipient_id
                or plan.rubric_version != self.rubric_version
            ):
                raise ValidationError(
                    "Assessment plan must match the exact tenant, recipient, "
                    "scenario set, and rubric"
                )


class CriterionFinding(models.TextChoices):
    DEMONSTRATED = "DEMONSTRATED", "Demonstrated"
    PARTIAL = "PARTIALLY_DEMONSTRATED", "Partially demonstrated"
    NOT_DEMONSTRATED = "NOT_DEMONSTRATED", "Not demonstrated"
    NOT_OBSERVABLE = "NOT_OBSERVABLE", "Not observable"
    REVIEW_REQUIRED = "REVIEW_REQUIRED", "Review required"


class AssessmentFinding(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization, on_delete=models.PROTECT, related_name="assessment_findings"
    )
    assessment = models.ForeignKey(Assessment, on_delete=models.PROTECT, related_name="findings")
    criterion_code = models.CharField(max_length=80)
    rubric_version = models.CharField(max_length=32)
    finding = models.CharField(max_length=32, choices=CriterionFinding.choices)
    turn = models.ForeignKey(
        SimulationTurn, on_delete=models.PROTECT, related_name="assessment_findings"
    )
    reviewer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    evidence_record = models.OneToOneField(
        VaultRecord, on_delete=models.PROTECT, related_name="assessment_finding"
    )
    critical_flag = models.BooleanField(default=False)
    reviewed_at = models.DateTimeField()
    amendment_number = models.PositiveSmallIntegerField(default=0)
    origin = models.CharField(
        max_length=32,
        choices=(
            ("HUMAN_AUTHORED", "Human authored"),
            ("SYSTEM_DRAFT_ACCEPTED", "System draft accepted by a human"),
            ("SYSTEM_DRAFT_AMENDED", "System draft amended by a human"),
        ),
        default="HUMAN_AUTHORED",
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("assessment", "criterion_code", "amendment_number"),
                name="unique_assessment_criterion_amendment",
            )
        ]

    def save(self, *args: Any, **kwargs: Any) -> None:
        self.full_clean()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        if (
            self.assessment.organization_id != self.organization_id
            or self.turn.organization_id != self.organization_id
            or self.turn.session_id != self.assessment.session_id
            or self.rubric_version != self.assessment.rubric_version
        ):
            raise ValidationError(
                "Assessment finding must remain within its exact tenant, session, and rubric"
            )
        record = self.evidence_record
        if (
            record.organization_id != self.organization_id
            or record.object_uuid != self.id
            or record.record_type != "assessment_evidence"
            or record.schema_version != "1.0"
        ):
            raise ValidationError("Assessment-finding encrypted-record linkage is invalid")


class SystemDraftDisposition(models.TextChoices):
    PENDING = "PENDING", "Pending human review"
    ACCEPTED = "ACCEPTED", "Accepted by a human"
    AMENDED = "AMENDED", "Amended by a human"
    DISMISSED = "DISMISSED", "Dismissed by a human"
    VOIDED = "VOIDED", "Voided"


class SystemDraftObservation(models.Model):
    """A deterministic evidence pointer, never an automatic criterion finding."""

    id = models.UUIDField(primary_key=True, editable=False)
    organization = models.ForeignKey(
        Organization, on_delete=models.PROTECT, related_name="system_draft_observations"
    )
    assessment = models.ForeignKey(
        Assessment, on_delete=models.PROTECT, related_name="system_draft_observations"
    )
    turn = models.ForeignKey(
        SimulationTurn, on_delete=models.PROTECT, related_name="system_draft_observations"
    )
    criterion_code = models.CharField(max_length=80)
    rubric_version = models.CharField(max_length=32)
    generator_version = models.CharField(max_length=32)
    rule_version = models.CharField(max_length=32)
    reason_code = models.CharField(max_length=80)
    draft_record = models.OneToOneField(
        VaultRecord, on_delete=models.PROTECT, related_name="system_draft_observation"
    )
    disposition = models.CharField(
        max_length=16,
        choices=SystemDraftDisposition.choices,
        default=SystemDraftDisposition.PENDING,
    )
    disposition_record = models.OneToOneField(
        VaultRecord,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="system_draft_disposition",
    )
    disposition_actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="system_draft_dispositions",
    )
    disposed_at = models.DateTimeField(null=True, blank=True)
    resulting_finding = models.OneToOneField(
        AssessmentFinding,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="source_system_draft",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("criterion_code", "id")
        constraints = [
            models.UniqueConstraint(
                fields=("assessment", "criterion_code", "rule_version"),
                name="unique_system_draft_criterion_rule",
            )
        ]

    def save(self, *args: Any, **kwargs: Any) -> None:
        if self.pk:
            previous = (
                SystemDraftObservation.objects.filter(pk=self.pk)
                .values(
                    "organization_id",
                    "assessment_id",
                    "turn_id",
                    "criterion_code",
                    "rubric_version",
                    "generator_version",
                    "rule_version",
                    "reason_code",
                    "draft_record_id",
                    "disposition",
                )
                .first()
            )
            if previous is not None:
                immutable = {key: value for key, value in previous.items() if key != "disposition"}
                current = {
                    "organization_id": self.organization_id,
                    "assessment_id": self.assessment_id,
                    "turn_id": self.turn_id,
                    "criterion_code": self.criterion_code,
                    "rubric_version": self.rubric_version,
                    "generator_version": self.generator_version,
                    "rule_version": self.rule_version,
                    "reason_code": self.reason_code,
                    "draft_record_id": self.draft_record_id,
                }
                if immutable != current:
                    raise ValidationError("System-draft source and rule metadata are immutable")
                if previous["disposition"] != SystemDraftDisposition.PENDING and (
                    previous["disposition"] != self.disposition
                ):
                    raise ValidationError("A completed system-draft disposition is immutable")
        self.full_clean()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        if (
            self.assessment.organization_id != self.organization_id
            or self.turn.organization_id != self.organization_id
            or self.turn.session_id != self.assessment.session_id
            or self.rubric_version != self.assessment.rubric_version
        ):
            raise ValidationError(
                "System draft must remain within its exact tenant, assessment, turn, and rubric"
            )
        if (
            self.draft_record.organization_id != self.organization_id
            or self.draft_record.object_uuid != self.id
            or self.draft_record.record_type != "system_draft_observation"
            or self.draft_record.schema_version != "1.0"
        ):
            raise ValidationError("System-draft encrypted-record linkage is invalid")
        pending = self.disposition == SystemDraftDisposition.PENDING
        disposition_fields = (
            self.disposition_record_id,
            self.disposition_actor_id,
            self.disposed_at,
        )
        if pending and any(value is not None for value in disposition_fields):
            raise ValidationError("A pending system draft cannot have disposition metadata")
        if not pending and self.disposition != SystemDraftDisposition.VOIDED:
            if any(value is None for value in disposition_fields):
                raise ValidationError(
                    "A completed system draft requires human disposition metadata"
                )
            record = self.disposition_record
            if (
                record is None
                or record.organization_id != self.organization_id
                or record.object_uuid != self.id
                or record.record_type != "system_draft_disposition"
                or record.schema_version != "1.0"
            ):
                raise ValidationError("System-draft disposition linkage is invalid")
        if self.resulting_finding_id is not None:
            finding = self.resulting_finding
            if (
                finding is None
                or finding.assessment_id != self.assessment_id
                or finding.turn_id != self.turn_id
                or finding.criterion_code != self.criterion_code
            ):
                raise ValidationError("System-draft resulting finding linkage is invalid")
        if (
            self.disposition
            in {
                SystemDraftDisposition.ACCEPTED,
                SystemDraftDisposition.AMENDED,
            }
            and self.resulting_finding_id is None
        ):
            raise ValidationError("An accepted or amended system draft requires a human finding")
        if self.disposition == SystemDraftDisposition.DISMISSED and self.resulting_finding_id:
            raise ValidationError("A dismissed system draft cannot create a finding")


class ReconciliationState(models.TextChoices):
    OPEN = "OPEN", "Reconciliation required"
    RESOLVED = "RESOLVED", "Reconciled by a human"


class AssessmentReconciliation(models.Model):
    id = models.UUIDField(primary_key=True, editable=False)
    organization = models.ForeignKey(
        Organization, on_delete=models.PROTECT, related_name="assessment_reconciliations"
    )
    assessment = models.OneToOneField(
        Assessment, on_delete=models.PROTECT, related_name="reconciliation"
    )
    state = models.CharField(
        max_length=16, choices=ReconciliationState.choices, default=ReconciliationState.OPEN
    )
    opened_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="assessment_reconciliations_opened",
    )
    opened_at = models.DateTimeField()
    resolved_outcome = models.CharField(max_length=80, blank=True)
    resolution_record = models.OneToOneField(
        VaultRecord,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="assessment_reconciliation",
    )
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="assessment_reconciliations_resolved",
    )
    resolved_at = models.DateTimeField(null=True, blank=True)

    def save(self, *args: Any, **kwargs: Any) -> None:
        if self.pk:
            previous = (
                AssessmentReconciliation.objects.filter(pk=self.pk)
                .values(
                    "organization_id",
                    "assessment_id",
                    "state",
                    "opened_by_id",
                    "opened_at",
                    "resolved_outcome",
                    "resolution_record_id",
                    "resolved_by_id",
                    "resolved_at",
                )
                .first()
            )
            if previous is not None:
                if (
                    previous["organization_id"] != self.organization_id
                    or previous["assessment_id"] != self.assessment_id
                    or previous["opened_by_id"] != self.opened_by_id
                    or previous["opened_at"] != self.opened_at
                ):
                    raise ValidationError("Assessment-reconciliation provenance is immutable")
                if previous["state"] == ReconciliationState.RESOLVED and previous != {
                    "organization_id": self.organization_id,
                    "assessment_id": self.assessment_id,
                    "state": self.state,
                    "opened_by_id": self.opened_by_id,
                    "opened_at": self.opened_at,
                    "resolved_outcome": self.resolved_outcome,
                    "resolution_record_id": self.resolution_record_id,
                    "resolved_by_id": self.resolved_by_id,
                    "resolved_at": self.resolved_at,
                }:
                    raise ValidationError("A completed reconciliation is immutable")
        self.full_clean()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        if self.assessment.organization_id != self.organization_id:
            raise ValidationError("Assessment reconciliation must remain within one tenant")
        if self.state == ReconciliationState.OPEN:
            if any(
                (
                    self.resolved_outcome,
                    self.resolution_record_id,
                    self.resolved_by_id,
                    self.resolved_at,
                )
            ):
                raise ValidationError("An open reconciliation cannot have resolution metadata")
        else:
            if (
                not self.resolved_outcome
                or self.resolution_record_id is None
                or self.resolved_by_id is None
                or self.resolved_at is None
            ):
                raise ValidationError("A resolved reconciliation requires accountable resolution")
            record = self.resolution_record
            if (
                record is None
                or record.organization_id != self.organization_id
                or record.object_uuid != self.id
                or record.record_type != "assessment_reconciliation"
                or record.schema_version != "1.0"
            ):
                raise ValidationError(
                    "Assessment-reconciliation encrypted-record linkage is invalid"
                )


class AppealState(models.TextChoices):
    SUBMITTED = "SUBMITTED", "Submitted"
    UNDER_REVIEW = "UNDER_REVIEW", "Under review"
    AMENDED = "AMENDED", "Amended"
    SUSTAINED = "SUSTAINED", "Sustained"
    CLOSED = "CLOSED", "Closed"


class AssessmentAppeal(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization, on_delete=models.PROTECT, related_name="assessment_appeals"
    )
    assessment = models.ForeignKey(Assessment, on_delete=models.PROTECT, related_name="appeals")
    candidate = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    state = models.CharField(
        max_length=24, choices=AppealState.choices, default=AppealState.SUBMITTED
    )
    request_record = models.OneToOneField(
        VaultRecord, on_delete=models.PROTECT, related_name="appeal_request"
    )
    response_record = models.OneToOneField(
        VaultRecord,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="appeal_response",
    )
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="appeals_reviewed",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


class SignedPackageState(models.TextChoices):
    LEGACY_UNCLASSIFIED = "LEGACY_UNCLASSIFIED", "Legacy package; current basis unavailable"
    CURRENT = "CURRENT", "Current"
    SUPERSEDED = "SUPERSEDED", "Superseded"
    VOIDED = "VOIDED", "Voided"


class SignedAssessmentPackage(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization, on_delete=models.PROTECT, related_name="assessment_packages"
    )
    assessment = models.ForeignKey(
        Assessment, on_delete=models.PROTECT, related_name="signed_packages"
    )
    schema_version = models.CharField(max_length=16, default="2.0")
    package_record = models.OneToOneField(
        VaultRecord, on_delete=models.PROTECT, related_name="signed_assessment_package"
    )
    signing_key_version = models.PositiveIntegerField()
    signature_algorithm = models.CharField(max_length=32, default="Ed25519")
    content_digest = models.CharField(max_length=64)
    signature = models.BinaryField(max_length=64)
    assessment_result_version = models.PositiveIntegerField(null=True, blank=True)
    state = models.CharField(
        max_length=24,
        choices=SignedPackageState.choices,
        default=SignedPackageState.CURRENT,
    )
    supersedes = models.OneToOneField(
        "self",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="superseded_by",
    )
    superseded_at = models.DateTimeField(null=True, blank=True)
    verified_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("assessment", "assessment_result_version"),
                condition=models.Q(assessment_result_version__isnull=False),
                name="unique_package_assessment_result_version",
            ),
            models.UniqueConstraint(
                fields=("assessment",),
                condition=models.Q(state=SignedPackageState.CURRENT),
                name="unique_current_assessment_package",
            ),
        ]

    def save(self, *args: Any, **kwargs: Any) -> None:
        if self.pk:
            previous = (
                SignedAssessmentPackage.objects.filter(pk=self.pk)
                .values(
                    "organization_id",
                    "assessment_id",
                    "schema_version",
                    "package_record_id",
                    "signing_key_version",
                    "signature_algorithm",
                    "content_digest",
                    "signature",
                    "assessment_result_version",
                    "supersedes_id",
                )
                .first()
            )
            current = {
                "organization_id": self.organization_id,
                "assessment_id": self.assessment_id,
                "schema_version": self.schema_version,
                "package_record_id": self.package_record_id,
                "signing_key_version": self.signing_key_version,
                "signature_algorithm": self.signature_algorithm,
                "content_digest": self.content_digest,
                "signature": self.signature,
                "assessment_result_version": self.assessment_result_version,
                "supersedes_id": self.supersedes_id,
            }
            if previous is not None and previous != current:
                raise ValidationError("Signed package content and version basis are immutable")
        self.full_clean()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        if self.assessment.organization_id != self.organization_id:
            raise ValidationError("Signed package and assessment must remain in one tenant")
        record = self.package_record
        if (
            record.organization_id != self.organization_id
            or record.object_uuid != self.id
            or record.record_type != "signed_assessment_package"
            or record.schema_version != self.schema_version
        ):
            raise ValidationError("Signed-package encrypted-record linkage is invalid")
        if self.state == SignedPackageState.LEGACY_UNCLASSIFIED:
            if self.assessment_result_version is not None:
                raise ValidationError("A legacy package cannot claim a current result version")
        elif self.assessment_result_version is None:
            raise ValidationError("A classified package requires an assessment result version")
        if (
            self.state == SignedPackageState.CURRENT
            and self.assessment_result_version != self.assessment.result_version
        ):
            raise ValidationError("A current package must match the current assessment version")
        if self.state == SignedPackageState.SUPERSEDED and self.superseded_at is None:
            raise ValidationError("A superseded package requires a supersession time")
        if self.state != SignedPackageState.SUPERSEDED and self.superseded_at is not None:
            raise ValidationError("Only a superseded package may have a supersession time")
        if self.supersedes_id is not None:
            prior = self.supersedes
            if (
                prior is None
                or prior.assessment_id != self.assessment_id
                or prior.organization_id != self.organization_id
                or prior.assessment_result_version is None
                or self.assessment_result_version is None
                or prior.assessment_result_version >= self.assessment_result_version
            ):
                raise ValidationError(
                    "Package supersession must link an older version of one result"
                )


class RecipientResultShareState(models.TextChoices):
    CURRENT = "CURRENT", "Available"
    STALE = "STALE", "Unavailable"


class RecipientResultShare(models.Model):
    """A consent-bound, encrypted, least-data result made available in Care4."""

    id = models.UUIDField(primary_key=True, editable=False)
    organization = models.ForeignKey(
        Organization,
        on_delete=models.PROTECT,
        related_name="recipient_result_shares",
    )
    recipient = models.ForeignKey(
        CareRecipient,
        on_delete=models.PROTECT,
        related_name="result_shares",
    )
    candidate = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="recipient_result_shares",
    )
    assessment = models.ForeignKey(
        Assessment,
        on_delete=models.PROTECT,
        related_name="recipient_result_shares",
    )
    package = models.ForeignKey(
        SignedAssessmentPackage,
        on_delete=models.PROTECT,
        related_name="recipient_result_shares",
    )
    recipient_consent_grant = models.ForeignKey(
        ConsentGrant,
        on_delete=models.PROTECT,
        related_name="recipient_result_shares_as_recipient",
    )
    candidate_consent_grant = models.ForeignKey(
        ConsentGrant,
        on_delete=models.PROTECT,
        related_name="recipient_result_shares_as_candidate",
    )
    summary_record = models.OneToOneField(
        VaultRecord,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="recipient_result_share",
    )
    schema_version = models.CharField(max_length=16, default="1.0")
    assessment_result_version = models.PositiveIntegerField()
    notice_version = models.CharField(max_length=32)
    notice_disclosure_digest = models.CharField(max_length=64)
    state = models.CharField(
        max_length=16,
        choices=RecipientResultShareState.choices,
        default=RecipientResultShareState.CURRENT,
    )
    stale_reason_code = models.CharField(max_length=64, blank=True)
    published_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="recipient_result_shares_published",
    )
    published_at = models.DateTimeField()
    staled_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("recipient__display_code", "candidate_id", "-published_at", "id")
        constraints = [
            models.UniqueConstraint(
                fields=(
                    "package",
                    "recipient_consent_grant",
                    "candidate_consent_grant",
                ),
                name="unique_result_share_consent_basis",
            ),
            models.UniqueConstraint(
                fields=("assessment",),
                condition=models.Q(state=RecipientResultShareState.CURRENT),
                name="unique_current_recipient_result_share",
            ),
        ]

    def save(self, *args: Any, **kwargs: Any) -> None:
        if self.pk:
            previous_row = (
                RecipientResultShare.objects.filter(pk=self.pk)
                .values(
                    "organization_id",
                    "recipient_id",
                    "candidate_id",
                    "assessment_id",
                    "package_id",
                    "recipient_consent_grant_id",
                    "candidate_consent_grant_id",
                    "summary_record_id",
                    "schema_version",
                    "assessment_result_version",
                    "notice_version",
                    "notice_disclosure_digest",
                    "published_by_id",
                    "published_at",
                    "state",
                )
                .first()
            )
            previous = cast(dict[str, Any] | None, previous_row)
            if previous is not None:
                mutable = {"state", "summary_record_id"}
                current = {
                    "organization_id": self.organization_id,
                    "recipient_id": self.recipient_id,
                    "candidate_id": self.candidate_id,
                    "assessment_id": self.assessment_id,
                    "package_id": self.package_id,
                    "recipient_consent_grant_id": self.recipient_consent_grant_id,
                    "candidate_consent_grant_id": self.candidate_consent_grant_id,
                    "summary_record_id": self.summary_record_id,
                    "schema_version": self.schema_version,
                    "assessment_result_version": self.assessment_result_version,
                    "notice_version": self.notice_version,
                    "notice_disclosure_digest": self.notice_disclosure_digest,
                    "published_by_id": self.published_by_id,
                    "published_at": self.published_at,
                    "state": self.state,
                }
                if any(previous[key] != current[key] for key in current if key not in mutable):
                    raise ValidationError(
                        "A recipient result share's publication basis is immutable"
                    )
                if (
                    previous["summary_record_id"] != self.summary_record_id
                    and self.summary_record_id is not None
                ):
                    raise ValidationError(
                        "Recipient result encrypted content cannot be replaced or restored"
                    )
                if (
                    previous["state"] == RecipientResultShareState.STALE
                    and self.state != RecipientResultShareState.STALE
                ):
                    raise ValidationError(
                        "An unavailable recipient result share cannot be restored"
                    )
        self.full_clean()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        assessment = self.assessment
        session = assessment.session
        package = self.package
        recipient_grant = self.recipient_consent_grant
        candidate_grant = self.candidate_consent_grant
        acceptance = session.notice_acceptance
        linked_organization_ids = {
            self.recipient.organization_id,
            assessment.organization_id,
            session.organization_id,
            package.organization_id,
            recipient_grant.organization_id,
            candidate_grant.organization_id,
        }
        candidate_is_tenant_member = self.candidate.memberships.filter(
            organization_id=self.organization_id,
        ).exists()
        candidate_is_active = self.candidate.memberships.filter(
            organization_id=self.organization_id,
            status="ACTIVE",
            role="CARE_WORKER",
        ).exists()
        publisher_is_tenant_member = self.published_by.memberships.filter(
            organization_id=self.organization_id,
        ).exists()
        if (
            linked_organization_ids != {self.organization_id}
            or not candidate_is_tenant_member
            or not publisher_is_tenant_member
        ):
            raise ValidationError("A recipient result share must remain within one organization")
        if self.state == RecipientResultShareState.CURRENT and not candidate_is_active:
            raise ValidationError("An available recipient result requires an active candidate")
        if (
            session.recipient_id != self.recipient_id
            or session.candidate_id != self.candidate_id
            or package.assessment_id != self.assessment_id
            or package.assessment_result_version != self.assessment_result_version
        ):
            raise ValidationError(
                "A recipient result share must match its exact recipient, candidate, and result"
            )
        for grant, subject_uuid, subject_kind in (
            (
                recipient_grant,
                self.recipient_id,
                ConsentSubjectKind.CARE_RECIPIENT,
            ),
            (
                candidate_grant,
                self.candidate_id,
                ConsentSubjectKind.CARE_WORKER_CANDIDATE,
            ),
        ):
            if (
                grant.subject_uuid != subject_uuid
                or grant.subject_kind != subject_kind
                or grant.purpose != ConsentPurpose.RECIPIENT_RESULT_SHARING
                or not isinstance(grant.collection_types, list)
                or ConsentCollectionType.REDACTED_RESULT_SUMMARY not in grant.collection_types
            ):
                raise ValidationError(
                    "A recipient result share requires exact recipient and candidate consent"
                )
        if (
            acceptance is None
            or acceptance.organization_id != self.organization_id
            or acceptance.candidate_id != self.candidate_id
        ):
            raise ValidationError("A recipient result share's candidate notice basis is invalid")
        if len(self.notice_disclosure_digest) != 64:
            raise ValidationError("Candidate notice digest is invalid")
        if self.summary_record_id is None:
            if self.state != RecipientResultShareState.STALE:
                raise ValidationError(
                    "An available recipient result share requires encrypted content"
                )
        else:
            record = self.summary_record
            if (
                record is None
                or record.organization_id != self.organization_id
                or record.object_uuid != self.id
                or record.record_type != "redacted_result_summary"
                or record.schema_version != self.schema_version
            ):
                raise ValidationError("Recipient result encrypted-record linkage is invalid")
        if self.state == RecipientResultShareState.CURRENT:
            if (
                acceptance.notice_version != self.notice_version
                or acceptance.disclosure_digest != self.notice_disclosure_digest
            ):
                raise ValidationError(
                    "An available recipient result must match its candidate notice basis"
                )
            if self.stale_reason_code or self.staled_at is not None:
                raise ValidationError("An available recipient result share cannot be marked stale")
        else:
            safe_reason = self.stale_reason_code.replace("_", "")
            if (
                not self.stale_reason_code
                or not safe_reason.isalnum()
                or self.stale_reason_code != self.stale_reason_code.upper()
                or self.staled_at is None
            ):
                raise ValidationError(
                    "An unavailable recipient result share requires a safe reason"
                )
