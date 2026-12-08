"""Strict, tenant-scoped forms for human-reviewed workforce workflows."""

from __future__ import annotations

import uuid
from typing import Any, cast

from django import forms
from django.db.models import QuerySet

from apps.care_profiles.models import CareRecipient, SourceLabel
from apps.governance.consent_policy import effective_consent_queryset
from apps.governance.models import ConsentGrant, ConsentPurpose, ConsentSubjectKind
from apps.organizations.models import Organization
from care4.json_tools import StrictJsonError, strict_json_loads

from .models import (
    AssignmentReview,
    CareWorker,
    FairnessStudy,
    ObservationWindow,
    OutcomeCategory,
    TrainingModuleProgress,
    TrainingPlan,
    TrainingState,
)
from .services import TRAINING_TRANSITIONS

SAFE_CODE_PATTERN = r"^[A-Z][A-Z0-9_]{0,79}$"
FAIRNESS_DOCUMENT_LIMIT = 262_144
ASSIGNMENT_REQUIREMENT_CHOICES = (
    ("LANGUAGE_CONFIRMED", "Human-confirmed task-relevant language ability"),
    ("AVAILABILITY_CONFIRMED", "Human-confirmed availability"),
    ("LOCATION_OR_TRAVEL_CONFIRMED", "Human-confirmed location or travel constraint"),
    ("CONTINUITY_PREFERENCE", "Documented continuity preference"),
    ("CARE_RECIPIENT_PREFERENCE", "Documented care-recipient preference"),
    ("SCENARIO_EVIDENCE", "Relevant human-reviewed simulation evidence"),
    ("TRAINING_STATUS", "Relevant training status"),
    ("CURRENT_READINESS", "Current version-linked readiness"),
    ("ASSIGNMENT_CONSTRAINT", "Other documented assignment constraint"),
)


class ConsentGrantChoiceField(forms.ModelChoiceField):  # type: ignore[type-arg]
    """Show only a pseudonymous grant reference and its versioned notice."""

    def label_from_instance(self, obj: ConsentGrant) -> str:
        return f"Grant {str(obj.id)[:8]} · notice {obj.notice_version}"


class RecipientChoiceField(forms.ModelChoiceField):  # type: ignore[type-arg]
    def label_from_instance(self, obj: CareRecipient) -> str:
        return obj.display_code


class WorkerMultipleChoiceField(forms.ModelMultipleChoiceField):  # type: ignore[type-arg]
    def label_from_instance(self, obj: CareWorker) -> str:
        return obj.display_code


class AssignmentChoiceField(forms.ModelChoiceField):  # type: ignore[type-arg]
    def label_from_instance(self, obj: AssignmentReview) -> str:
        return f"{obj.recipient.display_code} · discussion {str(obj.id)[:8]}"


class StudyChoiceField(forms.ModelChoiceField):  # type: ignore[type-arg]
    def label_from_instance(self, obj: FairnessStudy) -> str:
        return f"{obj.validation_study_identifier} · assessment {obj.assessment_version}"


def _selected_uuid(form: forms.Form, field_name: str) -> uuid.UUID | None:
    raw: object | None
    if form.is_bound:
        raw = form.data.get(field_name)
    else:
        raw = form.initial.get(field_name)
    if isinstance(raw, uuid.UUID):
        return raw
    if not isinstance(raw, str):
        return None
    try:
        return uuid.UUID(raw)
    except (TypeError, ValueError):
        return None


