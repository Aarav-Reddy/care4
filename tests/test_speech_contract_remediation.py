"""Remediation coverage for reviewed speech variants and browser-safe plans."""

from __future__ import annotations

import hashlib
import importlib
import json
import uuid
from copy import deepcopy
from typing import Any
from unittest.mock import patch

from django.apps import apps as django_apps
from django.core.exceptions import PermissionDenied
from django.test import SimpleTestCase
from django.urls import reverse

from apps.care_profiles.models import (
    CommunicationStyleProfileVersion,
    CommunicationStyleState,
    SourceLabel,
)
from apps.care_profiles.services import (
    COMMUNICATION_ATTRIBUTION_PRESERVE_REVIEWED,
    COMMUNICATION_CHARACTERISTICS,
    _create_communication_style_version_locked,
    communication_style_payload,
    create_communication_style_version,
    draft_from_published,
    publish_communication_style_schema_upgrade,
    publish_communication_style_version,
    update_communication_style_draft,
)
from apps.governance.crypto import VaultIntegrityError, put_encrypted_json
from apps.governance.models import ConsentPurpose
from apps.simulations.models import (
    Assessment,
    SyntheticUtterancePlan,
    SyntheticUtterancePlanState,
)
from apps.simulations.services import (
    MAX_BROWSER_SAFE_INTEGER,
    SyntheticSpeechUnavailableError,
    _variant_semantics_are_safe,
    add_finding,
    apply_turn,
    compile_synthetic_utterance_plan,
    create_current_utterance_plan,
    create_signed_package,
    finalize_assessment,
    historical_utterance_plan_payload,
    load_speech_presentation_catalog,
    scenario_instance_payload,
    select_speech_presentation_variant,
    start_session,
    synthetic_utterance_browser_payload,
    synthetic_utterance_plan_payload,
    verify_signed_package,
)
from care4.json_tools import StrictJsonError, canonical_json_bytes, validate_schema
from care4.text_safety import PlainSpeechTextError, validate_plain_speech_text
from tests.domain_support import Care4DomainTestCase


class PlainSpeechTextTests(SimpleTestCase):
    def test_markup_ssml_entities_controls_and_malformed_unicode_are_rejected(self) -> None:
        rejected = (
            "<speak>Hello</speak>",
            '<prosody rate="2">Hello</prosody>',
            "<script>alert(1)</script>",
            "<style>p{display:none}</style>",
            "<!DOCTYPE speak>",
            "<?xml version='1.0'?>",
            "ordinary <attempt>",
            "ordinary > attempt",
            "&lt;speak&gt;",
            "line\nbreak",
            "tab\ttext",
            "\ud800",
        )
        for value in rejected:
            with self.subTest(value=repr(value)), self.assertRaises(PlainSpeechTextError):
                validate_plain_speech_text(value, maximum_length=4000)

    def test_multilingual_rtl_punctuation_and_ellipsis_remain_unchanged(self) -> None:
        value = "مرحبًا، صديقي… هل ننتظر؟"
        self.assertEqual(
            validate_plain_speech_text(value, maximum_length=4000),
            value,
        )

    def test_empty_and_overlong_text_are_rejected(self) -> None:
        for value in ("", "x" * 4001):
            with self.assertRaises(PlainSpeechTextError):
                validate_plain_speech_text(value, maximum_length=4000)


