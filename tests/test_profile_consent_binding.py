"""Exact purpose-consent binding for care-profile contribution."""

from __future__ import annotations

from datetime import date, timedelta
from unittest import mock

from django.core.exceptions import ValidationError
from django.db.models import QuerySet
from django.urls import reverse
from django.utils import timezone

from apps.care_profiles.models import (
    CareRecipient,
    ProfileDimension,
    ProfileState,
    ProfileVersion,
    SourceLabel,
)
from apps.care_profiles.services import (
    ProfileTransitionError,
    add_profile_item,
    transition_profile,
)
from apps.governance.models import ConsentGrant, ConsentPurpose, ConsentState, VaultRecord
from tests.domain_support import Care4DomainTestCase


class ProfileConsentBindingTests(Care4DomainTestCase):
    @staticmethod
    def _item_fields(marker: str) -> dict[str, object]:
        return {
            "dimension": ProfileDimension.COMMUNICATION,
            "source_label": SourceLabel.FAMILY_REPORTED,
            "source_date": date(2026, 7, 27),
            "content": marker,
            "source_reference": "Synthetic exact-consent test source",
        }

    def test_first_write_requires_explicit_exact_grant_and_later_writes_reuse_it(
        self,
    ) -> None:
        recipient = self.create_recipient()
        profile = self.create_profile(recipient, bind_contribution_consent=False)
        exact = self.create_active_consent(
            subject_uuid=recipient.id,
            purpose=ConsentPurpose.PROFILE_CONTRIBUTION,
        )
        wrong_purpose = self.create_active_consent(
            subject_uuid=recipient.id,
            purpose=ConsentPurpose.SCENARIO_USE,
        )
        wrong_subject = self.create_active_consent(
            subject_uuid=self.create_recipient().id,
            purpose=ConsentPurpose.PROFILE_CONTRIBUTION,
        )
        wrong_tenant_recipient = self.create_recipient(organization=self.south)
        wrong_tenant = self.create_active_consent(
            organization=self.south,
            subject_uuid=wrong_tenant_recipient.id,
            purpose=ConsentPurpose.PROFILE_CONTRIBUTION,
            actor=self.south_owner,
        )

        before = VaultRecord.objects.count()
        with self.assertRaisesMessage(ValidationError, "Select an effective"):
            add_profile_item(profile, actor=self.owner, **self._item_fields("missing"))
        for invalid in (wrong_purpose, wrong_subject, wrong_tenant):
            with self.subTest(grant=invalid.id):
                with self.assertRaisesMessage(ValidationError, "not currently effective"):
                    add_profile_item(
                        profile,
                        actor=self.owner,
                        contribution_consent_grant=invalid,
                        **self._item_fields("invalid exact grant"),
                    )
        self.assertEqual(VaultRecord.objects.count(), before)
        profile.refresh_from_db()
        self.assertIsNone(profile.contribution_consent_grant_id)

        first = add_profile_item(
            profile,
            actor=self.owner,
            contribution_consent_grant=exact,
            **self._item_fields("bound first item"),
        )
        profile.refresh_from_db()
        self.assertEqual(profile.contribution_consent_grant_id, exact.id)
        self.assertEqual(first.profile_version_id, profile.id)

        replacement = self.create_active_consent(
            subject_uuid=recipient.id,
            purpose=ConsentPurpose.PROFILE_CONTRIBUTION,
        )
        profile.contribution_consent_grant = replacement
        with self.assertRaisesMessage(ValidationError, "cannot be replaced"):
            profile.save(update_fields=("contribution_consent_grant",))
        profile.refresh_from_db()
        with self.assertRaisesMessage(ValidationError, "already bound"):
            add_profile_item(
                profile,
                actor=self.owner,
                contribution_consent_grant=replacement,
                **self._item_fields("substitution attempt"),
            )
        second = add_profile_item(
            profile,
            actor=self.owner,
            **self._item_fields("same bound grant revalidated"),
        )
        self.assertEqual(second.profile_version_id, profile.id)

    def test_revoked_expired_or_not_yet_effective_bound_grant_blocks_new_content(
        self,
    ) -> None:
        recipient = self.create_recipient()
        profile = self.create_profile(recipient)
        grant = profile.contribution_consent_grant
        assert grant is not None
        add_profile_item(
            profile,
            actor=self.owner,
            **self._item_fields("initial authorized item"),
        )

        invalid_states = (
            {
                "status": ConsentState.REVOKED,
                "revoked_at": timezone.now(),
                "effective_at": timezone.now() - timedelta(minutes=1),
                "expires_at": None,
            },
            {
                "status": ConsentState.ACTIVE,
                "revoked_at": None,
                "effective_at": timezone.now() - timedelta(days=2),
                "expires_at": timezone.now() - timedelta(days=1),
            },
            {
                "status": ConsentState.ACTIVE,
                "revoked_at": None,
                "effective_at": timezone.now() + timedelta(days=1),
                "expires_at": None,
            },
        )
        for index, values in enumerate(invalid_states):
            with self.subTest(index=index):
                # Model validation prevents creating these active date states. A direct
                # update represents a legacy or externally corrupted historical row and
                # proves that every use still revalidates the bound grant fail closed.
                ConsentGrant.objects.filter(id=grant.id).update(**values)
                grant.refresh_from_db()
                before = VaultRecord.objects.count()
                with self.assertRaisesMessage(ValidationError, "not currently effective"):
                    add_profile_item(
                        profile,
                        actor=self.owner,
                        **self._item_fields(f"blocked item {index}"),
                    )
                self.assertEqual(VaultRecord.objects.count(), before)

    def test_publication_revalidates_bound_grant_and_locks_recipient(self) -> None:
        recipient = self.create_recipient()
        profile = self.create_profile(recipient)
        grant = profile.contribution_consent_grant
        assert grant is not None
        add_profile_item(
            profile,
            actor=self.owner,
            **self._item_fields("publication evidence"),
        )
        profile = transition_profile(profile, ProfileState.UNDER_REVIEW, actor=self.reviewer)
        grant.status = ConsentState.REVOKED
        grant.revoked_at = timezone.now()
        grant.save(update_fields=("status", "revoked_at"))
        with self.assertRaisesMessage(ProfileTransitionError, "not currently effective"):
            transition_profile(profile, ProfileState.PUBLISHED, actor=self.reviewer)
        profile.refresh_from_db()
        self.assertEqual(profile.state, ProfileState.UNDER_REVIEW)

        grant.status = ConsentState.ACTIVE
        grant.revoked_at = None
        grant.effective_at = timezone.now() - timedelta(minutes=1)
        grant.save(update_fields=("status", "revoked_at", "effective_at"))
        locked_models: list[type[object]] = []
        original_select_for_update = QuerySet.select_for_update

        def track_lock(
            queryset: QuerySet[object], *args: object, **kwargs: object
        ) -> QuerySet[object]:
            locked_models.append(queryset.model)
            return original_select_for_update(queryset, *args, **kwargs)

        with mock.patch.object(QuerySet, "select_for_update", track_lock):
            profile = transition_profile(profile, ProfileState.PUBLISHED, actor=self.reviewer)
        self.assertEqual(profile.state, ProfileState.PUBLISHED)
        self.assertIn(CareRecipient, locked_models)

    def test_intake_lists_only_exact_eligible_grants_and_binds_selection(self) -> None:
        recipient = self.create_recipient()
        profile = self.create_profile(recipient, bind_contribution_consent=False)
        exact = self.create_active_consent(
            subject_uuid=recipient.id,
            purpose=ConsentPurpose.PROFILE_CONTRIBUTION,
        )
        unrelated = self.create_active_consent(
            subject_uuid=self.create_recipient().id,
            purpose=ConsentPurpose.PROFILE_CONTRIBUTION,
        )
        self.activate_client(self.owner, self.north)
        url = reverse("care_profiles:profile_intake", kwargs={"profile_id": profile.id})

        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, str(exact.id)[:8])
        self.assertNotContains(response, str(unrelated.id)[:8])

        post_data = {
            "contribution_consent_grant": str(unrelated.id),
            "dimension": ProfileDimension.COMMUNICATION,
            "source_label": SourceLabel.FAMILY_REPORTED,
            "source_date": "2026-07-27",
            "content": "Synthetic rejected grant selection",
            "source_reference": "Synthetic source",
            "applicable_context": "",
            "conflict_group": "",
            "may_use_for_scenarios": "on",
            "verification_status": "UNVERIFIED",
        }
        denied = self.client.post(url, post_data)
        self.assertEqual(denied.status_code, 200)
        self.assertContains(denied, "Select a valid choice")
        self.assertFalse(profile.items.exists())

        post_data["contribution_consent_grant"] = str(exact.id)
        accepted = self.client.post(url, post_data)
        self.assertEqual(accepted.status_code, 302)
        profile.refresh_from_db()
        self.assertEqual(profile.contribution_consent_grant_id, exact.id)
        self.assertEqual(profile.items.count(), 1)

    def test_model_rejects_mismatched_static_consent_binding(self) -> None:
        recipient = self.create_recipient()
        other = self.create_recipient()
        wrong_subject = self.create_active_consent(
            subject_uuid=other.id,
            purpose=ConsentPurpose.PROFILE_CONTRIBUTION,
        )
        with self.assertRaisesMessage(ValidationError, "must match"):
            ProfileVersion.objects.create(
                organization=self.north,
                recipient=recipient,
                contribution_consent_grant=wrong_subject,
                version_number=1,
                created_by=self.owner,
            )
