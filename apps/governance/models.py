"""Minimal metadata models; sensitive detail stays encrypted."""

from __future__ import annotations

import uuid
from typing import Any

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from apps.organizations.models import Organization


class VaultRecord(models.Model):
    class StorageKind(models.TextChoices):
        DATABASE = "DATABASE", "Encrypted database payload"
        FILE = "FILE", "Encrypted vault file"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization, on_delete=models.PROTECT, related_name="vault_records"
    )
    object_uuid = models.UUIDField()
    record_type = models.CharField(max_length=64)
    schema_version = models.CharField(max_length=16, default="1.0")
    envelope_version = models.CharField(max_length=16, default="1.0")
    algorithm = models.CharField(max_length=32, default="AES-256-GCM")
    key_version = models.PositiveIntegerField()
    nonce = models.BinaryField(max_length=12)
    ciphertext = models.BinaryField(blank=True)
    storage_kind = models.CharField(
        max_length=16, choices=StorageKind.choices, default=StorageKind.DATABASE
    )
    storage_name = models.CharField(max_length=96, blank=True)
    content_digest = models.CharField(max_length=64)
    payload_size = models.PositiveIntegerField()
    revision = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("organization", "object_uuid", "record_type"),
                name="unique_vault_object_record_type",
            )
        ]


class VaultFileRotationState(models.TextChoices):
    STAGED = "STAGED", "New ciphertext staged"
    COMMITTED = "COMMITTED", "Record metadata committed"


class VaultFileRotation(models.Model):
    """Durable two-phase journal for an encrypted file-key rotation."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization, on_delete=models.PROTECT, related_name="vault_file_rotations"
    )
    record = models.OneToOneField(
        VaultRecord, on_delete=models.PROTECT, related_name="file_rotation"
    )
    state = models.CharField(
        max_length=16,
        choices=VaultFileRotationState.choices,
        default=VaultFileRotationState.STAGED,
    )
    old_storage_name = models.CharField(max_length=96)
    new_storage_name = models.CharField(max_length=96)
    expected_revision = models.PositiveIntegerField()
    lease_expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(
                fields=("organization", "state", "lease_expires_at"),
                name="vault_rotation_recovery_idx",
            )
        ]
        constraints = [
            models.UniqueConstraint(
                fields=("organization", "new_storage_name"),
                name="unique_staged_vault_name",
            )
        ]


class PhysicalFileDeletionArea(models.TextChoices):
    VAULT = "VAULT", "Encrypted vault file"
    EXPORT = "EXPORT", "Generated privacy export"


class PhysicalFileDeletionState(models.TextChoices):
    STAGED = "STAGED", "Metadata removal committed"
    COMMITTED = "COMMITTED", "Filesystem absence verified"


class PhysicalFileDeletionResult(models.TextChoices):
    PENDING = "PENDING", "Filesystem work pending"
    REMOVED = "REMOVED", "File removed by this operation"
    ALREADY_ABSENT = "ALREADY_ABSENT", "Journaled file already absent on recovery"
    MISSING_AT_STAGE = "MISSING_AT_STAGE", "File missing before metadata staging"


class PhysicalFileDeletion(models.Model):
    """Bounded journal bridging transactional metadata and filesystem deletion."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization, on_delete=models.PROTECT, related_name="physical_file_deletions"
    )
    area = models.CharField(max_length=16, choices=PhysicalFileDeletionArea.choices)
    target_uuid = models.UUIDField()
    target_type = models.CharField(max_length=32)
    storage_name = models.CharField(max_length=96)
    state = models.CharField(
        max_length=16,
        choices=PhysicalFileDeletionState.choices,
        default=PhysicalFileDeletionState.STAGED,
    )
    result = models.CharField(
        max_length=24,
        choices=PhysicalFileDeletionResult.choices,
        default=PhysicalFileDeletionResult.PENDING,
    )
    file_present_at_stage = models.BooleanField()
    operation_uuid = models.UUIDField(null=True, blank=True)
    subject_uuid = models.UUIDField(null=True, blank=True)
    data_class = models.CharField(max_length=64, blank=True)
    metadata_accounted_at = models.DateTimeField(null=True, blank=True)
    physical_accounted_at = models.DateTimeField(null=True, blank=True)
    committed_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(
                fields=("organization", "state", "created_at"),
                name="file_delete_recovery_idx",
            ),
            models.Index(
                fields=("operation_uuid", "data_class"),
                name="file_delete_progress_idx",
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=("organization", "area", "target_uuid"),
                name="unique_file_delete_target",
            ),
            models.UniqueConstraint(
                fields=("organization", "area", "storage_name"),
                name="unique_file_delete_name",
            ),
        ]


