from __future__ import annotations

import re
import uuid
from typing import Any

from django import forms
from django.db.models import QuerySet

from apps.governance.models import (
    ConsentGrant,
    ConsentPurpose,
    ConsentSubjectKind,
)
from care4.text_safety import PlainSpeechTextError, validate_plain_speech_text

from .models import (
    CareRecipient,
    ProfileDimension,
    RoutineCaptureMode,
    RoutineContext,
    SourceLabel,
    VerificationStatus,
)


class RecipientForm(forms.Form):
    display_code = forms.CharField(
        max_length=80,
        help_text="Use a pseudonymous customer-controlled code, not a person's name.",
    )


class ConsentGrantChoiceField(forms.ModelChoiceField):  # type: ignore[type-arg]
    subject_labels: dict[uuid.UUID, str]

    def label_from_instance(self, obj: ConsentGrant) -> str:
        expiry = obj.expires_at.date().isoformat() if obj.expires_at else "no scheduled expiry"
        subject_label = getattr(self, "subject_labels", {}).get(obj.subject_uuid)
        subject_prefix = f"{subject_label} · " if subject_label else ""
        return (
            f"{subject_prefix}{obj.get_purpose_display()} · {obj.get_status_display()} · "
            f"notice {obj.notice_version} · expires {expiry} · ref {str(obj.id)[:8]}"
        )


class RecipientChoiceField(forms.ModelChoiceField):  # type: ignore[type-arg]
    def label_from_instance(self, obj: CareRecipient) -> str:
        state = "active" if obj.active else "inactive"
        demo = "fictional demo recipient" if obj.is_demo else "care recipient"
        return f"{obj.display_code} · {demo} · {state} · ref {str(obj.id)[:8]}"


