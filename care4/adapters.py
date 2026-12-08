"""Explicit local-browser, deterministic, and unavailable integration boundaries.

Unavailable adapters accept no payload so sensitive data cannot accidentally cross
an unimplemented boundary. Browser-local speech is presentation-only and is never
executed by the server. Enabling another boundary requires a new implementation,
policy change, tests, and governance review.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True)
class AdapterStatus:
    capability_code: str
    status: str
    detail: str
    runtime_support: str = "NOT_APPLICABLE"
    fallback_capability: str | None = None


class ScenarioCompiler(Protocol):
    """Contract for a bounded scenario compiler."""

    def compile(
        self,
        *,
        profile_facts: list[dict[str, Any]],
        templates: list[dict[str, Any]],
        seed: int | str,
        mode: str,
        count: int,
        organization_id: str,
        profile_id: str,
        profile_version: int,
    ) -> dict[str, Any]: ...


class DeterministicLocalScenarioCompiler:
    """The only active compiler; it has no network or model dependency."""

    capability_code = "deterministic_scenario_generation"

    def compile(
        self,
        *,
        profile_facts: list[dict[str, Any]],
        templates: list[dict[str, Any]],
        seed: int | str,
        mode: str,
        count: int,
        organization_id: str,
        profile_id: str,
        profile_version: int,
    ) -> dict[str, Any]:
        from apps.simulations.services import deterministic_compile

        return deterministic_compile(
            profile_facts,
            templates,
            seed=seed,
            mode=mode,
            count=count,
            organization_id=organization_id,
            profile_id=profile_id,
            profile_version=profile_version,
        )


class UnavailableAdapter:
    """A data-free boundary that reports an unavailable capability."""

    def __init__(self, capability_code: str, detail: str) -> None:
        self._status = AdapterStatus(
            capability_code=capability_code,
            status="UNAVAILABLE",
            detail=detail,
        )

    def status(self) -> AdapterStatus:
        return self._status

    def execute(self) -> AdapterStatus:
        """Return status only; no data argument exists in this build."""
        return self._status


class BrowserLocalSyntheticSpeechAdapter:
    """Status boundary for transient, non-identifying browser speech presentation."""

    capability_code = "non_identifying_local_synthetic_speech"

    def status(self) -> AdapterStatus:
        return AdapterStatus(
            capability_code=self.capability_code,
            status="ACTIVE_LOCAL",
            detail=(
                "Opt-in presentation of already-visible simulated dialogue uses only "
                "browser-local speech synthesis."
            ),
            runtime_support="UNAVAILABLE_SERVER_SIDE",
            fallback_capability="text_simulation",
        )

    def server_runtime_status(self) -> AdapterStatus:
        """Report that browser/device voices cannot be probed by the Django process."""
        return AdapterStatus(
            capability_code=self.capability_code,
            status="UNAVAILABLE",
            detail=(
                "Browser speech support and installed local voices cannot be tested "
                "server-side; visible text remains available."
            ),
            runtime_support="UNAVAILABLE_SERVER_SIDE",
            fallback_capability="text_simulation",
        )


SCENARIO_DRAFTING = UnavailableAdapter(
    "model_assisted_scenario_drafting",
    "No model-backed drafting implementation or data flow exists.",
)
LOCAL_TEXT_GENERATION = UnavailableAdapter(
    "local_text_generation",
    "No local generative model is bundled or downloaded.",
)
LOCAL_SPEECH_TO_TEXT = UnavailableAdapter(
    "local_speech_to_text",
    "Only the C-201 rehearsal browser can transcribe. This server adapter accepts no audio.",
)
NON_IDENTIFYING_LOCAL_SYNTHETIC_SPEECH = BrowserLocalSyntheticSpeechAdapter()
CARE_SYSTEM_INTEGRATION = UnavailableAdapter(
    "care_system_integrations",
    "No external care-system connector or network implementation exists.",
)
AGGREGATE_ANALYTICS = UnavailableAdapter(
    "privacy_preserving_aggregate_analytics",
    "Federated or secure aggregate analytics are not implemented.",
)