class AuditEvent(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    version = models.CharField(max_length=16, default="1.0")
    organization = models.ForeignKey(
        Organization, on_delete=models.PROTECT, related_name="audit_events"
    )
    sequence = models.PositiveBigIntegerField()
    occurred_at = models.DateTimeField()
    actor_uuid = models.UUIDField()
    action_code = models.CharField(max_length=80)
    object_type = models.CharField(max_length=64)
    object_uuid = models.UUIDField()
    policy_version = models.CharField(max_length=32, blank=True)
    prior_hash = models.CharField(max_length=64)
    event_hash = models.CharField(max_length=64)
    result_code = models.CharField(max_length=32)

    class Meta:
        ordering = ("organization_id", "sequence")
        constraints = [
            models.UniqueConstraint(
                fields=("organization", "sequence"), name="unique_audit_sequence"
            ),
            models.UniqueConstraint(
                fields=("organization", "event_hash"), name="unique_audit_hash"
            ),
        ]

    def save(self, *args: Any, **kwargs: Any) -> None:
        if not self._state.adding:
            raise RuntimeError("Audit events are append-only")
        super().save(*args, **kwargs)

    def delete(self, *args: object, **kwargs: object) -> tuple[int, dict[str, int]]:
        raise RuntimeError("Audit events cannot be deleted through the application")


class ConsentPurpose(models.TextChoices):
    PROFILE_CONTRIBUTION = "PROFILE_CONTRIBUTION", "Care-profile contribution"
    ROUTINE_RECORDING = "ROUTINE_RECORDING", "Routine-interaction recording"
    ROUTINE_RETENTION = "ROUTINE_RETENTION", "Routine-interaction retention"
    SCENARIO_USE = "SCENARIO_USE", "Scenario use"
    SIMULATION = "SIMULATION", "Care-worker simulation"
    CANDIDATE_PARTICIPATION = (
        "CANDIDATE_PARTICIPATION",
        "Candidate participation and structured responses",
    )
    ASSESSMENT_RETENTION = "ASSESSMENT_RETENTION", "Assessment record retention"
    TRAINING = "TRAINING", "Training use"
    ASSIGNMENT_SUPPORT = "ASSIGNMENT_SUPPORT", "Assignment-discussion support"
    OUTCOME_FOLLOW_UP = "OUTCOME_FOLLOW_UP", "Outcome follow-up"
    EXPORT = "EXPORT", "Export"
    RECIPIENT_RESULT_SHARING = (
        "RECIPIENT_RESULT_SHARING",
        "Recipient or authorized-family result sharing",
    )
    NON_IDENTIFYING_SYNTHETIC_SPEECH_PRESENTATION = (
        "NON_IDENTIFYING_SYNTHETIC_SPEECH_PRESENTATION",
        "Non-identifying synthetic-speech presentation",
    )


class ConsentState(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    PENDING_REVIEW = "PENDING_REVIEW", "Pending review"
    ACTIVE = "ACTIVE", "Active"
    REVOKED = "REVOKED", "Revoked"
    EXPIRED = "EXPIRED", "Expired"
    REJECTED = "REJECTED", "Rejected"


class AuthorityStatus(models.TextChoices):
    UNVERIFIED = "UNVERIFIED", "Unverified"
    ACCEPTED = "ACCEPTED", "Accepted by customer reviewer"
    REJECTED = "REJECTED", "Rejected by customer reviewer"


class ClaimedAuthorityBasis(models.TextChoices):
    SUBJECT_SELF = "SUBJECT_SELF", "Subject acting for themself"
    CUSTOMER_REVIEWED_REPRESENTATIVE = (
        "CUSTOMER_REVIEWED_REPRESENTATIVE",
        "Claimed representative; customer review required",
    )
    CUSTOMER_POLICY_AUTHORITY = (
        "CUSTOMER_POLICY_AUTHORITY",
        "Authority claimed under customer policy",
    )
    OTHER_CLAIM_REQUIRES_REVIEW = (
        "OTHER_CLAIM_REQUIRES_REVIEW",
        "Other claim; encrypted details and customer review required",
    )


class ConsentScopeCode(models.TextChoices):
    PURPOSE_SPECIFIC_MINIMUM = (
        "PURPOSE_SPECIFIC_MINIMUM",
        "Minimum data needed for the selected purpose",
    )
    CUSTOMER_REVIEWED_LIMITED_SCOPE = (
        "CUSTOMER_REVIEWED_LIMITED_SCOPE",
        "Customer-reviewed limited scope",
    )
    CUSTOMER_POLICY_SCOPE = (
        "CUSTOMER_POLICY_SCOPE",
        "Scope defined by reviewed customer policy",
    )


class ConsentSubjectKind(models.TextChoices):
    CARE_RECIPIENT = "CARE_RECIPIENT", "Care recipient"
    CARE_WORKER_CANDIDATE = "CARE_WORKER_CANDIDATE", "Care worker or candidate"


class ConsentCollectionType(models.TextChoices):
    STRUCTURED_PROFILE = "STRUCTURED_PROFILE", "Source-labelled structured profile facts"
    SYNTHETIC_SPEECH_CHARACTERISTICS = (
        "SYNTHETIC_SPEECH_CHARACTERISTICS",
        "Manual communication-presentation settings",
    )
    STRUCTURED_ANNOTATION = "STRUCTURED_ANNOTATION", "Structured routine annotation"
    AUDIO_MEDIA = "AUDIO_MEDIA", "Routine audio media"
    VIDEO_MEDIA = "VIDEO_MEDIA", "Routine video media"
    SCENARIO_RECORD = "SCENARIO_RECORD", "Recipient-specific scenario record"
    SIMULATION_RESPONSE = "SIMULATION_RESPONSE", "Structured candidate response"
    ACCOMMODATION_REQUEST = "ACCOMMODATION_REQUEST", "Accommodation request"
    ASSESSMENT_RECORD = "ASSESSMENT_RECORD", "Human-reviewed assessment record"
    TRAINING_RECORD = "TRAINING_RECORD", "Training and practice record"
    ASSIGNMENT_RECORD = "ASSIGNMENT_RECORD", "Assignment-discussion record"
    OUTCOME_RECORD = "OUTCOME_RECORD", "Outcome observation"
    REDACTED_RESULT_SUMMARY = "REDACTED_RESULT_SUMMARY", "Redacted result summary"
    EXPORT_PACKAGE = "EXPORT_PACKAGE", "Subject export package"


class ConsentGrant(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization, on_delete=models.PROTECT, related_name="consent_grants"
    )
    schema_version = models.CharField(max_length=16, default="1.0")
    notice_id = models.UUIDField(default=uuid.uuid4)
    notice_version = models.CharField(max_length=32)
    subject_uuid = models.UUIDField()
    subject_kind = models.CharField(
        max_length=40,
        choices=ConsentSubjectKind.choices,
        blank=True,
        default="",
    )
    contract_version = models.CharField(max_length=32, default="1.1")
    collection_types = models.JSONField(default=list)
    grantor_uuid = models.UUIDField()
    claimed_authority_basis = models.CharField(max_length=80, choices=ClaimedAuthorityBasis.choices)
    authority_status = models.CharField(
        max_length=24, choices=AuthorityStatus.choices, default=AuthorityStatus.UNVERIFIED
    )
    purpose = models.CharField(max_length=64, choices=ConsentPurpose.choices)
    status = models.CharField(
        max_length=24, choices=ConsentState.choices, default=ConsentState.DRAFT
    )
    scope_code = models.CharField(max_length=80, choices=ConsentScopeCode.choices)
    effective_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="reviewed_consents",
    )
    details_record = models.OneToOneField(
        VaultRecord,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="consent_grant",
    )
    audit_event_uuid = models.UUIDField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=("organization", "subject_uuid", "purpose", "status"))]

    def save(self, *args: Any, **kwargs: Any) -> None:
        if self.pk:
            previous = (
                ConsentGrant.objects.filter(pk=self.pk)
                .values(
                    "organization_id",
                    "subject_uuid",
                    "subject_kind",
                    "contract_version",
                    "collection_types",
                    "grantor_uuid",
                    "notice_id",
                    "notice_version",
                    "claimed_authority_basis",
                    "purpose",
                    "scope_code",
                    "details_record_id",
                )
                .first()
            )
            if previous is not None:
                immutable = {
                    "organization_id": self.organization_id,
                    "subject_uuid": self.subject_uuid,
                    "subject_kind": self.subject_kind,
                    "contract_version": self.contract_version,
                    "collection_types": self.collection_types,
                    "grantor_uuid": self.grantor_uuid,
                    "notice_id": self.notice_id,
                    "notice_version": self.notice_version,
                    "claimed_authority_basis": self.claimed_authority_basis,
                    "purpose": self.purpose,
                    "scope_code": self.scope_code,
                    "details_record_id": self.details_record_id,
                }
                if previous != immutable:
                    raise ValidationError(
                        "A consent grant's subject, purpose, notice, scope, authority claim, "
                        "and encrypted details are immutable; create a new grant"
                    )
        self.clean()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        if self.claimed_authority_basis not in ClaimedAuthorityBasis.values:
            raise ValidationError("Unsupported claimed-authority basis code")
        if self.scope_code not in ConsentScopeCode.values:
            raise ValidationError("Unsupported consent scope code")
        if self.contract_version == "1.1":
            from .consent_matrix import validate_consent_contract

            validate_consent_contract(
                self,
                require_effective_dates=self.status == ConsentState.ACTIVE,
            )
        if self.details_record_id is not None:
            record = self.details_record
            if (
                record is None
                or record.organization_id != self.organization_id
                or record.object_uuid != self.id
                or record.record_type != "consent_supporting_details"
                or record.schema_version != self.schema_version
            ):
                raise ValidationError(
                    "Consent supporting-details encrypted-record linkage is invalid"
                )
        if (
            self.claimed_authority_basis == ClaimedAuthorityBasis.OTHER_CLAIM_REQUIRES_REVIEW
            and self.details_record_id is None
        ):
            raise ValidationError("Other authority claims require encrypted supporting details")


