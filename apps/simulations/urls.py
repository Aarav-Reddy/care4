from django.urls import path

from . import views

app_name = "simulations"
urlpatterns = [
    path("sessions/<uuid:session_id>/voice-delivery/", views.voice_delivery, name="voice_delivery"),
    path("ontology/", views.ontology_library, name="ontology"),
    path("scenario-sets/", views.scenario_sets, name="scenario_sets"),
    path("scenario-sets/generate/", views.scenario_generate, name="scenario_generate"),
    path(
        "scenario-sets/<uuid:scenario_set_id>/",
        views.scenario_set_detail,
        name="scenario_set_detail",
    ),
    path("assign/", views.assign_session, name="assign"),
    path("sessions/", views.session_list, name="sessions"),
    path(
        "sessions/<uuid:session_id>/notice/",
        views.candidate_notice,
        name="candidate_notice",
    ),
    path("sessions/<uuid:session_id>/", views.session_interaction, name="session"),
    path(
        "sessions/<uuid:session_id>/accommodation/",
        views.accommodation,
        name="accommodation",
    ),
    path("assessments/", views.assessment_list, name="assessments"),
    path(
        "assessments/<uuid:assessment_id>/",
        views.assessment_review,
        name="assessment_review",
    ),
    path(
        "assessments/<uuid:assessment_id>/second-review/",
        views.assessment_second_review,
        name="assessment_second_review",
    ),
    path(
        "assessments/<uuid:assessment_id>/reconciliation/",
        views.assessment_reconciliation,
        name="assessment_reconciliation",
    ),
    path(
        "assessment-drafts/<uuid:draft_id>/disposition/",
        views.system_draft_disposition,
        name="system_draft_disposition",
    ),
    path(
        "assessments/<uuid:assessment_id>/appeal/",
        views.appeal,
        name="appeal",
    ),
    path(
        "appeals/<uuid:appeal_id>/review/",
        views.appeal_review,
        name="appeal_review",
    ),
    path("packages/<uuid:package_id>/", views.package_view, name="package"),
    path(
        "packages/<uuid:package_id>/recipient-result/",
        views.publish_recipient_result,
        name="publish_recipient_result",
    ),
    path(
        "recipient-results/",
        views.recipient_result_list,
        name="recipient_results",
    ),
    path(
        "recipient-results/<uuid:share_id>/",
        views.recipient_result_detail,
        name="recipient_result_detail",
    ),
]
