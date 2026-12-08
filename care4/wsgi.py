"""WSGI entry point."""

import os

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "care4.settings.production")

from django.core.wsgi import get_wsgi_application

application = get_wsgi_application()
