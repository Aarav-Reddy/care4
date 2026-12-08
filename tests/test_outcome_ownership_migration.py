"""Migration regression for evidence-based outcome subject ownership."""

from __future__ import annotations

import uuid
from datetime import date

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase
from django.utils import timezone

from apps.care_profiles.models import CareRecipient, SourceLabel
from apps.governance.models import (
    AuthorityStatus,
    ClaimedAuthorityBasis,
    ConsentGrant,
    ConsentPurpose,
    ConsentScopeCode,
    ConsentState,
    ConsentSubjectKind,
    VaultRecord,
)
from apps.organizations.models import Membership, Organization, Role, User
from apps.workforce.models import (
    AssignmentReview,
    CareWorker,
    ObservationWindow,
    OutcomeCategory,
    OutcomeObservation,
)


class OutcomeOwnershipMigrationTests(TransactionTestCase):
    migrate_from = ("workforce", "0006_outcome_subject_ownership")
    migrate_to = ("workforce", "0007_reconcile_outcome_subject_ownership")

    def _migrate(self, target: tuple[str, str]):
        executor = MigrationExecutor(connection)
        executor.migrate([target])
        return executor.loader.project_state([target]).apps

    def test_exact_grant_repairs_subject_and_ambiguous_rows_stop_atomically(self) -> None:
        organization = Organization.objects.create(display_name="Synthetic Migration Tenant")
        candidate = User.objects.create_user(username="synthetic-migration-candidate")
        Membership.objects.create(
            organization=organization,
            user=candidate,
            role=Role.CARE_WORKER,
        )
        recipient = CareRecipient.objects.create(
            organization=organization,
            display_code="Synthetic Migration Recipient",
            is_demo=True,
        )
        worker = CareWorker.objects.create(
            organization=organization,
            user=candidate,
            display_code="Synthetic Migration Worker",
        )
        assignment = AssignmentReview.objects.create(
            organization=organization,
            recipient=recipient,
        )
        assignment.candidate_workers.add(worker)
        grant = ConsentGrant.objects.create(
            organization=organization,
            contract_version="1.0",
            notice_version="1.0",
            subject_uuid=candidate.id,
            subject_kind=ConsentSubjectKind.CARE_WORKER_CANDIDATE,
            grantor_uuid=candidate.id,
            claimed_authority_basis=ClaimedAuthorityBasis.SUBJECT_SELF,
            authority_status=AuthorityStatus.ACCEPTED,
            purpose=ConsentPurpose.OUTCOME_FOLLOW_UP,
            status=ConsentState.ACTIVE,
            scope_code=ConsentScopeCode.PURPOSE_SPECIFIC_MINIMUM,
            effective_at=timezone.now(),
        )
        outcome_id = uuid.uuid4()
        details = VaultRecord.objects.create(
            organization=organization,
            object_uuid=outcome_id,
            record_type="outcome_observation",
            key_version=1,
            nonce=b"0" * 12,
            ciphertext=b"synthetic",
            content_digest="0" * 64,
            payload_size=9,
        )
        outcome = OutcomeObservation.objects.create(
            id=outcome_id,
            organization=organization,
            assignment_uuid=assignment.id,
            subject_kind=ConsentSubjectKind.CARE_WORKER_CANDIDATE,
            subject_uuid=candidate.id,
            category=OutcomeCategory.FIRST_SHIFT_READINESS,
            observation_window=ObservationWindow.FIRST_SHIFT,
            observed_on=date(2026, 9, 4),
            purpose_code=ConsentPurpose.OUTCOME_FOLLOW_UP,
            authority_basis_code="SYNTHETIC_SELF_REPORT",
            source_code="SYNTHETIC_CANDIDATE",
            source_label=SourceLabel.CARE_WORKER_REPORTED,
            verification_status="UNVERIFIED",
            reviewer=candidate,
            consent_grant=grant,
            details_record=details,
        )

        historical_apps = self._migrate(self.migrate_from)
        HistoricalOutcome = historical_apps.get_model("workforce", "OutcomeObservation")
        HistoricalOutcome.objects.filter(id=outcome.id).update(
            subject_kind=ConsentSubjectKind.CARE_RECIPIENT,
            subject_uuid=recipient.id,
        )
        self._migrate(self.migrate_to)
        outcome.refresh_from_db()
        self.assertEqual(outcome.subject_kind, ConsentSubjectKind.CARE_WORKER_CANDIDATE)
        self.assertEqual(outcome.subject_uuid, candidate.id)

        historical_apps = self._migrate(self.migrate_from)
        HistoricalOutcome = historical_apps.get_model("workforce", "OutcomeObservation")
        HistoricalOutcome.objects.filter(id=outcome.id).update(
            subject_kind=ConsentSubjectKind.CARE_RECIPIENT,
            subject_uuid=recipient.id,
            consent_grant_id=None,
        )
        with self.assertRaisesRegex(RuntimeError, "requires review"):
            self._migrate(self.migrate_to)
        unchanged = HistoricalOutcome.objects.get(id=outcome.id)
        self.assertEqual(unchanged.subject_kind, ConsentSubjectKind.CARE_RECIPIENT)
        self.assertEqual(unchanged.subject_uuid, recipient.id)

        HistoricalOutcome.objects.filter(id=outcome.id).update(consent_grant_id=grant.id)
        self._migrate(self.migrate_to)
        outcome.refresh_from_db()
        self.assertEqual(outcome.subject_kind, ConsentSubjectKind.CARE_WORKER_CANDIDATE)
        self.assertEqual(outcome.subject_uuid, candidate.id)
