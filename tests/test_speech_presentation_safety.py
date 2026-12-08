"""Fail-closed semantic-safety policy coverage for speech presentation."""

from __future__ import annotations

import hashlib
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase

from apps.simulations.services import (
    SyntheticSpeechUnavailableError,
    _automatic_semantic_signature,
    _policy_semantic_contract_is_preserved,
    _validate_speech_presentation_safety_policy,
    load_ontology,
    load_speech_presentation_catalog,
    load_speech_presentation_safety_policy,
)
from care4.json_tools import StrictJsonError, canonical_json_bytes

EXPECTED_TEMPLATE_MODES = {
    "ordinary_routine_support": "EXPERT_REVIEWED_VARIANTS_ALLOWED",
    "medication_refusal_communication": "CANONICAL_ONLY",
    "medication_already_taken_belief": "CANONICAL_ONLY",
    "medication_appearance_change": "CANONICAL_ONLY",
    "medication_nausea_or_swallowing": "CANONICAL_ONLY",
    "unclear_medication_record": "CANONICAL_ONLY",
    "suspected_fall_or_post_fall_uncertainty": "CANONICAL_ONLY",
    "later_day_confusion_or_agitation": "CANONICAL_ONLY",
    "misplaced_item_accusation": "CANONICAL_ONLY",
    "repeated_questions_or_requests": "CANONICAL_ONLY",
    "exit_seeking_or_wandering_concern": "CANONICAL_ONLY",
    "sudden_routine_change": "CANONICAL_ONLY",
    "hearing_language_or_communication_difficulty": ("EXPERT_REVIEWED_VARIANTS_ALLOWED"),
    "personal_care_refusal_non_intimate": "CANONICAL_ONLY",
    "family_disagreement_or_boundary_conflict": "CANONICAL_ONLY",
    "verbal_aggression": "CANONICAL_ONLY",
    "unexpected_environmental_change": "CANONICAL_ONLY",
    "novel_judgment_more_information_needed": "CANONICAL_ONLY",
}


def _sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class SpeechPresentationSafetyPolicyTests(SimpleTestCase):
    def setUp(self) -> None:
        self.catalog = load_speech_presentation_catalog()
        self.ontology = load_ontology()
        self.policy = load_speech_presentation_safety_policy(
            catalog=self.catalog,
            ontology=self.ontology,
        )

    def _assert_invalid(
        self,
        policy: dict[str, object],
        *,
        catalog: dict[str, object] | None = None,
        ontology: dict[str, object] | None = None,
    ) -> None:
        with self.assertRaises((SyntheticSpeechUnavailableError, StrictJsonError)):
            _validate_speech_presentation_safety_policy(
                policy,
                catalog=self.catalog if catalog is None else catalog,
                ontology=self.ontology if ontology is None else ontology,
            )

    def test_all_current_templates_have_exact_fail_closed_classification(self) -> None:
        entries = self.policy["template_policies"]
        actual = {entry["scenario_template_id"]: entry["mode"] for entry in entries}
        self.assertEqual(actual, EXPECTED_TEMPLATE_MODES)
        ontology_pairs = {
            (
                template["template_id"],
                template["scenario_version"],
                template["category"],
            )
            for template in self.ontology["templates"]
        }
        policy_pairs = {
            (
                entry["scenario_template_id"],
                entry["scenario_template_version"],
                entry["category"],
            )
            for entry in entries
        }
        self.assertEqual(policy_pairs, ontology_pairs)
        self.assertEqual(len(entries), 18)
        for entry in entries:
            if entry["mode"] == "CANONICAL_ONLY":
                self.assertEqual(entry["approved_presentations"], [])

    def test_unknown_future_template_and_category_mismatch_fail_closed(self) -> None:
        future_ontology = deepcopy(self.ontology)
        future = deepcopy(future_ontology["templates"][0])
        future["template_id"] = "future_unclassified_template"
        future["title"] = "Synthetic future template"
        future_ontology["templates"].append(future)
        future_policy = deepcopy(self.policy)
        future_policy["ontology_canonical_sha256"] = hashlib.sha256(
            canonical_json_bytes(future_ontology)
        ).hexdigest()
        self._assert_invalid(future_policy, ontology=future_ontology)

        mismatched = deepcopy(self.policy)
        mismatched["template_policies"][0]["category"] = "COMMUNICATION_DIFFICULTY"
        self._assert_invalid(mismatched)

    def test_absent_malformed_and_unsupported_policy_fail_closed(self) -> None:
        missing = Path("/definitely-not-present-care4-speech-policy.json")
        with patch(
            "apps.simulations.services.SPEECH_PRESENTATION_SAFETY_POLICY_PATH",
            missing,
        ):
            with self.assertRaises(SyntheticSpeechUnavailableError):
                load_speech_presentation_safety_policy(
                    catalog=self.catalog,
                    ontology=self.ontology,
                )

        with patch(
            "apps.simulations.services.strict_json_loads",
            side_effect=StrictJsonError("synthetic malformed policy"),
        ):
            with self.assertRaises(SyntheticSpeechUnavailableError):
                load_speech_presentation_safety_policy(
                    catalog=self.catalog,
                    ontology=self.ontology,
                )

        unsupported = deepcopy(self.policy)
        unsupported["policy_version"] = "2.0"
        self._assert_invalid(unsupported)

    def test_changed_catalog_or_approved_rendered_digest_fails_closed(self) -> None:
        changed_catalog = deepcopy(self.catalog)
        changed_catalog["limitations"].append(
            "Synthetic mutation used only to prove the policy digest binding."
        )
        self._assert_invalid(self.policy, catalog=changed_catalog)

        changed_approval = deepcopy(self.policy)
        changed_approval["template_policies"][0]["approved_presentations"][0][
            "rendered_dialogue_digest"
        ] = "0" * 64
        self._assert_invalid(changed_approval)

    def test_catalog_cannot_bypass_policy_by_omitting_variant_literals(self) -> None:
        changed_catalog = deepcopy(self.catalog)
        changed_variant = changed_catalog["variants"][0]
        changed_variant["protected_literals"] = []
        changed_variant["rendered_visible_and_spoken_dialogue"] = (
            "All right. Yes, please wait, friend. I would like the unfamiliar "
            "activity… before changing routines. Could you give me a moment?"
        )
        changed_policy = deepcopy(self.policy)
        changed_policy["catalog_canonical_sha256"] = hashlib.sha256(
            canonical_json_bytes(changed_catalog)
        ).hexdigest()
        contract = changed_policy["template_policies"][0]["approved_presentations"][0]
        contract["rendered_dialogue_digest"] = _sha256_text(
            changed_variant["rendered_visible_and_spoken_dialogue"]
        )
        self._assert_invalid(changed_policy, catalog=changed_catalog)

    def test_approved_selection_contract_is_deterministic_and_exact(self) -> None:
        first = load_speech_presentation_safety_policy(
            catalog=deepcopy(self.catalog),
            ontology=deepcopy(self.ontology),
        )
        second = load_speech_presentation_safety_policy(
            catalog=deepcopy(self.catalog),
            ontology=deepcopy(self.ontology),
        )
        self.assertEqual(canonical_json_bytes(first), canonical_json_bytes(second))


