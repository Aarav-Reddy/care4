from __future__ import annotations

from django.db import migrations


RECIPIENT = "CARE_RECIPIENT"
CANDIDATE = "CARE_WORKER_CANDIDATE"
OUTCOME_PURPOSE = "OUTCOME_FOLLOW_UP"


def reconcile_outcome_subjects(apps, schema_editor) -> None:
    """Bind historical outcomes only from their exact purpose-specific grant.

    Migration 0006 introduced ownership columns before both recipient- and
    candidate-owned follow-up records were supported end to end. The exact
    consent grant is the only authoritative historical discriminator. This
    reconciliation validates every row before updating any row and stops for
    operator review when that evidence is absent or inconsistent.
    """

    OutcomeObservation = apps.get_model("workforce", "OutcomeObservation")
    AssignmentReview = apps.get_model("workforce", "AssignmentReview")
    ConsentGrant = apps.get_model("governance", "ConsentGrant")
    database = schema_editor.connection.alias
    corrections: list[tuple[object, str, object]] = []
    ambiguous_count = 0

    outcomes = OutcomeObservation.objects.using(database).all().order_by("id")
    for outcome in outcomes.iterator():
        grant = (
            ConsentGrant.objects.using(database)
            .filter(id=outcome.consent_grant_id)
            .first()
            if outcome.consent_grant_id is not None
            else None
        )
        assignment = (
            AssignmentReview.objects.using(database)
            .filter(
                id=outcome.assignment_uuid,
                organization_id=outcome.organization_id,
            )
            .prefetch_related("candidate_workers")
            .first()
        )
        if (
            grant is None
            or assignment is None
            or grant.organization_id != outcome.organization_id
            or grant.purpose != OUTCOME_PURPOSE
            or grant.subject_kind not in {RECIPIENT, CANDIDATE}
            or grant.subject_uuid is None
        ):
            ambiguous_count += 1
            continue

        if grant.subject_kind == RECIPIENT:
            valid_subject = grant.subject_uuid == assignment.recipient_id
        else:
            candidate_subjects = {
                worker.user_id or worker.id for worker in assignment.candidate_workers.all()
            }
            valid_subject = grant.subject_uuid in candidate_subjects
        if not valid_subject:
            ambiguous_count += 1
            continue
        corrections.append((outcome, grant.subject_kind, grant.subject_uuid))

    if ambiguous_count:
        raise RuntimeError(
            "Historical outcome ownership requires review: "
            f"{ambiguous_count} row(s) lack one unambiguous tenant-scoped "
            "OUTCOME_FOLLOW_UP grant. No outcome ownership was changed."
        )

    for outcome, subject_kind, subject_uuid in corrections:
        if outcome.subject_kind == subject_kind and outcome.subject_uuid == subject_uuid:
            continue
        OutcomeObservation.objects.using(database).filter(id=outcome.id).update(
            subject_kind=subject_kind,
            subject_uuid=subject_uuid,
        )


class Migration(migrations.Migration):
    dependencies = [
        ("governance", "0012_deletion_subject_review_and_lease"),
        ("workforce", "0006_outcome_subject_ownership"),
    ]

    operations = [
        migrations.RunPython(reconcile_outcome_subjects, reconcile_outcome_subjects),
    ]
