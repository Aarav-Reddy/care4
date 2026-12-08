"""Readable, exact-recipient choices for primary synthetic demo workflows."""

from __future__ import annotations

import uuid
from pathlib import Path

from django.conf import settings

from apps.care_profiles.forms import RoutineInteractionForm
from apps.care_profiles.models import ProfileState, RoutineCaptureMode, RoutineContext
from apps.governance.models import ConsentGrant, ConsentPurpose
from apps.simulations.forms import ScenarioGenerationForm, SimulationAssignmentForm
from apps.simulations.models import ScenarioSet
from tests.domain_support import Care4DomainTestCase


class ScopedReadableChoiceTests(Care4DomainTestCase):
    def test_scenario_generation_accepts_only_the_selected_recipient_grant(self) -> None:
        recipient_a = self.create_recipient(code="Fictional Recipient A-104")
        recipient_b = self.create_recipient(code="Fictional Recipient B-205")
        profile_a = self.create_profile(recipient_a, state=ProfileState.PUBLISHED)
        profile_b = self.create_profile(recipient_b, state=ProfileState.PUBLISHED)
        grant_a = self.create_active_consent(
            subject_uuid=recipient_a.id,
            purpose=ConsentPurpose.SCENARIO_USE,
        )
        grant_b = self.create_active_consent(
            subject_uuid=recipient_b.id,
            purpose=ConsentPurpose.SCENARIO_USE,
        )
        profiles = (
            type(profile_a)
            .objects.filter(id__in=(profile_a.id, profile_b.id))
            .select_related("recipient")
        )
        grants = ConsentGrant.objects.filter(id__in=(grant_a.id, grant_b.id))

        mismatched = ScenarioGenerationForm(
            {
                "profile_id": str(profile_a.id),
                "consent_grant": str(grant_b.id),
                "seed": "104",
                "count": "8",
            },
            profiles=profiles,
            consent_grants=grants,
        )
        consent_field = mismatched.fields["consent_grant"]
        self.assertEqual(list(consent_field.queryset), [grant_a])  # type: ignore[attr-defined]
        self.assertFalse(mismatched.is_valid())
        self.assertIn("consent_grant", mismatched.errors)

        exact = ScenarioGenerationForm(
            {
                "profile_id": str(profile_b.id),
                "consent_grant": str(grant_b.id),
                "seed": "205",
                "count": "8",
            },
            profiles=profiles,
            consent_grants=grants,
        )
        self.assertTrue(exact.is_valid(), exact.errors)
        label = exact.fields["consent_grant"].label_from_instance(grant_b)  # type: ignore[attr-defined]
        self.assertIn(recipient_b.display_code, label)
        self.assertIn(grant_b.get_purpose_display(), label)
        self.assertIn(grant_b.get_status_display(), label)
        self.assertNotIn(str(recipient_b.id), label)

    def test_assignment_accepts_only_the_selected_scenario_recipient_grant(self) -> None:
        recipient_a = self.create_recipient(code="Fictional Recipient A-104")
        recipient_b = self.create_recipient(code="Fictional Recipient B-205")
        scenario_a, _instance_a = self.create_scenario_set(recipient=recipient_a)
        scenario_b, _instance_b = self.create_scenario_set(recipient=recipient_b)
        grant_a = self.create_active_consent(
            subject_uuid=recipient_a.id,
            purpose=ConsentPurpose.SIMULATION,
        )
        grant_b = self.create_active_consent(
            subject_uuid=recipient_b.id,
            purpose=ConsentPurpose.SIMULATION,
        )
        scenario_sets = ScenarioSet.objects.filter(
            id__in=(scenario_a.id, scenario_b.id)
        ).select_related("profile_version__recipient")
        grants = ConsentGrant.objects.filter(id__in=(grant_a.id, grant_b.id))

        mismatched = SimulationAssignmentForm(
            {
                "scenario_set": str(scenario_a.id),
                "candidates": [str(self.candidate.id)],
                "simulation_consent": str(grant_b.id),
                "request_token": str(uuid.uuid4()),
            },
            scenario_sets=scenario_sets,
            candidates=type(self.candidate).objects.filter(id=self.candidate.id),
            simulation_consents=grants,
        )
        consent_field = mismatched.fields["simulation_consent"]
        self.assertEqual(list(consent_field.queryset), [grant_a])  # type: ignore[attr-defined]
        self.assertFalse(mismatched.is_valid())
        self.assertIn("simulation_consent", mismatched.errors)

        exact = SimulationAssignmentForm(
            {
                "scenario_set": str(scenario_b.id),
                "candidates": [str(self.candidate.id)],
                "simulation_consent": str(grant_b.id),
                "request_token": str(uuid.uuid4()),
            },
            scenario_sets=scenario_sets,
            candidates=type(self.candidate).objects.filter(id=self.candidate.id),
            simulation_consents=grants,
        )
        self.assertTrue(exact.is_valid(), exact.errors)
        label = exact.fields["simulation_consent"].label_from_instance(grant_b)  # type: ignore[attr-defined]
        self.assertIn(recipient_b.display_code, label)
        self.assertNotIn(str(recipient_b.id), label)

    def test_routine_recording_accepts_only_the_selected_recipient_grant(self) -> None:
        recipient_a = self.create_recipient(code="Fictional Recipient A-104")
        recipient_b = self.create_recipient(code="Fictional Recipient B-205")
        grant_a = self.create_active_consent(
            subject_uuid=recipient_a.id,
            purpose=ConsentPurpose.ROUTINE_RECORDING,
        )
        grant_b = self.create_active_consent(
            subject_uuid=recipient_b.id,
            purpose=ConsentPurpose.ROUTINE_RECORDING,
        )
        recipients = type(recipient_a).objects.filter(id__in=(recipient_a.id, recipient_b.id))
        grants = ConsentGrant.objects.filter(id__in=(grant_a.id, grant_b.id))

        mismatched = RoutineInteractionForm(
            {
                "recipient": str(recipient_a.id),
                "context": RoutineContext.MORNING_GREETING,
                "recording_kind": RoutineCaptureMode.AUDIO_RECORDING,
                "recording_consent_grant": str(grant_b.id),
            },
            recipients=recipients,
            recording_grants=grants,
            recording_available=True,
        )
        consent_field = mismatched.fields["recording_consent_grant"]
        self.assertEqual(list(consent_field.queryset), [grant_a])  # type: ignore[attr-defined]
        self.assertFalse(mismatched.is_valid())
        self.assertIn("recording_consent_grant", mismatched.errors)

        exact = RoutineInteractionForm(
            {
                "recipient": str(recipient_b.id),
                "context": RoutineContext.MORNING_GREETING,
                "recording_kind": RoutineCaptureMode.AUDIO_RECORDING,
                "recording_consent_grant": str(grant_b.id),
            },
            recipients=recipients,
            recording_grants=grants,
            recording_available=True,
        )
        self.assertTrue(exact.is_valid(), exact.errors)
        label = exact.fields["recording_consent_grant"].label_from_instance(grant_b)  # type: ignore[attr-defined]
        self.assertIn(recipient_b.display_code, label)
        self.assertNotIn(str(recipient_b.id), label)

        manual = RoutineInteractionForm(
            {
                "recipient": str(recipient_b.id),
                "context": RoutineContext.MORNING_GREETING,
                "manual_only": "on",
            },
            recipients=recipients,
            recording_grants=grants,
            recording_available=True,
        )
        self.assertTrue(manual.is_valid(), manual.errors)
        self.assertEqual(
            manual.cleaned_data["capture_mode"],
            RoutineCaptureMode.MANUAL_ONLY,
        )


class IdentifierPresentationSourceTests(Care4DomainTestCase):
    def test_primary_templates_do_not_render_full_identifiers_as_headline_copy(self) -> None:
        template_root = Path(settings.BASE_DIR) / "templates"
        prohibited_fragments = {
            "simulations/scenario_sets.html": ("{{ item.id }}</a>",),
            "simulations/assessment_list.html": (
                "{{ item.id }}</a>",
                "candidate {{ item.session.candidate_id }}",
            ),
            "simulations/assessment_second_review.html": ("Assessment {{ assessment.id }}",),
            "care_profiles/communication_style_review.html": (
                "consent grant {{ version.consent_grant_id }}",
                "<td>{{ provenance.reviewer_pseudonymous_id",
            ),
            "care_profiles/communication_style_edit.html": (
                "<code>{{ group.reviewer_pseudonymous_id }}</code>",
            ),
        }
        for relative, fragments in prohibited_fragments.items():
            source = (template_root / relative).read_text(encoding="utf-8")
            with self.subTest(template=relative):
                for fragment in fragments:
                    self.assertNotIn(fragment, source)
                self.assertIn("technical", source.casefold())