class AutomaticSemanticSignatureTests(SimpleTestCase):
    def test_adversarial_factual_substitutions_are_rejected(self) -> None:
        substitutions = (
            (
                "Please come today evening after breakfast.",
                "Please come tomorrow morning before breakfast.",
            ),
            ("Please bring two cups.", "Please bring three cups."),
            ("Use the blue cup.", "Use the red cup."),
            ("This may be the usual item.", "This is the usual item."),
            ("Take this before breakfast.", "Take this after breakfast."),
            ("Complete the first step.", "Complete the last step."),
            ("Please come Monday.", "Please come Tuesday."),
            ("Please come at 8:00.", "Please come at 9:00."),
            ("The record says one tablet.", "The record says two tablets."),
            ("Do not continue.", "Continue."),
            ("It may be incomplete.", "It is complete."),
            ("Ask the supervisor.", "Ask the doctor."),
            ("The cause is unknown.", "The cause is dementia."),
        )
        for canonical, changed in substitutions:
            with self.subTest(canonical=canonical, changed=changed):
                self.assertNotEqual(
                    _automatic_semantic_signature(canonical),
                    _automatic_semantic_signature(changed),
                )

    def test_policy_atoms_reject_unprotected_attribute_substitution(self) -> None:
        canonical = "Use the blue cup."
        changed = "Use the red cup."
        contract = {
            "base_dialogue_digest": _sha256_text(canonical),
            "rendered_dialogue_digest": _sha256_text(changed),
            "semantic_atoms": {
                "actions": ["Use"],
                "objects": ["cup"],
                "object_attributes": ["blue"],
            },
            "required_ordered_atoms": ["Use", "blue", "cup"],
        }
        self.assertFalse(
            _policy_semantic_contract_is_preserved(
                canonical_source_dialogue=canonical,
                rendered_dialogue=changed,
                contract=contract,
            )
        )

    def test_identical_reviewed_factual_text_remains_stable(self) -> None:
        value = (
            "It may be Monday at 8:00 before the first dose of one tablet; "
            "do not guess, and ask the supervisor."
        )
        self.assertEqual(
            _automatic_semantic_signature(value),
            _automatic_semantic_signature(value),
        )
