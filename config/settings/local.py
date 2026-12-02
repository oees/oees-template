"""Local development in compose. Never used outside a developer machine."""

from config.settings.base import *

DEBUG = True
SECRET_KEY = env.str("DJANGO_SECRET_KEY")
ALLOWED_HOSTS = ["localhost", "127.0.0.1", "0.0.0.0"]  # noqa: S104 - local compose only.
