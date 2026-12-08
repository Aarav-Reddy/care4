from __future__ import annotations

import uuid
from typing import Any, cast

from django import forms

from apps.organizations.models import Organization

from .models import (
    ClaimedAuthorityBasis,
    ConsentCollectionType,
    ConsentPurpose,
    ConsentScopeCode,
    ConsentSubjectKind,
    DeletionDataClass,
)
from .privacy_requests import CANDIDATE_SELF_DELETION_CLASSES


class TenantResolvedSubjectChoiceField(forms.TypedChoiceField):
    """Render tenant-scoped choices while deferring authorization to the resolver.

    A linked ``CareWorker`` UUID is a supported alias for its candidate user UUID.
    It therefore cannot always be one of the canonical values rendered by the
    select.  This field still requires a well-formed UUID; the view's
    tenant-and-subject-kind resolver remains the fail-closed authorization check.
    """

    def validate(self, value: Any) -> None:
        forms.Field.validate(self, value)


class ConsentGrantForm(forms.Form):
    subject_kind = forms.ChoiceField(
        choices=ConsentSubjectKind.choices,
        help_text="Choose the kind of person whose data and use are covered.",
    )
    subject_uuid = TenantResolvedSubjectChoiceField(
        choices=(),
        coerce=uuid.UUID,
        empty_value=None,
        label="Person",
        help_text="Choose a pseudonymous person in the active organization.",
    )
    notice_version = forms.CharField(max_length=32, initial="privacy-notice-1.0")
    purpose = forms.ChoiceField(choices=ConsentPurpose.choices)
    claimed_authority_basis = forms.ChoiceField(
        choices=ClaimedAuthorityBasis.choices,
        help_text="Record the claimed basis; Care4 does not decide legal authority.",
    )
    scope_code = forms.ChoiceField(choices=ConsentScopeCode.choices)
    collection_types = forms.MultipleChoiceField(
        choices=ConsentCollectionType.choices,
        widget=forms.CheckboxSelectMultiple,
        help_text="Select only the minimum authorized collection types.",
    )
    default_retention_days = forms.IntegerField(min_value=0, max_value=3650, initial=30)
    maximum_retention_days = forms.IntegerField(min_value=1, max_value=3650, initial=365)
    delete_on_revocation = forms.BooleanField(required=False, initial=True)
    backup_limitation_acknowledged = forms.BooleanField(
        help_text="Application deletion cannot remove external backups or manually copied exports."
    )
    supporting_details = forms.CharField(
        max_length=2000,
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text="Encrypted. Do not add unnecessary medical or identity details.",
    )
    expires_at = forms.DateTimeField(
        required=False,
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}),
    )

    def __init__(
        self,
        *args: Any,
        organization: Organization | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        if organization is None:
            return
        subject_field = cast(forms.TypedChoiceField, self.fields["subject_uuid"])
        subject_field.choices = _organization_subject_choices(organization)

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean() or {}
        purpose = cleaned.get("purpose")
        subject_kind = cleaned.get("subject_kind")
        collection_types = cleaned.get("collection_types") or []
        if purpose and subject_kind:
            from .consent_matrix import CONSENT_MATRIX

            rule = CONSENT_MATRIX.get((purpose, subject_kind))
            if rule is None:
                self.add_error(
                    "purpose",
                    "This purpose is not available for the selected subject type.",
                )
            else:
                selected = set(collection_types)
                if not rule.required.issubset(selected) or any(
                    not selected.intersection(group) for group in rule.required_any
                ):
                    self.add_error(
                        "collection_types",
                        "Select every collection required for this purpose.",
                    )
                if not selected.issubset(rule.allowed):
                    self.add_error(
                        "collection_types",
                        "One or more selected collections are outside this purpose.",
                    )
        default_days = cleaned.get("default_retention_days")
        maximum_days = cleaned.get("maximum_retention_days")
        if default_days is not None and maximum_days is not None and default_days > maximum_days:
            self.add_error(
                "default_retention_days",
                "Default retention cannot exceed the reviewed maximum.",
            )
        expires_at = cleaned.get("expires_at")
        if expires_at is not None:
            from django.utils import timezone

            if expires_at <= timezone.now():
                self.add_error("expires_at", "Expiry must be in the future.")
        return cleaned


def _organization_subject_choices(organization: Organization) -> list[tuple[str, str]]:
    from apps.care_profiles.models import CareRecipient
    from apps.organizations.models import Membership, MembershipStatus, Role
    from apps.workforce.models import CareWorker

    choices: list[tuple[str, str]] = []
    for recipient in CareRecipient.objects.filter(organization=organization).order_by(
        "display_code", "id"
    ):
        state = "active" if recipient.active else "inactive"
        choices.append(
            (
                str(recipient.id),
                f"Recipient — {recipient.display_code} — {state} · ref {recipient.id.hex[:8]}",
            )
        )
    represented_user_ids: set[uuid.UUID] = set()
    for worker in (
        CareWorker.objects.filter(organization=organization)
        .select_related("user")
        .order_by("display_code", "id")
    ):
        subject_id = worker.user_id or worker.id
        if worker.user_id is not None:
            represented_user_ids.add(worker.user_id)
        state = "active" if worker.active else "inactive"
        choices.append(
            (
                str(subject_id),
                f"Candidate — {worker.display_code} — {state} · ref {subject_id.hex[:8]}",
            )
        )
    for membership in (
        Membership.objects.filter(
            organization=organization,
            role=Role.CARE_WORKER,
            status=MembershipStatus.ACTIVE,
        )
        .exclude(user_id__in=represented_user_ids)
        .select_related("user")
        .order_by("user__display_label", "user__username", "user_id")
    ):
        label = membership.user.display_label or membership.user.username
        choices.append(
            (
                str(membership.user_id),
                f"Candidate — {label} — active · ref {membership.user_id.hex[:8]}",
            )
        )
    return choices


class PrivacyExportForm(forms.Form):
    subject_kind = forms.ChoiceField(
        choices=ConsentSubjectKind.choices,
        help_text="Choose whose records are being exported.",
    )
    subject_uuid = forms.TypedChoiceField(
        choices=(),
        coerce=uuid.UUID,
        empty_value=None,
        label="Person",
        help_text="Only people represented in the active organization are available.",
    )
    acknowledge_sensitive_download = forms.BooleanField(
        help_text="I understand downloaded exports leave application-controlled retention."
    )

    def __init__(
        self,
        *args: Any,
        organization: Organization | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        if organization is None:
            return
        subject_field = cast(forms.TypedChoiceField, self.fields["subject_uuid"])
        subject_field.choices = _organization_subject_choices(organization)


class DeletionRequestForm(forms.Form):
    subject_kind = forms.ChoiceField(
        choices=ConsentSubjectKind.choices,
        help_text="Choose whether this request is for a recipient or a candidate.",
    )
    subject_uuid = forms.TypedChoiceField(
        choices=(),
        coerce=uuid.UUID,
        empty_value=None,
        label="Person",
        help_text="Choose an exact pseudonymous person in the active organization.",
    )
    request_reason = forms.CharField(
        max_length=2000,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text=(
            "Encrypted. Explain the request and avoid unnecessary health or identity detail."
        ),
    )
    requested_classes = forms.MultipleChoiceField(
        choices=DeletionDataClass.choices,
        widget=forms.CheckboxSelectMultiple,
        help_text=(
            "Select each application-managed data class to remove. Related drafts and "
            "readiness may be invalidated; external backups require separate action."
        ),
    )
    acknowledge_backup_limitation = forms.BooleanField(
        help_text="External backups and manually copied exports require separate action."
    )
    typed_confirmation = forms.CharField(
        max_length=32,
        help_text='Type "REQUEST DELETION" exactly. This submits for review; it does not delete.',
    )

    def __init__(
        self,
        *args: Any,
        organization: Organization | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        self.organization = organization
        if organization is None:
            return
        subject_field = cast(forms.TypedChoiceField, self.fields["subject_uuid"])
        subject_field.choices = _organization_subject_choices(organization)

    def clean_requested_classes(self) -> list[str]:
        selected = list(self.cleaned_data["requested_classes"])
        if len(selected) != len(set(selected)):
            raise forms.ValidationError("Each deletion data class may be selected only once.")
        selected_set = set(selected)
        return [value for value in DeletionDataClass.values if value in selected_set]

    def clean_typed_confirmation(self) -> str:
        value = str(self.cleaned_data["typed_confirmation"]).strip()
        if value != "REQUEST DELETION":
            raise forms.ValidationError('Type "REQUEST DELETION" exactly to continue.')
        return value

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean() or {}
        organization = self.organization
        subject_kind = cleaned.get("subject_kind")
        subject_uuid = cleaned.get("subject_uuid")
        requested_classes = cleaned.get("requested_classes")
        if organization is None or not subject_kind or subject_uuid is None:
            return cleaned
        from .subject_inventory import (
            deletion_classes_for_subject_kind,
            resolve_export_subject,
        )

        try:
            resolve_export_subject(
                organization,
                subject_kind=subject_kind,
                subject_uuid=subject_uuid,
            )
        except forms.ValidationError as exc:
            self.add_error("subject_uuid", exc)
        if requested_classes:
            try:
                allowed = set(deletion_classes_for_subject_kind(subject_kind))
            except forms.ValidationError as exc:
                self.add_error("subject_kind", exc)
            else:
                if not set(requested_classes).issubset(allowed):
                    self.add_error(
                        "requested_classes",
                        "One or more data classes are not owned by this subject type.",
                    )
        return cleaned


class DeletionAuthorityReviewForm(forms.Form):
    authority_evidence = forms.CharField(
        max_length=2000,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text=(
            "Encrypted. Record how identity or authority was reviewed without unnecessary detail."
        ),
    )
    review_reason = forms.CharField(
        max_length=2000,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text="Encrypted. Explain why the request is approved or rejected.",
    )
    hold_reason_code = forms.CharField(
        max_length=64,
        required=False,
        help_text=(
            "Optional reviewed legal/accountability hold code, for example LEGAL_HOLD. "
            "A held request records no deletion until the hold is released."
        ),
    )
    typed_confirmation = forms.CharField(max_length=32)

    def __init__(
        self,
        *args: Any,
        decision: str,
        expected_confirmation: str | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        self.decision = decision
        expected = expected_confirmation or (
            "APPROVE DELETION" if decision == "APPROVED" else "REJECT DELETION"
        )
        self.expected_confirmation = expected
        self.fields["typed_confirmation"].help_text = f'Type "{expected}" exactly.'

    def clean_hold_reason_code(self) -> str:
        value = str(self.cleaned_data["hold_reason_code"]).strip()
        if value and (
            value != value.upper() or not value[0].isalpha() or not value.replace("_", "").isalnum()
        ):
            raise forms.ValidationError("Use an uppercase safe hold code such as LEGAL_HOLD.")
        return value

    def clean_typed_confirmation(self) -> str:
        value = str(self.cleaned_data["typed_confirmation"]).strip()
        if value != self.expected_confirmation:
            raise forms.ValidationError(f'Type "{self.expected_confirmation}" exactly to continue.')
        return value


class DeletionExecutionForm(forms.Form):
    impact_digest = forms.CharField(widget=forms.HiddenInput, max_length=64)
    typed_confirmation = forms.CharField(max_length=128)

    def __init__(self, *args: Any, expected_confirmation: str, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.expected_confirmation = expected_confirmation
        self.fields[
            "typed_confirmation"
        ].help_text = (
            f'Type "{expected_confirmation}" exactly. This action cannot be undone in Care4.'
        )

    def clean_typed_confirmation(self) -> str:
        value = str(self.cleaned_data["typed_confirmation"]).strip()
        if value != self.expected_confirmation:
            raise forms.ValidationError(
                f'Type "{self.expected_confirmation}" exactly to execute deletion.'
            )
        return value


class CandidateExportRequestForm(forms.Form):
    acknowledge_sensitive_export = forms.BooleanField(
        help_text=(
            "I understand an authorized privacy administrator must review and generate "
            "the export, and that a delivered copy leaves application-controlled retention."
        )
    )


class CandidateDeletionRequestForm(forms.Form):
    requested_classes = forms.MultipleChoiceField(
        choices=tuple(
            (value, DeletionDataClass(value).label) for value in CANDIDATE_SELF_DELETION_CLASSES
        ),
        widget=forms.CheckboxSelectMultiple,
        help_text=(
            "Select only your candidate-related data classes. A privacy administrator "
            "must review and execute the request."
        ),
    )
    acknowledge_backup_limitation = forms.BooleanField(
        help_text="External backups and manually copied exports require separate action."
    )

    def clean_requested_classes(self) -> list[str]:
        selected = list(self.cleaned_data["requested_classes"])
        if len(selected) != len(set(selected)):
            raise forms.ValidationError("Each deletion data class may be selected only once.")
        selected_set = set(selected)
        return [value for value in CANDIDATE_SELF_DELETION_CLASSES if value in selected_set]


class OrganizationRecordingControlsForm(forms.Form):
    recording_enabled = forms.BooleanField(
        required=False,
        label="Enable the organization recording gate",
        help_text=(
            "This gate alone never authorizes recording. The global feature gate, exact "
            "consent, accepted authority review, disclosure, and operator attestations "
            "must also pass."
        ),
    )
    raw_media_retention_days = forms.IntegerField(
        min_value=1,
        max_value=30,
        label="Raw-media retention (days)",
        help_text=(
            "The ordinary maximum is 30 days. Earlier deletion may occur after structured "
            "annotation or consent revocation."
        ),
    )
    acknowledge_recording_boundaries = forms.BooleanField(
        label="I confirm the recording boundaries",
        help_text=(
            "Recording must never start automatically, continue after objection or "
            "apparent unwillingness, capture intimate care, stage distress, or include an "
            "uninvolved third party without an approved basis."
        ),
    )


class OrganizationSyntheticSpeechControlsForm(forms.Form):
    synthetic_speech_enabled = forms.BooleanField(
        required=False,
        label="Enable optional non-identifying synthetic speech",
        help_text=(
            "This organization gate alone does not authorize use. A published "
            "communication style, exact purpose-specific consent, accepted authority "
            "review, an allowed operational mode, and a compatible browser-local voice "
            "are still required."
        ),
    )
    acknowledge_speech_boundaries = forms.BooleanField(
        label="I confirm the non-identifying speech boundaries",
        help_text=(
            "Speech remains optional presentation of visible simulated text. Exact voice "
            "cloning, remote TTS, raw-recording playback, candidate audio capture or "
            "analysis, generated-audio export, autoplay, and scoring from audio choices "
            "remain prohibited."
        ),
    )
