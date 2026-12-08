"""Human-entered communication-style UI, consent, and tenant-scope tests."""

from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from apps.care_profiles.forms import CommunicationStyleForm
from apps.care_profiles.models import (
    CommunicationStyleProfileVersion,
    CommunicationStyleState,
    ProfileState,
    SourceLabel,
)
from apps.care_profiles.services import (
    COMMUNICATION_ATTRIBUTION_PRESERVE_REVIEWED,
    _create_communication_style_version_locked,
    communication_style_payload,
    create_communication_style_version,
)
from apps.governance.crypto import put_encrypted_json
from apps.governance.models import (
    AuthorityStatus,
    ClaimedAuthorityBasis,
    ConsentGrant,
    ConsentPurpose,
    ConsentScopeCode,
    ConsentState,
)
from apps.organizations.models import Role
from apps.simulations.services import (
    _variant_predicates_match,
    load_speech_presentation_catalog,
)
from tests.domain_support import Care4DomainTestCase


class CommunicationStyleUITests(Care4DomainTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.north.synthetic_speech_enabled = True
        self.north.save(update_fields=("synthetic_speech_enabled",))
        self.recipient = self.create_recipient()
        self.profile = self.create_profile(
            self.recipient,
            state=ProfileState.PUBLISHED,
        )
        grant_id = uuid.uuid4()
        details = put_encrypted_json(
            organization=self.north,
            object_uuid=grant_id,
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
                "supporting_details": "Synthetic UI test consent scope.",
            },
        )
        self.grant = ConsentGrant.objects.create(
            id=grant_id,
            organization=self.north,
            subject_uuid=self.recipient.id,
            subject_kind="CARE_RECIPIENT",
            collection_types=["SYNTHETIC_SPEECH_CHARACTERISTICS"],
            grantor_uuid=self.owner.id,
            notice_version="synthetic-speech-notice-1.0",
            claimed_authority_basis=(ClaimedAuthorityBasis.CUSTOMER_REVIEWED_REPRESENTATIVE),
            authority_status=AuthorityStatus.ACCEPTED,
            purpose=(ConsentPurpose.NON_IDENTIFYING_SYNTHETIC_SPEECH_PRESENTATION),
            status=ConsentState.ACTIVE,
            scope_code=ConsentScopeCode.PURPOSE_SPECIFIC_MINIMUM,
            effective_at=timezone.now() - timedelta(minutes=1),
            reviewed_by=self.owner,
            details_record=details,
        )
        self.intake_url = reverse(
            "care_profiles:communication_style_intake",
            kwargs={"profile_id": self.profile.id},
        )

    def valid_post(self, **overrides: str) -> dict[str, str]:
        values = {
            "consent_grant": str(self.grant.id),
            "preferred_language": "en-US",
            "speech_pace_category": "SLOW",
            "initial_response_latency_minimum_ms": "400",
            "initial_response_latency_maximum_ms": "800",
            "between_clause_pause_ms": "250",
            "between_sentence_pause_ms": "600",
            "repetition_frequency": "OCCASIONAL",
            "repetition_maximum": "1",
            "permitted_repeated_phrases": "Please give me a moment.",
            "permitted_repeated_questions": "What happens next?",
            "preferred_vocabulary": "tea\nquiet room",
            "forms_of_address": "friend",
            "common_sentence_length": "SHORT",
            "observed_unfinished_sentence_pattern": "Sometimes ends with an unfinished clause.",
            "unfinished_sentence_presentation_mode": "NONE",
            "conversational_turn_length": "BRIEF",
            "acknowledgement_phrases": "All right.",
            "one_instruction_at_a_time": "on",
            "source_label": SourceLabel.FAMILY_REPORTED,
            "verification_state": "UNVERIFIED",
            "may_use_in_simulation": "on",
            "shared_provenance_attestation": "on",
        }
        values.update(overrides)
        return values

    def mixed_post(
        self,
        *,
        provenance_overrides: dict[str, dict[str, str]] | None = None,
        **value_overrides: str,
    ) -> dict[str, str]:
        values = self.valid_post(**value_overrides)
        for shared_field in (
            "source_label",
            "verification_state",
            "may_use_in_simulation",
            "shared_provenance_attestation",
        ):
            values.pop(shared_field, None)
        for characteristic, _label in CommunicationStyleForm.PROVENANCE_CHARACTERISTICS:
            selected = {
                "source_label": SourceLabel.OBSERVED,
                "verification_state": "VERIFIED",
                "may_use_in_simulation": "on",
            }
            if provenance_overrides and characteristic in provenance_overrides:
                selected.update(provenance_overrides[characteristic])
            for attribute, value in selected.items():
                field_name = CommunicationStyleForm._provenance_field_name(
                    characteristic,
                    attribute,
                )
                if value:
                    values[field_name] = value
                else:
                    values.pop(field_name, None)
        return values

    def create_through_ui(self) -> CommunicationStyleProfileVersion:
        self.activate_client(self.owner, self.north)
        response = self.client.post(self.intake_url, self.valid_post())
        self.assertEqual(response.status_code, 302)
        return CommunicationStyleProfileVersion.objects.get(source_profile_version=self.profile)

    def test_intake_records_bounded_manual_fields_and_per_field_provenance(
        self,
    ) -> None:
        unrelated = self.create_active_consent(
            subject_uuid=self.recipient.id,
            purpose=ConsentPurpose.SCENARIO_USE,
        )
        unscoped_speech = self.create_active_consent(
            subject_uuid=self.recipient.id,
            purpose=(ConsentPurpose.NON_IDENTIFYING_SYNTHETIC_SPEECH_PRESENTATION),
        )
        ConsentGrant.objects.filter(id=unscoped_speech.id).update(
            collection_types=["STRUCTURED_PROFILE"]
        )
        self.activate_client(self.owner, self.north)

        response = self.client.get(self.intake_url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, str(self.grant.id)[:8])
        self.assertNotContains(response, str(unrelated.id)[:8])
        self.assertNotContains(response, str(unscoped_speech.id)[:8])
        self.assertContains(response, "does not analyse audio")
        created_response = self.client.post(self.intake_url, self.valid_post())
        self.assertEqual(created_response.status_code, 302)
        version = CommunicationStyleProfileVersion.objects.get(source_profile_version=self.profile)
        payload = communication_style_payload(version)
        self.assertEqual(payload["preferred_language"], "en-US")
        self.assertEqual(payload["playback_rate"], Decimal("0.85"))
        self.assertEqual(payload["repetition_maximum"], 1)
        self.assertEqual(payload["preferred_vocabulary"], ["tea", "quiet room"])
        self.assertTrue(payload["may_use_in_simulation"])
        self.assertEqual(len(payload["characteristic_provenance"]), 18)
        for provenance in payload["characteristic_provenance"].values():
            self.assertEqual(
                provenance["source_label"],
                SourceLabel.FAMILY_REPORTED,
            )
            self.assertEqual(provenance["verification_state"], "UNVERIFIED")
            self.assertEqual(
                provenance["reviewer_pseudonymous_id"],
                str(self.owner.id),
            )
            self.assertTrue(provenance["may_use_in_simulation"])

    def test_mixed_provenance_create_reopen_and_grouped_invariants(self) -> None:
        mixed = {
            "preferred_language": {
                "source_label": SourceLabel.FAMILY_REPORTED,
                "verification_state": "UNVERIFIED",
            },
            "observed_unfinished_sentence_pattern": {
                "source_label": SourceLabel.SPECULATION,
                "verification_state": "UNVERIFIED",
                "may_use_in_simulation": "",
            },
            "unfinished_sentence_presentation_mode": {
                "source_label": SourceLabel.CARE_WORKER_REPORTED,
                "verification_state": "VERIFIED",
            },
            "permitted_repeated_questions": {
                "source_label": SourceLabel.FAMILY_REPORTED,
                "verification_state": "REJECTED",
                "may_use_in_simulation": "",
            },
        }
        self.activate_client(self.owner, self.north)
        created = self.client.post(
            self.intake_url,
            self.mixed_post(provenance_overrides=mixed),
        )
        self.assertEqual(created.status_code, 302)
        version = CommunicationStyleProfileVersion.objects.get(source_profile_version=self.profile)
        payload = communication_style_payload(version)

        self.assertEqual(
            payload["characteristic_provenance"]["preferred_language"]["source_label"],
            SourceLabel.FAMILY_REPORTED,
        )
        self.assertFalse(
            payload["characteristic_provenance"]["observed_unfinished_sentence_pattern"][
                "may_use_in_simulation"
            ]
        )
        self.assertTrue(
            payload["characteristic_provenance"]["unfinished_sentence_presentation_mode"][
                "may_use_in_simulation"
            ]
        )
        self.assertFalse(
            payload["characteristic_provenance"]["permitted_repeated_questions"][
                "may_use_in_simulation"
            ]
        )
        self.assertTrue(payload["may_use_in_simulation"])
        self.assertEqual(
            payload["characteristic_provenance"]["playback_rate"],
            payload["characteristic_provenance"]["speech_pace_category"],
        )
        self.assertEqual(
            payload["characteristic_provenance"]["initial_response_latency_ms"]["source_label"],
            SourceLabel.OBSERVED,
        )

        edit_url = reverse(
            "care_profiles:communication_style_edit",
            kwargs={"style_version_id": version.id},
        )
        reopened = self.client.get(edit_url)
        self.assertEqual(reopened.status_code, 200)
        form = reopened.context["form"]
        self.assertEqual(
            form.initial[
                CommunicationStyleForm._provenance_field_name(
                    "preferred_language",
                    "source_label",
                )
            ],
            SourceLabel.FAMILY_REPORTED,
        )
        self.assertEqual(
            form.initial[
                CommunicationStyleForm._provenance_field_name(
                    "unfinished_sentence_presentation_mode",
                    "source_label",
                )
            ],
            SourceLabel.CARE_WORKER_REPORTED,
        )

    def test_no_op_edit_preserves_reviewers_and_one_change_reattributes_one_field(
        self,
    ) -> None:
        mixed = {
            "preferred_language": {
                "source_label": SourceLabel.FAMILY_REPORTED,
                "verification_state": "UNVERIFIED",
            },
            "observed_unfinished_sentence_pattern": {
                "source_label": SourceLabel.SPECULATION,
                "verification_state": "UNVERIFIED",
                "may_use_in_simulation": "",
            },
        }
        self.activate_client(self.owner, self.north)
        response = self.client.post(
            self.intake_url,
            self.mixed_post(provenance_overrides=mixed),
        )
        self.assertEqual(response.status_code, 302)
        version = CommunicationStyleProfileVersion.objects.select_related("content_record").get(
            source_profile_version=self.profile
        )
        initial_payload = communication_style_payload(version)
        edit_url = reverse(
            "care_profiles:communication_style_edit",
            kwargs={"style_version_id": version.id},
        )

        self.activate_client(self.privacy_admin, self.north)
        no_op = self.client.post(
            edit_url,
            self.mixed_post(
                provenance_overrides=mixed,
                expected_revision=str(version.content_record.revision),
            ),
        )
        self.assertEqual(no_op.status_code, 302)
        version.refresh_from_db()
        no_op_payload = communication_style_payload(version)
        self.assertEqual(
            no_op_payload["characteristic_provenance"],
            initial_payload["characteristic_provenance"],
        )

        changed = self.client.post(
            edit_url,
            self.mixed_post(
                provenance_overrides={
                    **mixed,
                    "preferred_vocabulary": {
                        "source_label": SourceLabel.CARE_WORKER_REPORTED,
                        "verification_state": "VERIFIED",
                    },
                },
                preferred_vocabulary="tea\ncalm space",
                expected_revision=str(version.content_record.revision),
            ),
        )
        self.assertEqual(changed.status_code, 302)
        version.refresh_from_db()
        changed_payload = communication_style_payload(version)
        for characteristic, provenance in changed_payload["characteristic_provenance"].items():
            expected_reviewer = (
                str(self.privacy_admin.id)
                if characteristic == "preferred_vocabulary"
                else str(self.owner.id)
            )
            self.assertEqual(
                provenance["reviewer_pseudonymous_id"],
                expected_reviewer,
                characteristic,
            )

    def test_shared_provenance_action_explicitly_replaces_mixed_choices(self) -> None:
        self.activate_client(self.owner, self.north)
        created = self.client.post(
            self.intake_url,
            self.mixed_post(
                provenance_overrides={
                    "preferred_language": {
                        "source_label": SourceLabel.FAMILY_REPORTED,
                        "verification_state": "UNVERIFIED",
                    }
                }
            ),
        )
        self.assertEqual(created.status_code, 302)
        version = CommunicationStyleProfileVersion.objects.select_related("content_record").get(
            source_profile_version=self.profile
        )
        edit_url = reverse(
            "care_profiles:communication_style_edit",
            kwargs={"style_version_id": version.id},
        )
        self.activate_client(self.privacy_admin, self.north)
        replaced = self.client.post(
            edit_url,
            self.valid_post(
                source_label=SourceLabel.CARE_WORKER_REPORTED,
                verification_state="VERIFIED",
                expected_revision=str(version.content_record.revision),
            ),
        )
        self.assertEqual(replaced.status_code, 302)
        version.refresh_from_db()
        payload = communication_style_payload(version)
        for provenance in payload["characteristic_provenance"].values():
            self.assertEqual(
                provenance["source_label"],
                SourceLabel.CARE_WORKER_REPORTED,
            )
            self.assertEqual(provenance["verification_state"], "VERIFIED")
            self.assertEqual(
                provenance["reviewer_pseudonymous_id"],
                str(self.privacy_admin.id),
            )

    def test_one_ineligible_field_does_not_disable_unrelated_fields(self) -> None:
        self.activate_client(self.owner, self.north)
        response = self.client.post(
            self.intake_url,
            self.mixed_post(
                provenance_overrides={
                    "observed_unfinished_sentence_pattern": {
                        "source_label": SourceLabel.SPECULATION,
                        "verification_state": "UNVERIFIED",
                        "may_use_in_simulation": "",
                    },
                    "permitted_repeated_questions": {
                        "source_label": SourceLabel.FAMILY_REPORTED,
                        "verification_state": "REJECTED",
                        "may_use_in_simulation": "",
                    },
                }
            ),
        )
        self.assertEqual(response.status_code, 302)
        payload = communication_style_payload(
            CommunicationStyleProfileVersion.objects.get(source_profile_version=self.profile)
        )
        self.assertTrue(payload["may_use_in_simulation"])
        self.assertTrue(
            payload["characteristic_provenance"]["preferred_language"]["may_use_in_simulation"]
        )
        self.assertFalse(
            payload["characteristic_provenance"]["observed_unfinished_sentence_pattern"][
                "may_use_in_simulation"
            ]
        )

    def test_exact_relevant_provenance_controls_variant_predicate(self) -> None:
        form = CommunicationStyleForm(
            self.mixed_post(
                preferred_language="en",
                repetition_frequency="FREQUENT",
                permitted_repeated_questions="Could you give me a moment?",
                preferred_vocabulary="please",
                forms_of_address="friend",
                acknowledgement_phrases="All right.",
                unfinished_sentence_presentation_mode="TRAILING_OFF",
            ),
            consent_grants=ConsentGrant.objects.filter(id=self.grant.id),
        )
        self.assertTrue(form.is_valid(), form.errors)
        document = form.to_document(reviewer_id=str(self.owner.id))
        variant = load_speech_presentation_catalog()["variants"][0]
        self.assertTrue(_variant_predicates_match(document, variant))

        denied = self.mixed_post(
            provenance_overrides={
                "preferred_vocabulary": {
                    "source_label": SourceLabel.OBSERVED,
                    "verification_state": "VERIFIED",
                    "may_use_in_simulation": "",
                }
            },
            preferred_language="en",
            repetition_frequency="FREQUENT",
            permitted_repeated_questions="Could you give me a moment?",
            preferred_vocabulary="please",
            forms_of_address="friend",
            acknowledgement_phrases="All right.",
            unfinished_sentence_presentation_mode="TRAILING_OFF",
        )
        denied_form = CommunicationStyleForm(
            denied,
            consent_grants=ConsentGrant.objects.filter(id=self.grant.id),
        )
        self.assertTrue(denied_form.is_valid(), denied_form.errors)
        self.assertFalse(
            _variant_predicates_match(
                denied_form.to_document(reviewer_id=str(self.owner.id)),
                variant,
            )
        )

    def test_organization_gate_and_exact_effective_consent_fail_closed(self) -> None:
        self.north.synthetic_speech_enabled = False
        self.north.save(update_fields=("synthetic_speech_enabled",))
        self.activate_client(self.owner, self.north)

        disabled = self.client.post(self.intake_url, self.valid_post())

        self.assertEqual(disabled.status_code, 200)
        self.assertContains(disabled, "has not enabled")
        self.assertFalse(CommunicationStyleProfileVersion.objects.exists())

        self.north.synthetic_speech_enabled = True
        self.north.save(update_fields=("synthetic_speech_enabled",))
        ConsentGrant.objects.filter(id=self.grant.id).update(
            authority_status=AuthorityStatus.REJECTED
        )
        rejected_authority = self.client.post(
            self.intake_url,
            self.valid_post(),
        )
        self.assertEqual(rejected_authority.status_code, 200)
        self.assertContains(rejected_authority, "Select a valid choice")
        ConsentGrant.objects.filter(id=self.grant.id).update(
            authority_status=AuthorityStatus.ACCEPTED
        )
        self.grant.refresh_from_db()
        self.grant.status = ConsentState.REVOKED
        self.grant.revoked_at = timezone.now()
        self.grant.save(update_fields=("status", "revoked_at"))
        revoked = self.client.post(self.intake_url, self.valid_post())
        self.assertEqual(revoked.status_code, 200)
        self.assertContains(revoked, "Select a valid choice")
        self.assertFalse(CommunicationStyleProfileVersion.objects.exists())

    def test_privacy_administrator_is_an_authorized_human_editor(self) -> None:
        self.activate_client(self.privacy_admin, self.north)
        response = self.client.get(self.intake_url)
        self.assertEqual(response.status_code, 200)
        created = self.client.post(self.intake_url, self.valid_post())
        self.assertEqual(created.status_code, 302)
        version = CommunicationStyleProfileVersion.objects.get(source_profile_version=self.profile)
        payload = communication_style_payload(version)
        reviewer_ids = {
            value["reviewer_pseudonymous_id"]
            for value in payload["characteristic_provenance"].values()
        }
        self.assertEqual(reviewer_ids, {str(self.privacy_admin.id)})

    def test_creation_service_rebinds_all_new_provenance_to_authenticated_actor(
        self,
    ) -> None:
        form = CommunicationStyleForm(
            self.mixed_post(),
            consent_grants=ConsentGrant.objects.filter(id=self.grant.id),
        )
        self.assertTrue(form.is_valid(), form.errors)
        forged = form.to_document(reviewer_id=str(self.south_owner.id))

        version = create_communication_style_version(
            self.profile,
            actor=self.owner,
            consent_grant=self.grant,
            document=forged,
        )

        payload = communication_style_payload(version)
        self.assertEqual(
            {
                value["reviewer_pseudonymous_id"]
                for value in payload["characteristic_provenance"].values()
            },
            {str(self.owner.id)},
        )

    def test_legacy_draft_opens_and_upgrades_only_on_authorized_save(self) -> None:
        form = CommunicationStyleForm(
            self.mixed_post(),
            consent_grants=ConsentGrant.objects.filter(id=self.grant.id),
        )
        self.assertTrue(form.is_valid(), form.errors)
        legacy_document = form.to_document(reviewer_id=str(self.owner.id))
        legacy_document.pop("unfinished_sentence_presentation_mode")
        legacy_document["characteristic_provenance"].pop("unfinished_sentence_presentation_mode")
        legacy = _create_communication_style_version_locked(
            self.profile,
            actor=self.owner,
            consent_grant=self.grant,
            document=legacy_document,
            schema_version="1.0",
            attribution_mode=COMMUNICATION_ATTRIBUTION_PRESERVE_REVIEWED,
        )
        original_revision = legacy.content_record.revision
        edit_url = reverse(
            "care_profiles:communication_style_edit",
            kwargs={"style_version_id": legacy.id},
        )
        self.activate_client(self.privacy_admin, self.north)

        opened = self.client.get(edit_url)

        self.assertEqual(opened.status_code, 200)
        self.assertEqual(legacy.schema_version, "1.0")
        self.assertEqual(
            opened.context["form"].initial[
                "unfinished_sentence_presentation_mode_provenance_source_label"
            ],
            SourceLabel.INTERPRETATION,
        )
        self.assertFalse(
            opened.context["form"].initial[
                "unfinished_sentence_presentation_mode_provenance_may_use_in_simulation"
            ]
        )
        saved = self.client.post(
            edit_url,
            self.mixed_post(
                provenance_overrides={
                    "unfinished_sentence_presentation_mode": {
                        "source_label": SourceLabel.INTERPRETATION,
                        "verification_state": "UNVERIFIED",
                        "may_use_in_simulation": "",
                    }
                },
                expected_revision=str(original_revision),
            ),
        )
        self.assertEqual(
            saved.status_code,
            302,
            saved.context["form"].errors.as_json() if saved.context else "",
        )
        legacy.refresh_from_db()
        legacy.content_record.refresh_from_db()
        upgraded = communication_style_payload(legacy)
        self.assertEqual(legacy.schema_version, "1.1")
        self.assertEqual(legacy.content_record.schema_version, "1.1")
        self.assertEqual(legacy.content_record.revision, original_revision + 1)
        self.assertEqual(
            upgraded["characteristic_provenance"]["preferred_language"]["reviewer_pseudonymous_id"],
            str(self.owner.id),
        )
        self.assertEqual(
            upgraded["characteristic_provenance"]["unfinished_sentence_presentation_mode"][
                "reviewer_pseudonymous_id"
            ],
            str(self.privacy_admin.id),
        )
        self.assertFalse(
            upgraded["characteristic_provenance"]["unfinished_sentence_presentation_mode"][
                "may_use_in_simulation"
            ]
        )

    def test_only_authorized_tenant_role_can_read_or_mutate(self) -> None:
        coordinator = self.make_user(
            "synthetic-coordinator-north",
            self.north,
            Role.CARE_COORDINATOR,
        )
        self.activate_client(coordinator, self.north)
        denied = self.client.get(self.intake_url)
        self.assertEqual(denied.status_code, 403)

        version = self.create_through_ui()
        review_url = reverse(
            "care_profiles:communication_style_review",
            kwargs={"style_version_id": version.id},
        )
        self.activate_client(self.south_owner, self.south)
        cross_tenant = self.client.get(review_url)
        self.assertEqual(cross_tenant.status_code, 404)
        cross_tenant_post = self.client.post(review_url, {"action": "publish"})
        self.assertEqual(cross_tenant_post.status_code, 404)
        version.refresh_from_db()
        self.assertEqual(version.state, CommunicationStyleState.DRAFT)

    def test_speculation_and_rejected_characteristics_cannot_be_activated(
        self,
    ) -> None:
        self.activate_client(self.owner, self.north)
        for source_label, verification, expected in (
            (
                SourceLabel.SPECULATION,
                "UNVERIFIED",
                "Speculation is excluded",
            ),
            (
                SourceLabel.FAMILY_REPORTED,
                "REJECTED",
                "cannot be used",
            ),
            (
                SourceLabel.FAMILY_REPORTED,
                "CONFLICTED",
                "cannot be used",
            ),
        ):
            with self.subTest(
                source_label=source_label,
                verification=verification,
            ):
                response = self.client.post(
                    self.intake_url,
                    self.valid_post(
                        source_label=source_label,
                        verification_state=verification,
                    ),
                )
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, expected)
                self.assertFalse(CommunicationStyleProfileVersion.objects.exists())

    def test_clinical_or_policy_source_requires_verified_human_review(self) -> None:
        self.activate_client(self.owner, self.north)
        response = self.client.post(
            self.intake_url,
            self.valid_post(
                source_label=SourceLabel.CLINICAL_OR_CARE_PLAN_FACT,
                verification_state="UNVERIFIED",
            ),
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "must be verified")
        self.assertFalse(CommunicationStyleProfileVersion.objects.exists())

        per_characteristic = self.client.post(
            self.intake_url,
            self.mixed_post(
                provenance_overrides={
                    "between_clause_pause_ms": {
                        "source_label": SourceLabel.POLICY_OR_SAFETY_RULE,
                        "verification_state": "UNVERIFIED",
                    }
                }
            ),
        )
        self.assertEqual(per_characteristic.status_code, 200)
        self.assertContains(per_characteristic, "must be verified")
        self.assertContains(
            per_characteristic,
            'href="#id_between_clause_pause_ms_provenance_verification_state"',
        )
        self.assertFalse(CommunicationStyleProfileVersion.objects.exists())

        verified = self.client.post(
            self.intake_url,
            self.mixed_post(
                provenance_overrides={
                    "between_clause_pause_ms": {
                        "source_label": SourceLabel.POLICY_OR_SAFETY_RULE,
                        "verification_state": "VERIFIED",
                    }
                }
            ),
        )
        self.assertEqual(verified.status_code, 302)
        payload = communication_style_payload(
            CommunicationStyleProfileVersion.objects.get(source_profile_version=self.profile)
        )
        self.assertEqual(
            payload["characteristic_provenance"]["between_clause_pause_ms"][
                "reviewer_pseudonymous_id"
            ],
            str(self.owner.id),
        )

    def test_published_profile_and_bounded_form_values_are_required(self) -> None:
        type(self.profile).objects.filter(id=self.profile.id).update(state=ProfileState.SUPERSEDED)
        self.profile.refresh_from_db()
        self.activate_client(self.owner, self.north)
        stale = self.client.post(self.intake_url, self.valid_post())
        self.assertEqual(stale.status_code, 200)
        self.assertContains(stale, "requires this exact care profile to be published")
        self.assertFalse(CommunicationStyleProfileVersion.objects.exists())

        type(self.profile).objects.filter(id=self.profile.id).update(state=ProfileState.PUBLISHED)
        self.profile.refresh_from_db()
        invalid = self.client.post(
            self.intake_url,
            self.valid_post(
                preferred_language="not_a_language",
                repetition_maximum="4",
                between_sentence_pause_ms="3001",
            ),
        )
        self.assertEqual(invalid.status_code, 200)
        self.assertContains(invalid, "valid bounded BCP 47")
        self.assertContains(invalid, "Ensure this value is less than or equal to 3")
        self.assertContains(invalid, "Ensure this value is less than or equal to 3000")

    def test_review_escapes_untrusted_multilingual_content_and_publishes_by_post(
        self,
    ) -> None:
        self.activate_client(self.owner, self.north)
        payload = self.valid_post(
            preferred_language="ar",
            preferred_vocabulary="مرحبا",
            observed_unfinished_sentence_pattern="<script>window.bad = true</script>",
        )
        response = self.client.post(self.intake_url, payload)
        self.assertEqual(response.status_code, 302)
        version = CommunicationStyleProfileVersion.objects.get(source_profile_version=self.profile)
        review_url = reverse(
            "care_profiles:communication_style_review",
            kwargs={"style_version_id": version.id},
        )

        review = self.client.get(review_url)

        self.assertEqual(review.status_code, 200)
        self.assertContains(review, "&lt;script&gt;window.bad = true&lt;/script&gt;")
        self.assertNotContains(review, "<script>window.bad = true</script>")
        self.assertContains(review, "مرحبا")
        publish = self.client.post(review_url, {"action": "publish"})
        self.assertEqual(publish.status_code, 302)
        version.refresh_from_db()
        self.assertEqual(version.state, CommunicationStyleState.PUBLISHED)
        version.state = CommunicationStyleState.REVOKED
        with self.assertRaisesMessage(
            ValidationError,
            "Published and historical communication-style versions are immutable",
        ):
            version.save()

    def test_get_review_never_publishes_and_unknown_post_action_fails_closed(
        self,
    ) -> None:
        version = self.create_through_ui()
        review_url = reverse(
            "care_profiles:communication_style_review",
            kwargs={"style_version_id": version.id},
        )
        get_response = self.client.get(review_url)
        self.assertEqual(get_response.status_code, 200)
        version.refresh_from_db()
        self.assertEqual(version.state, CommunicationStyleState.DRAFT)

        response = self.client.post(review_url, {"action": "delete"})
        self.assertEqual(response.status_code, 302)
        version.refresh_from_db()
        self.assertEqual(version.state, CommunicationStyleState.DRAFT)

    def test_draft_edit_is_encrypted_versioned_and_rejects_stale_post(self) -> None:
        version = self.create_through_ui()
        edit_url = reverse(
            "care_profiles:communication_style_edit",
            kwargs={"style_version_id": version.id},
        )
        edit_page = self.client.get(edit_url)
        self.assertEqual(edit_page.status_code, 200)
        self.assertContains(edit_page, "Only this encrypted draft will change")
        original_revision = version.content_record.revision
        updated_data = self.valid_post(
            preferred_vocabulary="tea\ncalm space",
            expected_revision=str(original_revision),
        )

        saved = self.client.post(edit_url, updated_data)

        self.assertEqual(saved.status_code, 302)
        version = CommunicationStyleProfileVersion.objects.select_related("content_record").get(
            id=version.id
        )
        self.assertEqual(version.content_record.revision, original_revision + 1)
        self.assertEqual(
            communication_style_payload(version)["preferred_vocabulary"],
            ["tea", "calm space"],
        )
        stale = self.client.post(
            edit_url,
            self.valid_post(
                preferred_vocabulary="stale overwrite",
                expected_revision=str(original_revision),
            ),
        )
        self.assertEqual(stale.status_code, 200)
        self.assertContains(stale, "changed; reload before editing")
        version.refresh_from_db()
        self.assertEqual(
            communication_style_payload(version)["preferred_vocabulary"],
            ["tea", "calm space"],
        )

    def test_published_revision_creates_new_profile_and_style_drafts(self) -> None:
        self.activate_client(self.owner, self.north)
        created = self.client.post(
            self.intake_url,
            self.mixed_post(
                provenance_overrides={
                    "preferred_language": {
                        "source_label": SourceLabel.FAMILY_REPORTED,
                        "verification_state": "UNVERIFIED",
                    },
                    "observed_unfinished_sentence_pattern": {
                        "source_label": SourceLabel.SPECULATION,
                        "verification_state": "UNVERIFIED",
                        "may_use_in_simulation": "",
                    },
                }
            ),
        )
        self.assertEqual(created.status_code, 302)
        version = CommunicationStyleProfileVersion.objects.get(source_profile_version=self.profile)
        review_url = reverse(
            "care_profiles:communication_style_review",
            kwargs={"style_version_id": version.id},
        )
        published = self.client.post(review_url, {"action": "publish"})
        self.assertEqual(published.status_code, 302)
        version.refresh_from_db()
        self.assertEqual(version.state, CommunicationStyleState.PUBLISHED)

        replacement_grant = self.create_active_consent(
            subject_uuid=self.recipient.id,
            purpose=ConsentPurpose.PROFILE_CONTRIBUTION,
        )
        revised = self.client.post(
            reverse(
                "care_profiles:profile_review",
                kwargs={"profile_id": self.profile.id},
            ),
            {
                "action": "revise",
                "contribution_consent_grant": str(replacement_grant.id),
            },
        )

        self.assertEqual(revised.status_code, 302)
        new_profile = self.recipient.profile_versions.get(version_number=2)
        self.assertEqual(new_profile.state, ProfileState.DRAFT)
        copied_style = CommunicationStyleProfileVersion.objects.get(
            source_profile_version=new_profile
        )
        self.assertEqual(copied_style.state, CommunicationStyleState.DRAFT)
        self.assertEqual(
            communication_style_payload(copied_style)["preferred_vocabulary"],
            communication_style_payload(version)["preferred_vocabulary"],
        )
        self.assertEqual(
            communication_style_payload(copied_style)["characteristic_provenance"],
            communication_style_payload(version)["characteristic_provenance"],
        )
        version.refresh_from_db()
        self.assertEqual(version.state, CommunicationStyleState.PUBLISHED)
        edit_url = reverse(
            "care_profiles:communication_style_edit",
            kwargs={"style_version_id": copied_style.id},
        )
        self.assertEqual(self.client.get(edit_url).status_code, 200)

    def test_per_characteristic_controls_have_accessible_groups_and_error_links(
        self,
    ) -> None:
        self.activate_client(self.owner, self.north)
        page = self.client.get(self.intake_url)
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "<legend>Preferred language provenance</legend>", html=True)
        self.assertContains(
            page,
            "<legend>Structured unfinished-sentence presentation provenance</legend>",
            html=True,
        )
        self.assertContains(
            page,
            'for="id_preferred_language_provenance_source_label"',
        )
        self.assertContains(
            page,
            'for="id_preferred_language_provenance_verification_state"',
        )
        self.assertNotContains(
            page,
            "create a separately reviewed version",
        )

        invalid = self.mixed_post()
        invalid.pop("preferred_language_provenance_source_label")
        error = self.client.post(self.intake_url, invalid)
        self.assertEqual(error.status_code, 200)
        self.assertContains(
            error,
            'href="#id_preferred_language_provenance_source_label"',
        )
        self.assertContains(
            error,
            "Select a source label for preferred language.",
        )

    def test_templates_have_no_inline_handlers_or_unsafe_rendering(self) -> None:
        version = self.create_through_ui()
        review_url = reverse(
            "care_profiles:communication_style_review",
            kwargs={"style_version_id": version.id},
        )
        response = self.client.get(review_url)
        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")
        template_root = Path(settings.BASE_DIR) / "templates" / "care_profiles"
        template_source = (template_root / "communication_style_form.html").read_text(
            encoding="utf-8"
        )
        template_source += (template_root / "communication_style_review.html").read_text(
            encoding="utf-8"
        )
        template_source += (template_root / "communication_style_edit.html").read_text(
            encoding="utf-8"
        )
        for source in (content, template_source):
            self.assertNotIn(" onclick=", source.lower())
            self.assertNotIn(" onsubmit=", source.lower())
            self.assertNotIn("|safe", source)
            self.assertNotIn("innerHTML", source)
