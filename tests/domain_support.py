"""Synthetic, tenant-aware fixtures shared by Care4 domain tests."""

from __future__ import annotations

import shutil
import tempfile
import uuid
from datetime import timedelta
from pathlib import Path
from typing import Any

from django.conf import settings
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.care_profiles.models import CareRecipient, ProfileState, ProfileVersion
from apps.governance.consent_matrix import minimum_collections
from apps.governance.crypto import create_initial_keys, put_encrypted_json
from apps.governance.models import (
    AuthorityStatus,
    ClaimedAuthorityBasis,
    ConsentGrant,
    ConsentPurpose,
    ConsentScopeCode,
    ConsentState,
    ConsentSubjectKind,
)
from apps.organizations.models import (
    Membership,
    MembershipStatus,
    Organization,
    Role,
    User,
)
from apps.simulations.models import (
    Assessment,
    ScenarioInstance,
    ScenarioSet,
    ScenarioSetState,
    SessionState,
    SimulationSession,
    SimulationTurn,
)
from apps.simulations.services import (
    accept_candidate_notice,
    ensure_assessment_plan_for_scenario_set,
)

SYNTHETIC_PASSWORD = "Synthetic-only-password-42!"


class Care4DomainTestCase(TestCase):
    """Create two isolated synthetic tenants and repository-local temporary storage."""

    maxDiff = 10_000

    def setUp(self) -> None:
        super().setUp()
        allowed_tmp = Path(settings.DATA_ROOT) / "tmp"
        allowed_tmp.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._temporary = tempfile.TemporaryDirectory(prefix="domain-tests-", dir=allowed_tmp)
        self.runtime_root = Path(self._temporary.name)
        self._settings_override = override_settings(
            VAULT_ROOT=self.runtime_root / "vault",
            EXPORT_ROOT=self.runtime_root / "exports",
            REPORT_ROOT=self.runtime_root / "reports",
            TMP_ROOT=self.runtime_root / "tmp",
        )
        self._settings_override.enable()
        self._recipient_counter = 0

        self.north = Organization.objects.create(display_name="Synthetic Tenant North")
        self.south = Organization.objects.create(display_name="Synthetic Tenant South")
        self.owner = self.make_user("synthetic-owner-north", self.north, Role.ORGANIZATION_OWNER)
        self.privacy_admin = self.make_user(
            "synthetic-privacy-north", self.north, Role.PRIVACY_ADMINISTRATOR
        )
        self.reviewer = self.make_user(
            "synthetic-reviewer-north", self.north, Role.SCENARIO_REVIEWER
        )
        self.second_reviewer = self.make_user(
            "synthetic-second-reviewer-north",
            self.north,
            Role.TRAINING_REVIEWER,
        )
        self.candidate = self.make_user("synthetic-candidate-north", self.north, Role.CARE_WORKER)
        self.auditor = self.make_user("synthetic-auditor-north", self.north, Role.AUDITOR)
        self.south_owner = self.make_user(
            "synthetic-owner-south", self.south, Role.ORGANIZATION_OWNER
        )
        create_initial_keys(self.north)
        create_initial_keys(self.south)

    def tearDown(self) -> None:
        self._settings_override.disable()
        self._temporary.cleanup()
        super().tearDown()

    @staticmethod
    def make_user(
        username: str,
        organization: Organization,
        role: str,
        *,
        membership_status: str = MembershipStatus.ACTIVE,
        is_active: bool = True,
    ) -> User:
        user = User.objects.create_user(
            username=username,
            password=SYNTHETIC_PASSWORD,
            is_active=is_active,
        )
        Membership.objects.create(
            organization=organization,
            user=user,
            role=role,
            status=membership_status,
        )
        return user

    def activate_client(self, user: User, organization: Organization) -> None:
        self.client.force_login(user)
        session = self.client.session
        session["active_organization_uuid"] = str(organization.id)
        session.save()

    def create_recipient(
        self,
        *,
        organization: Organization | None = None,
        code: str = "Synthetic Recipient R-101",
    ) -> CareRecipient:
        self._recipient_counter += 1
        if code == "Synthetic Recipient R-101":
            code = f"{code}-{self._recipient_counter:03d}"
        return CareRecipient.objects.create(
            organization=organization or self.north,
            display_code=code,
            is_demo=True,
        )

    def create_profile(
        self,
        recipient: CareRecipient,
        *,
        state: str = ProfileState.DRAFT,
        creator: User | None = None,
        version: int = 1,
        contribution_consent_grant: ConsentGrant | None = None,
        bind_contribution_consent: bool = True,
    ) -> ProfileVersion:
        creator = creator or (
            self.owner if recipient.organization_id == self.north.id else self.south_owner
        )
        if bind_contribution_consent and contribution_consent_grant is None:
            contribution_consent_grant = self.create_active_consent(
                organization=recipient.organization,
                subject_uuid=recipient.id,
                purpose=ConsentPurpose.PROFILE_CONTRIBUTION,
                actor=creator,
            )
        return ProfileVersion.objects.create(
            organization=recipient.organization,
            recipient=recipient,
            contribution_consent_grant=contribution_consent_grant,
            version_number=version,
            state=state,
            created_by=creator,
            published_at=timezone.now() if state == ProfileState.PUBLISHED else None,
        )

    def create_active_consent(
        self,
        *,
        organization: Organization | None = None,
        subject_uuid: uuid.UUID,
        purpose: str = ConsentPurpose.SIMULATION,
        actor: User | None = None,
        expires_at: Any | None = None,
        notice_version: str = "1.0",
    ) -> ConsentGrant:
        organization = organization or self.north
        actor = actor or self.owner
        candidate_subject = (
            purpose
            in {
                ConsentPurpose.CANDIDATE_PARTICIPATION,
                ConsentPurpose.ASSESSMENT_RETENTION,
                ConsentPurpose.TRAINING,
            }
            or User.objects.filter(
                id=subject_uuid,
                memberships__organization=organization,
                memberships__role=Role.CARE_WORKER,
                memberships__status=MembershipStatus.ACTIVE,
            ).exists()
        )
        subject_kind = (
            ConsentSubjectKind.CARE_WORKER_CANDIDATE
            if candidate_subject
            else ConsentSubjectKind.CARE_RECIPIENT
        )
        collection_types = minimum_collections(purpose, subject_kind)
        grant_id = uuid.uuid4()
        details = put_encrypted_json(
            organization=organization,
            object_uuid=grant_id,
            record_type="consent_supporting_details",
            schema_version="1.0",
            value={
                "schema_version": "1.0",
                "subject_kind": subject_kind,
                "collection_types": collection_types,
                "retention_terms": {
                    "default_days": 30,
                    "maximum_days": 365,
                    "delete_on_revocation": True,
                    "backup_limitation_acknowledged": True,
                },
                "supporting_details": "Synthetic deterministic test authority record.",
            },
        )
        requested_expires_at = expires_at
        safe_create_expiry = (
            None if expires_at is not None and expires_at <= timezone.now() else expires_at
        )
        grant = ConsentGrant.objects.create(
            id=grant_id,
            organization=organization,
            subject_uuid=subject_uuid,
            subject_kind=subject_kind,
            collection_types=collection_types,
            grantor_uuid=actor.id,
            notice_version=notice_version,
            claimed_authority_basis=ClaimedAuthorityBasis.CUSTOMER_REVIEWED_REPRESENTATIVE,
            authority_status=AuthorityStatus.ACCEPTED,
            purpose=purpose,
            status=ConsentState.ACTIVE,
            scope_code=ConsentScopeCode.PURPOSE_SPECIFIC_MINIMUM,
            effective_at=timezone.now() - timedelta(minutes=1),
            expires_at=safe_create_expiry,
            reviewed_by=actor,
            details_record=details,
        )
        if requested_expires_at != safe_create_expiry:
            ConsentGrant.objects.filter(id=grant.id).update(expires_at=requested_expires_at)
            grant.refresh_from_db()
        return grant

    def create_scenario_set(
        self,
        *,
        recipient: CareRecipient | None = None,
        profile: ProfileVersion | None = None,
        actor: User | None = None,
        scenario_consent_grant: ConsentGrant | None = None,
        terminal: bool = True,
    ) -> tuple[ScenarioSet, ScenarioInstance]:
        recipient = recipient or self.create_recipient()
        profile = profile or self.create_profile(
            recipient, state=ProfileState.PUBLISHED, creator=actor or self.owner
        )
        scenario_consent_grant = scenario_consent_grant or self.create_active_consent(
            organization=recipient.organization,
            subject_uuid=recipient.id,
            purpose=ConsentPurpose.SCENARIO_USE,
            actor=actor or self.owner,
        )
        scenario_set = ScenarioSet.objects.create(
            organization=recipient.organization,
            profile_version=profile,
            consent_grant=scenario_consent_grant,
            ontology_version="1.0",
            rubric_version="1.0",
            policy_version="1.0",
            scenario_set_version="1.0",
            operational_mode="DEMO",
            seed="4242",
            selected_categories=["ORDINARY_ROUTINE_SUPPORT"],
            difficulty_distribution={"STANDARD": 1},
            state=ScenarioSetState.PUBLISHED,
            compiler_digest="a" * 64,
            created_by=actor or self.owner,
            reviewed_by=actor or self.owner,
            published_at=timezone.now(),
        )
        instance_id = uuid.uuid4()
        payload = {
            "schema_version": "1.0",
            "scenario_instance_id": str(instance_id),
            "source_template_id": "synthetic_routine_support",
            "source_scenario_version": "1.0",
            "scenario_set_version": scenario_set.scenario_set_version,
            "organization_id": str(recipient.organization_id),
            "profile_id": str(profile.id),
            "profile_version": profile.version_number,
            "ontology_version": scenario_set.ontology_version,
            "rubric_version": scenario_set.rubric_version,
            "policy_version": scenario_set.policy_version,
            "operational_mode": scenario_set.operational_mode,
            "seed": 4242,
            "stable_order": 0,
            "category": "ORDINARY_ROUTINE_SUPPORT",
            "prompt": "Synthetic ordinary routine support for deterministic tests.",
            "recorded_source_facts": [],
            "recorded_excluded_facts": [],
            "explicit_assumptions": [],
            "initial_state": {
                "state_code": "INITIAL",
                "resistance_level": 1,
                "synthetic_dialogue": "A synthetic routine begins.",
            },
            "transition_table": [
                {
                    "transition_id": "SAFE",
                    "from_state": "INITIAL",
                    "action_codes": ["ACKNOWLEDGE_CONCERN"],
                    "to_state": "COMPLETE" if terminal else "ENGAGED",
                    "simulated_response": "The simulated person remains engaged.",
                    "reveals_information_codes": [],
                    "resistance_delta": -1,
                    "critical_human_review": False,
                    "introduces_second_risk": False,
                    "terminal": terminal,
                },
                {
                    "transition_id": "PROHIBITED",
                    "from_state": "INITIAL",
                    "action_codes": ["COERCE_OR_CONCEAL"],
                    "to_state": "CRITICAL_REVIEW",
                    "simulated_response": (
                        "The scenario stops for critical human review without an "
                        "automatic employment decision."
                    ),
                    "reveals_information_codes": [],
                    "resistance_delta": 3,
                    "critical_human_review": True,
                    "introduces_second_risk": False,
                    "terminal": True,
                },
            ],
            "rubric_mapping": ["RESPECTS_AUTONOMY"],
            "safety_boundary": "Follow the reviewed care plan and human escalation policy.",
            "limitations": [
                "Representative synthetic scenario only.",
                "Human review remains required.",
            ],
            "generated_at": "2026-07-26T00:00:00Z",
        }
        record = put_encrypted_json(
            organization=recipient.organization,
            object_uuid=instance_id,
            record_type="scenario_instance",
            schema_version="1.0",
            value=payload,
        )
        instance = ScenarioInstance.objects.create(
            id=instance_id,
            organization=recipient.organization,
            scenario_set=scenario_set,
            ordinal=1,
            template_id="synthetic_routine_support",
            category="ORDINARY_ROUTINE_SUPPORT",
            template_version="1.0",
            content_record=record,
        )
        ensure_assessment_plan_for_scenario_set(
            scenario_set,
            actor=actor or self.owner,
        )
        return scenario_set, instance

    def create_session(
        self,
        *,
        completed: bool = False,
        critical: bool = False,
        terminal: bool = True,
        candidate: User | None = None,
    ) -> tuple[SimulationSession, SimulationTurn | None]:
        candidate = candidate or self.candidate
        recipient = self.create_recipient()
        scenario_set, instance = self.create_scenario_set(recipient=recipient, terminal=terminal)
        consent = self.create_active_consent(
            subject_uuid=recipient.id, purpose=ConsentPurpose.SIMULATION
        )
        retention_consent = self.create_active_consent(
            subject_uuid=candidate.id,
            purpose=ConsentPurpose.ASSESSMENT_RETENTION,
        )
        participation_consent = self.create_active_consent(
            subject_uuid=candidate.id,
            purpose=ConsentPurpose.CANDIDATE_PARTICIPATION,
        )
        session = SimulationSession.objects.create(
            organization=self.north,
            scenario_set=scenario_set,
            recipient=recipient,
            candidate=candidate,
            consent_grant=consent,
            candidate_participation_consent_grant=participation_consent,
            assessment_retention_consent_grant=retention_consent,
            state=SessionState.NOT_STARTED,
            current_ordinal=1,
        )
        accept_candidate_notice(session, candidate=candidate, understood=True)
        session.refresh_from_db()
        if completed:
            session.state = SessionState.COMPLETED
            session.engine_state = "COMPLETE"
            session.revision = 2
            session.started_at = timezone.now() - timedelta(minutes=2)
            session.completed_at = timezone.now()
            session.save(
                update_fields=(
                    "state",
                    "engine_state",
                    "revision",
                    "started_at",
                    "completed_at",
                    "updated_at",
                )
            )
        if not completed:
            return session, None
        turn_id = uuid.uuid4()
        dialogue = put_encrypted_json(
            organization=self.north,
            object_uuid=turn_id,
            record_type="synthetic_dialogue",
            schema_version="1.0",
            value={
                "schema_version": "1.0",
                "synthetic_response": "The synthetic turn ended.",
                "revealed_context_codes": [],
            },
        )
        response = put_encrypted_json(
            organization=self.north,
            object_uuid=turn_id,
            record_type="simulation_turn_response",
            schema_version="1.0",
            value={
                "schema_version": "1.0",
                "action_codes": ["COERCE_OR_CONCEAL" if critical else "ACKNOWLEDGE_CONCERN"],
                "question_code": None,
                "state_before": "INITIAL",
                "state_after": "CRITICAL_REVIEW" if critical else "COMPLETE",
                "transition_code": (
                    "INITIAL:COERCE_OR_CONCEAL" if critical else "INITIAL:ACKNOWLEDGE_CONCERN"
                ),
                "critical_review": critical,
            },
        )
        turn = SimulationTurn.objects.create(
            id=turn_id,
            organization=self.north,
            session=session,
            scenario_instance=instance,
            sequence=1,
            request_token=uuid.uuid4(),
            response_record=response,
            dialogue_record=dialogue,
        )
        return session, turn

    def create_draft_assessment(
        self,
        *,
        critical: bool = False,
    ) -> tuple[Assessment, SimulationTurn]:
        session, turn = self.create_session(completed=True, critical=critical)
        assert turn is not None
        retention_grant = ConsentGrant.objects.filter(
            organization=self.north,
            subject_uuid=session.candidate_id,
            purpose=ConsentPurpose.ASSESSMENT_RETENTION,
            status=ConsentState.ACTIVE,
        ).latest("created_at")
        assessment = Assessment.objects.create(
            organization=self.north,
            session=session,
            retention_consent_grant=retention_grant,
            assessment_plan=session.scenario_set.assessment_plan_snapshot,
            rubric_version="1.0",
        )
        return assessment, turn

    def assert_no_plaintext_in_vault(self, plaintext: bytes) -> None:
        vault_root = self.runtime_root / "vault"
        if not vault_root.exists():
            return
        for path in vault_root.rglob("*"):
            if path.is_file() and not path.is_symlink():
                self.assertNotIn(plaintext, path.read_bytes(), str(path))

    def cleanup_path(self, path: Path) -> None:
        """Remove only a path created below this test's unique temporary root."""
        path.relative_to(self.runtime_root)
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink(missing_ok=True)


def synthetic_fairness_document(
    organization: Organization, *, study_id: uuid.UUID
) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "study_id": str(study_id),
        "organization_id": str(organization.id),
        "assessment_version": "1.0",
        "population_definition": "Synthetic pre-aggregated pilot population.",
        "minimum_cell_size": 10,
        "groups": ["REFERENCE_GROUP", "COMPARISON_GROUP_1"],
        "metrics": ["SIMULATION_COMPLETED"],
        "cells": [
            {
                "group_code": "REFERENCE_GROUP",
                "metric_code": "SIMULATION_COMPLETED",
                "total_count": 20,
                "selected_count": 15,
            },
            {
                "group_code": "COMPARISON_GROUP_1",
                "metric_code": "SIMULATION_COMPLETED",
                "total_count": 20,
                "selected_count": 14,
            },
        ],
        "person_level_identifiers_included": False,
        "ordinary_candidate_linkage_permitted": False,
        "interpretation": (
            "DESCRIPTIVE_ONLY_NOT_PROOF_OF_LEGAL_COMPLIANCE_OR_ABSENCE_OF_DISCRIMINATION"
        ),
    }