class DeletionState(models.TextChoices):
    REQUESTED = "REQUESTED", "Requested"
    AUTHORITY_REVIEW = "IDENTITY_OR_AUTHORITY_REVIEW", "Identity or authority review"
    APPROVED = "APPROVED", "Approved"
    EXECUTING = "EXECUTING", "Executing"
    COMPLETED = "COMPLETED", "Completed"
    PARTIAL_FAILED = "PARTIAL_FAILED", "Partially failed"
    REJECTED = "REJECTED", "Rejected"


class DeletionDataClass(models.TextChoices):
    CONSENT_SUPPORTING_DETAILS = (
        "CONSENT_SUPPORTING_DETAILS",
        "Consent supporting details",
    )
    PROFILE_CONTENT = "PROFILE_CONTENT", "Care-recipient profile content"
    ROUTINE_MEDIA = "ROUTINE_MEDIA", "Raw routine-interaction media"
    ROUTINE_ANNOTATIONS = "ROUTINE_ANNOTATIONS", "Routine-interaction annotations"
    GENERATED_SCENARIOS = "GENERATED_SCENARIOS", "Generated scenario instances"
    SIMULATION_RESPONSES = "SIMULATION_RESPONSES", "Simulation responses"
    ASSESSMENTS = "ASSESSMENTS", "Assessments, packages, and appeals"
    ACCOMMODATIONS = "ACCOMMODATIONS", "Accommodation details"
    TRAINING = "TRAINING", "Training plans and progress"
    READINESS = "READINESS", "Readiness records"
    ASSIGNMENT_SUPPORT = "ASSIGNMENT_SUPPORT", "Assignment Discussion Support records"
    OUTCOMES = "OUTCOMES", "Outcome observations"
    EXPORTS = "EXPORTS", "Generated privacy exports"


