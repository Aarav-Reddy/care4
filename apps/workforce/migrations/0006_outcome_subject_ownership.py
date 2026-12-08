from __future__ import annotations

from django.db import migrations, models


def populate_recipient_owned_outcomes(apps, schema_editor) -> None:
    OutcomeObservation = apps.get_model("workforce", "OutcomeObservation")
    AssignmentReview = apps.get_model("workforce", "AssignmentReview")
    for outcome in OutcomeObservation.objects.filter(subject_uuid__isnull=True).iterator():
        assignment = AssignmentReview.objects.filter(
            id=outcome.assignment_uuid,
            organization_id=outcome.organization_id,
        ).first()
        if assignment is None:
            raise RuntimeError(
                "An historical outcome has no tenant-scoped assignment; its subject cannot "
                "be inferred safely. Review that row before retrying this migration."
            )
        outcome.subject_kind = "CARE_RECIPIENT"
        outcome.subject_uuid = assignment.recipient_id
        outcome.save(update_fields=("subject_kind", "subject_uuid"))


class Migration(migrations.Migration):
    dependencies = [("workforce", "0005_training_progress_retests_and_readiness_basis")]

    operations = [
        migrations.AlterField(
            model_name="outcomeobservation",
            name="source_label",
            field=models.CharField(
                choices=[
                    ("OBSERVED", "Observed"),
                    ("RECIPIENT_REPORTED", "Recipient reported"),
                    ("FAMILY_REPORTED", "Family reported"),
                    ("CARE_WORKER_REPORTED", "Care worker reported"),
                    ("CLINICAL_OR_CARE_PLAN_FACT", "Clinical or care-plan fact"),
                    ("POLICY_OR_SAFETY_RULE", "Policy or safety rule"),
                    ("INTERPRETATION", "Interpretation"),
                    ("SPECULATION", "Speculation"),
                ],
                max_length=40,
            ),
        ),
        migrations.AddField(
            model_name="outcomeobservation",
            name="subject_kind",
            field=models.CharField(
                blank=True,
                choices=[
                    ("CARE_RECIPIENT", "Care recipient"),
                    ("CARE_WORKER_CANDIDATE", "Care worker or candidate"),
                ],
                max_length=32,
            ),
        ),
        migrations.AddField(
            model_name="outcomeobservation",
            name="subject_uuid",
            field=models.UUIDField(null=True),
        ),
        migrations.RunPython(populate_recipient_owned_outcomes, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="outcomeobservation",
            name="subject_kind",
            field=models.CharField(
                choices=[
                    ("CARE_RECIPIENT", "Care recipient"),
                    ("CARE_WORKER_CANDIDATE", "Care worker or candidate"),
                ],
                max_length=32,
            ),
        ),
        migrations.AlterField(
            model_name="outcomeobservation",
            name="subject_uuid",
            field=models.UUIDField(),
        ),
        migrations.RemoveConstraint(
            model_name="outcomeobservation",
            name="unique_assignment_outcome_window",
        ),
        migrations.AddConstraint(
            model_name="outcomeobservation",
            constraint=models.UniqueConstraint(
                fields=(
                    "organization",
                    "assignment_uuid",
                    "subject_kind",
                    "subject_uuid",
                    "category",
                    "observation_window",
                ),
                name="unique_assignment_outcome_window",
            ),
        ),
    ]
