"""URL root. `HealthCheckMiddleware` answers `/healthz` and `/readyz` before routing.

The site serves no public API. A site with a real API client asks tech first.
"""

from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", include("apps.pages.urls")),
]

handler404 = "apps.core.views.not_found"
handler500 = "apps.core.views.server_error"
