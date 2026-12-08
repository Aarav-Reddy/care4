from django.urls import path

from . import views

app_name = "governance"
urlpatterns = [
    path("privacy/", views.privacy_center, name="privacy_center"),
    path(
        "privacy/recording-controls/",
        views.recording_controls,
        name="recording_controls",
    ),
    path(
        "privacy/synthetic-speech-controls/",
        views.synthetic_speech_controls,
        name="synthetic_speech_controls",
    ),
    path(
        "privacy/my-requests/",
        views.candidate_privacy_requests,
        name="candidate_privacy_requests",
    ),
    path("consents/new/", views.consent_create, name="consent_create"),
    path("consents/<uuid:grant_id>/", views.consent_review, name="consent_review"),
    path("consents/<uuid:grant_id>/revoke/", views.consent_revoke, name="consent_revoke"),
    path("exports/new/", views.export_request, name="export_request"),
    path(
        "exports/<uuid:export_id>/generate/",
        views.export_generate,
        name="export_generate",
    ),
    path("exports/<uuid:export_id>/download/", views.export_download, name="export_download"),
    path("deletions/new/", views.deletion_request, name="deletion_request"),
    path(
        "deletions/<uuid:deletion_id>/",
        views.deletion_review,
        name="deletion_review",
    ),
    path("retention/", views.retention_status, name="retention_status"),
    path("audit/", views.audit_status, name="audit_status"),
]
