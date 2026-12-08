from django.urls import path

from . import views

app_name = "care_profiles"
urlpatterns = [
    path(
        "communication-styles/<uuid:style_version_id>/sample-permission/listen/",
        views.sample_voice_audio,
        name="sample_voice_audio",
    ),
    path(
        "communication-styles/<uuid:style_version_id>/sample-permission/",
        views.sample_voice_review,
        name="sample_voice_review",
    ),
    path("", views.recipient_list, name="recipients"),
    path("new/", views.recipient_create, name="recipient_create"),
    path("<uuid:recipient_id>/", views.recipient_detail, name="recipient_detail"),
    path("profiles/<uuid:profile_id>/intake/", views.profile_intake, name="profile_intake"),
    path("profiles/<uuid:profile_id>/review/", views.profile_review, name="profile_review"),
    path(
        "profiles/<uuid:profile_id>/items/<uuid:item_id>/review/",
        views.profile_item_review,
        name="profile_item_review",
    ),
    path(
        "profiles/<uuid:profile_id>/communication-style/",
        views.communication_style_intake,
        name="communication_style_intake",
    ),
    path(
        "communication-styles/<uuid:style_version_id>/review/",
        views.communication_style_review,
        name="communication_style_review",
    ),
    path(
        "communication-styles/<uuid:style_version_id>/edit/",
        views.communication_style_edit,
        name="communication_style_edit",
    ),
    path("routine-interactions/", views.routine_library, name="routine_library"),
    path(
        "routine-interactions/<uuid:interaction_id>/annotate/",
        views.annotate,
        name="annotate",
    ),
    path(
        "routine-interactions/capture/<uuid:interaction_id>/",
        views.capture,
        name="capture",
    ),
    path(
        "routine-interactions/<uuid:interaction_id>/media/",
        views.media_download,
        name="media_download",
    ),
]
