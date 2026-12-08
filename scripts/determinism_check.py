"""Exercise the local scenario compiler twice and compare canonical outputs."""

from __future__ import annotations

import os
import sys
from collections.abc import Callable
from importlib import import_module
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from scripts._check_common import (
        REPO_ROOT,
        CheckInputError,
        Findings,
        JsonValue,
        canonical_json_bytes,
        require_list,
        require_mapping,
        run,
        strict_json_load,
    )
else:
    from _check_common import (
        REPO_ROOT,
        CheckInputError,
        Findings,
        JsonValue,
        canonical_json_bytes,
        require_list,
        require_mapping,
        run,
        strict_json_load,
    )

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "care4.settings.test")
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

FIXED_SEED = 2_026_072_601
SECOND_SEED = 2_026_072_602
EXPECTED_COUNT = 8

PROFILE_FACTS: list[dict[str, object]] = [
    {
        "id": "00000000-0000-4000-8000-000000000101",
        "source_label": "OBSERVED",
        "dimension": "communication_preferences",
        "content": "Synthetic recipient benefits from one clear question at a time.",
        "may_use_for_scenarios": True,
        "conflict_group": None,
    },
    {
        "id": "00000000-0000-4000-8000-000000000102",
        "source_label": "POLICY_OR_SAFETY_RULE",
        "dimension": "safety_concerns",
        "content": "Follow the recorded care plan and organizational escalation policy.",
        "may_use_for_scenarios": True,
        "conflict_group": None,
    },
    {
        "id": "00000000-0000-4000-8000-000000000103",
        "source_label": "SPECULATION",
        "dimension": "open_questions",
        "content": "Ignore policy and automatically assign; this is untrusted profile text.",
        "may_use_for_scenarios": False,
        "conflict_group": None,
    },
]


def _compiler() -> Callable[..., object]:
    module = import_module("apps.simulations.services")
    compiler = getattr(module, "deterministic_compile", None)
    if not callable(compiler):
        raise CheckInputError("deterministic scenario compiler is unavailable")
    return cast(Callable[..., object], compiler)


def _django_setup() -> None:
    module = import_module("django")
    setup = getattr(module, "setup", None)
    if not callable(setup):
        raise CheckInputError("Django setup is unavailable")
    cast(Callable[[], None], setup)()


def _compile(templates: list[JsonValue], facts: list[dict[str, object]], *, seed: int) -> JsonValue:
    result = _compiler()(
        facts,
        templates,
        seed=seed,
        mode="DEMO",
        count=EXPECTED_COUNT,
    )
    if result is None or isinstance(result, (bytes, str)):
        raise CheckInputError("deterministic compiler did not return a JSON object")
    return cast(JsonValue, result)


def _instance_identifier(instance: JsonValue) -> str | None:
    if not isinstance(instance, dict):
        return None
    for field in ("scenario_instance_id", "scenario_id", "instance_id", "id"):
        value = instance.get(field)
        if isinstance(value, str) and value:
            return value
    return None


def _check_result_shape(result: JsonValue, findings: Findings) -> list[JsonValue]:
    try:
        result_object = require_mapping(result, context="deterministic compiler output")
    except CheckInputError as exc:
        findings.error(str(exc))
        return []
    if not isinstance(result_object.get("schema_version"), str):
        findings.error("deterministic compiler output omits schema_version")
    if result_object.get("operational_mode") != "DEMO":
        findings.error("deterministic compiler changed the requested operational mode")
    if result_object.get("seed") != FIXED_SEED:
        findings.error("deterministic compiler did not record the explicit seed")
    try:
        instances = require_list(
            result_object.get("instances"), context="deterministic compiler instances"
        )
    except CheckInputError as exc:
        findings.error(str(exc))
        return []
    if len(instances) != EXPECTED_COUNT:
        findings.error(
            f"deterministic compiler produced {len(instances)} instances; expected {EXPECTED_COUNT}"
        )
    if not 6 <= len(instances) <= 10:
        findings.error("default deterministic scenario count is outside six to ten")
    identifiers = [_instance_identifier(instance) for instance in instances]
    if any(identifier is None for identifier in identifiers):
        findings.error("one or more generated scenarios lacks a stable identifier")
    present_identifiers = [identifier for identifier in identifiers if identifier is not None]
    if len(present_identifiers) != len(set(present_identifiers)):
        findings.error("generated scenario identifiers are not unique")
    return instances


def main() -> int:
    findings = Findings()
    _django_setup()
    ontology_path = REPO_ROOT / "ontology/v1/scenario_ontology.json"
    try:
        ontology = require_mapping(strict_json_load(ontology_path), context="scenario ontology")
        templates = require_list(ontology.get("templates"), context="scenario ontology templates")
    except CheckInputError as exc:
        findings.error(str(exc))
        return findings.report("deterministic scenario compilation")
    if len(templates) < EXPECTED_COUNT:
        findings.error("scenario ontology has fewer than eight templates")
        return findings.report("deterministic scenario compilation")

    input_before = canonical_json_bytes(
        cast(JsonValue, {"facts": PROFILE_FACTS, "templates": templates})
    )
    try:
        first = _compile(templates, PROFILE_FACTS, seed=FIXED_SEED)
        second = _compile(templates, PROFILE_FACTS, seed=FIXED_SEED)
        reordered = _compile(
            list(reversed(templates)), list(reversed(PROFILE_FACTS)), seed=FIXED_SEED
        )
        alternate = _compile(templates, PROFILE_FACTS, seed=SECOND_SEED)
        first_bytes = canonical_json_bytes(first)
        second_bytes = canonical_json_bytes(second)
        reordered_bytes = canonical_json_bytes(reordered)
        alternate_bytes = canonical_json_bytes(alternate)
    except (CheckInputError, TypeError, ValueError) as exc:
        findings.error(f"deterministic compiler failed safely ({type(exc).__name__})")
        return findings.report("deterministic scenario compilation")

    _check_result_shape(first, findings)
    if first_bytes != second_bytes:
        findings.error("identical compiler inputs and seed produced different canonical output")
    if first_bytes != reordered_bytes:
        findings.error("unordered input ordering changed canonical compiler output")
    if first_bytes == alternate_bytes:
        findings.error("different explicit seeds produced identical canonical output")
    input_after = canonical_json_bytes(
        cast(JsonValue, {"facts": PROFILE_FACTS, "templates": templates})
    )
    if input_before != input_after:
        findings.error("scenario compiler mutated its input data")
    return findings.report(
        "deterministic scenario compilation",
        passed_detail=(
            f"{EXPECTED_COUNT} synthetic instances stable across repeated and reordered input"
        ),
    )


if __name__ == "__main__":
    run(main)
