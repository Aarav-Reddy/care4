"""Recipient self-scope, guided intake, independent review, and manual capture tests."""

from __future__ import annotations

from datetime import date

from django.core.exceptions import ValidationError
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from apps.care_profiles.models import (
    CareRecipient,
    ProfileDimension,
    ProfileState,
    RecipientSelfAccess,
    RoutineCaptureMode,
    RoutineContext,
    RoutineInteraction,
    SourceLabel,
    VerificationStatus,
)
from apps.care_profiles.policies import scope_recipient_queryset, user_can_access_recipient
from apps.care_profiles.services import (
    ProfileTransitionError,
    add_profile_item,
    capture_allowed,
    create_routine_interaction,
    draft_from_published,
    profile_item_payload,
    review_profile_item,
    store_routine_media,
    transition_profile,
)
from apps.governance.models import ConsentPurpose, ConsentState, VaultRecord
from apps.organizations.models import Role
from tests.domain_support import Care4DomainTestCase


class RecipientSelfAccessTests(Care4DomainTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.recipient = self.create_recipient(code="Synthetic Recipient Self A-104")
        self.other = self.create_recipient(code="Synthetic Recipient Other A-105")
        self.profile = self.create_profile(self.recipient)
        self.other_profile = self.create_profile(self.other)
        self.recipient_user = self.make_user(
            "synthetic-recipient-self-a104",
            self.north,
            Role.RECIPIENT,
        )
        self.membership = self.recipient_user.memberships.get(
            organization=self.north,
            role=Role.RECIPIENT,
        )
        self.access = RecipientSelfAccess.objects.create(
            organization=self.north,
            membership=self.membership,
            recipient=self.recipient,
        )

    def test_self_role_sees_and_contributes_only_to_exact_recipient(self) -> None:
        self.assertTrue(
            user_can_access_recipient(self.recipient_user, self.recipient, "profile.create")
        )
        self.assertFalse(
            user_can_access_recipient(self.recipient_user, self.other, "profile.create")
        )
        visible = scope_recipient_queryset(
            CareRecipient.objects.all(),
            self.membership,
            "profile.view",
        )
        self.assertEqual(list(visible), [self.recipient])

        item = add_profile_item(
            self.profile,
            actor=self.recipient_user,
            dimension=ProfileDimension.ROUTINES,
            source_label=SourceLabel.RECIPIENT_REPORTED,
            source_date=date(2026, 9, 3),
            content="I prefer the fictional morning routine to begin quietly.",
            source_reference="Synthetic recipient self-report",
        )
        self.assertEqual(item.verification_status, VerificationStatus.PENDING)
        self.assertEqual(
            profile_item_payload(item)["source_label"],
            SourceLabel.RECIPIENT_REPORTED,
        )
        with self.assertRaisesMessage(
            ValidationError,
            "own truthful report source label",
        ):
            add_profile_item(
                self.profile,
                actor=self.recipient_user,
                dimension=ProfileDimension.ROUTINES,
                source_label=SourceLabel.OBSERVED,
                source_date=date(2026, 9, 3),
                content="Synthetic incorrectly attributed observation.",
                source_reference="Synthetic source",
            )
        with self.assertRaisesMessage(ValidationError, "not authorized"):
            add_profile_item(
                self.other_profile,
                actor=self.recipient_user,
                dimension=ProfileDimension.ROUTINES,
                source_label=SourceLabel.RECIPIENT_REPORTED,
                source_date=date(2026, 9, 3),
                content="Synthetic cross-recipient attempt.",
                source_reference="Synthetic source",
            )

    def test_self_role_ui_is_scoped_and_cannot_review_or_publish(self) -> None:
        self.activate_client(self.recipient_user, self.north)
        listing = self.client.get(reverse("care_profiles:recipients"))
        self.assertEqual(listing.status_code, 200)
        self.assertContains(listing, self.recipient.display_code)
        self.assertNotContains(listing, self.other.display_code)
        self.assertEqual(
            self.client.get(
                reverse(
                    "care_profiles:recipient_detail",
                    kwargs={"recipient_id": self.other.id},
                )
            ).status_code,
            404,
        )
        intake = self.client.get(
            reverse("care_profiles:profile_intake", kwargs={"profile_id": self.profile.id})
        )
        self.assertEqual(intake.status_code, 200)
        self.assertContains(intake, "Recipient report")
        self.assertNotContains(intake, "Family reported")
        review_url = reverse(
            "care_profiles:profile_review",
            kwargs={"profile_id": self.profile.id},
        )
        self.assertContains(self.client.get(review_url), "cannot verify their own")
        self.assertEqual(
            self.client.post(
                review_url,
                {"action": "transition", "target": ProfileState.UNDER_REVIEW},
            ).status_code,
            403,
        )

    def test_mapping_rejects_wrong_role_and_cross_tenant_recipient(self) -> None:
        owner_membership = self.owner.memberships.get(
            organization=self.north,
            role=Role.ORGANIZATION_OWNER,
        )
        with self.assertRaises(ValidationError):
            RecipientSelfAccess.objects.create(
                organization=self.north,
                membership=owner_membership,
                recipient=self.other,
            )
        south_recipient = self.create_recipient(organization=self.south)
        with self.assertRaises(ValidationError):
            RecipientSelfAccess.objects.create(
                organization=self.north,
                membership=self.membership,
                recipient=south_recipient,
            )


class ProfileIndependentReviewAndRevisionTests(Care4DomainTestCase):
    def test_contributor_cannot_self_verify_and_reviewer_updates_both_representations(self) -> None:
        recipient = self.create_recipient()
        profile = self.create_profile(recipient)
        with self.assertRaisesMessage(ValidationError, "independent reviewer"):
            add_profile_item(
                profile,
                actor=self.owner,
                dimension=ProfileDimension.COMMUNICATION,
                source_label=SourceLabel.OBSERVED,
                source_date=date(2026, 9, 3),
                content="Synthetic self-verified attempt.",
                source_reference="Synthetic source",
                verification_status=VerificationStatus.VERIFIED,
            )
        pending = add_profile_item(
            profile,
            actor=self.owner,
            dimension=ProfileDimension.COMMUNICATION,
            source_label=SourceLabel.OBSERVED,
            source_date=date(2026, 9, 3),
            content="A short synthetic question was followed by quiet response time.",
            source_reference="Synthetic observation note",
        )
        reviewed = review_profile_item(
            pending,
            reviewer=self.reviewer,
            verification_status=VerificationStatus.VERIFIED,
            may_use_for_scenarios=True,
        )
        payload = profile_item_payload(reviewed)
        self.assertEqual(reviewed.reviewer, self.reviewer)
        self.assertEqual(reviewed.verification_status, VerificationStatus.VERIFIED)
        self.assertEqual(payload["reviewer_pseudonymous_id"], str(self.reviewer.id))
        self.assertEqual(payload["verification_status"], VerificationStatus.VERIFIED)
        with self.assertRaisesMessage(ValidationError, "cannot review their own"):
            review_profile_item(
                reviewed,
                reviewer=self.owner,
                verification_status=VerificationStatus.VERIFIED,
                may_use_for_scenarios=True,
            )
        clinical = add_profile_item(
            profile,
            actor=self.owner,
            dimension=ProfileDimension.CARE_PLAN_RULE,
            source_label=SourceLabel.CLINICAL_OR_CARE_PLAN_FACT,
            source_date=date(2026, 9, 3),
            content="A synthetic record requires human confirmation before scenario use.",
            source_reference="Synthetic record awaiting review",
            may_use_for_scenarios=True,
        )
        self.assertFalse(clinical.may_use_for_scenarios)
        rejected = review_profile_item(
            clinical,
            reviewer=self.reviewer,
            verification_status=VerificationStatus.REJECTED,
            may_use_for_scenarios=True,
        )
        self.assertFalse(rejected.may_use_for_scenarios)
        self.assertFalse(profile_item_payload(rejected)["scenario_use_allowed"])

    def test_revision_requires_new_effective_grant_preserves_provenance_and_replays(self) -> None:
        recipient = self.create_recipient()
        profile = self.create_profile(recipient)
        item = add_profile_item(
            profile,
            actor=self.owner,
            dimension=ProfileDimension.ROUTINES,
            source_label=SourceLabel.FAMILY_REPORTED,
            source_date=date(2026, 9, 2),
            content="A fictional familiar drink is reported before transition.",
            source_reference="Synthetic authorized family report",
        )
        profile = transition_profile(profile, ProfileState.UNDER_REVIEW, actor=self.reviewer)
        profile = transition_profile(profile, ProfileState.PUBLISHED, actor=self.reviewer)
        with self.assertRaisesMessage(ProfileTransitionError, "new effective"):
            draft_from_published(
                profile,
                actor=self.owner,
                contribution_consent_grant=None,
            )
        with self.assertRaisesMessage(ProfileTransitionError, "explicit replacement"):
            draft_from_published(
                profile,
                actor=self.owner,
                contribution_consent_grant=profile.contribution_consent_grant,
            )
        replacement = self.create_active_consent(
            subject_uuid=recipient.id,
            purpose=ConsentPurpose.PROFILE_CONTRIBUTION,
            notice_version="replacement-1.1",
        )
        draft = draft_from_published(
            profile,
            actor=self.owner,
            contribution_consent_grant=replacement,
        )
        replay = draft_from_published(
            profile,
            actor=self.owner,
            contribution_consent_grant=replacement,
        )
        copied = draft.items.get()
        self.assertEqual(replay.id, draft.id)
        self.assertEqual(draft.contribution_consent_grant, replacement)
        self.assertEqual(copied.author_id, item.author_id)
        self.assertEqual(copied.reviewer_id, item.reviewer_id)
        self.assertEqual(
            profile_item_payload(copied)["recorded_at"],
            profile_item_payload(item)["recorded_at"],
        )

        replacement.status = ConsentState.REVOKED
        replacement.revoked_at = timezone.now()
        replacement.save(update_fields=("status", "revoked_at"))
        with self.assertRaisesMessage(ProfileTransitionError, "not currently effective"):
            draft_from_published(
                profile,
                actor=self.owner,
                contribution_consent_grant=replacement,
            )


class ManualRoutineRouteTests(Care4DomainTestCase):
    def test_manual_route_is_default_readable_and_binds_no_recording_consent(self) -> None:
        recipient = self.create_recipient(code="Synthetic Manual Recipient")
        self.activate_client(self.owner, self.north)
        url = reverse("care_profiles:routine_library")
        page = self.client.get(url)
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'name="recipient"', html=False)
        self.assertNotContains(page, 'name="recipient_id"', html=False)
        self.assertNotContains(page, 'name="consent_grant_id"', html=False)
        response = self.client.post(
            url,
            {
                "recipient": str(recipient.id),
                "context": RoutineContext.MORNING_GREETING,
                "manual_only": "on",
            },
        )
        interaction = RoutineInteraction.objects.get(recipient=recipient)
        self.assertRedirects(
            response,
            reverse("care_profiles:annotate", kwargs={"interaction_id": interaction.id}),
        )
        self.assertEqual(interaction.capture_mode, RoutineCaptureMode.MANUAL_ONLY)
        self.assertIsNone(interaction.consent_grant_id)
        self.assertEqual(
            capture_allowed(interaction),
            (False, "This interaction was deliberately created as manual annotation only"),
        )

    @override_settings(ROUTINE_RECORDING_ENABLED=True)
    def test_deliberate_audio_capture_requires_exact_consent_and_video_is_not_inferred(
        self,
    ) -> None:
        self.north.recording_enabled = True
        self.north.save(update_fields=("recording_enabled",))
        recipient = self.create_recipient()
        audio_grant = self.create_active_consent(
            subject_uuid=recipient.id,
            purpose=ConsentPurpose.ROUTINE_RECORDING,
            actor=self.privacy_admin,
        )
        interaction = create_routine_interaction(
            recipient,
            actor=self.owner,
            context=RoutineContext.MORNING_GREETING,
            capture_mode=RoutineCaptureMode.AUDIO_RECORDING,
            recording_consent_grant=audio_grant,
        )
        self.assertEqual(interaction.capture_mode, RoutineCaptureMode.AUDIO_RECORDING)
        self.assertTrue(capture_allowed(interaction)[0])
        before = VaultRecord.objects.count()
        with self.assertRaisesMessage(ValidationError, "audio media only"):
            store_routine_media(
                interaction,
                actor=self.owner,
                payload=b"\x1a\x45\xdf\xa3synthetic-video-container",
                content_type="video/webm",
                filename="synthetic.webm",
                declared_duration_seconds=5,
                disclosure_visible=True,
                subject_willing=True,
                context_appropriate=True,
                third_parties_authorized=True,
                no_provocation=True,
            )
        self.assertEqual(VaultRecord.objects.count(), before)
        with self.assertRaisesMessage(ValidationError, "Manual-only"):
            create_routine_interaction(
                recipient,
                actor=self.owner,
                context=RoutineContext.MORNING_GREETING,
                capture_mode=RoutineCaptureMode.MANUAL_ONLY,
                recording_consent_grant=audio_grant,
            )
