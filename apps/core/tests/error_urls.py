"""Test-only URLconf: the site's routes plus one view that always fails."""

from django.http import HttpRequest, HttpResponse
from django.urls import path

from config import urls


def broken(_request: HttpRequest) -> HttpResponse:
    raise RuntimeError("a bug in a view")


urlpatterns = [path("broken/", broken), *urls.urlpatterns]

handler404 = urls.handler404
handler500 = urls.handler500
