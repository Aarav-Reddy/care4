"""URL configuration for the isolated synthetic customer demo."""

from django.urls import path

from apps.core import customer_demo_views
from care4.urls import urlpatterns as standard_urlpatterns

urlpatterns = [
    path("customer-demo/", customer_demo_views.hub, name="customer_demo_hub"),
    path("customer-demo/intake/", customer_demo_views.intake, name="customer_demo_intake"),
    path("customer-demo/audio/", customer_demo_views.audio, name="customer_demo_audio"),
    path(
        "customer-demo/audio/delete/",
        customer_demo_views.audio_delete,
        name="customer_demo_audio_delete",
    ),
    path("customer-demo/payment/", customer_demo_views.payment, name="customer_demo_payment"),
    *standard_urlpatterns,
]