class DeletionRequest(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization, on_delete=models.PROTECT, related_name="deletion_requests"
    )
    subject_uuid = models.UUIDField()
    subject_kind = models.CharField(
        max_length=32,
        choices=ConsentSubjectKind.choices,
        blank=True,
        default="",
    )
    state = models.CharField(
        max_length=32, choices=DeletionState.choices, default=DeletionState.REQUESTED
    )
    requested_classes = models.JSONField(default=list)
    completed_classes = models.JSONField(default=list)
    failed_classes = models.JSONField(default=list)
    class_results = models.JSONField(default=list)
    request_fingerprint = models.CharField(max_length=64, blank=True, default="", db_index=True)
    request_details_record = models.OneToOneField(
        VaultRecord,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="deletion_request_details",
    )
    review_record = models.OneToOneField(
        VaultRecord,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="deletion_authority_review",
    )
    approved_impact_digest = models.CharField(max_length=64, blank=True, default="")
    hold_reason_code = models.CharField(max_length=64, blank=True)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="deletion_requests"
    )
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="reviewed_deletions",
    )
    execution_started_at = models.DateTimeField(null=True, blank=True)
    execution_lease_token = models.UUIDField(null=True, blank=True)
    execution_lease_expires_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    audit_tombstone_event_uuid = models.UUIDField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("organization", "request_fingerprint"),
                condition=(
                    ~models.Q(request_fingerprint="")
                    & models.Q(
                        state__in=(
                            DeletionState.REQUESTED,
                            DeletionState.AUTHORITY_REVIEW,
                            DeletionState.APPROVED,
                            DeletionState.EXECUTING,
                            DeletionState.PARTIAL_FAILED,
                        )
                    )
                ),
                name="unique_open_deletion_request_fingerprint",
            )
        ]

    def save(self, *args: Any, **kwargs: Any) -> None:
        self.clean()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        if self.subject_kind and self.subject_kind not in ConsentSubjectKind.values:
            raise ValidationError("Deletion subject type is unsupported")
        for value, label in (
            (self.request_fingerprint, "request fingerprint"),
            (self.approved_impact_digest, "approved impact digest"),
        ):
            if value and (
                len(value) != 64 or any(character not in "0123456789abcdef" for character in value)
            ):
                raise ValidationError(f"Deletion {label} is invalid")
        if (self.execution_lease_token is None) != (self.execution_lease_expires_at is None):
            raise ValidationError("Deletion execution lease metadata is incomplete")
        for record, record_type in (
            (self.request_details_record, "deletion_request_details"),
            (self.review_record, "deletion_authority_review"),
        ):
            if record is not None and (
                record.organization_id != self.organization_id
                or record.object_uuid != self.id
                or record.record_type != record_type
                or record.schema_version != "1.0"
            ):
                raise ValidationError("Deletion encrypted-record linkage is invalid")


