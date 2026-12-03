"""App Platform. Values without a default must be set or the process will not start."""

from apps.core.log_shipping import with_axiom_handler
from config.settings.base import *

DEBUG = False
SECRET_KEY = env.str("DJANGO_SECRET_KEY")
ALLOWED_HOSTS = env.list("DJANGO_ALLOWED_HOSTS")
CSRF_TRUSTED_ORIGINS = env.list("DJANGO_CSRF_TRUSTED_ORIGINS")

# App Platform terminates TLS and forwards the original scheme in X-Forwarded-Proto.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = True
# One year by default. A browser keeps the value for that long, so a lower value from
# the environment is the only way to shorten it before the first response.
SECURE_HSTS_SECONDS = env.int("DJANGO_SECURE_HSTS_SECONDS", default=60 * 60 * 24 * 365)
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
# W021 asks for HSTS preload. Preload puts the domain in a list that ships inside the
# browsers, and a removal from that list takes months. Only tech can decide on it for a
# domain, so the template does not set SECURE_HSTS_PRELOAD.
SILENCED_SYSTEM_CHECKS = ["security.W021"]
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True

STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"
    },
}

# Log shipping to Axiom, in production only. AXIOM_URL must be the EU ingest URL of
# the site's dataset; any other value stops the start. The handler reads AXIOM_TOKEN
# itself, so the token never sits in the settings. Without both, logs stay on stdout.
LOGGING = with_axiom_handler(
    LOGGING,
    url=env.str("AXIOM_URL", default=""),
    token=env.str("AXIOM_TOKEN", default=""),
)
