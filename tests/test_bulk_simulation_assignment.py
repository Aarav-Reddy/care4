"""Atomic, consent-bound reuse of one scenario set across fictional candidates."""

from __future__ import annotations

import uuid

from django.core.exceptions import ValidationError
from django.urls import reverse

from apps.governance.models import ConsentPurpose
from apps.organizations.models import Role
from apps.simulations.models import SimulationSession
from apps.simulations.services import assign_simulation_sessions
from tests.domain_support import Care4DomainTestCase


class BulkSimulationAssignmentTests(Care4DomainTestCase):
    def _candidate_grants(self, candidate_id: uuid.UUID) -> None:
        self.create_active_consent(
            subject_uuid=candidate_id,
            purpose=ConsentPurpose.CANDIDATE_PARTICIPATION,
        )
        self.create_active_consent(
            subject_uuid=candidate_id,
            purpose=ConsentPurpose.ASSESSMENT_RETENTION,
        )

    def test_bulk_assignment_is_atomic_independent_and_replay_safe(self) -> None:
        assigner = self.make_user(
            "synthetic-bulk-assigner",
            self.north,
            Role.CARE_COORDINATOR,
        )
        scenario_set, _instance = self.create_scenario_set()
        simulation_grant = self.create_active_consent(
            subject_uuid=scenario_set.profile_version.recipient_id,
            purpose=ConsentPurpose.SIMULATION,
        )
        candidate_b = self.make_user(
            "synthetic-bulk-candidate-b",
            self.north,
            Role.CARE_WORKER,
        )
        self._candidate_grants(self.candidate.id)
        self._candidate_grants(candidate_b.id)
        token = uuid.uuid4()

        first = assign_simulation_sessions(
            scenario_set,
            candidates=[candidate_b, self.candidate],
            simulation_consent=simulation_grant,
            actor=assigner,
            request_token=token,
        )
        replay = assign_simulation_sessions(
            scenario_set,
            candidates=[self.candidate, candidate_b],
            simulation_consent=simulation_grant,
            actor=assigner,
            request_token=token,
        )

        self.assertEqual({item.id for item in first}, {item.id for item in replay})
        self.assertEqual(SimulationSession.objects.filter(scenario_set=scenario_set).count(), 2)
        self.assertEqual(
            {item.candidate_id for item in first},
            {self.candidate.id, candidate_b.id},
        )
        self.assertTrue(all(item.candidate_participation_consent_grant_id for item in first))
        self.assertTrue(all(item.assessment_retention_consent_grant_id for item in first))

    def test_missing_candidate_prerequisite_rolls_back_the_whole_batch(self) -> None:
        assigner = self.make_user(
            "synthetic-bulk-assigner",
            self.north,
            Role.CARE_COORDINATOR,
        )
        scenario_set, _instance = self.create_scenario_set()
        simulation_grant = self.create_active_consent(
            subject_uuid=scenario_set.profile_version.recipient_id,
            purpose=ConsentPurpose.SIMULATION,
        )
        candidate_b = self.make_user(
            "synthetic-bulk-missing-consent",
            self.north,
            Role.CARE_WORKER,
        )
        self._candidate_grants(self.candidate.id)

        with self.assertRaisesRegex(ValidationError, "Every selected candidate"):
            assign_simulation_sessions(
                scenario_set,
                candidates=[self.candidate, candidate_b],
                simulation_consent=simulation_grant,
                actor=assigner,
                request_token=uuid.uuid4(),
            )

        self.assertFalse(SimulationSession.objects.filter(scenario_set=scenario_set).exists())

    def test_staff_assignment_page_posts_readable_multi_candidate_choices(self) -> None:
        assigner = self.make_user(
            "synthetic-bulk-assigner",
            self.north,
            Role.CARE_COORDINATOR,
        )
        scenario_set, _instance = self.create_scenario_set()
        simulation_grant = self.create_active_consent(
            subject_uuid=scenario_set.profile_version.recipient_id,
            purpose=ConsentPurpose.SIMULATION,
        )
        candidate_b = self.make_user(
            "synthetic-bulk-ui-candidate-b",
            self.north,
            Role.CARE_WORKER,
        )
        self._candidate_grants(self.candidate.id)
        self._candidate_grants(candidate_b.id)
        self.activate_client(assigner, self.north)

        response = self.client.post(
            reverse("simulations:assign"),
            {
                "scenario_set": str(scenario_set.id),
                "candidates": [str(self.candidate.id), str(candidate_b.id)],
                "simulation_consent": str(simulation_grant.id),
                "request_token": str(uuid.uuid4()),
            },
        )

        self.assertRedirects(response, reverse("simulations:sessions"))
        self.assertEqual(SimulationSession.objects.filter(scenario_set=scenario_set).count(), 2)

    def test_superuser_status_does_not_make_a_staff_account_a_candidate(self) -> None:
        scenario_set, _instance = self.create_scenario_set()
        simulation_grant = self.create_active_consent(
            subject_uuid=scenario_set.profile_version.recipient_id,
            purpose=ConsentPurpose.SIMULATION,
        )
        self.owner.is_superuser = True
        self.owner.save(update_fields=("is_superuser",))
        self._candidate_grants(self.owner.id)

        with self.assertRaisesRegex(ValidationError, "not an active participant"):
            assign_simulation_sessions(
                scenario_set,
                candidates=[self.owner],
                simulation_consent=simulation_grant,
                actor=self.owner,
                request_token=uuid.uuid4(),
            )

        self.assertFalse(SimulationSession.objects.filter(scenario_set=scenario_set).exists())