class ProfileItemForm(forms.Form):
    contribution_consent_grant = ConsentGrantChoiceField(
        queryset=ConsentGrant.objects.none(),
        empty_label="Select an effective profile-contribution grant",
        help_text=(
            "The selected grant is bound to this profile version when its first item is saved."
        ),
    )
    dimension = forms.ChoiceField(choices=ProfileDimension.choices)
    source_label = forms.ChoiceField(choices=SourceLabel.choices)
    source_date = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    review_by = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}),
        help_text="Optional source-review date. Expired items are excluded from new scenarios.",
    )
    content = forms.CharField(
        max_length=4000,
        widget=forms.Textarea(attrs={"rows": 5}),
        help_text=(
            "State only what the source supports. Do not diagnose or infer intent or emotion."
        ),
    )
    source_reference = forms.CharField(
        max_length=500,
        help_text="Describe the authorized source; the description is encrypted.",
    )
    applicable_context = forms.CharField(
        max_length=1000, required=False, widget=forms.Textarea(attrs={"rows": 2})
    )
    conflict_group = forms.CharField(
        max_length=64,
        required=False,
        help_text="Use the same neutral conflict code for statements that disagree.",
    )
    may_use_for_scenarios = forms.BooleanField(required=False, initial=True)
    verification_status = forms.ChoiceField(
        choices=(
            (VerificationStatus.PENDING, "Pending independent review"),
            (VerificationStatus.UNVERIFIED, "Unverified report"),
            (VerificationStatus.CONFLICTED, "Unresolved conflict"),
        ),
        initial=VerificationStatus.PENDING,
        help_text=(
            "Contributors cannot verify or reject their own statements. An independent "
            "authorized reviewer makes those decisions on the review screen."
        ),
    )

    def __init__(
        self,
        *args: Any,
        consent_grants: QuerySet[ConsentGrant] | None = None,
        bound_consent_grant: ConsentGrant | None = None,
        source_choices: tuple[tuple[str, str], ...] | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        field = self.fields["contribution_consent_grant"]
        if not isinstance(field, forms.ModelChoiceField):
            raise TypeError("Profile contribution consent field is misconfigured")
        field.queryset = (
            consent_grants if consent_grants is not None else ConsentGrant.objects.none()
        )
        if bound_consent_grant is not None:
            field.initial = bound_consent_grant
            field.disabled = True
            field.help_text = (
                "This profile version is permanently bound to the displayed grant. "
                "Its current effectiveness is checked again on every write and publication."
            )
        if source_choices is not None:
            source_field = self.fields["source_label"]
            if not isinstance(source_field, forms.ChoiceField):
                raise TypeError("Profile source-label field is misconfigured")
            source_field.choices = source_choices


class ProfileItemReviewForm(forms.Form):
    verification_status = forms.ChoiceField(
        choices=(
            (VerificationStatus.VERIFIED, "Verified source"),
            (VerificationStatus.REJECTED, "Rejected after review"),
            (VerificationStatus.CONFLICTED, "Unresolved conflict"),
            (VerificationStatus.PENDING, "Return to pending"),
            (VerificationStatus.UNVERIFIED, "Mark unverified"),
        )
    )
    may_use_for_scenarios = forms.BooleanField(
        required=False,
        help_text=(
            "Only supported, non-rejected, non-conflicted, non-speculative items may be used."
        ),
    )
    conflict_group = forms.CharField(
        max_length=64,
        required=False,
        help_text="Use the same neutral code on statements that remain in conflict.",
    )


class ProfileRevisionForm(forms.Form):
    contribution_consent_grant = ConsentGrantChoiceField(
        queryset=ConsentGrant.objects.none(),
        empty_label="Select a new effective profile-contribution grant",
        help_text=(
            "A revision is a new immutable version and must bind a currently effective "
            "replacement grant. The published version remains unchanged."
        ),
    )

    def __init__(
        self,
        *args: Any,
        consent_grants: QuerySet[ConsentGrant] | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        field = self.fields["contribution_consent_grant"]
        if not isinstance(field, forms.ModelChoiceField):
            raise TypeError("Profile revision consent field is misconfigured")
        field.queryset = (
            consent_grants if consent_grants is not None else ConsentGrant.objects.none()
        )


class RoutineInteractionForm(forms.Form):
    recipient = RecipientChoiceField(
        queryset=CareRecipient.objects.none(),
        empty_label="Select an eligible care recipient",
    )
    context = forms.ChoiceField(choices=RoutineContext.choices)
    manual_only = forms.BooleanField(
        required=False,
        initial=True,
        help_text=(
            "Recommended. Create the complete structured annotation route without requesting "
            "microphone or camera permission or retaining raw media."
        ),
    )
    recording_kind = forms.ChoiceField(
        required=False,
        choices=(
            (RoutineCaptureMode.AUDIO_RECORDING, "Audio-only communication sample"),
            (RoutineCaptureMode.VIDEO_RECORDING, "Video and audio (deliberate camera request)"),
        ),
        initial=RoutineCaptureMode.AUDIO_RECORDING,
    )
    recording_consent_grant = ConsentGrantChoiceField(
        queryset=ConsentGrant.objects.none(),
        required=False,
        empty_label="Select exact recording consent",
        error_messages={
            "invalid_choice": (
                "Select a currently effective recording grant for this care recipient."
            )
        },
    )

    def __init__(
        self,
        *args: Any,
        recipients: QuerySet[CareRecipient] | None = None,
        recording_grants: QuerySet[ConsentGrant] | None = None,
        recording_available: bool = False,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        recipient_field = self.fields["recipient"]
        grant_field = self.fields["recording_consent_grant"]
        if not isinstance(recipient_field, forms.ModelChoiceField) or not isinstance(
            grant_field, forms.ModelChoiceField
        ):
            raise TypeError("Routine interaction choice fields are misconfigured")
        recipient_field.queryset = (
            recipients if recipients is not None else CareRecipient.objects.none()
        )
        selected_recipient: CareRecipient | None = None
        if self.is_bound:
            raw_recipient = self.data.get(self.add_prefix("recipient"))
            try:
                selected_recipient_id = uuid.UUID(str(raw_recipient))
            except (TypeError, ValueError):
                selected_recipient_id = None
            if selected_recipient_id is not None:
                selected_recipient = recipient_field.queryset.filter(
                    id=selected_recipient_id
                ).first()
        else:
            selected_recipient = recipient_field.queryset.order_by("display_code", "id").first()
            if selected_recipient is not None:
                recipient_field.initial = selected_recipient
        available_grants = (
            recording_grants if recording_grants is not None else ConsentGrant.objects.none()
        )
        grant_field.queryset = (
            available_grants.filter(
                subject_kind=ConsentSubjectKind.CARE_RECIPIENT,
                subject_uuid=selected_recipient.id,
                purpose=ConsentPurpose.ROUTINE_RECORDING,
            )
            if selected_recipient is not None
            else ConsentGrant.objects.none()
        )
        if isinstance(grant_field, ConsentGrantChoiceField):
            grant_field.subject_labels = (
                {selected_recipient.id: selected_recipient.display_code}
                if selected_recipient is not None
                else {}
            )
        self.recording_available = recording_available
        if not recording_available:
            self.fields["recording_kind"].disabled = True
            grant_field.disabled = True
            grant_field.help_text = (
                "Optional recording is unavailable. Manual structured annotation remains complete."
            )

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean() or {}
        recipient = cleaned.get("recipient")
        manual_only = cleaned.get("manual_only") is True
        grant = cleaned.get("recording_consent_grant")
        if manual_only:
            if grant is not None:
                self.add_error(
                    "recording_consent_grant",
                    "Manual-only records do not bind recording consent.",
                )
            cleaned["capture_mode"] = RoutineCaptureMode.MANUAL_ONLY
            return cleaned
        if not self.recording_available:
            self.add_error(
                "manual_only",
                "Recording is unavailable; keep manual-only selected.",
            )
        capture_mode = cleaned.get("recording_kind")
        if capture_mode not in {
            RoutineCaptureMode.AUDIO_RECORDING,
            RoutineCaptureMode.VIDEO_RECORDING,
        }:
            self.add_error("recording_kind", "Choose audio-only or deliberate video capture.")
        if grant is None:
            self.add_error(
                "recording_consent_grant",
                "Select an effective purpose-specific recording grant.",
            )
        elif recipient is not None:
            if (
                grant.organization_id != recipient.organization_id
                or grant.subject_kind != ConsentSubjectKind.CARE_RECIPIENT
                or grant.subject_uuid != recipient.id
                or grant.purpose != ConsentPurpose.ROUTINE_RECORDING
            ):
                self.add_error(
                    "recording_consent_grant",
                    "Select an effective recording grant for this care recipient.",
                )
        cleaned["capture_mode"] = capture_mode
        return cleaned


class RoutineAnnotationForm(forms.Form):
    retention_consent_grant = ConsentGrantChoiceField(
        queryset=ConsentGrant.objects.none(),
        empty_label="Select an effective routine-retention grant",
        help_text=(
            "The first annotation permanently binds this interaction to the selected "
            "routine-retention grant."
        ),
    )
    routine = forms.CharField(max_length=500)
    routine_source_label = forms.ChoiceField(choices=SourceLabel.choices)
    preceding_event = forms.CharField(max_length=1000, widget=forms.Textarea(attrs={"rows": 2}))
    preceding_event_source_label = forms.ChoiceField(choices=SourceLabel.choices)
    request_made = forms.CharField(max_length=1000, widget=forms.Textarea(attrs={"rows": 2}))
    request_made_source_label = forms.ChoiceField(choices=SourceLabel.choices)
    observed_initial_response = forms.CharField(
        max_length=2000, widget=forms.Textarea(attrs={"rows": 3})
    )
    initial_response_source_label = forms.ChoiceField(choices=SourceLabel.choices)
    communication_characteristic = forms.ChoiceField(
        choices=(
            ("SPEECH_PACE", "Speech pace"),
            ("APPROXIMATE_VOLUME", "Approximate volume"),
            ("RESPONSE_LATENCY", "Response latency"),
            ("PAUSE_PATTERN", "Pause pattern"),
            ("REPEATED_WORDS", "Repeated words"),
            ("REPEATED_QUESTIONS", "Repeated questions"),
            ("REPEATED_STORIES", "Repeated stories"),
            ("WORD_FINDING_DIFFICULTY_OBSERVED", "Word-finding difficulty as observed"),
            ("UNFINISHED_SENTENCES", "Unfinished sentences"),
            (
                "REDUCED_CLARITY_OR_SLURRING_OBSERVED",
                "Reduced clarity or slurring as observed",
            ),
            ("PREFERRED_LANGUAGE", "Preferred language"),
            ("VOCABULARY", "Vocabulary"),
            ("FORM_OF_ADDRESS", "Form of address"),
            ("NONVERBAL_GESTURE", "Observer-described nonverbal gesture"),
        )
    )
    communication_observation = forms.CharField(
        max_length=2000, widget=forms.Textarea(attrs={"rows": 3})
    )
    communication_source_label = forms.ChoiceField(choices=SourceLabel.choices)
    helpful_response_tried = forms.CharField(
        max_length=2000, widget=forms.Textarea(attrs={"rows": 3}), required=False
    )
    helpful_response_source_label = forms.ChoiceField(choices=SourceLabel.choices, required=False)
    observed_outcome = forms.CharField(
        max_length=2000, widget=forms.Textarea(attrs={"rows": 3}), required=False
    )
    observed_outcome_source_label = forms.ChoiceField(choices=SourceLabel.choices, required=False)
    reported_unhelpful_response = forms.CharField(
        max_length=2000, widget=forms.Textarea(attrs={"rows": 3}), required=False
    )
    reported_unhelpful_source_label = forms.ChoiceField(choices=SourceLabel.choices, required=False)
    effectiveness_context = forms.ChoiceField(
        choices=(
            ("INSTRUCTION_STYLE", "Instruction style"),
            ("CORRECTION", "Correction"),
            ("INTERRUPTION", "Interruption"),
            ("RUSHING", "Rushing"),
            ("UNEXPECTED_TOUCH", "Unexpected touch"),
            ("ROUTINE_CHANGE", "Routine change"),
            ("REASSURANCE", "Reassurance"),
            (
                "CONFUSION_WITHDRAWAL_RESISTANCE_OR_ESCALATION",
                "Confusion, withdrawal, resistance, or escalation",
            ),
        )
    )
    effectiveness_approach = forms.CharField(
        max_length=2000, widget=forms.Textarea(attrs={"rows": 2})
    )
    appeared_more_effective = forms.BooleanField(required=False)
    effectiveness_source_label = forms.ChoiceField(
        choices=SourceLabel.choices,
        help_text="Label the source for this observed or reported effectiveness statement.",
    )

    def __init__(
        self,
        *args: Any,
        consent_grants: QuerySet[ConsentGrant] | None = None,
        bound_consent_grant: ConsentGrant | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        field = self.fields["retention_consent_grant"]
        if not isinstance(field, forms.ModelChoiceField):
            raise TypeError("Routine-retention consent field is misconfigured")
        if bound_consent_grant is None:
            field.queryset = (
                consent_grants if consent_grants is not None else ConsentGrant.objects.none()
            )
        else:
            field.queryset = ConsentGrant.objects.filter(id=bound_consent_grant.id)
            field.initial = bound_consent_grant
            field.disabled = True
            field.help_text = (
                "This interaction is permanently bound to the displayed grant. Its current "
                "effectiveness is checked again before every annotation read or write."
            )

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean() or {}
        pairs = (
            ("helpful_response_tried", "helpful_response_source_label"),
            ("observed_outcome", "observed_outcome_source_label"),
            ("reported_unhelpful_response", "reported_unhelpful_source_label"),
        )
        for text_field, label_field in pairs:
            if cleaned.get(text_field) and not cleaned.get(label_field):
                self.add_error(label_field, "A source label is required when text is provided.")
            if cleaned.get(label_field) and not cleaned.get(text_field):
                self.add_error(text_field, "Text is required when a source label is selected.")
        return cleaned


class CommunicationStyleForm(forms.Form):
    """Bounded manual intake for non-identifying presentation characteristics."""

    PROVENANCE_CHARACTERISTICS = (
        ("preferred_language", "Preferred language"),
        ("speech_pace_category", "Speech pace and derived playback rate"),
        ("initial_response_latency_ms", "Initial response-latency range"),
        ("between_clause_pause_ms", "Between-clause pause"),
        ("between_sentence_pause_ms", "Between-sentence pause"),
        ("repetition_frequency", "Repetition frequency"),
        ("repetition_maximum", "Repetition maximum"),
        ("permitted_repeated_phrases", "Permitted repeated phrases"),
        ("permitted_repeated_questions", "Permitted repeated questions"),
        ("preferred_vocabulary", "Preferred vocabulary"),
        ("forms_of_address", "Forms of address"),
        ("common_sentence_length", "Common sentence length"),
        (
            "observed_unfinished_sentence_pattern",
            "Observed unfinished-sentence note",
        ),
        (
            "unfinished_sentence_presentation_mode",
            "Structured unfinished-sentence presentation",
        ),
        ("conversational_turn_length", "Conversational turn length"),
        ("acknowledgement_phrases", "Acknowledgement phrases"),
        ("one_instruction_at_a_time", "One-instruction-at-a-time preference"),
    )
    RATE_BY_PACE = {
        "SLOW": 0.85,
        "MODERATE": 1.0,
        "FAST": 1.15,
    }
    LIST_FIELDS = (
        "permitted_repeated_phrases",
        "permitted_repeated_questions",
        "preferred_vocabulary",
        "forms_of_address",
        "acknowledgement_phrases",
    )
    LANGUAGE_TAG = re.compile(
        r"^[A-Za-z]{2,3}(?:-[A-Za-z]{4})?(?:-(?:[A-Za-z]{2}|[0-9]{3}))?"
        r"(?:-(?:[A-Za-z0-9]{5,8}|[0-9][A-Za-z0-9]{3}))*"
        r"(?:-x(?:-[A-Za-z0-9]{1,8})+)?$"
    )
    DISALLOWED_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

    consent_grant = ConsentGrantChoiceField(
        queryset=ConsentGrant.objects.none(),
        empty_label="Select an effective synthetic-speech presentation grant",
        help_text=(
            "This is separate from recording, recording retention, exact voice cloning, "
            "model training, and export."
        ),
    )
    expected_revision = forms.IntegerField(
        required=False,
        min_value=1,
        widget=forms.HiddenInput,
    )
    preferred_language = forms.CharField(
        max_length=64,
        initial="en",
        help_text="Validated BCP 47 language tag, for example en, en-US, or ar.",
    )
    speech_pace_category = forms.ChoiceField(
        choices=(
            ("SLOW", "Slower representative pace"),
            ("MODERATE", "Moderate representative pace"),
            ("FAST", "Faster representative pace"),
        ),
        initial="MODERATE",
        help_text="Care4 derives a bounded playback rate from this category.",
    )
    initial_response_latency_minimum_ms = forms.IntegerField(
        min_value=0,
        max_value=10_000,
        initial=0,
        label="Minimum response latency (milliseconds)",
    )
    initial_response_latency_maximum_ms = forms.IntegerField(
        min_value=0,
        max_value=10_000,
        initial=0,
        label="Maximum response latency (milliseconds)",
    )
    between_clause_pause_ms = forms.IntegerField(
        min_value=0,
        max_value=1_500,
        initial=0,
        label="Between-clause pause (milliseconds)",
    )
    between_sentence_pause_ms = forms.IntegerField(
        min_value=0,
        max_value=3_000,
        initial=250,
        label="Between-sentence pause (milliseconds)",
    )
    repetition_frequency = forms.ChoiceField(
        choices=(
            ("NONE", "None"),
            ("OCCASIONAL", "Occasional"),
            ("FREQUENT", "Frequent"),
        ),
        initial="NONE",
    )
    repetition_maximum = forms.IntegerField(
        min_value=0,
        max_value=3,
        initial=0,
        help_text="Hard maximum per synthetic turn; zero is required when frequency is none.",
    )
    permitted_repeated_phrases = forms.CharField(
        required=False,
        max_length=4_019,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text="Optional. One manually reviewed phrase per line; up to 20.",
    )
    permitted_repeated_questions = forms.CharField(
        required=False,
        max_length=4_019,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text="Optional. One manually reviewed question per line; up to 20.",
    )
    preferred_vocabulary = forms.CharField(
        required=False,
        max_length=4_019,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text="Optional. One preferred term per line; up to 20.",
    )
    forms_of_address = forms.CharField(
        required=False,
        max_length=4_019,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text="Optional. One preferred form of address per line; up to 20.",
    )
    common_sentence_length = forms.ChoiceField(
        choices=(
            ("SHORT", "Short"),
            ("MEDIUM", "Medium"),
            ("LONG", "Long"),
            ("VARIED", "Varied"),
        ),
        initial="VARIED",
    )
    observed_unfinished_sentence_pattern = forms.CharField(
        required=False,
        max_length=500,
        widget=forms.Textarea(attrs={"rows": 2}),
        help_text=(
            "Optional objective observation only. Do not infer confusion, impairment, or intent."
        ),
    )
    unfinished_sentence_presentation_mode = forms.ChoiceField(
        choices=(
            ("NONE", "No unfinished-sentence presentation"),
            ("TRAILING_OFF", "Expert-authored trailing off"),
            ("SELF_INTERRUPTION", "Expert-authored self-interruption"),
            ("SHORT_RESTART", "Expert-authored short restart"),
        ),
        initial="NONE",
        help_text=(
            "Separate structured presentation permission. An observation alone never "
            "creates unfinished synthetic speech."
        ),
    )
    conversational_turn_length = forms.ChoiceField(
        choices=(
            ("BRIEF", "Brief"),
            ("MODERATE", "Moderate"),
            ("EXTENDED", "Extended"),
            ("VARIED", "Varied"),
        ),
        initial="VARIED",
    )
    acknowledgement_phrases = forms.CharField(
        required=False,
        max_length=4_019,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text="Optional. One manually reviewed acknowledgement per line; up to 20.",
    )
    one_instruction_at_a_time = forms.BooleanField(
        required=False,
        help_text="Record only as an observed or reported communication preference.",
    )
    source_label = forms.ChoiceField(
        choices=(("", "Select a shared source label"), *SourceLabel.choices),
        required=False,
        label="Shared source label",
        help_text=("Used only when the explicit shared-provenance action below is selected."),
    )
    verification_state = forms.ChoiceField(
        choices=(
            ("", "Select a shared verification state"),
            *VerificationStatus.choices,
        ),
        required=False,
        label="Shared verification state",
        help_text=("Used only when the explicit shared-provenance action below is selected."),
    )
    may_use_in_simulation = forms.BooleanField(
        required=False,
        label="Shared presentation-use permission",
        help_text=(
            "Used only when the explicit shared-provenance action below is selected. "
            "Presentation permission never affects scenario state or assessment."
        ),
    )
    shared_provenance_attestation = forms.BooleanField(
        required=False,
        label="Apply this shared provenance to every characteristic",
        help_text=(
            "Optional convenience action. Selecting it explicitly replaces every "
            "per-characteristic source, verification state, and use permission on save."
        ),
    )

    def __init__(
        self,
        *args: Any,
        consent_grants: QuerySet[ConsentGrant] | None = None,
        bound_consent_grant: ConsentGrant | None = None,
        existing_document: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        self._existing_document = existing_document
        field = self.fields["consent_grant"]
        if not isinstance(field, forms.ModelChoiceField):
            raise TypeError("Synthetic-speech consent field is misconfigured")
        if bound_consent_grant is None:
            field.queryset = (
                consent_grants if consent_grants is not None else ConsentGrant.objects.none()
            )
        else:
            field.queryset = ConsentGrant.objects.filter(id=bound_consent_grant.id)
            field.initial = bound_consent_grant
            field.disabled = True
            field.help_text = (
                "This draft remains permanently bound to the displayed exact consent "
                "grant. Its effectiveness and collection scope are checked again on save."
            )
        for characteristic, label in self.PROVENANCE_CHARACTERISTICS:
            self.fields[self._provenance_field_name(characteristic, "source_label")] = (
                forms.ChoiceField(
                    choices=(("", "Select a source label"), *SourceLabel.choices),
                    required=False,
                    label="Source label",
                    help_text=(
                        f"Epistemic source for {label.lower()}; it is not inferred "
                        "from another characteristic."
                    ),
                )
            )
            self.fields[self._provenance_field_name(characteristic, "verification_state")] = (
                forms.ChoiceField(
                    choices=(("", "Select a verification state"), *VerificationStatus.choices),
                    required=False,
                    label="Verification state",
                    help_text=(
                        "Clinical, care-plan, policy, and safety sources require verified "
                        "human review."
                    ),
                )
            )
            self.fields[self._provenance_field_name(characteristic, "may_use_in_simulation")] = (
                forms.BooleanField(
                    required=False,
                    label="May use this characteristic in simulation presentation",
                    help_text=(
                        "A denial applies to this characteristic even when other "
                        "characteristics are permitted."
                    ),
                )
            )

    @staticmethod
    def _provenance_field_name(characteristic: str, attribute: str) -> str:
        return f"{characteristic}_provenance_{attribute}"

    @property
    def provenance_groups(self) -> list[dict[str, Any]]:
        groups: list[dict[str, Any]] = []
        existing_provenance = (
            self._existing_document.get("characteristic_provenance", {})
            if isinstance(self._existing_document, dict)
            else {}
        )
        for characteristic, label in self.PROVENANCE_CHARACTERISTICS:
            existing = (
                existing_provenance.get(characteristic, {})
                if isinstance(existing_provenance, dict)
                else {}
            )
            reviewer_id = (
                existing.get("reviewer_pseudonymous_id") if isinstance(existing, dict) else None
            )
            groups.append(
                {
                    "key": characteristic,
                    "label": label,
                    "source_label": self[
                        self._provenance_field_name(characteristic, "source_label")
                    ],
                    "verification_state": self[
                        self._provenance_field_name(
                            characteristic,
                            "verification_state",
                        )
                    ],
                    "may_use_in_simulation": self[
                        self._provenance_field_name(
                            characteristic,
                            "may_use_in_simulation",
                        )
                    ],
                    "reviewer_pseudonymous_id": reviewer_id,
                }
            )
        return groups

    @classmethod
    def _bounded_lines(cls, value: str, *, label: str) -> list[str]:
        values = [item.strip() for item in value.splitlines() if item.strip()]
        if len(values) > 20:
            raise forms.ValidationError(f"{label} permits no more than 20 entries.")
        if len(values) != len(set(values)):
            raise forms.ValidationError(f"{label} contains a duplicate entry.")
        if any(len(item) > 200 for item in values):
            raise forms.ValidationError(f"{label} entries may not exceed 200 characters.")
        if any(cls.DISALLOWED_CONTROL.search(item) for item in values):
            raise forms.ValidationError(f"{label} contains a disallowed control character.")
        try:
            for item in values:
                validate_plain_speech_text(item, maximum_length=200)
        except PlainSpeechTextError as exc:
            raise forms.ValidationError(
                f"{label} accepts bounded plain Unicode only; markup and SSML are prohibited."
            ) from exc
        return values

    @staticmethod
    def _canonical_language_tag(value: str) -> str:
        parts = value.split("-")
        canonical = [parts[0].lower()]
        for part in parts[1:]:
            if len(part) == 4 and part.isalpha():
                canonical.append(part.title())
            elif (len(part) == 2 and part.isalpha()) or (len(part) == 3 and part.isdigit()):
                canonical.append(part.upper())
            else:
                canonical.append(part.lower())
        return "-".join(canonical)

    def clean_preferred_language(self) -> str:
        value = self.cleaned_data["preferred_language"].strip()
        if self.LANGUAGE_TAG.fullmatch(value) is None:
            raise forms.ValidationError("Enter a valid bounded BCP 47 language tag.")
        return self._canonical_language_tag(value)

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean() or {}
        minimum = cleaned.get("initial_response_latency_minimum_ms")
        maximum = cleaned.get("initial_response_latency_maximum_ms")
        if minimum is not None and maximum is not None and minimum > maximum:
            self.add_error(
                "initial_response_latency_maximum_ms",
                "Maximum latency must be greater than or equal to minimum latency.",
            )
        frequency = cleaned.get("repetition_frequency")
        repetition_maximum = cleaned.get("repetition_maximum")
        if frequency == "NONE" and repetition_maximum not in {None, 0}:
            self.add_error(
                "repetition_maximum",
                "Repetition maximum must be zero when frequency is none.",
            )
        elif frequency not in {None, "NONE"} and repetition_maximum == 0:
            self.add_error(
                "repetition_maximum",
                "Choose a maximum of at least one for active repetition.",
            )
        shared_provenance = bool(cleaned.get("shared_provenance_attestation"))
        if shared_provenance:
            self._validate_provenance_selection(
                source_field="source_label",
                verification_field="verification_state",
                may_use_field="may_use_in_simulation",
                label="Shared provenance",
            )
        else:
            for characteristic, label in self.PROVENANCE_CHARACTERISTICS:
                self._validate_provenance_selection(
                    source_field=self._provenance_field_name(
                        characteristic,
                        "source_label",
                    ),
                    verification_field=self._provenance_field_name(
                        characteristic,
                        "verification_state",
                    ),
                    may_use_field=self._provenance_field_name(
                        characteristic,
                        "may_use_in_simulation",
                    ),
                    label=label,
                )
        for field_name in self.LIST_FIELDS:
            raw_value = cleaned.get(field_name)
            if not isinstance(raw_value, str):
                continue
            try:
                cleaned[field_name] = self._bounded_lines(
                    raw_value,
                    label=str(self.fields[field_name].label or field_name),
                )
            except forms.ValidationError as exc:
                self.add_error(field_name, exc)
        unfinished = cleaned.get("observed_unfinished_sentence_pattern")
        if isinstance(unfinished, str):
            unfinished = unfinished.strip()
            if self.DISALLOWED_CONTROL.search(unfinished):
                self.add_error(
                    "observed_unfinished_sentence_pattern",
                    "The observation contains a disallowed control character.",
                )
            cleaned["observed_unfinished_sentence_pattern"] = unfinished or None
        return cleaned

    def _validate_provenance_selection(
        self,
        *,
        source_field: str,
        verification_field: str,
        may_use_field: str,
        label: str,
    ) -> None:
        source_label = self.cleaned_data.get(source_field)
        verification = self.cleaned_data.get(verification_field)
        may_use = bool(self.cleaned_data.get(may_use_field))
        if not source_label:
            self.add_error(source_field, f"Select a source label for {label.lower()}.")
        if not verification:
            self.add_error(
                verification_field,
                f"Select a verification state for {label.lower()}.",
            )
        if source_label == SourceLabel.SPECULATION and may_use:
            self.add_error(
                may_use_field,
                "Speculation is excluded from synthetic-speech presentation.",
            )
        if (
            verification
            in {
                VerificationStatus.REJECTED,
                VerificationStatus.CONFLICTED,
            }
            and may_use
        ):
            self.add_error(
                may_use_field,
                "Rejected or conflicted characteristics cannot be used in simulation.",
            )
        if (
            source_label
            in {
                SourceLabel.CLINICAL_OR_CARE_PLAN_FACT,
                SourceLabel.POLICY_OR_SAFETY_RULE,
            }
            and verification != VerificationStatus.VERIFIED
        ):
            self.add_error(
                verification_field,
                "A clinical, care-plan, policy, or safety source must be verified.",
            )

    def to_document(self, *, reviewer_id: str) -> dict[str, Any]:
        if not self.is_valid():
            raise ValueError("Communication-style document requires a valid form")
        pace = self.cleaned_data["speech_pace_category"]
        document = {
            "preferred_language": self.cleaned_data["preferred_language"],
            "speech_pace_category": pace,
            "playback_rate": self.RATE_BY_PACE[pace],
            "initial_response_latency_ms": {
                "minimum": self.cleaned_data["initial_response_latency_minimum_ms"],
                "maximum": self.cleaned_data["initial_response_latency_maximum_ms"],
            },
            "between_clause_pause_ms": self.cleaned_data["between_clause_pause_ms"],
            "between_sentence_pause_ms": self.cleaned_data["between_sentence_pause_ms"],
            "repetition_frequency": self.cleaned_data["repetition_frequency"],
            "repetition_maximum": self.cleaned_data["repetition_maximum"],
            "permitted_repeated_phrases": self.cleaned_data["permitted_repeated_phrases"],
            "permitted_repeated_questions": self.cleaned_data["permitted_repeated_questions"],
            "preferred_vocabulary": self.cleaned_data["preferred_vocabulary"],
            "forms_of_address": self.cleaned_data["forms_of_address"],
            "common_sentence_length": self.cleaned_data["common_sentence_length"],
            "observed_unfinished_sentence_pattern": self.cleaned_data[
                "observed_unfinished_sentence_pattern"
            ],
            "unfinished_sentence_presentation_mode": self.cleaned_data[
                "unfinished_sentence_presentation_mode"
            ],
            "conversational_turn_length": self.cleaned_data["conversational_turn_length"],
            "acknowledgement_phrases": self.cleaned_data["acknowledgement_phrases"],
            "one_instruction_at_a_time": bool(self.cleaned_data["one_instruction_at_a_time"]),
        }
        shared_provenance = bool(self.cleaned_data.get("shared_provenance_attestation"))
        existing_provenance = (
            self._existing_document.get("characteristic_provenance", {})
            if isinstance(self._existing_document, dict)
            else {}
        )
        provenance: dict[str, dict[str, Any]] = {}
        for characteristic, _label in self.PROVENANCE_CHARACTERISTICS:
            if shared_provenance:
                source_label = self.cleaned_data["source_label"]
                verification_state = self.cleaned_data["verification_state"]
                may_use = bool(self.cleaned_data["may_use_in_simulation"])
            else:
                source_label = self.cleaned_data[
                    self._provenance_field_name(characteristic, "source_label")
                ]
                verification_state = self.cleaned_data[
                    self._provenance_field_name(
                        characteristic,
                        "verification_state",
                    )
                ]
                may_use = bool(
                    self.cleaned_data[
                        self._provenance_field_name(
                            characteristic,
                            "may_use_in_simulation",
                        )
                    ]
                )
            existing = (
                existing_provenance.get(characteristic, {})
                if isinstance(existing_provenance, dict)
                else {}
            )
            unchanged = (
                isinstance(existing, dict)
                and self._existing_document is not None
                and self._existing_document.get(characteristic) == document[characteristic]
                and existing.get("source_label") == source_label
                and existing.get("verification_state") == verification_state
                and bool(existing.get("may_use_in_simulation")) == may_use
            )
            provenance[characteristic] = {
                "source_label": source_label,
                "verification_state": verification_state,
                "reviewer_pseudonymous_id": (
                    existing.get("reviewer_pseudonymous_id") if unchanged else reviewer_id
                ),
                "may_use_in_simulation": may_use,
            }
        provenance["playback_rate"] = dict(provenance["speech_pace_category"])
        document["characteristic_provenance"] = provenance
        document["may_use_in_simulation"] = any(
            value["may_use_in_simulation"] for value in provenance.values()
        )
        return document


class MediaCaptureUploadForm(forms.Form):
    declared_duration_seconds = forms.IntegerField(min_value=1, max_value=120)
    disclosure_visible = forms.BooleanField()
    subject_willing = forms.BooleanField(
        help_text="Stop and discard if the person objects or appears unwilling."
    )
    context_appropriate = forms.BooleanField(
        help_text="No intimate care, procedure, examination, or crisis context."
    )
    third_parties_authorized = forms.BooleanField()
    no_provocation = forms.BooleanField(
        help_text="The interaction was naturally occurring and no distress was manufactured."
    )

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["media"] = forms.FileField()
