"""Tenant identity and cryptographic-key metadata."""

from __future__ import annotations

import uuid

from django.contrib.auth.models import AbstractUser
from django.db import models
from django.db.models import Q


class User(AbstractUser):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    email = models.EmailField(blank=True)
    display_label = models.CharField(max_length=120, blank=True)
    deleted_at = models.DateTimeField(null=True, blank=True)

    @property
    def pseudonymous_id(self) -> str:
        return str(self.id)


class Organization(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    display_name = models.CharField(max_length=160)
    is_active = models.BooleanField(default=True)
    recording_enabled = models.BooleanField(default=False)
    synthetic_speech_enabled = models.BooleanField(default=False)
    raw_media_retention_days = models.PositiveSmallIntegerField(default=7)
    export_retention_hours = models.PositiveSmallIntegerField(default=24)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("display_name", "id")
        constraints = [
            models.CheckConstraint(
                condition=Q(raw_media_retention_days__gte=1) & Q(raw_media_retention_days__lte=30),
                name="organization_media_retention_1_30",
            )
        ]

    def __str__(self) -> str:
        return self.display_name


class Role(models.TextChoices):
    SYSTEM_ADMINISTRATOR = "SYSTEM_ADMIN", "System administrator"
    ORGANIZATION_OWNER = "ORG_OWNER", "Organization owner"
    PRIVACY_ADMINISTRATOR = "PRIVACY_ADMIN", "Privacy administrator"
    CARE_COORDINATOR = "CARE_COORDINATOR", "Care coordinator"
    SCENARIO_REVIEWER = "SCENARIO_REVIEWER", "Clinical or scenario reviewer"
    ASSIGNMENT_REVIEWER = "ASSIGNMENT_REVIEWER", "Recruiter or assignment reviewer"
    TRAINING_REVIEWER = "TRAINING_REVIEWER", "Training reviewer"
    RECIPIENT = "RECIPIENT", "Care recipient"
    FAMILY_CONTRIBUTOR = "FAMILY_CONTRIBUTOR", "Family contributor"
    CARE_WORKER = "CARE_WORKER", "Care worker or candidate"
    AUDITOR = "AUDITOR", "Auditor or read-only reviewer"


class MembershipStatus(models.TextChoices):
    ACTIVE = "ACTIVE", "Active"
    INACTIVE = "INACTIVE", "Inactive"
    SUSPENDED = "SUSPENDED", "Suspended"


class Membership(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE, related_name="memberships"
    )
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="memberships")
    role = models.CharField(max_length=32, choices=Role.choices)
    status = models.CharField(
        max_length=16, choices=MembershipStatus.choices, default=MembershipStatus.ACTIVE
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("organization", "user", "role"), name="unique_membership_role"
            )
        ]


class OrganizationDataKey(models.Model):
    """An organization data key wrapped by the configured local master key."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization, on_delete=models.PROTECT, related_name="data_keys"
    )
    key_version = models.PositiveIntegerField()
    master_key_version = models.PositiveIntegerField(default=1)
    algorithm = models.CharField(max_length=32, default="AES-256-GCM")
    envelope_version = models.CharField(max_length=16, default="1.0")
    nonce = models.BinaryField(max_length=12)
    wrapped_ciphertext = models.BinaryField()
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    retired_at = models.DateTimeField(null=True, blank=True)
    rotation_reason_code = models.CharField(max_length=64, blank=True)

    class Meta:
        ordering = ("organization_id", "key_version")
        constraints = [
            models.UniqueConstraint(
                fields=("organization", "key_version"), name="unique_tenant_key_version"
            ),
            models.UniqueConstraint(
                fields=("organization",),
                condition=Q(active=True),
                name="one_active_tenant_key",
            ),
        ]


class OrganizationSigningKey(models.Model):
    """Ed25519 signing key; private material is encrypted by an organization key."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization, on_delete=models.PROTECT, related_name="signing_keys"
    )
    signing_key_version = models.PositiveIntegerField()
    tenant_key_version = models.PositiveIntegerField()
    algorithm = models.CharField(max_length=32, default="Ed25519")
    envelope_version = models.CharField(max_length=16, default="1.0")
    nonce = models.BinaryField(max_length=12)
    encrypted_private_key = models.BinaryField()
    public_key = models.BinaryField(max_length=32)
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    retired_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("organization", "signing_key_version"),
                name="unique_signing_key_version",
            ),
            models.UniqueConstraint(
                fields=("organization",),
                condition=Q(active=True),
                name="one_active_signing_key",
            ),
        ]