class SpeechContractRemediationTests(Care4DomainTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.north.synthetic_speech_enabled = True
        self.north.save(update_fields=("synthetic_speech_enabled",))

    def _style_document(self) -> dict[str, Any]:
        provenance = {
            name: {
                "source_label": SourceLabel.OBSERVED,
                "verification_state": "VERIFIED",
                "reviewer_pseudonymous_id": str(self.owner.id),
                "may_use_in_simulation": True,
            }
            for name in sorted(COMMUNICATION_CHARACTERISTICS)
        }
        return {
            "preferred_language": "en",
            "speech_pace_category": "SLOW",
            "playback_rate": 0.85,
            "initial_response_latency_ms": {"minimum": 200, "maximum": 400},
            "between_clause_pause_ms": 150,
            "between_sentence_pause_ms": 300,
            "repetition_frequency": "FREQUENT",
            "repetition_maximum": 1,
            "permitted_repeated_phrases": [],
            "permitted_repeated_questions": ["Could you give me a moment?"],
            "preferred_vocabulary": ["please"],
            "forms_of_address": ["friend"],
            "common_sentence_length": "SHORT",
            "observed_unfinished_sentence_pattern": (
                "A synthetic manual observation records a trailing-off pattern."
            ),
            "unfinished_sentence_presentation_mode": "TRAILING_OFF",
            "conversational_turn_length": "BRIEF",
            "acknowledgement_phrases": ["All right."],
            "one_instruction_at_a_time": True,
            "characteristic_provenance": provenance,
            "may_use_in_simulation": True,
        }

    def _prepared_session(self) -> tuple[Any, Any, Any]:
        session, _turn = self.create_session()
        scenario = session.scenario_set.instances.get(ordinal=1)
        payload = scenario_instance_payload(scenario)
        payload["source_template_id"] = "ordinary_routine_support"
        payload["initial_state"]["synthetic_dialogue"] = (
            "The simulated person says they would like to finish the familiar "
            "activity before changing routines."
        )
        put_encrypted_json(
            organization=self.north,
            object_uuid=scenario.id,
            record_type="scenario_instance",
            schema_version="1.0",
            value=payload,
            expected_revision=scenario.content_record.revision,
        )
        type(scenario).objects.filter(id=scenario.id).update(template_id="ordinary_routine_support")
        scenario.refresh_from_db()
        consent_id = uuid.uuid4()
        details = put_encrypted_json(
            organization=self.north,
            object_uuid=consent_id,
            record_type="consent_supporting_details",
            schema_version="1.0",
            value={
                "schema_version": "1.0",
                "subject_kind": "CARE_RECIPIENT",
                "collection_types": ["SYNTHETIC_SPEECH_CHARACTERISTICS"],
                "retention_terms": {
                    "default_days": 30,
                    "maximum_days": 365,
                    "delete_on_revocation": True,
                    "backup_limitation_acknowledged": True,
                },
                "supporting_details": "Synthetic reviewed speech-variant fixture.",
            },
        )
        from django.utils import timezone

        from apps.governance.models import (
            AuthorityStatus,
            ClaimedAuthorityBasis,
            ConsentGrant,
            ConsentPurpose,
            ConsentScopeCode,
            ConsentState,
        )

        grant = ConsentGrant.objects.create(
            id=consent_id,
            organization=self.north,
            subject_uuid=session.recipient_id,
            subject_kind="CARE_RECIPIENT",
            collection_types=["SYNTHETIC_SPEECH_CHARACTERISTICS"],
            grantor_uuid=self.owner.id,
            notice_version="1.0",
            claimed_authority_basis=(ClaimedAuthorityBasis.CUSTOMER_REVIEWED_REPRESENTATIVE),
            authority_status=AuthorityStatus.ACCEPTED,
            purpose=ConsentPurpose.NON_IDENTIFYING_SYNTHETIC_SPEECH_PRESENTATION,
            status=ConsentState.ACTIVE,
            scope_code=ConsentScopeCode.PURPOSE_SPECIFIC_MINIMUM,
            effective_at=timezone.now(),
            reviewed_by=self.owner,
            details_record=details,
        )
        draft = create_communication_style_version(
            session.scenario_set.profile_version,
            actor=self.owner,
            consent_grant=grant,
            document=self._style_document(),
        )
        style = publish_communication_style_version(draft, reviewer=self.owner)
        start_session(session, candidate=self.candidate)
        session.refresh_from_db()
        return session, scenario, style

    def test_published_variant_changes_only_visible_and_spoken_presentation(self) -> None:
        session, scenario, style = self._prepared_session()
        canonical = scenario_instance_payload(scenario)["initial_state"]["synthetic_dialogue"]
        plan = compile_synthetic_utterance_plan(
            session,
            scenario,
            communication_style_version=style,
            canonical_source_dialogue=canonical,
            deterministic_seed=1,
            actor=self.candidate,
        )
        payload = synthetic_utterance_plan_payload(plan, actor=self.candidate)

        self.assertEqual(payload["schema_version"], "2.0")
        self.assertEqual(payload["canonical_source_dialogue"], canonical)
        self.assertNotEqual(payload["rendered_display_dialogue"], canonical)
        self.assertIsNotNone(payload["selected_variant_id"])
        self.assertIsNone(payload["fallback_reason"])
        self.assertIn("All right.", payload["rendered_display_dialogue"])
        self.assertIn("friend", payload["rendered_display_dialogue"])
        self.assertIn("please", payload["rendered_display_dialogue"])
        self.assertIn("…", payload["rendered_display_dialogue"])
        self.assertEqual(payload["repetition"]["applied_repetitions"], 1)
        self.assertEqual(
            payload["repetition"]["repeated_text"],
            "Could you give me a moment?",
        )
        self.assertEqual(
            " ".join(chunk["text"] for chunk in payload["chunks"]),
            payload["rendered_display_dialogue"],
        )
        self.assertEqual(
            payload["base_dialogue_digest"],
            hashlib.sha256(canonical.encode()).hexdigest(),
        )
        self.assertEqual(
            payload["rendered_dialogue_digest"],
            hashlib.sha256(payload["rendered_display_dialogue"].encode()).hexdigest(),
        )
        trailing_chunk = next(chunk for chunk in payload["chunks"] if chunk["text"].endswith("…"))
        self.assertEqual(trailing_chunk["pause_after_ms"], 300)

        browser_payload = synthetic_utterance_browser_payload(payload)
        validate_schema(browser_payload, "synthetic_utterance_browser_plan")
        self.assertNotIn("canonical_source_dialogue", browser_payload)
        self.assertEqual(
            browser_payload["rendered_display_dialogue"],
            payload["rendered_display_dialogue"],
        )
        invalid_browser_payload = deepcopy(browser_payload)
        invalid_browser_payload["unexpected"] = "not allowed"
        with self.assertRaises(StrictJsonError):
            validate_schema(
                invalid_browser_payload,
                "synthetic_utterance_browser_plan",
            )

        current_payload = create_current_utterance_plan(
            session,
            canonical_source_dialogue=canonical,
            actor=self.candidate,
        )
        self.activate_client(self.candidate, self.north)
        response = self.client.get(
            reverse("simulations:session", kwargs={"session_id": session.id})
        )
        self.assertEqual(response.status_code, 200)
        markup = response.content.decode("utf-8")
        self.assertIn(current_payload["rendered_display_dialogue"], markup)
        self.assertNotIn(canonical, markup)

    def test_variant_selection_is_deterministic_and_seeded_with_stable_ties(self) -> None:
        session, scenario, style = self._prepared_session()
        canonical = scenario_instance_payload(scenario)["initial_state"]["synthetic_dialogue"]
        catalog = load_speech_presentation_catalog()
        selections: dict[int, str] = {}
        for seed in range(16):
            selected, version, fallback = select_speech_presentation_variant(
                session,
                scenario,
                style,
                style=self._style_document()
                | {
                    "schema_version": "1.1",
                    "profile_version": style.source_profile_version.version_number,
                    "communication_style_version": style.version_number,
                    "consent_scope": style.consent_grant.scope_code,
                },
                canonical_source_dialogue=canonical,
                deterministic_seed=seed,
                catalog=catalog,
            )
            self.assertEqual(version, "1.1")
            self.assertEqual(fallback, "")
            assert selected is not None
            selections[seed] = selected["variant_id"]
            repeated, _, _ = select_speech_presentation_variant(
                session,
                scenario,
                style,
                style=self._style_document()
                | {
                    "schema_version": "1.1",
                    "profile_version": style.source_profile_version.version_number,
                    "communication_style_version": style.version_number,
                    "consent_scope": style.consent_grant.scope_code,
                },
                canonical_source_dialogue=canonical,
                deterministic_seed=seed,
                catalog=catalog,
            )
            assert repeated is not None
            self.assertEqual(repeated["variant_id"], selections[seed])
        self.assertEqual(
            set(selections.values()),
            {
                "ordinary_routine_brief_trailing_a",
                "ordinary_routine_brief_trailing_b",
            },
        )

    def test_closed_predicates_never_interpolate_profile_text(self) -> None:
        session, scenario, style = self._prepared_session()
        canonical = scenario_instance_payload(scenario)["initial_state"]["synthetic_dialogue"]
        document = self._style_document()
        document["preferred_vocabulary"] = ["PRIVATE_PROFILE_LITERAL"]
        selected, _version, fallback = select_speech_presentation_variant(
            session,
            scenario,
            style,
            style=document,
            canonical_source_dialogue=canonical,
            deterministic_seed=1,
        )
        self.assertIsNone(selected)
        self.assertEqual(fallback, "NO_APPLICABLE_PUBLISHED_VARIANT")
        plan = compile_synthetic_utterance_plan(
            session,
            scenario,
            communication_style_version=style,
            canonical_source_dialogue=canonical,
            deterministic_seed=2,
            actor=self.candidate,
        )
        payload = synthetic_utterance_plan_payload(plan, actor=self.candidate)
        self.assertNotIn("PRIVATE_PROFILE_LITERAL", canonical_json_bytes(payload).decode())

    def test_contains_exact_requires_a_whole_rendered_value(self) -> None:
        session, scenario, style = self._prepared_session()
        canonical = scenario_instance_payload(scenario)["initial_state"]["synthetic_dialogue"]
        catalog = deepcopy(load_speech_presentation_catalog())
        for variant in catalog["variants"]:
            variant["rendered_visible_and_spoken_dialogue"] = variant[
                "rendered_visible_and_spoken_dialogue"
            ].replace("friend", "friendly")

        selected, _version, fallback = select_speech_presentation_variant(
            session,
            scenario,
            style,
            style=self._style_document(),
            canonical_source_dialogue=canonical,
            deterministic_seed=1,
            catalog=catalog,
        )

        self.assertIsNone(selected)
        self.assertEqual(fallback, "NO_APPLICABLE_PUBLISHED_VARIANT")

    def test_preferred_language_predicate_is_required_and_must_be_eligible(self) -> None:
        session, scenario, style = self._prepared_session()
        canonical = scenario_instance_payload(scenario)["initial_state"]["synthetic_dialogue"]
        catalog = deepcopy(load_speech_presentation_catalog())
        for variant in catalog["variants"]:
            variant["applicability_predicates"] = [
                predicate
                for predicate in variant["applicability_predicates"]
                if predicate["field"] != "preferred_language"
            ]
        with self.assertRaises(StrictJsonError):
            validate_schema(catalog, "speech_presentation_variant")

        selected, _version, fallback = select_speech_presentation_variant(
            session,
            scenario,
            style,
            style=self._style_document(),
            canonical_source_dialogue=canonical,
            deterministic_seed=1,
            catalog=catalog,
        )
        self.assertIsNone(selected)
        self.assertEqual(fallback, "NO_APPLICABLE_PUBLISHED_VARIANT")

        valid_catalog = load_speech_presentation_catalog()
        duplicate_language_catalog = deepcopy(valid_catalog)
        duplicate_language_catalog["variants"][0]["applicability_predicates"].append(
            {
                "field": "preferred_language",
                "operator": "EQUALS",
                "value": "en",
            }
        )
        with self.assertRaises(StrictJsonError):
            validate_schema(
                duplicate_language_catalog,
                "speech_presentation_variant",
            )
        for source_update in (
            {"may_use_in_simulation": False},
            {"verification_state": "UNVERIFIED"},
        ):
            with self.subTest(source_update=source_update):
                ineligible_style = self._style_document()
                ineligible_style["characteristic_provenance"]["preferred_language"].update(
                    source_update
                )
                selected, _version, fallback = select_speech_presentation_variant(
                    session,
                    scenario,
                    style,
                    style=ineligible_style,
                    canonical_source_dialogue=canonical,
                    deterministic_seed=1,
                    catalog=valid_catalog,
                )
                self.assertIsNone(selected)
                self.assertEqual(fallback, "NO_APPLICABLE_PUBLISHED_VARIANT")

    def test_missing_or_malformed_catalog_degrades_to_visible_text(self) -> None:
        session, scenario, _style = self._prepared_session()
        canonical = scenario_instance_payload(scenario)["initial_state"]["synthetic_dialogue"]
        missing = self.runtime_root / "missing-speech-catalog.json"
        with patch(
            "apps.simulations.services.SPEECH_PRESENTATION_CATALOG_PATH",
            missing,
        ):
            with self.assertRaises(SyntheticSpeechUnavailableError) as caught:
                load_speech_presentation_catalog()
            self.assertEqual(caught.exception.code, "CATALOG_INVALID")

            self.activate_client(self.candidate, self.north)
            response = self.client.get(
                reverse("simulations:session", kwargs={"session_id": session.id})
            )
            completed_text_turn = self.client.post(
                reverse(
                    "simulations:session",
                    kwargs={"session_id": session.id},
                ),
                {
                    "action": "turn",
                    "action_codes": "ACKNOWLEDGE_CONCERN",
                    "question_code": "",
                    "rationale": "",
                    "expected_revision": session.revision,
                    "request_token": uuid.uuid4(),
                },
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(completed_text_turn.status_code, 302)
        self.assertEqual(session.turns.count(), 1)
        markup = response.content.decode("utf-8")
        self.assertIn(canonical, markup)
        self.assertNotIn(
            '<script id="care4-local-synthetic-speech-plan"',
            markup,
        )
        self.assertIn("UNAVAILABLE or disabled", markup)

        with patch(
            "apps.simulations.services.strict_json_loads",
            side_effect=StrictJsonError("synthetic malformed catalog"),
        ):
            with self.assertRaises(SyntheticSpeechUnavailableError) as malformed:
                load_speech_presentation_catalog()
        self.assertEqual(malformed.exception.code, "CATALOG_INVALID")

    def test_missing_safety_policy_falls_back_to_canonical_dialogue(self) -> None:
        session, scenario, style = self._prepared_session()
        canonical = scenario_instance_payload(scenario)["initial_state"]["synthetic_dialogue"]
        missing = self.runtime_root / "missing-speech-safety-policy.json"
        with patch(
            "apps.simulations.services.SPEECH_PRESENTATION_SAFETY_POLICY_PATH",
            missing,
        ):
            plan = compile_synthetic_utterance_plan(
                session,
                scenario,
                communication_style_version=style,
                canonical_source_dialogue=canonical,
                deterministic_seed=3,
                actor=self.candidate,
            )
        payload = synthetic_utterance_plan_payload(plan, actor=self.candidate)
        self.assertEqual(payload["rendered_display_dialogue"], canonical)
        self.assertIsNone(payload["selected_variant_id"])
        self.assertEqual(
            payload["fallback_reason"],
            "NO_APPLICABLE_PUBLISHED_VARIANT",
        )
        self.assertEqual(payload["repetition"]["applied_repetitions"], 0)
        self.assertIsNone(payload["repetition"]["repeated_text"])

    def test_canonical_only_medication_dialogue_cannot_gain_repetition(self) -> None:
        session, scenario, style = self._prepared_session()
        canonical = (
            "The simulated medication discussion remains uncertain. Could you give me a moment?"
        )
        scenario_payload = scenario_instance_payload(scenario)
        scenario.template_id = "medication_refusal_communication"
        scenario.category = "MEDICATION_REFUSAL_COMMUNICATION"
        scenario.save(update_fields=("template_id", "category"))
        scenario_payload["source_template_id"] = scenario.template_id
        scenario_payload["category"] = scenario.category
        scenario_payload["initial_state"]["synthetic_dialogue"] = canonical
        put_encrypted_json(
            organization=self.north,
            object_uuid=scenario.id,
            record_type="scenario_instance",
            schema_version="1.0",
            value=scenario_payload,
            expected_revision=scenario.content_record.revision,
        )
        scenario.content_record.refresh_from_db()

        plan = compile_synthetic_utterance_plan(
            session,
            scenario,
            communication_style_version=style,
            canonical_source_dialogue=canonical,
            deterministic_seed=1,
            actor=self.candidate,
        )
        payload = synthetic_utterance_plan_payload(plan, actor=self.candidate)

        self.assertEqual(payload["rendered_display_dialogue"], canonical)
        self.assertIsNone(payload["selected_variant_id"])
        self.assertEqual(payload["repetition"]["applied_repetitions"], 0)
        self.assertIsNone(payload["repetition"]["repeated_text"])

    def test_protected_literal_or_safety_review_failure_falls_back_to_canonical(self) -> None:
        session, scenario, style = self._prepared_session()
        canonical = scenario_instance_payload(scenario)["initial_state"]["synthetic_dialogue"]
        catalog = deepcopy(load_speech_presentation_catalog())
        for variant in catalog["variants"]:
            variant["rendered_visible_and_spoken_dialogue"] = (
                "All right, friend. Please wait… Could you give me a moment?"
            )
        selected, _version, fallback = select_speech_presentation_variant(
            session,
            scenario,
            style,
            style=self._style_document(),
            canonical_source_dialogue=canonical,
            deterministic_seed=1,
            catalog=catalog,
        )
        self.assertIsNone(selected)
        self.assertEqual(fallback, "NO_APPLICABLE_PUBLISHED_VARIANT")

    def test_safety_critical_variant_cannot_swap_unlisted_medication_name(self) -> None:
        variant = deepcopy(load_speech_presentation_catalog()["variants"][0])
        variant["risk_classification"] = "SAFETY_CRITICAL"
        variant["review_metadata"]["expert_safety_reviewed"] = True
        variant["protected_literals"] = []
        variant["applicability_predicates"] = [
            {
                "field": "preferred_language",
                "operator": "EQUALS",
                "value": "en",
            }
        ]
        canonical = "Ask about Lisinopril medication."
        variant["rendered_visible_and_spoken_dialogue"] = "Ask about Metformin medication."
        self.assertFalse(
            _variant_semantics_are_safe(
                variant,
                canonical_source_dialogue=canonical,
                scenario_category="MEDICATION_REFUSAL",
            )
        )
        variant["rendered_visible_and_spoken_dialogue"] = canonical
        self.assertFalse(
            _variant_semantics_are_safe(
                variant,
                canonical_source_dialogue=canonical,
                scenario_category="MEDICATION_REFUSAL",
            )
        )

    def test_browser_safe_seed_boundaries_and_canonical_json(self) -> None:
        session, scenario, style = self._prepared_session()
        canonical = scenario_instance_payload(scenario)["initial_state"]["synthetic_dialogue"]
        for seed in (0, 1, MAX_BROWSER_SAFE_INTEGER):
            plan = compile_synthetic_utterance_plan(
                session,
                scenario,
                communication_style_version=style,
                canonical_source_dialogue=canonical,
                deterministic_seed=seed,
                actor=self.candidate,
            )
            payload = synthetic_utterance_plan_payload(plan, actor=self.candidate)
            self.assertEqual(
                json.loads(canonical_json_bytes(payload))["deterministic_seed"],
                seed,
            )
        for seed in (
            MAX_BROWSER_SAFE_INTEGER + 1,
            True,
            "1",
            -1,
        ):
            with (
                self.subTest(seed=seed),
                self.assertRaisesRegex(
                    SyntheticSpeechUnavailableError,
                    "seed is invalid",
                ),
            ):
                compile_synthetic_utterance_plan(
                    session,
                    scenario,
                    communication_style_version=style,
                    canonical_source_dialogue=canonical,
                    deterministic_seed=seed,  # type: ignore[arg-type]
                    actor=self.candidate,
                )

    def test_plan_schema_rejects_unsafe_seed_and_markup(self) -> None:
        session, scenario, style = self._prepared_session()
        canonical = scenario_instance_payload(scenario)["initial_state"]["synthetic_dialogue"]
        plan = compile_synthetic_utterance_plan(
            session,
            scenario,
            communication_style_version=style,
            canonical_source_dialogue=canonical,
            deterministic_seed=1,
            actor=self.candidate,
        )
        payload = synthetic_utterance_plan_payload(plan, actor=self.candidate)
        for mutate in (
            lambda item: item.update({"deterministic_seed": MAX_BROWSER_SAFE_INTEGER + 1}),
            lambda item: item.update({"rendered_display_dialogue": "<speak>Hello</speak>"}),
            lambda item: item["chunks"][0].update({"text": "&lt;script&gt;"}),
        ):
            invalid = deepcopy(payload)
            mutate(invalid)
            with self.assertRaises(StrictJsonError):
                validate_schema(invalid, "synthetic_utterance_plan")

    def test_old_contract_migration_stales_without_erasing_ciphertext(self) -> None:
        session, scenario, style = self._prepared_session()
        old_id = uuid.uuid4()
        old_payload = {
            "schema_version": "1.0",
            "canonical_source_dialogue": "Historical synthetic dialogue.",
            "rendered_display_dialogue": "Historical synthetic dialogue.",
            "language": "en",
            "rate": 1.0,
            "volume": 1.0,
            "chunks": [{"text": "Historical synthetic dialogue.", "pause_after_ms": 0}],
            "response_latency_ms": 0,
            "repetition": {
                "frequency": "NONE",
                "maximum_repetitions": 0,
                "applied_repetitions": 0,
                "repeated_text": None,
            },
            "communication_style_profile_version": style.version_number,
            "scenario_version": scenario.template_version,
            "policy_version": scenario.scenario_set.policy_version,
            "deterministic_seed": 9_223_372_036_854_775_807,
            "derivation_id": "b" * 64,
            "disclosure_required": True,
        }
        old_record = put_encrypted_json(
            organization=self.north,
            object_uuid=old_id,
            record_type="synthetic_utterance_plan",
            schema_version="1.0",
            value=old_payload,
        )
        old_plan = SyntheticUtterancePlan.objects.create(
            id=old_id,
            organization=self.north,
            session=session,
            scenario_instance=scenario,
            communication_style_version=style,
            schema_version="1.0",
            policy_version=scenario.scenario_set.policy_version,
            derivation_id="b" * 64,
            content_record=old_record,
        )
        ciphertext = bytes(old_record.ciphertext)
        migration = importlib.import_module(
            "apps.simulations.migrations.0006_utterance_plan_contract_v2"
        )
        migration.stale_v1_current_plans(django_apps, None)
        old_plan.refresh_from_db()
        old_record.refresh_from_db()
        self.assertEqual(old_plan.state, SyntheticUtterancePlanState.STALE)
        self.assertEqual(
            old_plan.stale_reason_code,
            "PLAN_CONTRACT_V1_JS_UNSAFE_SEED",
        )
        self.assertEqual(old_plan.content_record_id, old_record.id)
        self.assertEqual(bytes(old_record.ciphertext), ciphertext)
        historical = historical_utterance_plan_payload(
            old_plan,
            actor=self.reviewer,
        )
        self.assertEqual(historical, old_payload)
        with self.assertRaises(PermissionDenied):
            historical_utterance_plan_payload(
                old_plan,
                actor=self.candidate,
            )
        with self.assertRaises(SyntheticSpeechUnavailableError):
            synthetic_utterance_plan_payload(
                old_plan,
                actor=self.candidate,
            )
        with self.assertRaisesRegex(VaultIntegrityError, "projection source is invalid"):
            synthetic_utterance_browser_payload(historical)

    def test_historical_style_upgrade_creates_new_version_and_stales_old_plan(
        self,
    ) -> None:
        session, scenario, original = self._prepared_session()
        type(original).objects.filter(id=original.id).update(state="SUPERSEDED")
        legacy_document = self._style_document()
        legacy_document.pop("unfinished_sentence_presentation_mode")
        legacy_document["characteristic_provenance"].pop("unfinished_sentence_presentation_mode")
        legacy = _create_communication_style_version_locked(
            session.scenario_set.profile_version,
            actor=self.owner,
            consent_grant=original.consent_grant,
            document=legacy_document,
            schema_version="1.0",
            attribution_mode=COMMUNICATION_ATTRIBUTION_PRESERVE_REVIEWED,
        )
        legacy = publish_communication_style_version(legacy, reviewer=self.owner)
        canonical = scenario_instance_payload(scenario)["initial_state"]["synthetic_dialogue"]
        old_plan = compile_synthetic_utterance_plan(
            session,
            scenario,
            communication_style_version=legacy,
            canonical_source_dialogue=canonical,
            deterministic_seed=1,
            actor=self.candidate,
        )
        legacy_ciphertext = bytes(legacy.content_record.ciphertext)

        upgraded = publish_communication_style_schema_upgrade(
            legacy,
            actor=self.owner,
            reviewer=self.owner,
            document=self._style_document(),
        )
        legacy.refresh_from_db()
        legacy.content_record.refresh_from_db()
        old_plan.refresh_from_db()

        self.assertEqual(legacy.state, "SUPERSEDED")
        self.assertEqual(bytes(legacy.content_record.ciphertext), legacy_ciphertext)
        self.assertEqual(upgraded.schema_version, "1.1")
        self.assertGreater(upgraded.version_number, legacy.version_number)
        self.assertEqual(
            communication_style_payload(upgraded)["unfinished_sentence_presentation_mode"],
            "TRAILING_OFF",
        )
        self.assertEqual(old_plan.state, SyntheticUtterancePlanState.STALE)
        self.assertEqual(
            old_plan.stale_reason_code,
            "COMMUNICATION_STYLE_SUPERSEDED",
        )

    def test_profile_revision_upgrades_legacy_style_to_editable_v11_draft(self) -> None:
        session, _scenario, original = self._prepared_session()
        session.recipient.is_demo = False
        session.recipient.save(update_fields=("is_demo",))
        type(original).objects.filter(id=original.id).update(state="SUPERSEDED")
        legacy_document = self._style_document()
        legacy_document.pop("unfinished_sentence_presentation_mode")
        legacy_document["characteristic_provenance"].pop("unfinished_sentence_presentation_mode")
        legacy = _create_communication_style_version_locked(
            session.scenario_set.profile_version,
            actor=self.owner,
            consent_grant=original.consent_grant,
            document=legacy_document,
            schema_version="1.0",
            attribution_mode=COMMUNICATION_ATTRIBUTION_PRESERVE_REVIEWED,
        )
        legacy = publish_communication_style_version(legacy, reviewer=self.owner)
        legacy_ciphertext = bytes(legacy.content_record.ciphertext)

        replacement_consent = self.create_active_consent(
            subject_uuid=session.recipient_id,
            purpose=ConsentPurpose.PROFILE_CONTRIBUTION,
            notice_version="revision-1.1",
        )
        profile_draft = draft_from_published(
            session.scenario_set.profile_version,
            actor=self.owner,
            contribution_consent_grant=replacement_consent,
        )
        copied = CommunicationStyleProfileVersion.objects.get(source_profile_version=profile_draft)
        copied_payload = communication_style_payload(copied)
        legacy.refresh_from_db()
        legacy.content_record.refresh_from_db()

        self.assertEqual(legacy.state, CommunicationStyleState.PUBLISHED)
        self.assertEqual(bytes(legacy.content_record.ciphertext), legacy_ciphertext)
        self.assertEqual(copied.state, CommunicationStyleState.DRAFT)
        self.assertEqual(copied.schema_version, "1.1")
        self.assertEqual(
            copied_payload["unfinished_sentence_presentation_mode"],
            "NONE",
        )
        self.assertEqual(
            copied_payload["observed_unfinished_sentence_pattern"],
            legacy_document["observed_unfinished_sentence_pattern"],
        )
        presentation_source = copied_payload["characteristic_provenance"][
            "unfinished_sentence_presentation_mode"
        ]
        observation_source = copied_payload["characteristic_provenance"][
            "observed_unfinished_sentence_pattern"
        ]
        self.assertNotEqual(presentation_source, observation_source)
        self.assertEqual(presentation_source["source_label"], "INTERPRETATION")
        self.assertEqual(presentation_source["verification_state"], "UNVERIFIED")
        self.assertEqual(presentation_source["reviewer_pseudonymous_id"], str(self.owner.id))
        self.assertFalse(presentation_source["may_use_in_simulation"])

        updated = self._style_document()
        updated["unfinished_sentence_presentation_mode"] = "SHORT_RESTART"
        update_communication_style_draft(
            copied,
            actor=self.owner,
            document=updated,
            expected_revision=copied.content_record.revision,
        )
        copied.refresh_from_db()
        self.assertEqual(
            communication_style_payload(copied)["unfinished_sentence_presentation_mode"],
            "SHORT_RESTART",
        )

    def test_signed_package_records_only_non_sensitive_variant_metadata(self) -> None:
        session, scenario, style = self._prepared_session()
        canonical = scenario_instance_payload(scenario)["initial_state"]["synthetic_dialogue"]
        plan = compile_synthetic_utterance_plan(
            session,
            scenario,
            communication_style_version=style,
            canonical_source_dialogue=canonical,
            deterministic_seed=1,
            actor=self.candidate,
        )
        turn = apply_turn(
            session,
            candidate=self.candidate,
            action_codes=["ACKNOWLEDGE_CONCERN"],
            question_code="",
            request_token=uuid.uuid4(),
            expected_revision=session.revision,
        )
        assessment = Assessment.objects.get(session=session)
        add_finding(
            assessment,
            reviewer=self.reviewer,
            criterion_code="RESPECTS_AUTONOMY",
            finding="DEMONSTRATED",
            turn=turn,
            observed_action="Selected the bounded respectful action.",
            evidence_excerpt="Structured action only.",
            explanation="Human-reviewed synthetic evidence.",
            uncertainty="Presentation is not assessment evidence.",
        )
        assessment = finalize_assessment(
            assessment,
            reviewer=self.reviewer,
            outcome="TRAINING_DISCUSSION",
            acknowledge_limitations=True,
        )
        package = create_signed_package(assessment, actor=self.reviewer)
        payload = verify_signed_package(package)
        metadata = payload["speech_presentation_metadata"]
        self.assertEqual(len(metadata), 1)
        self.assertEqual(metadata[0]["presentation_plan_id"], str(plan.id))
        self.assertEqual(
            metadata[0]["rendered_dialogue_digest"],
            plan.rendered_dialogue_digest,
        )
        serialized = canonical_json_bytes(payload).decode()
        self.assertNotIn("preferred_vocabulary", serialized)
        self.assertNotIn("acknowledgement_phrases", serialized)
        self.assertNotIn("observed_unfinished_sentence_pattern", serialized)
