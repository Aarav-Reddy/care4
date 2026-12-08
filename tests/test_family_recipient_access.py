"""Recipient-scoped family-contributor authorization regressions."""

from __future__ import annotations

from datetime import date
from unittest import mock

from django.core.exceptions import ValidationError
from django.urls import reverse

from apps.care_profiles.models import (
    FamilyRecipientAccess,
    ProfileDimension,
    ProfileState,
    ProfileVersion,
    RoutineContext,
    RoutineInteraction,
    SourceLabel,
)
from apps.care_profiles.policies import (
    membership_can_access_recipient,
    scope_recipient_queryset,
    user_can_access_recipient,
)
from apps.care_profiles.services import add_profile_item, annotate_interaction
from apps.governance.models import ConsentPurpose, VaultRecord
from apps.organizations.models import Membership, MembershipStatus, Role
from tests.domain_support import Care4DomainTestCase


class FamilyRecipientAccessTests(Care4DomainTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.family = self.make_user(
            "synthetic-family-contributor",
            self.north,
            Role.FAMILY_CONTRIBUTOR,
        )
        self.family_membership = self.family.memberships.get(
            organization=self.north,
            role=Role.FAMILY_CONTRIBUTOR,
        )
        self.allowed_recipient = self.create_recipient(code="Synthetic Recipient Family Scope A")
        self.unrelated_recipient = self.create_recipient(code="Synthetic Recipient Family Scope B")
        self.cross_tenant_recipient = self.create_recipient(
            organization=self.south,
            code="Synthetic Recipient Family Scope South",
        )
        self.access = FamilyRecipientAccess.objects.create(
            organization=self.north,
            membership=self.family_membership,
            recipient=self.allowed_recipient,
        )
        self.allowed_profile = self.create_profile(self.allowed_recipient)
        self.unrelated_profile = self.create_profile(self.unrelated_recipient)
        self.cross_tenant_profile = self.create_profile(
            self.cross_tenant_recipient,
            creator=self.south_owner,
        )
        self.allowed_interaction = RoutineInteraction.objects.create(
            organization=self.north,
            recipient=self.allowed_recipient,
            context=RoutineContext.MORNING_GREETING,
            created_by=self.owner,
        )
        self.unrelated_interaction = RoutineInteraction.objects.create(
            organization=self.north,
            recipient=self.unrelated_recipient,
            context=RoutineContext.OFFERING_REFRESHMENT,
            created_by=self.owner,
        )

    @staticmethod
    def _annotation() -> dict[str, object]:
        return {
            "routine": "Synthetic morning greeting",
            "preceding_event": "The observer entered the shared room.",
            "request_made": "The observer offered a choice of drinks.",
            "observed_initial_response": "The recipient paused before selecting water.",
            "routine_source_label": SourceLabel.OBSERVED,
            "preceding_event_source_label": SourceLabel.OBSERVED,
            "request_made_source_label": SourceLabel.OBSERVED,
            "initial_response_source_label": SourceLabel.OBSERVED,
            "communication_characteristic": "RESPONSE_LATENCY",
            "communication_observation": "A short pause occurred before the response.",
            "communication_source_label": SourceLabel.OBSERVED,
            "helpful_response_tried": "The observer allowed additional response time.",
            "helpful_response_source_label": SourceLabel.OBSERVED,
            "observed_outcome": "The recipient selected water.",
            "observed_outcome_source_label": SourceLabel.OBSERVED,
            "reported_unhelpful_response": "",
            "reported_unhelpful_source_label": "",
            "effectiveness_context": "INSTRUCTION_STYLE",
            "effectiveness_approach": "Offer two clear choices and allow time.",
            "appeared_more_effective": True,
            "effectiveness_source_label": SourceLabel.OBSERVED,
        }

    def test_mapping_is_tenant_bound_and_non_family_roles_keep_tenant_scope(self) -> None:
        self.assertTrue(
            membership_can_access_recipient(
                self.family_membership,
                self.allowed_recipient,
                "profile.view",
            )
        )
        self.assertFalse(
            membership_can_access_recipient(
                self.family_membership,
                self.unrelated_recipient,
                "profile.view",
            )
        )
        self.assertFalse(
            membership_can_access_recipient(
                self.family_membership,
                self.cross_tenant_recipient,
                "profile.view",
            )
        )
        visible = scope_recipient_queryset(
            self.north.care_recipients.all(),
            self.family_membership,
            "profile.view",
        )
        self.assertEqual(list(visible), [self.allowed_recipient])

        owner_membership = self.owner.memberships.get(
            organization=self.north,
            role=Role.ORGANIZATION_OWNER,
        )
        self.assertEqual(
            set(
                scope_recipient_queryset(
                    self.north.care_recipients.all(),
                    owner_membership,
                    "profile.view",
                ).values_list("id", flat=True)
            ),
            {self.allowed_recipient.id, self.unrelated_recipient.id},
        )
        with self.assertRaises(ValidationError):
            FamilyRecipientAccess.objects.create(
                organization=self.north,
                membership=self.family_membership,
                recipient=self.cross_tenant_recipient,
            )
        with self.assertRaises(ValidationError):
            FamilyRecipientAccess.objects.create(
                organization=self.north,
                membership=owner_membership,
                recipient=self.unrelated_recipient,
            )

    def test_recipient_scope_aggregates_all_active_roles_in_the_tenant(self) -> None:
        Membership.objects.create(
            organization=self.north,
            user=self.family,
            role=Role.CARE_COORDINATOR,
        )

        self.assertTrue(
            membership_can_access_recipient(
                self.family_membership,
                self.unrelated_recipient,
                "profile.view",
            )
        )
        visible = scope_recipient_queryset(
            self.north.care_recipients.all(),
            self.family_membership,
            "profile.view",
        )
        self.assertEqual(
            set(visible.values_list("id", flat=True)),
            {self.allowed_recipient.id, self.unrelated_recipient.id},
        )

    def test_lists_details_profiles_and_interactions_are_recipient_scoped(self) -> None:
        allowed_marker = "SYNTHETIC FAMILY ACCESS ALLOWED 4d91"
        unrelated_marker = "SYNTHETIC FAMILY ACCESS DENIED 82ac"
        add_profile_item(
            self.allowed_profile,
            actor=self.owner,
            dimension=ProfileDimension.COMMUNICATION,
            source_label=SourceLabel.FAMILY_REPORTED,
            source_date=date(2026, 7, 27),
            content=allowed_marker,
            source_reference="Synthetic mapped family report",
        )
        add_profile_item(
            self.unrelated_profile,
            actor=self.owner,
            dimension=ProfileDimension.COMMUNICATION,
            source_label=SourceLabel.FAMILY_REPORTED,
            source_date=date(2026, 7, 27),
            content=unrelated_marker,
            source_reference="Synthetic unrelated family report",
        )
        published = ProfileVersion.objects.create(
            organization=self.north,
            recipient=self.allowed_recipient,
            version_number=2,
            state=ProfileState.PUBLISHED,
            created_by=self.owner,
        )
        self.activate_client(self.family, self.north)

        response = self.client.get(reverse("care_profiles:recipients"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.allowed_recipient.display_code)
        self.assertNotContains(response, self.unrelated_recipient.display_code)
        self.assertNotContains(response, "Create pseudonymous recipient")
        self.assertEqual(
            self.client.get(reverse("care_profiles:recipient_create")).status_code,
            403,
        )

        dashboard = self.client.get(reverse("dashboard"))
        self.assertEqual(dashboard.context["counts"]["recipients"], 1)
        self.assertEqual(dashboard.context["counts"]["profiles"], 2)

        allowed_detail = self.client.get(
            reverse(
                "care_profiles:recipient_detail",
                kwargs={"recipient_id": self.allowed_recipient.id},
            )
        )
        self.assertEqual(allowed_detail.status_code, 200)
        for recipient in (self.unrelated_recipient, self.cross_tenant_recipient):
            with self.subTest(recipient=recipient.id):
                response = self.client.get(
                    reverse(
                        "care_profiles:recipient_detail",
                        kwargs={"recipient_id": recipient.id},
                    )
                )
                self.assertEqual(response.status_code, 404)

        intake = self.client.get(
            reverse(
                "care_profiles:profile_intake",
                kwargs={"profile_id": self.allowed_profile.id},
            )
        )
        self.assertEqual(intake.status_code, 200)
        self.assertContains(intake, allowed_marker)
        with mock.patch("apps.care_profiles.views.profile_item_payload") as decrypt:
            denied = self.client.get(
                reverse(
                    "care_profiles:profile_intake",
                    kwargs={"profile_id": self.unrelated_profile.id},
                )
            )
        self.assertEqual(denied.status_code, 404)
        decrypt.assert_not_called()
        self.assertEqual(
            self.client.get(
                reverse(
                    "care_profiles:profile_intake",
                    kwargs={"profile_id": self.cross_tenant_profile.id},
                )
            ).status_code,
            404,
        )
        published_view = self.client.get(
            reverse(
                "care_profiles:profile_review",
                kwargs={"profile_id": published.id},
            )
        )
        self.assertEqual(published_view.status_code, 200)
        self.assertContains(published_view, "read-only profile view")
        self.assertNotContains(published_view, "Apply reviewed transition")
        self.assertEqual(
            self.client.post(
                reverse(
                    "care_profiles:profile_review",
                    kwargs={"profile_id": published.id},
                ),
                {"target": ProfileState.REVOKED},
            ).status_code,
            403,
        )

        library = self.client.get(reverse("care_profiles:routine_library"))
        self.assertEqual(library.status_code, 200)
        self.assertContains(library, self.allowed_recipient.display_code)
        self.assertNotContains(library, self.unrelated_recipient.display_code)
        self.assertNotContains(library, "Recording gates")
        self.assertEqual(
            self.client.get(
                reverse(
                    "care_profiles:annotate",
                    kwargs={"interaction_id": self.allowed_interaction.id},
                )
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.get(
                reverse(
                    "care_profiles:annotate",
                    kwargs={"interaction_id": self.unrelated_interaction.id},
                )
            ).status_code,
            404,
        )

        before = RoutineInteraction.objects.filter(organization=self.north).count()
        denied_create = self.client.post(
            reverse("care_profiles:routine_library"),
            {
                "recipient": str(self.unrelated_recipient.id),
                "context": RoutineContext.MORNING_GREETING,
                "manual_only": "on",
            },
        )
        self.assertEqual(denied_create.status_code, 200)
        self.assertContains(denied_create, "Select a valid choice")
        self.assertEqual(
            RoutineInteraction.objects.filter(organization=self.north).count(),
            before,
        )
        allowed_create = self.client.post(
            reverse("care_profiles:routine_library"),
            {
                "recipient": str(self.allowed_recipient.id),
                "context": RoutineContext.MORNING_GREETING,
                "manual_only": "on",
            },
        )
        self.assertEqual(allowed_create.status_code, 302)
        self.assertEqual(
            RoutineInteraction.objects.filter(
                organization=self.north,
                recipient=self.allowed_recipient,
            ).count(),
            2,
        )

    def test_direct_services_deny_unmapped_and_cross_tenant_content(self) -> None:
        item = add_profile_item(
            self.allowed_profile,
            actor=self.family,
            dimension=ProfileDimension.ROUTINES,
            source_label=SourceLabel.FAMILY_REPORTED,
            source_date=date(2026, 7, 27),
            content="Synthetic mapped routine contribution",
            source_reference="Synthetic mapped source",
        )
        self.assertEqual(item.profile_version, self.allowed_profile)
        before = VaultRecord.objects.count()
        for profile in (self.unrelated_profile, self.cross_tenant_profile):
            with self.subTest(profile=profile.id):
                with self.assertRaisesMessage(
                    ValidationError,
                    "Actor is not authorized for this care recipient",
                ):
                    add_profile_item(
                        profile,
                        actor=self.family,
                        dimension=ProfileDimension.ROUTINES,
                        source_label=SourceLabel.FAMILY_REPORTED,
                        source_date=date(2026, 7, 27),
                        content="Synthetic unauthorized routine contribution",
                        source_reference="Synthetic unauthorized source",
                    )
        self.assertEqual(VaultRecord.objects.count(), before)

        retention_consent = self.create_active_consent(
            subject_uuid=self.allowed_recipient.id,
            purpose=ConsentPurpose.ROUTINE_RETENTION,
        )
        annotated = annotate_interaction(
            self.allowed_interaction,
            actor=self.family,
            annotation=self._annotation(),
            retention_consent_grant=retention_consent,
        )
        self.assertIsNotNone(annotated.annotation_record_id)
        with self.assertRaisesMessage(
            ValidationError,
            "Actor is not authorized for this care recipient",
        ):
            annotate_interaction(
                self.unrelated_interaction,
                actor=self.family,
                annotation=self._annotation(),
            )
        self.unrelated_interaction.refresh_from_db()
        self.assertIsNone(self.unrelated_interaction.annotation_record_id)

    def test_inactive_mapping_and_membership_fail_closed(self) -> None:
        self.access.is_active = False
        self.access.save(update_fields=("is_active", "updated_at"))
        self.assertFalse(
            user_can_access_recipient(
                self.family,
                self.allowed_recipient,
                "profile.create",
            )
        )
        with self.assertRaises(ValidationError):
            add_profile_item(
                self.allowed_profile,
                actor=self.family,
                dimension=ProfileDimension.ROUTINES,
                source_label=SourceLabel.FAMILY_REPORTED,
                source_date=date(2026, 7, 27),
                content="Synthetic inactive mapping contribution",
                source_reference="Synthetic inactive mapping source",
            )
        self.activate_client(self.family, self.north)
        response = self.client.get(reverse("care_profiles:recipients"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, self.allowed_recipient.display_code)
        self.assertEqual(
            self.client.get(
                reverse(
                    "care_profiles:recipient_detail",
                    kwargs={"recipient_id": self.allowed_recipient.id},
                )
            ).status_code,
            404,
        )

        self.access.is_active = True
        self.access.save(update_fields=("is_active", "updated_at"))
        self.family_membership.status = MembershipStatus.INACTIVE
        self.family_membership.save(update_fields=("status", "updated_at"))
        self.assertFalse(
            membership_can_access_recipient(
                self.family_membership,
                self.allowed_recipient,
                "profile.view",
            )
        )
        self.assertFalse(
            user_can_access_recipient(
                self.family,
                self.allowed_recipient,
                "profile.create",
            )
        )
