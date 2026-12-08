from django.urls import path

from . import views

app_name = "workforce"
urlpatterns = [
    path("", views.index, name="index"),
    path("workers/", views.worker_list, name="workers"),
    path("training/", views.training_list, name="training"),
    path("training/<uuid:plan_id>/", views.training_detail, name="training_detail"),
    path(
        "training/<uuid:plan_id>/transition/",
        views.training_transition,
        name="training_transition",
    ),
    path(
        "training/<uuid:plan_id>/modules/<uuid:progress_id>/checkpoint/",
        views.training_checkpoint,
        name="training_checkpoint",
    ),
    path(
        "training/<uuid:plan_id>/modules/<uuid:progress_id>/complete/",
        views.training_module_complete,
        name="training_module_complete",
    ),
    path(
        "training/<uuid:plan_id>/modules/<uuid:progress_id>/approve/",
        views.training_module_approve,
        name="training_module_approve",
    ),
    path(
        "training/<uuid:plan_id>/practice-again/",
        views.practice_retest_create,
        name="practice_retest_create",
    ),
    path("retests/<uuid:retest_id>/", views.retest_detail, name="retest_detail"),
    path(
        "retests/<uuid:retest_id>/compare/",
        views.comparison_create,
        name="comparison_create",
    ),
    path(
        "comparisons/<uuid:comparison_id>/",
        views.comparison_detail,
        name="comparison_detail",
    ),
    path("readiness/", views.readiness_list, name="readiness"),
    path("assignment-support/", views.assignment_list, name="assignments"),
    path(
        "assignment-support/new/",
        views.assignment_create,
        name="assignment_create",
    ),
    path(
        "assignment-support/<uuid:review_id>/",
        views.assignment_detail,
        name="assignment_detail",
    ),
    path(
        "assignment-support/<uuid:review_id>/decision/",
        views.assignment_decision,
        name="assignment_decision",
    ),
    path("outcomes/", views.outcome_list, name="outcomes"),
    path("outcomes/new/", views.outcome_create, name="outcome_create"),
    path("metrics/", views.metrics, name="metrics"),
    path("fairness/", views.fairness_registry, name="fairness"),
    path("fairness/import/", views.fairness_import, name="fairness_import"),
]
