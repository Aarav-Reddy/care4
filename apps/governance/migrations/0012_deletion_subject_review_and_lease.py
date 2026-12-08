from __future__ import annotations

from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("governance", "0011_subject_owned_privacy_exports"),
    ]

    operations = [
        migrations.AddField(
            model_name="deletionrequest",
            name="approved_impact_digest",
            field=models.CharField(blank=True, default="", max_length=64),
        ),
        migrations.AddField(
            model_name="deletionrequest",
            name="execution_lease_expires_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="deletionrequest",
            name="execution_lease_token",
            field=models.UUIDField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="deletionrequest",
            name="request_details_record",
            field=models.OneToOneField(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="deletion_request_details",
                to="governance.vaultrecord",
            ),
        ),
        migrations.AddField(
            model_name="deletionrequest",
            name="request_fingerprint",
            field=models.CharField(blank=True, db_index=True, default="", max_length=64),
        ),
        migrations.AddField(
            model_name="deletionrequest",
            name="review_record",
            field=models.OneToOneField(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="deletion_authority_review",
                to="governance.vaultrecord",
            ),
        ),
        migrations.AddField(
            model_name="deletionrequest",
            name="subject_kind",
            field=models.CharField(
                blank=True,
                choices=[
                    ("CARE_RECIPIENT", "Care recipient"),
                    ("CARE_WORKER_CANDIDATE", "Care worker or candidate"),
                ],
                default="",
                max_length=32,
            ),
        ),
        migrations.AddConstraint(
            model_name="deletionrequest",
            constraint=models.UniqueConstraint(
                condition=(
                    ~models.Q(request_fingerprint="")
                    & models.Q(
                        state__in=(
                            "REQUESTED",
                            "IDENTITY_OR_AUTHORITY_REVIEW",
                            "APPROVED",
                            "EXECUTING",
                            "PARTIAL_FAILED",
                        )
                    )
                ),
                fields=("organization", "request_fingerprint"),
                name="unique_open_deletion_request_fingerprint",
            ),
        ),
    ]
