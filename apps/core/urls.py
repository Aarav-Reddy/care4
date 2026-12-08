from django.urls import path

from . import private_voice, views

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("my-voice/", private_voice.page, name="private_voice"),
    path("my-voice/api/<str:action>/", private_voice.api, name="private_voice_api"),
    path("health/", views.health, name="health"),
    path("presenter/", views.presenter_hub, name="presenter_hub"),
    path("vision-versus-demo/", views.vision_vs_demo, name="vision_vs_demo"),
    path("safety-notice/", views.safety_notice, name="safety_notice"),
    path("capabilities/", views.capabilities, name="capabilities"),
    path("system-doctor/", views.system_doctor, name="system_doctor"),
    path("help/", views.help_and_limitations, name="help"),
    path("legal-and-privacy/", views.legal_notices, name="legal_notices"),
]
