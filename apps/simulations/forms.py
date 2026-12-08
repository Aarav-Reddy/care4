from __future__ import annotations

import uuid
from typing import Any, cast

from django import forms
from django.db.models import QuerySet

from apps.care_profiles.models import ProfileVersion
from apps.governance.models import (
    ConsentGrant,
    ConsentPurpose,
    ConsentSubjectKind,
)
from apps.organizations.models import User

from .models import (
    Assessment,
    CriterionFinding,
    ScenarioSet,
    SecondReviewDecision,
    SimulationTurn,
    SystemDraftDisposition,
)
from .services import (
    HUMAN_OUTCOMES,
    NOTICE_DIGEST,
    NOTICE_VERSION,
    assessment_plan_payload,
    load_ontology,
    load_rubric,
)


class ConsentGrantChoiceField(forms.ModelChoiceField):  # type: ignore[type-arg]
    subject_labels: dict[uuid.UUID, str]

    def label_from_instance(self, obj: ConsentGrant) -> str:
        subject_label = getattr(self, "subject_labels", {}).get(
            obj.subject_uuid,
            "Selected recipient",
        )
        expiry = obj.expires_at.date().isoformat() if obj.expires_at else "no scheduled expiry"
        return (
            f"{subject_label} · {obj.get_purpose_display()} · {obj.get_status_display()} "
            f"· expires {expiry} · notice {obj.notice_version} · ref {str(obj.id)[:8]}"
        )


class ScenarioSetChoiceField(forms.ModelChoiceField):  # type: ignore[type-arg]
    def label_from_instance(self, obj: ScenarioSet) -> str:
        recipient = obj.profile_version.recipient
        return (
            f"{recipient.display_code} · {obj.instances.count()} representative scenarios "
            f"· {obj.get_state_display()} · set {str(obj.id)[:8]}"
        )


class CandidateChoiceField(forms.ModelChoiceField):  # type: ignore[type-arg]
    def label_from_instance(self, obj: User) -> str:
        label = obj.display_label.strip() or obj.username
        return f"{label} · fictional candidate {str(obj.id)[:8]}"


class CandidateMultipleChoiceField(forms.ModelMultipleChoiceField):  # type: ignore[type-arg]
    def label_from_instance(self, obj: User) -> str:
        label = obj.display_label.strip() or obj.username
        return f"{label} · fictional candidate {str(obj.id)[:8]}"


class SimulationTurnChoiceField(forms.ModelChoiceField):  # type: ignore[type-arg]
    def label_from_instance(self, obj: SimulationTurn) -> str:
        return (
            f"Turn {obj.sequence} · scenario {obj.scenario_instance.ordinal} "
            f"· {obj.scenario_instance.category.replace('_', ' ').title()}"
        )


class ProfileVersionChoiceField(forms.ModelChoiceField):  # type: ignore[type-arg]
    def label_from_instance(self, obj: ProfileVersion) -> str:
        return (
            f"{obj.recipient.display_code} · published profile v{obj.version_number} "
            f"· ref {str(obj.id)[:8]}"
        )


def _selected_uuid(form: forms.Form, field_name: str) -> uuid.UUID | None:
    if form.is_bound:
        raw: object | None = form.data.get(form.add_prefix(field_name))
    else:
        raw = form.initial.get(field_name) or form.fields[field_name].initial
    if hasattr(raw, "pk"):
        raw = cast(Any, raw).pk
    if isinstance(raw, uuid.UUID):
        return raw
    if not isinstance(raw, str):
        return None
    try:
        return uuid.UUID(raw)
    except (TypeError, ValueError):
        return None


