"""ASGI entry point."""

import os

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "care4.settings.production")

from django.core.asgi import get_asgi_application

application = get_asgi_application()
