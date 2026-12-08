"""Exhaustive tests for the versioned consent purpose/subject/collection contract."""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

from django.core.exceptions import ValidationError
from django.utils import timezone

from apps.governance.consent_matrix import (
    ALL_COLLECTION_TYPES,
    CANDIDATE,
    CONSENT_CONTRACT_VERSION,
    CONSENT_MATRIX,
    RECIPIENT,
    minimum_collections,
    validate_consent_contract,
)
from apps.governance.models import ConsentPurpose, ConsentScopeCode
from tests.domain_support import Care4DomainTestCase


class ConsentMatrixTests(Care4DomainTestCase):
    @staticmethod
    def contract(purpose: str, subject_kind: str, collections: list[str]):
        return SimpleNamespace(
            purpose=purpose,
            subject_kind=subject_kind,
            collection_types=collections,
            contract_version=CONSENT_CONTRACT_VERSION,
            effective_at=timezone.now() - timedelta(minutes=1),
            expires_at=timezone.now() + timedelta(days=1),
            scope_code=ConsentScopeCode.PURPOSE_SPECIFIC_MINIMUM,
        )

    def test_every_declared_matrix_row_accepts_its_minimum(self) -> None:
        for purpose, subject_kind in sorted(CONSENT_MATRIX):
            with self.subTest(purpose=purpose, subject_kind=subject_kind):
                grant = self.contract(
                    purpose,
                    subject_kind,
                    minimum_collections(purpose, subject_kind),
                )
                self.assertEqual(
                    validate_consent_contract(grant, require_effective_dates=True),
                    CONSENT_MATRIX[(purpose, subject_kind)],
                )

    def test_every_undeclared_purpose_subject_pair_fails_closed(self) -> None:
        for purpose in ConsentPurpose.values:
            for subject_kind in (RECIPIENT, CANDIDATE):
                if (purpose, subject_kind) in CONSENT_MATRIX:
                    continue
                with self.subTest(purpose=purpose, subject_kind=subject_kind):
                    with self.assertRaises(ValidationError):
                        minimum_collections(purpose, subject_kind)

    def test_missing_extra_duplicate_and_legacy_collections_fail(self) -> None:
        valid = self.contract(
            ConsentPurpose.PROFILE_CONTRIBUTION,
            RECIPIENT,
            ["STRUCTURED_PROFILE"],
        )
        mutations = (
            [],
            ["STRUCTURED_PROFILE", "STRUCTURED_PROFILE"],
            ["STRUCTURED_PROFILE", "SIMULATION_RESPONSE"],
            [sorted(ALL_COLLECTION_TYPES)[0], "NOT_A_COLLECTION"],
        )
        for collections in mutations:
            with self.subTest(collections=collections):
                invalid = self.contract(valid.purpose, valid.subject_kind, collections)
                with self.assertRaises(ValidationError):
                    validate_consent_contract(invalid)
        valid.contract_version = "LEGACY_REVIEW_REQUIRED"
        with self.assertRaisesRegex(ValidationError, "legacy consent"):
            validate_consent_contract(valid)

    def test_required_read_collection_is_enforced(self) -> None:
        grant = self.contract(
            ConsentPurpose.CANDIDATE_PARTICIPATION,
            CANDIDATE,
            ["SIMULATION_RESPONSE"],
        )
        with self.assertRaisesRegex(ValidationError, "required data collection"):
            validate_consent_contract(
                grant,
                required_collections=("ACCOMMODATION_REQUEST",),
            )

    def test_model_rejects_expired_active_contract(self) -> None:
        candidate_grant = self.create_active_consent(
            subject_uuid=self.candidate.id,
            purpose=ConsentPurpose.CANDIDATE_PARTICIPATION,
        )
        candidate_grant.expires_at = timezone.now() - timedelta(seconds=1)
        with self.assertRaisesRegex(ValidationError, "expired"):
            candidate_grant.save(update_fields=("expires_at",))