class ScenarioGenerationForm(forms.Form):
    profile_id = ProfileVersionChoiceField(
        queryset=ProfileVersion.objects.none(),
        empty_label="Select a published recipient profile",
        label="Recipient profile",
    )
    consent_grant = ConsentGrantChoiceField(
        queryset=ConsentGrant.objects.none(),
        empty_label="Select an effective scenario-use grant",
        error_messages={
            "invalid_choice": (
                "Select a currently effective scenario-use grant for this care recipient."
            )
        },
        help_text=(
            "The selected grant must match the profile recipient and is permanently "
            "bound to the generated scenario set."
        ),
    )
    categories = forms.MultipleChoiceField(required=False, choices=())
    seed = forms.IntegerField(min_value=0, max_value=9_223_372_036_854_775_807)
    count = forms.IntegerField(
        min_value=6,
        max_value=10,
        initial=8,
        help_text=("Choose no more scenarios than the selected published categories can supply."),
    )

    def __init__(
        self,
        *args: Any,
        profiles: QuerySet[ProfileVersion] | None = None,
        consent_grants: QuerySet[ConsentGrant] | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        profile_field = self.fields["profile_id"]
        if not isinstance(profile_field, forms.ModelChoiceField):
            raise TypeError("Recipient-profile choice field is misconfigured")
        available_profiles = profiles if profiles is not None else ProfileVersion.objects.none()
        profile_field.queryset = available_profiles
        selected_profile_id = _selected_uuid(self, "profile_id")
        selected_profile = (
            available_profiles.filter(id=selected_profile_id).first()
            if selected_profile_id is not None
            else None
        )
        if selected_profile is None and not self.is_bound:
            selected_profile = available_profiles.order_by(
                "recipient__display_code",
                "version_number",
                "id",
            ).first()
            if selected_profile is not None:
                profile_field.initial = selected_profile
        grant_field = self.fields["consent_grant"]
        if not isinstance(grant_field, ConsentGrantChoiceField):
            raise TypeError("Scenario-use consent field is misconfigured")
        available_grants = (
            consent_grants if consent_grants is not None else ConsentGrant.objects.none()
        )
        grant_field.queryset = (
            available_grants.filter(
                subject_kind=ConsentSubjectKind.CARE_RECIPIENT,
                subject_uuid=selected_profile.recipient_id,
                purpose=ConsentPurpose.SCENARIO_USE,
            )
            if selected_profile is not None
            else ConsentGrant.objects.none()
        )
        grant_field.subject_labels = (
            {selected_profile.recipient_id: selected_profile.recipient.display_code}
            if selected_profile is not None
            else {}
        )
        ontology = load_ontology()
        categories = sorted({str(item["category"]) for item in ontology.get("templates", [])})
        cast(forms.MultipleChoiceField, self.fields["categories"]).choices = [
            (item, item.replace("_", " ").title()) for item in categories
        ]

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean() or {}
        categories = cleaned.get("categories") or []
        count = cleaned.get("count")
        profile = cleaned.get("profile_id")
        grant = cleaned.get("consent_grant")
        if isinstance(profile, ProfileVersion) and isinstance(grant, ConsentGrant):
            if (
                grant.organization_id != profile.organization_id
                or grant.subject_kind != ConsentSubjectKind.CARE_RECIPIENT
                or grant.subject_uuid != profile.recipient_id
                or grant.purpose != ConsentPurpose.SCENARIO_USE
            ):
                self.add_error(
                    "consent_grant",
                    "Select an effective scenario-use grant for this care recipient.",
                )
        ontology = load_ontology()
        available = {
            str(item["template_id"])
            for item in ontology.get("templates", [])
            if not categories or item.get("category") in categories
        }
        if isinstance(count, int) and count > len(available):
            self.add_error(
                "count",
                (
                    f"Only {len(available)} published scenario template(s) match those "
                    "categories. Reduce the count or choose more categories."
                ),
            )
        return cleaned


class SimulationAssignmentForm(forms.Form):
    scenario_set = ScenarioSetChoiceField(
        queryset=ScenarioSet.objects.none(),
        empty_label="Select a published recipient scenario set",
    )
    candidates = CandidateMultipleChoiceField(
        queryset=User.objects.none(),
        widget=forms.CheckboxSelectMultiple,
        label="Fictional candidates",
        help_text=(
            "Select one or more candidates. Each receives an independent attempt with "
            "their own active participation and assessment-retention grants."
        ),
    )
    simulation_consent = ConsentGrantChoiceField(
        queryset=ConsentGrant.objects.none(),
        empty_label="Select effective recipient simulation consent",
        error_messages={
            "invalid_choice": (
                "Select a currently effective simulation grant for this care recipient."
            )
        },
    )
    request_token = forms.UUIDField(initial=uuid.uuid4, widget=forms.HiddenInput)

    def __init__(
        self,
        *args: Any,
        scenario_sets: QuerySet[ScenarioSet] | None = None,
        candidates: QuerySet[User] | None = None,
        simulation_consents: QuerySet[ConsentGrant] | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        querysets: dict[str, QuerySet[Any]] = {
            "scenario_set": (
                scenario_sets if scenario_sets is not None else ScenarioSet.objects.none()
            ),
            "candidates": candidates if candidates is not None else User.objects.none(),
            "simulation_consent": (
                simulation_consents
                if simulation_consents is not None
                else ConsentGrant.objects.none()
            ),
        }
        for field_name, queryset in querysets.items():
            field = self.fields[field_name]
            if not isinstance(field, forms.ModelChoiceField):
                raise TypeError(f"{field_name} choice field is misconfigured")
            field.queryset = queryset
        scenario_field = cast(ScenarioSetChoiceField, self.fields["scenario_set"])
        available_sets = scenario_sets if scenario_sets is not None else ScenarioSet.objects.none()
        selected_set_id = _selected_uuid(self, "scenario_set")
        selected_set = (
            available_sets.filter(id=selected_set_id).first()
            if selected_set_id is not None
            else None
        )
        if selected_set is None and not self.is_bound:
            selected_set = available_sets.order_by(
                "profile_version__recipient__display_code",
                "id",
            ).first()
            if selected_set is not None:
                scenario_field.initial = selected_set
        consent_field = cast(ConsentGrantChoiceField, self.fields["simulation_consent"])
        available_consents = querysets["simulation_consent"]
        consent_field.queryset = (
            available_consents.filter(
                subject_kind=ConsentSubjectKind.CARE_RECIPIENT,
                subject_uuid=selected_set.profile_version.recipient_id,
                purpose=ConsentPurpose.SIMULATION,
            )
            if selected_set is not None
            else ConsentGrant.objects.none()
        )
        consent_field.subject_labels = (
            {
                selected_set.profile_version.recipient_id: (
                    selected_set.profile_version.recipient.display_code
                )
            }
            if selected_set is not None
            else {}
        )

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean() or {}
        scenario_set = cleaned.get("scenario_set")
        grant = cleaned.get("simulation_consent")
        if isinstance(scenario_set, ScenarioSet) and isinstance(grant, ConsentGrant):
            if (
                grant.organization_id != scenario_set.organization_id
                or grant.subject_kind != ConsentSubjectKind.CARE_RECIPIENT
                or grant.subject_uuid != scenario_set.profile_version.recipient_id
                or grant.purpose != ConsentPurpose.SIMULATION
            ):
                self.add_error(
                    "simulation_consent",
                    "Select an effective simulation grant for this care recipient.",
                )
        return cleaned

    def clean_candidates(self) -> QuerySet[User]:
        candidates = cast(QuerySet[User], self.cleaned_data["candidates"])
        if candidates.count() > 25:
            raise forms.ValidationError("Select no more than 25 fictional candidates at once.")
        return candidates


class CandidateNoticeForm(forms.Form):
    understood = forms.BooleanField(
        label=(
            "I reviewed this notice and understand that participation is optional, "
            "structured actions are evidence, and results require human review."
        )
    )
    notice_version = forms.CharField(
        initial=NOTICE_VERSION,
        widget=forms.HiddenInput,
    )
    disclosure_digest = forms.CharField(
        initial=NOTICE_DIGEST,
        widget=forms.HiddenInput,
    )

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean() or {}
        if (
            cleaned.get("notice_version") != NOTICE_VERSION
            or cleaned.get("disclosure_digest") != NOTICE_DIGEST
        ):
            raise forms.ValidationError(
                "The notice changed. Reload this page and review the current version."
            )
        return cleaned


class SimulationControlForm(forms.Form):
    """Optimistic-lock and idempotency fields for a session control action."""

    expected_revision = forms.IntegerField(min_value=0, widget=forms.HiddenInput)
    request_token = forms.UUIDField(widget=forms.HiddenInput)


class SimulationTurnForm(forms.Form):
    action_codes = forms.ChoiceField(choices=(), widget=forms.RadioSelect)
    question_code = forms.ChoiceField(choices=(), required=False)
    rationale = forms.CharField(
        max_length=2000,
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text=(
            "Optional reviewer evidence only. It is encrypted and never automatically scored."
        ),
    )
    expected_revision = forms.IntegerField(min_value=0, widget=forms.HiddenInput)
    request_token = forms.UUIDField(widget=forms.HiddenInput)

    def __init__(self, *args: Any, actions: list[str], **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        cast(forms.ChoiceField, self.fields["action_codes"]).choices = [
            (code, code.replace("_", " ").title()) for code in actions
        ]
        cast(forms.ChoiceField, self.fields["question_code"]).choices = [
            ("", "No clarifying question"),
            *[
                (code, code.replace("_", " ").title())
                for code in actions
                if code.startswith("ASK_")
            ],
        ]

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean() or {}
        action_code = cleaned.get("action_codes")
        if isinstance(action_code, str):
            cleaned["action_codes"] = [action_code]
        return cleaned


class AccommodationForm(forms.Form):
    requested_adjustment = forms.CharField(
        max_length=2000,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text="Describe the delivery adjustment needed; unnecessary diagnosis is not required.",
    )


class FindingForm(forms.Form):
    criterion_code = forms.ChoiceField(choices=())
    finding = forms.ChoiceField(choices=CriterionFinding.choices)
    turn = SimulationTurnChoiceField(
        queryset=SimulationTurn.objects.none(),
        empty_label="Select structured turn evidence",
    )
    observed_action = forms.CharField(max_length=2000)
    evidence_excerpt = forms.CharField(max_length=500, widget=forms.Textarea(attrs={"rows": 2}))
    explanation = forms.CharField(max_length=2000, widget=forms.Textarea(attrs={"rows": 3}))
    uncertainty = forms.CharField(max_length=1000, widget=forms.Textarea(attrs={"rows": 2}))

    def __init__(
        self,
        *args: Any,
        assessment: Assessment | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        rubric = load_rubric()
        allowed_codes = {str(item["criterion_code"]) for item in rubric["criteria"]}
        if assessment is not None:
            assessment_plan = assessment.assessment_plan
            if assessment_plan is not None:
                plan = assessment_plan_payload(assessment_plan)
                allowed_codes &= {str(item["criterion_code"]) for item in plan["selected_criteria"]}
        cast(forms.ChoiceField, self.fields["criterion_code"]).choices = [
            (item["criterion_code"], item["title"])
            for item in rubric["criteria"]
            if item["criterion_code"] in allowed_codes
        ]
        turn_field = self.fields["turn"]
        if not isinstance(turn_field, forms.ModelChoiceField):
            raise TypeError("Assessment turn choice field is misconfigured")
        turn_field.queryset = (
            SimulationTurn.objects.filter(session=assessment.session)
            .select_related("scenario_instance")
            .order_by("sequence", "id")
            if assessment is not None
            else SimulationTurn.objects.none()
        )


class SystemDraftDispositionForm(forms.Form):
    disposition = forms.ChoiceField(
        label="Disposition (required)",
        choices=(
            (SystemDraftDisposition.ACCEPTED, "Accept as a human finding"),
            (SystemDraftDisposition.AMENDED, "Amend into a human finding"),
            (SystemDraftDisposition.DISMISSED, "Dismiss the draft"),
        ),
    )
    finding = forms.ChoiceField(
        choices=(("", "No finding"), *CriterionFinding.choices),
        required=False,
        label="Human finding (required when accepting or amending)",
    )
    explanation = forms.CharField(
        max_length=2000,
        required=False,
        label="Human explanation (required when accepting or amending)",
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text="Required when accepting or amending. Explain the human judgment.",
    )
    uncertainty = forms.CharField(
        max_length=1000,
        required=False,
        label="Uncertainty or missing information (optional)",
        widget=forms.Textarea(attrs={"rows": 2}),
    )
    dismissal_reason = forms.CharField(
        max_length=2000,
        required=False,
        label="Dismissal reason (required when dismissing)",
        widget=forms.Textarea(attrs={"rows": 2}),
        help_text="Required when dismissing a system draft.",
    )


class ReconciliationForm(forms.Form):
    outcome = forms.ChoiceField(
        label="Human-reviewed outcome (required)",
        choices=[(item, item.replace("_", " ").title()) for item in sorted(HUMAN_OUTCOMES)],
    )
    explanation = forms.CharField(
        label="Reconciliation explanation (required)",
        max_length=4000,
        widget=forms.Textarea(attrs={"rows": 5}),
    )
    uncertainty = forms.CharField(
        max_length=2000,
        required=False,
        label="Uncertainty or missing information (optional)",
        widget=forms.Textarea(attrs={"rows": 3}),
    )
    acknowledge_limitations = forms.BooleanField(
        label=(
            "I reviewed both human decisions, the structured evidence, uncertainty, and "
            "limitations. This reconciliation is not an employment decision."
        )
    )


class FinalizeAssessmentForm(forms.Form):
    outcome = forms.ChoiceField(
        choices=[(item, item.replace("_", " ").title()) for item in sorted(HUMAN_OUTCOMES)]
    )
    acknowledge_scenario_limitations = forms.BooleanField()
    acknowledge_profile_source_limitations = forms.BooleanField()
    acknowledge_accommodation_status = forms.BooleanField()
    acknowledge_uncertainty = forms.BooleanField()
    acknowledge_no_employment_decision = forms.BooleanField()


class SecondReviewForm(forms.Form):
    decision = forms.ChoiceField(choices=SecondReviewDecision.choices)
    acknowledge_scenario_limitations = forms.BooleanField()
    acknowledge_profile_source_limitations = forms.BooleanField()
    acknowledge_accommodation_status = forms.BooleanField()
    acknowledge_uncertainty = forms.BooleanField()
    acknowledge_no_employment_decision = forms.BooleanField()


class AppealForm(forms.Form):
    request_text = forms.CharField(
        max_length=4000,
        widget=forms.Textarea(attrs={"rows": 5}),
        help_text="Describe the correction or human review requested.",
    )


class AppealResponseForm(forms.Form):
    outcome = forms.ChoiceField(
        choices=(
            ("SUSTAINED", "Sustain the reviewed assessment"),
            ("AMENDED", "Amend the reviewed assessment"),
        ),
        help_text="This records a human response; it never creates an employment decision.",
    )
    response_text = forms.CharField(
        max_length=4000,
        widget=forms.Textarea(attrs={"rows": 5}),
        help_text="Explain the human response, correction, uncertainty, and any next step.",
    )


class PackageExportForm(forms.Form):
    export_format = forms.ChoiceField(
        choices=(
            ("plaintext", "Signed plaintext JSON"),
            ("passphrase", "Passphrase-encrypted package"),
        )
    )
    passphrase = forms.CharField(
        min_length=12,
        max_length=1024,
        required=False,
        widget=forms.PasswordInput(render_value=False),
        help_text="Required for encrypted export. Care4 never stores or logs this passphrase.",
    )

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean() or {}
        if cleaned.get("export_format") == "passphrase" and not cleaned.get("passphrase"):
            self.add_error("passphrase", "A passphrase is required for encrypted export.")
        return cleaned
