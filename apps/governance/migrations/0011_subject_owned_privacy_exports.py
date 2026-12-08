from __future__ import annotations

from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


def copy_reviewed_subject_kind(apps, schema_editor):
    PrivacyExport = apps.get_model("governance", "PrivacyExport")
    allowed = {"CARE_RECIPIENT", "CARE_WORKER_CANDIDATE"}
    for export in PrivacyExport.objects.exclude(consent_grant_id=None).iterator():
        grant = export.consent_grant
        if grant.subject_kind in allowed:
            PrivacyExport.objects.filter(id=export.id).update(subject_kind=grant.subject_kind)


class Migration(migrations.Migration):
    dependencies = [
        ("governance", "0010_consent_contract_matrix"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="privacyexport",
            name="authorized_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="authorized_privacy_exports",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="privacyexport",
            name="request_fingerprint",
            field=models.CharField(blank=True, db_index=True, default="", max_length=64),
        ),
        migrations.AddField(
            model_name="privacyexport",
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
        migrations.RunPython(
            copy_reviewed_subject_kind,
            reverse_code=migrations.RunPython.noop,
        ),
        migrations.AddConstraint(
            model_name="privacyexport",
            constraint=models.UniqueConstraint(
                condition=(
                    ~models.Q(request_fingerprint="")
                    & models.Q(status__in=("REQUESTED", "GENERATING", "WRITING", "READY"))
                ),
                fields=("organization", "request_fingerprint"),
                name="unique_open_privacy_export_fingerprint",
            ),
        ),
    ]