class TrainingTransitionForm(forms.Form):
    target = forms.ChoiceField(
        choices=(),
        label="Next training state",
        help_text="Only the next state allowed by the versioned workflow can be selected.",
    )

    def __init__(self, *args: Any, plan: TrainingPlan, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        targets = sorted(TRAINING_TRANSITIONS.get(plan.state, frozenset()))
        field = cast(forms.ChoiceField, self.fields["target"])
        field.choices = [(target, TrainingState(target).label) for target in targets]


class TrainingCheckpointForm(forms.Form):
    checkpoint_code = forms.ChoiceField(
        choices=(),
        widget=forms.RadioSelect,
        label="Learning checkpoint",
        help_text="Choose one reviewed objective to mark complete.",
    )
    request_token = forms.UUIDField(initial=uuid.uuid4, widget=forms.HiddenInput)

    def __init__(
        self,
        *args: Any,
        progress: TrainingModuleProgress,
        checkpoints: list[dict[str, Any]],
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        del progress
        field = cast(forms.ChoiceField, self.fields["checkpoint_code"])
        field.choices = [
            (str(item["code"]), str(item["title"]))
            for item in checkpoints
            if not bool(item.get("completed"))
        ]


class TrainingModuleActionForm(forms.Form):
    request_token = forms.UUIDField(initial=uuid.uuid4, widget=forms.HiddenInput)


class PracticeRetestForm(forms.Form):
    request_token = forms.UUIDField(initial=uuid.uuid4, widget=forms.HiddenInput)
    confirm_versions = forms.BooleanField(
        label="Use the baseline profile, scenario set, and rubric versions for practice",
        help_text=(
            "All exact purpose-specific consents are rechecked before a new attempt is created."
        ),
    )


class AssignmentReviewForm(forms.Form):
    recipient = RecipientChoiceField(
        queryset=CareRecipient.objects.none(),
        empty_label=None,
        help_text="Only active care recipients in the current organization are available.",
    )
    workers = WorkerMultipleChoiceField(
        queryset=CareWorker.objects.none(),
        widget=forms.CheckboxSelectMultiple,
        help_text="Select one or more active care workers; display order remains neutral.",
    )
    consent_grant = ConsentGrantChoiceField(
        queryset=ConsentGrant.objects.none(),
        empty_label="Select an effective assignment-support grant",
        help_text=(
            "The grant must be active, authority accepted, and specific to the selected "
            "care recipient and assignment-discussion purpose."
        ),
    )
    requirement_code = forms.ChoiceField(
        choices=ASSIGNMENT_REQUIREMENT_CHOICES,
        help_text="Select only a documented job- or care-relevant construct.",
    )
    requirement_description = forms.CharField(
        min_length=1,
        max_length=500,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text=(
            "Describe a confirmed job- or care-relevant requirement without protected traits "
            "or inferred personality."
        ),
    )
    requirement_source = forms.RegexField(
        regex=SAFE_CODE_PATTERN,
        max_length=80,
        help_text="A bounded customer-controlled source code.",
        error_messages={"invalid": "Use 1 to 80 uppercase letters, numbers, or underscores."},
    )
    requirement_is_required = forms.BooleanField(
        required=False,
        initial=True,
        label="This requirement is required",
    )
    job_or_care_relevance_confirmed = forms.BooleanField(
        label="I confirm this requirement is job- or care-relevant",
        help_text=(
            "Do not enter race, religion, disability, sex, gender, age, origin, accent, "
            "personality, appearance, or another protected characteristic or proxy."
        ),
    )

    def __init__(self, *args: Any, organization: Organization, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        recipients = CareRecipient.objects.filter(
            organization=organization,
            active=True,
        ).order_by("display_code", "id")
        workers = CareWorker.objects.filter(
            organization=organization,
            active=True,
        ).order_by("display_code", "id")
        recipient_field = cast(RecipientChoiceField, self.fields["recipient"])
        worker_field = cast(WorkerMultipleChoiceField, self.fields["workers"])
        consent_field = cast(ConsentGrantChoiceField, self.fields["consent_grant"])
        recipient_field.queryset = recipients
        worker_field.queryset = workers

        selected_id = _selected_uuid(self, "recipient")
        selected = recipients.filter(id=selected_id).first() if selected_id is not None else None
        if selected is None and not self.is_bound:
            selected = recipients.first()
            if selected is not None:
                recipient_field.initial = selected
        consent_field.queryset = (
            effective_consent_queryset(
                organization,
                subject_uuid=selected.id,
                purpose=ConsentPurpose.ASSIGNMENT_SUPPORT,
            )
            if selected is not None
            else ConsentGrant.objects.none()
        )

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean() or {}
        recipient = cleaned.get("recipient")
        grant = cleaned.get("consent_grant")
        workers = cleaned.get("workers")
        if isinstance(workers, QuerySet) and workers.count() > 100:
            self.add_error("workers", "Select no more than 100 care workers.")
        if isinstance(recipient, CareRecipient) and isinstance(grant, ConsentGrant):
            if (
                grant.organization_id != recipient.organization_id
                or grant.subject_uuid != recipient.id
                or grant.purpose != ConsentPurpose.ASSIGNMENT_SUPPORT
            ):
                self.add_error(
                    "consent_grant",
                    "Select an effective assignment-support grant for this care recipient.",
                )
        return cleaned

    def requirement(self) -> dict[str, object]:
        return {
            "code": self.cleaned_data["requirement_code"],
            "description": self.cleaned_data["requirement_description"],
            "required": self.cleaned_data["requirement_is_required"],
            "source": self.cleaned_data["requirement_source"],
        }


class AssignmentDecisionForm(forms.Form):
    decision_code = forms.ChoiceField(
        choices=(
            ("CONTINUE_HUMAN_DISCUSSION", "Continue human discussion"),
            ("REQUEST_MORE_INFORMATION", "Request more information"),
            ("REQUEST_ADDITIONAL_TRAINING", "Request additional training"),
            ("NO_ASSIGNMENT_DECISION_RECORDED", "No assignment decision recorded"),
        ),
        help_text="Care4 never assigns or rejects a care worker automatically.",
    )
    reason = forms.CharField(
        min_length=1,
        max_length=2000,
        widget=forms.Textarea(attrs={"rows": 4}),
        help_text="Record the accountable human reasoning and limitations.",
    )
    overrides = forms.CharField(
        max_length=2000,
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text="Record any human override of the displayed evidence.",
    )
    unresolved_risk = forms.CharField(
        max_length=2000,
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text="Record unresolved requirements or missing evidence requiring follow-up.",
    )
    additional_training_required = forms.BooleanField(required=False)


class OutcomeFollowUpForm(forms.Form):
    assignment = AssignmentChoiceField(
        queryset=AssignmentReview.objects.none(),
        empty_label=None,
        help_text="Only assignment discussions in the current organization are available.",
    )
    consent_grant = ConsentGrantChoiceField(
        queryset=ConsentGrant.objects.none(),
        empty_label="Select an effective outcome-follow-up grant",
        help_text=(
            "The grant must remain active, authority accepted, and specific to the "
            "selected recipient or candidate."
        ),
    )
    outcome_subject = forms.ChoiceField(
        choices=(),
        required=True,
        label="Person this observation is about",
        help_text=(
            "Choose the recipient or candidate who owns this follow-up record. "
            "Shared context must be minimized and separately authorized."
        ),
    )
    category = forms.ChoiceField(choices=OutcomeCategory.choices)
    observation_window = forms.ChoiceField(choices=ObservationWindow.choices)
    observed_on = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    authority_basis_code = forms.RegexField(
        regex=SAFE_CODE_PATTERN,
        max_length=80,
        help_text="A bounded customer-controlled authority-basis code.",
    )
    source_code = forms.RegexField(
        regex=SAFE_CODE_PATTERN,
        max_length=80,
        help_text="A bounded pseudonymous source code.",
    )
    source_label = forms.ChoiceField(choices=SourceLabel.choices)
    verification_status = forms.ChoiceField(
        choices=(
            ("UNVERIFIED", "Unverified"),
            ("PENDING", "Pending verification"),
            ("VERIFIED", "Verified by an authorized human"),
            ("DISPUTED", "Disputed"),
        )
    )
    details = forms.CharField(
        min_length=1,
        max_length=4000,
        widget=forms.Textarea(attrs={"rows": 5}),
        help_text=(
            "Encrypted descriptive details only. Do not claim that Care4 caused or "
            "prevented an outcome."
        ),
    )

    def __init__(self, *args: Any, organization: Organization, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        assignments = (
            AssignmentReview.objects.filter(
                organization=organization,
                matrix_record__isnull=False,
            )
            .select_related("recipient")
            .prefetch_related("candidate_workers")
            .order_by("-created_at", "id")
        )
        assignment_field = cast(AssignmentChoiceField, self.fields["assignment"])
        consent_field = cast(ConsentGrantChoiceField, self.fields["consent_grant"])
        assignment_field.queryset = assignments

        selected_id = _selected_uuid(self, "assignment")
        selected = assignments.filter(id=selected_id).first() if selected_id is not None else None
        if selected is None and not self.is_bound:
            selected = assignments.first()
            if selected is not None:
                assignment_field.initial = selected
        subject_field = cast(forms.ChoiceField, self.fields["outcome_subject"])
        subject_choices: list[tuple[str, str]] = []
        default_subject = ""
        if selected is not None:
            default_subject = f"{ConsentSubjectKind.CARE_RECIPIENT}|{selected.recipient_id}"
            subject_choices.append(
                (
                    default_subject,
                    f"Recipient — {selected.recipient.display_code} — fictional",
                )
            )
            for worker in selected.candidate_workers.order_by("display_code", "id"):
                candidate_id = worker.user_id or worker.id
                subject_choices.append(
                    (
                        f"{ConsentSubjectKind.CARE_WORKER_CANDIDATE}|{candidate_id}",
                        f"Candidate — {worker.display_code} — fictional",
                    )
                )
            subject_field.initial = default_subject
        subject_field.choices = subject_choices
        selected_subject = (
            str(self.data.get("outcome_subject") or default_subject)
            if self.is_bound
            else default_subject
        )
        subject_kind: str = ConsentSubjectKind.CARE_RECIPIENT
        subject_uuid = selected.recipient_id if selected is not None else None
        if "|" in selected_subject:
            raw_kind, raw_uuid = selected_subject.split("|", 1)
            try:
                parsed_uuid = uuid.UUID(raw_uuid)
            except ValueError:
                parsed_uuid = None
            if raw_kind in ConsentSubjectKind.values and parsed_uuid is not None:
                subject_kind = raw_kind
                subject_uuid = parsed_uuid
        consent_field.queryset = (
            effective_consent_queryset(
                organization,
                subject_uuid=subject_uuid,
                purpose=ConsentPurpose.OUTCOME_FOLLOW_UP,
                subject_kind=subject_kind,
            )
            if selected is not None and subject_uuid is not None
            else ConsentGrant.objects.none()
        )

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean() or {}
        assignment = cleaned.get("assignment")
        grant = cleaned.get("consent_grant")
        outcome_subject = cleaned.get("outcome_subject")
        subject_kind = ""
        subject_uuid = None
        if isinstance(outcome_subject, str) and "|" in outcome_subject:
            subject_kind, raw_uuid = outcome_subject.split("|", 1)
            try:
                subject_uuid = uuid.UUID(raw_uuid)
            except ValueError:
                subject_uuid = None
        if isinstance(assignment, AssignmentReview):
            allowed_subjects = {
                (
                    ConsentSubjectKind.CARE_RECIPIENT,
                    assignment.recipient_id,
                ),
                *{
                    (
                        ConsentSubjectKind.CARE_WORKER_CANDIDATE,
                        worker.user_id or worker.id,
                    )
                    for worker in assignment.candidate_workers.all()
                },
            }
            if (subject_kind, subject_uuid) not in allowed_subjects:
                self.add_error(
                    "outcome_subject",
                    "Choose a person represented in this assignment discussion.",
                )
        if isinstance(assignment, AssignmentReview) and isinstance(grant, ConsentGrant):
            if (
                grant.organization_id != assignment.organization_id
                or grant.subject_kind != subject_kind
                or grant.subject_uuid != subject_uuid
                or grant.purpose != ConsentPurpose.OUTCOME_FOLLOW_UP
            ):
                self.add_error(
                    "consent_grant",
                    "Select an effective outcome-follow-up grant for this assignment.",
                )
        return cleaned


class FairnessAggregateImportForm(forms.Form):
    study = StudyChoiceField(
        queryset=FairnessStudy.objects.none(),
        empty_label=None,
        help_text="Import only into an existing study in the current organization.",
    )
    document = forms.CharField(
        max_length=FAIRNESS_DOCUMENT_LIMIT,
        widget=forms.Textarea(
            attrs={
                "rows": 14,
                "spellcheck": "false",
            }
        ),
        help_text=(
            "Strict aggregate-fairness JSON only. Duplicate keys, unknown fields, "
            "person-level identifiers, and cells below ten are rejected."
        ),
    )

    def __init__(self, *args: Any, organization: Organization, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        study_field = cast(StudyChoiceField, self.fields["study"])
        study_field.queryset = FairnessStudy.objects.filter(organization=organization).order_by(
            "validation_study_identifier", "id"
        )

    def clean_document(self) -> dict[str, Any]:
        raw = self.cleaned_data["document"]
        try:
            parsed = strict_json_loads(raw, max_bytes=FAIRNESS_DOCUMENT_LIMIT)
        except StrictJsonError as exc:
            raise forms.ValidationError(str(exc)) from exc
        if not isinstance(parsed, dict):
            raise forms.ValidationError("The aggregate fairness document must be a JSON object.")
        return cast(dict[str, Any], parsed)

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean() or {}
        study = cleaned.get("study")
        document = cleaned.get("document")
        if isinstance(study, FairnessStudy) and isinstance(document, dict):
            if document.get("study_id") != str(study.id):
                self.add_error("document", "The document study identifier does not match.")
            if document.get("organization_id") != str(study.organization_id):
                self.add_error("document", "The document organization identifier does not match.")
            if document.get("assessment_version") != study.assessment_version:
                self.add_error("document", "The document assessment version does not match.")
        return cleaned
