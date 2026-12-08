"""Versioned epistemically-labelled profiles and bounded routine interactions."""

from __future__ import annotations

import uuid
from typing import Any

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from apps.governance.models import ConsentGrant, ConsentPurpose, VaultRecord
from apps.organizations.models import Membership, Organization, Role


class CareRecipient(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization, on_delete=models.PROTECT, related_name="care_recipients"
    )
    display_code = models.CharField(max_length=80)
    is_demo = models.BooleanField(default=False)
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("display_code", "id")
        constraints = [
            models.UniqueConstraint(
                fields=("organization", "display_code"), name="unique_recipient_display_code"
            )
        ]


class FamilyRecipientAccess(models.Model):
    """Explicit tenant-bound scope for one family contributor and recipient."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization,
        on_delete=models.PROTECT,
        related_name="family_recipient_accesses",
    )
    membership = models.ForeignKey(
        Membership,
        on_delete=models.CASCADE,
        related_name="family_recipient_accesses",
    )
    recipient = models.ForeignKey(
        CareRecipient,
        on_delete=models.CASCADE,
        related_name="family_recipient_accesses",
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("organization_id", "recipient_id", "membership_id")
        constraints = [
            models.UniqueConstraint(
                fields=("membership", "recipient"),
                name="unique_family_membership_recipient",
            )
        ]
        indexes = [
            models.Index(
                fields=("organization", "membership", "is_active"),
                name="family_recipient_scope_idx",
            )
        ]

    def save(self, *args: Any, **kwargs: Any) -> None:
        self.full_clean()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        if (
            self.membership.organization_id != self.organization_id
            or self.recipient.organization_id != self.organization_id
        ):
            raise ValidationError("Family recipient access must remain within one organization")
        if self.membership.role != Role.FAMILY_CONTRIBUTOR:
            raise ValidationError(
                "Recipient-scoped access requires a family contributor membership"
            )


class RecipientSelfAccess(models.Model):
    """One active tenant-bound membership may represent only its own recipient."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization,
        on_delete=models.PROTECT,
        related_name="recipient_self_accesses",
    )
    membership = models.OneToOneField(
        Membership,
        on_delete=models.CASCADE,
        related_name="recipient_self_access",
    )
    recipient = models.OneToOneField(
        CareRecipient,
        on_delete=models.CASCADE,
        related_name="self_access",
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("organization_id", "recipient_id", "membership_id")
        indexes = [
            models.Index(
                fields=("organization", "membership", "is_active"),
                name="recipient_self_scope_idx",
            )
        ]

    def save(self, *args: Any, **kwargs: Any) -> None:
        self.full_clean()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        if (
            self.membership.organization_id != self.organization_id
            or self.recipient.organization_id != self.organization_id
        ):
            raise ValidationError("Recipient self-access must remain within one organization")
        if self.membership.role != Role.RECIPIENT:
            raise ValidationError("Recipient self-access requires a care-recipient membership")


class ProfileState(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    UNDER_REVIEW = "UNDER_REVIEW", "Under review"
    PUBLISHED = "PUBLISHED", "Published"
    SUPERSEDED = "SUPERSEDED", "Superseded"
    REVOKED = "REVOKED", "Revoked"


class ProfileVersion(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization, on_delete=models.PROTECT, related_name="profile_versions"
    )
    recipient = models.ForeignKey(
        CareRecipient, on_delete=models.PROTECT, related_name="profile_versions"
    )
    contribution_consent_grant = models.ForeignKey(
        ConsentGrant,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="profile_versions",
    )
    schema_version = models.CharField(max_length=16, default="1.0")
    version_number = models.PositiveIntegerField()
    state = models.CharField(
        max_length=24, choices=ProfileState.choices, default=ProfileState.DRAFT
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_profile_versions",
    )
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="reviewed_profile_versions",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    published_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("recipient_id", "-version_number")
        constraints = [
            models.UniqueConstraint(
                fields=("recipient", "version_number"), name="unique_profile_version"
            )
        ]

    def save(self, *args: Any, **kwargs: Any) -> None:
        if self.pk:
            previous = (
                ProfileVersion.objects.filter(pk=self.pk)
                .values("state", "contribution_consent_grant_id")
                .first()
            )
            if previous and previous["state"] in {
                ProfileState.PUBLISHED,
                ProfileState.SUPERSEDED,
                ProfileState.REVOKED,
            }:
                raise ValidationError("Published and historical profile versions are immutable")
            if (
                previous
                and previous["contribution_consent_grant_id"] is not None
                and previous["contribution_consent_grant_id"] != self.contribution_consent_grant_id
            ):
                raise ValidationError(
                    "A profile version's contribution consent grant cannot be replaced"
                )
        if self.contribution_consent_grant_id is not None:
            grant = self.contribution_consent_grant
            if grant is None:
                raise ValidationError("Profile contribution consent linkage is unavailable")
            if (
                grant.organization_id != self.organization_id
                or grant.subject_uuid != self.recipient_id
                or grant.purpose != ConsentPurpose.PROFILE_CONTRIBUTION
            ):
                raise ValidationError(
                    "Profile contribution consent must match the organization, recipient, "
                    "and contribution purpose"
                )
        super().save(*args, **kwargs)


class CommunicationStyleState(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    PUBLISHED = "PUBLISHED", "Published"
    SUPERSEDED = "SUPERSEDED", "Superseded"
    REVOKED = "REVOKED", "Revoked"


class CommunicationStyleProfile(models.Model):
    """Stable recipient-scoped identity for versioned communication-style data."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization,
        on_delete=models.PROTECT,
        related_name="communication_style_profiles",
    )
    recipient = models.OneToOneField(
        CareRecipient,
        on_delete=models.PROTECT,
        related_name="communication_style_profile",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("organization_id", "recipient_id")

    def save(self, *args: Any, **kwargs: Any) -> None:
        self.full_clean()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        if self.recipient.organization_id != self.organization_id:
            raise ValidationError("Communication-style profile must remain within one organization")


class CommunicationStyleProfileVersion(models.Model):
    """Encrypted, source-labelled presentation characteristics for one profile version."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization,
        on_delete=models.PROTECT,
        related_name="communication_style_versions",
    )
    style_profile = models.ForeignKey(
        CommunicationStyleProfile,
        on_delete=models.PROTECT,
        related_name="versions",
    )
    source_profile_version = models.ForeignKey(
        ProfileVersion,
        on_delete=models.PROTECT,
        related_name="communication_style_versions",
    )
    consent_grant = models.ForeignKey(
        ConsentGrant,
        on_delete=models.PROTECT,
        related_name="communication_style_versions",
    )
    schema_version = models.CharField(max_length=16, default="1.1")
    version_number = models.PositiveIntegerField()
    state = models.CharField(
        max_length=16,
        choices=CommunicationStyleState.choices,
        default=CommunicationStyleState.DRAFT,
    )
    content_record = models.OneToOneField(
        VaultRecord,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="communication_style_version",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_communication_style_versions",
    )
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="reviewed_communication_style_versions",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    published_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("style_profile_id", "-version_number")
        constraints = [
            models.UniqueConstraint(
                fields=("style_profile", "version_number"),
                name="unique_communication_style_version",
            ),
            models.UniqueConstraint(
                fields=("source_profile_version",),
                condition=models.Q(state__in=("DRAFT", "PUBLISHED")),
                name="one_current_style_per_source_profile",
            ),
        ]

    def save(self, *args: Any, **kwargs: Any) -> None:
        if self.pk:
            previous = (
                CommunicationStyleProfileVersion.objects.filter(pk=self.pk)
                .values("state", "content_record_id", "consent_grant_id")
                .first()
            )
            if previous and previous["state"] in {
                CommunicationStyleState.PUBLISHED,
                CommunicationStyleState.SUPERSEDED,
                CommunicationStyleState.REVOKED,
            }:
                raise ValidationError(
                    "Published and historical communication-style versions are immutable"
                )
            if previous and (
                previous["content_record_id"] != self.content_record_id
                or previous["consent_grant_id"] != self.consent_grant_id
            ):
                raise ValidationError(
                    "Communication-style content and consent are immutable per version"
                )
        self.full_clean()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        if (
            self.style_profile.organization_id != self.organization_id
            or self.style_profile.recipient_id != self.source_profile_version.recipient_id
            or self.source_profile_version.organization_id != self.organization_id
        ):
            raise ValidationError(
                "Communication-style version must match its organization and recipient"
            )
        if (
            self.consent_grant.organization_id != self.organization_id
            or self.consent_grant.subject_uuid != self.style_profile.recipient_id
            or self.consent_grant.purpose
            != ConsentPurpose.NON_IDENTIFYING_SYNTHETIC_SPEECH_PRESENTATION
        ):
            raise ValidationError(
                "Communication-style consent must match the recipient and exact purpose"
            )
        if self.content_record_id is None:
            if self.state != CommunicationStyleState.REVOKED:
                raise ValidationError(
                    "Only a revoked communication-style version may have erased content"
                )
        else:
            record = self.content_record
            if (
                record is None
                or record.organization_id != self.organization_id
                or record.object_uuid != self.id
                or record.record_type != "communication_style_profile"
                or record.schema_version != self.schema_version
            ):
                raise ValidationError("Communication-style encrypted-record linkage is invalid")


class SourceLabel(models.TextChoices):
    OBSERVED = "OBSERVED", "Observed"
    RECIPIENT_REPORTED = "RECIPIENT_REPORTED", "Recipient reported"
    FAMILY_REPORTED = "FAMILY_REPORTED", "Family reported"
    CARE_WORKER_REPORTED = "CARE_WORKER_REPORTED", "Care worker reported"
    CLINICAL_OR_CARE_PLAN_FACT = (
        "CLINICAL_OR_CARE_PLAN_FACT",
        "Clinical or care-plan fact",
    )
    POLICY_OR_SAFETY_RULE = "POLICY_OR_SAFETY_RULE", "Policy or safety rule"
    INTERPRETATION = "INTERPRETATION", "Interpretation"
    SPECULATION = "SPECULATION", "Speculation"


class VerificationStatus(models.TextChoices):
    UNVERIFIED = "UNVERIFIED", "Unverified"
    PENDING = "PENDING", "Pending"
    VERIFIED = "VERIFIED", "Verified source"
    REJECTED = "REJECTED", "Rejected"
    CONFLICTED = "CONFLICTED", "Conflicted"


class ProfileDimension(models.TextChoices):
    COMMUNICATION = "COMMUNICATION", "Communication preferences"
    SPEECH_RESPONSE = "SPEECH_RESPONSE", "Speech and response characteristics"
    LANGUAGE_ADDRESS = "LANGUAGE_ADDRESS", "Language and forms of address"
    ROUTINES = "ROUTINES", "Routines"
    FOOD_DRINK = "FOOD_DRINK", "Food and drink preferences"
    CULTURAL_RELIGIOUS = "CULTURAL_RELIGIOUS", "Cultural and religious preferences"
    ENVIRONMENT = "ENVIRONMENT", "Environmental preferences"
    STRESSORS = "STRESSORS", "Known stressors and triggers"
    REASSURING = "REASSURING", "Commonly reassuring approaches"
    UNHELPFUL = "UNHELPFUL", "Commonly unhelpful approaches"
    ROUTINE_CHANGE = "ROUTINE_CHANGE", "Reactions to routine changes"
    CORRECTION = "CORRECTION", "Reactions to correction"
    RUSHING = "RUSHING", "Reactions to being rushed"
    UNEXPECTED_TOUCH = "UNEXPECTED_TOUCH", "Reactions to unexpected touch"
    SUPPORT_NEEDS = "SUPPORT_NEEDS", "Reported or documented support needs"
    OBSERVED_RESPONSE = "OBSERVED_RESPONSE", "Observed behavioural response"
    SAFETY_CONCERN = "SAFETY_CONCERN", "Safety concern"
    CARE_PLAN_RULE = "CARE_PLAN_RULE", "Existing care-plan rule"
    EFFECTIVE_INTERVENTION = "EFFECTIVE_INTERVENTION", "Effective intervention"
    INEFFECTIVE_INTERVENTION = (
        "INEFFECTIVE_INTERVENTION",
        "Ineffective or contraindicated intervention",
    )
    ESCALATION = "ESCALATION", "Escalation rule"
    FAMILY_BOUNDARY = "FAMILY_BOUNDARY", "Family or household boundary"
    ACCESSIBILITY = "ACCESSIBILITY", "Accessibility need"
    OPEN_QUESTION = "OPEN_QUESTION", "Open question or conflict"


class ProfileItem(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization, on_delete=models.PROTECT, related_name="profile_items"
    )
    profile_version = models.ForeignKey(
        ProfileVersion, on_delete=models.PROTECT, related_name="items"
    )
    schema_version = models.CharField(max_length=16, default="1.0")
    dimension = models.CharField(max_length=40, choices=ProfileDimension.choices)
    source_label = models.CharField(max_length=40, choices=SourceLabel.choices)
    verification_status = models.CharField(
        max_length=24, choices=VerificationStatus.choices, default=VerificationStatus.UNVERIFIED
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="profile_items"
    )
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="reviewed_profile_items",
    )
    source_date = models.DateField()
    review_by = models.DateField(null=True, blank=True)
    conflict_group = models.CharField(max_length=64, blank=True)
    may_use_for_scenarios = models.BooleanField(default=True)
    content_record = models.OneToOneField(
        VaultRecord, on_delete=models.PROTECT, related_name="profile_item"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("dimension", "created_at", "id")

    def clean(self) -> None:
        if self.organization_id != self.profile_version.organization_id:
            raise ValidationError("Profile item organization does not match profile version")
        if self.profile_version.state not in {ProfileState.DRAFT, ProfileState.UNDER_REVIEW}:
            raise ValidationError("Items may only be changed on draft or review-stage profiles")
        if self.reviewer_id is not None and self.reviewer_id == self.author_id:
            raise ValidationError("A profile contributor cannot independently review their item")
        if (
            self.verification_status in {VerificationStatus.VERIFIED, VerificationStatus.REJECTED}
            and self.reviewer_id is None
        ):
            raise ValidationError("Verified or rejected items require an independent reviewer")
        if (
            self.verification_status
            in {
                VerificationStatus.REJECTED,
                VerificationStatus.CONFLICTED,
            }
            and self.may_use_for_scenarios
        ):
            raise ValidationError("Rejected or conflicted items are excluded from scenarios")
        if self.source_label == SourceLabel.SPECULATION and self.may_use_for_scenarios:
            raise ValidationError("Speculation is excluded from scenario generation")
        if (
            self.source_label
            in {
                SourceLabel.CLINICAL_OR_CARE_PLAN_FACT,
                SourceLabel.POLICY_OR_SAFETY_RULE,
            }
            and self.may_use_for_scenarios
            and (
                self.reviewer_id is None or self.verification_status != VerificationStatus.VERIFIED
            )
        ):
            raise ValidationError(
                "Only independently verified facts and rules may be used for scenarios"
            )


class RoutineContext(models.TextChoices):
    MORNING_GREETING = "MORNING_GREETING", "Morning greeting"
    OFFERING_REFRESHMENT = "OFFERING_REFRESHMENT", "Offering tea, food, or water"
    MEDICATION_REMINDER = "MEDICATION_REMINDER", "Routine medication reminder"
    CHOOSING_ACTIVITY = "CHOOSING_ACTIVITY", "Choosing clothes or an activity"
    PREPARING_TO_LEAVE = "PREPARING_TO_LEAVE", "Preparing to leave"
    MISPLACED_OBJECT = "MISPLACED_OBJECT", "Looking for a misplaced object"
    TRANSITION = "TRANSITION", "Moving between rooms or activities"
    FAMILIAR_TASK = "FAMILIAR_TASK", "Familiar non-intimate care task"
    SMALL_INTERRUPTION = "SMALL_INTERRUPTION", "Small natural interruption"
    CHANGE_OF_PLAN = "CHANGE_OF_PLAN", "Ordinary change of plan"


class RoutineCaptureMode(models.TextChoices):
    MANUAL_ONLY = "MANUAL_ONLY", "Manual annotation only"
    AUDIO_RECORDING = "AUDIO_RECORDING", "Audio recording"
    VIDEO_RECORDING = "VIDEO_RECORDING", "Video recording"
    LEGACY_UNCLASSIFIED = "LEGACY_UNCLASSIFIED", "Legacy recording mode unavailable"


class InteractionState(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    ANNOTATED = "ANNOTATED", "Annotated"
    MEDIA_RETAINED = "MEDIA_RETAINED", "Media retained"
    MEDIA_DELETED = "MEDIA_DELETED", "Media deleted"
    REJECTED = "REJECTED", "Rejected"


class RoutineInteraction(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization, on_delete=models.PROTECT, related_name="routine_interactions"
    )
    recipient = models.ForeignKey(
        CareRecipient, on_delete=models.PROTECT, related_name="routine_interactions"
    )
    context = models.CharField(max_length=40, choices=RoutineContext.choices)
    capture_mode = models.CharField(
        max_length=24,
        choices=RoutineCaptureMode.choices,
        default=RoutineCaptureMode.MANUAL_ONLY,
    )
    state = models.CharField(
        max_length=24, choices=InteractionState.choices, default=InteractionState.DRAFT
    )
    consent_grant = models.ForeignKey(ConsentGrant, null=True, blank=True, on_delete=models.PROTECT)
    retention_consent_grant = models.ForeignKey(
        ConsentGrant,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="retained_routine_interactions",
    )
    media_record = models.OneToOneField(
        VaultRecord,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="routine_media",
    )
    annotation_record = models.OneToOneField(
        VaultRecord,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="routine_annotation",
    )
    media_content_type = models.CharField(max_length=80, blank=True)
    declared_duration_seconds = models.PositiveSmallIntegerField(null=True, blank=True)
    uploaded_at = models.DateTimeField(null=True, blank=True)
    media_expires_at = models.DateTimeField(null=True, blank=True)
    hold_until = models.DateTimeField(null=True, blank=True)
    hold_reason_code = models.CharField(max_length=64, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at", "id")

    def save(self, *args: Any, **kwargs: Any) -> None:
        if self.pk:
            previous_grants = (
                RoutineInteraction.objects.filter(pk=self.pk)
                .values_list("consent_grant_id", "retention_consent_grant_id")
                .first()
            )
            if previous_grants is not None:
                prior_recording, prior_retention = previous_grants
                if prior_recording is not None and prior_recording != self.consent_grant_id:
                    raise ValidationError(
                        "A routine interaction's recording consent grant cannot be replaced"
                    )
                if (
                    prior_retention is not None
                    and prior_retention != self.retention_consent_grant_id
                ):
                    raise ValidationError(
                        "A routine interaction's retention consent grant cannot be replaced"
                    )
        self.clean()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        if self.recipient.organization_id != self.organization_id:
            raise ValidationError("Routine interaction must remain within one organization")
        if self.capture_mode == RoutineCaptureMode.MANUAL_ONLY and self.consent_grant_id:
            raise ValidationError("Manual-only interactions cannot bind recording consent")
        if (
            self.capture_mode
            in {RoutineCaptureMode.AUDIO_RECORDING, RoutineCaptureMode.VIDEO_RECORDING}
            and self.consent_grant_id is None
        ):
            raise ValidationError("A recording interaction requires exact recording consent")
        for grant, purpose, label in (
            (
                self.consent_grant if self.consent_grant_id is not None else None,
                ConsentPurpose.ROUTINE_RECORDING,
                "recording",
            ),
            (
                self.retention_consent_grant
                if self.retention_consent_grant_id is not None
                else None,
                ConsentPurpose.ROUTINE_RETENTION,
                "annotation retention",
            ),
        ):
            if grant is not None and (
                grant.organization_id != self.organization_id
                or grant.subject_uuid != self.recipient_id
                or grant.purpose != purpose
            ):
                raise ValidationError(
                    f"Routine {label} consent must match the organization, recipient, "
                    "and exact purpose"
                )
        for record, record_type, label in (
            (
                self.media_record if self.media_record_id is not None else None,
                "routine_media",
                "media",
            ),
            (
                self.annotation_record if self.annotation_record_id is not None else None,
                "routine_annotation",
                "annotation",
            ),
        ):
            if record is not None and (
                record.organization_id != self.organization_id
                or record.object_uuid != self.id
                or record.record_type != record_type
                or record.schema_version != "1.0"
            ):
                raise ValidationError(f"Routine {label} encrypted-record linkage is invalid")
