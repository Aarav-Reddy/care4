"""Small, version-bound forms for the local product shell."""

from __future__ import annotations

import hashlib
from typing import Any

from django import forms

SAFETY_NOTICE_VERSION = "2026.09.03"
SAFETY_NOTICE_ITEMS = (
    "Simulated people and scenarios are plausible training aids, not exact replicas "
    "or predictions.",
    "Care4 does not diagnose, decide employment, assign workers, or replace emergency procedures.",
    "No candidate camera, microphone, facial, emotion, accent, appearance, or personality "
    "analysis occurs.",
    "Human reviewers remain accountable and must consider uncertainty, accommodation, "
    "correction, and appeal.",
    "Use only authorized, minimum-necessary data. This local interview build uses fictional "
    "data only.",
)
SAFETY_NOTICE_DIGEST = hashlib.sha256(
    (SAFETY_NOTICE_VERSION + "\n" + "\n".join(SAFETY_NOTICE_ITEMS)).encode("utf-8"),
    usedforsecurity=True,
).hexdigest()


class SafetyNoticeAcknowledgementForm(forms.Form):
    notice_version = forms.CharField(
        widget=forms.HiddenInput,
        initial=SAFETY_NOTICE_VERSION,
    )
    notice_digest = forms.CharField(
        widget=forms.HiddenInput,
        initial=SAFETY_NOTICE_DIGEST,
    )
    acknowledge = forms.BooleanField(
        label="I have read and understand these local-demo boundaries",
        help_text="This acknowledgement does not replace consent, training, or human review.",
    )

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean() or {}
        if (
            cleaned.get("notice_version") != SAFETY_NOTICE_VERSION
            or cleaned.get("notice_digest") != SAFETY_NOTICE_DIGEST
        ):
            raise forms.ValidationError("The safety notice changed. Review the current version.")
        return cleaned
