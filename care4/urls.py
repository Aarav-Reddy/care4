"""Top-level route configuration."""

from django.contrib.auth import views as auth_views
from django.urls import include, path

from apps.core.interview_login import LocalLoginView, staff_walkthrough
from apps.simulations.local_voice import local_asr_asset, local_voice_asset

urlpatterns = [
    path("local-asr/<str:name>", local_asr_asset, name="local_asr_asset"),
    path("local-voice/<str:name>", local_voice_asset, name="local_voice_asset"),
    path(
        "sign-in/",
        LocalLoginView.as_view(template_name="registration/login.html"),
        name="login",
    ),
    path("sign-out/", auth_views.LogoutView.as_view(), name="logout"),
    path("interview/staff/", staff_walkthrough, name="interview_staff_walkthrough"),
    path("", include("apps.core.urls")),
    path("organizations/", include("apps.organizations.urls")),
    path("governance/", include("apps.governance.urls")),
    path("care-profiles/", include("apps.care_profiles.urls")),
    path("simulations/", include("apps.simulations.urls")),
    path("workforce/", include("apps.workforce.urls")),
]

handler400 = "apps.core.errors.bad_request"
handler403 = "apps.core.errors.permission_denied"
handler404 = "apps.core.errors.page_not_found"
handler500 = "apps.core.errors.server_error"