class PrivacyExport(models.Model):
    class ExportKind(models.TextChoices):
        PRIVACY_PACKAGE = "PRIVACY_PACKAGE", "Privacy export package"
        SIGNED_ASSESSMENT = "SIGNED_ASSESSMENT", "Signed assessment export"

    class ExportFormat(models.TextChoices):
        INTERNAL_ENCRYPTED = "INTERNAL_ENCRYPTED", "Application-encrypted temporary package"
        SIGNED_PLAINTEXT = "SIGNED_PLAINTEXT", "Signed plaintext JSON"
        PASSPHRASE_ENCRYPTED = (
            "PASSPHRASE_ENCRYPTED",
            "Passphrase-encrypted signed package",
        )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization, on_delete=models.PROTECT, related_name="privacy_exports"
    )
    subject_uuid = models.UUIDField()
    subject_kind = models.CharField(
        max_length=32,
        choices=ConsentSubjectKind.choices,
        blank=True,
        default="",
    )
    consent_grant = models.ForeignKey(
        ConsentGrant,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="privacy_exports",
    )
    schema_version = models.CharField(max_length=16, default="1.0")
    export_kind = models.CharField(
        max_length=32,
        choices=ExportKind.choices,
        default=ExportKind.PRIVACY_PACKAGE,
    )
    export_format = models.CharField(
        max_length=32,
        choices=ExportFormat.choices,
        default=ExportFormat.INTERNAL_ENCRYPTED,
    )
    source_object_uuid = models.UUIDField(null=True, blank=True)
    storage_name = models.CharField(max_length=96, blank=True)
    nonce = models.BinaryField(max_length=12, null=True, blank=True)
    key_version = models.PositiveIntegerField(null=True, blank=True)
    content_digest = models.CharField(max_length=64, blank=True)
    payload_size = models.PositiveIntegerField(default=0)
    encrypted = models.BooleanField(default=False)
    raw_media_included = models.BooleanField(default=False)
    status = models.CharField(max_length=24, default="REQUESTED")
    request_fingerprint = models.CharField(max_length=64, blank=True, default="", db_index=True)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="privacy_exports"
    )
    authorized_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="authorized_privacy_exports",
    )
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("organization", "request_fingerprint"),
                condition=(
                    ~models.Q(request_fingerprint="")
                    & models.Q(status__in=("REQUESTED", "GENERATING", "WRITING", "READY"))
                ),
                name="unique_open_privacy_export_fingerprint",
            )
        ]

    def save(self, *args: Any, **kwargs: Any) -> None:
        if self.pk:
            previous = (
                PrivacyExport.objects.filter(pk=self.pk)
                .values(
                    "consent_grant_id",
                    "organization_id",
                    "subject_uuid",
                    "subject_kind",
                    "request_fingerprint",
                    "authorized_by_id",
                )
                .first()
            )
            if (
                previous is not None
                and previous["consent_grant_id"] is not None
                and (previous["consent_grant_id"] != self.consent_grant_id)
            ):
                raise ValidationError("An export's consent grant cannot be replaced")
            if (
                previous is not None
                and previous["authorized_by_id"] is not None
                and previous["authorized_by_id"] != self.authorized_by_id
            ):
                raise ValidationError("An export's authorizing actor cannot be replaced")
            if previous is not None and any(
                previous[field] != getattr(self, field)
                for field in (
                    "organization_id",
                    "subject_uuid",
                    "subject_kind",
                    "request_fingerprint",
                )
            ):
                raise ValidationError("An export's subject and request identity are immutable")
        self.clean()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        if self.consent_grant_id is not None:
            grant = self.consent_grant
            if not self.subject_kind and grant is not None:
                self.subject_kind = grant.subject_kind
            if (
                grant is None
                or grant.organization_id != self.organization_id
                or grant.subject_uuid != self.subject_uuid
                or grant.purpose != ConsentPurpose.EXPORT
                or grant.subject_kind != self.subject_kind
            ):
                raise ValidationError(
                    "Export consent must match the organization, subject type, subject, and purpose"
                )
        if self.request_fingerprint and (
            len(self.request_fingerprint) != 64
            or any(character not in "0123456789abcdef" for character in self.request_fingerprint)
        ):
            raise ValidationError("Privacy-export request fingerprint is invalid")
        if self.export_kind == self.ExportKind.SIGNED_ASSESSMENT:
            if self.source_object_uuid is None or self.export_format not in {
                self.ExportFormat.SIGNED_PLAINTEXT,
                self.ExportFormat.PASSPHRASE_ENCRYPTED,
            }:
                raise ValidationError("Signed assessment export metadata is incomplete")
        elif self.export_format != self.ExportFormat.INTERNAL_ENCRYPTED:
            raise ValidationError("Privacy-package export format is invalid")
