"""A page can show personal data: no shared cache may keep it."""

from typing import cast

import pytest
from django.http import HttpRequest, HttpResponse, StreamingHttpResponse
from django.test import Client, RequestFactory

from apps.core.middleware import PrivateNoStoreMiddleware

NO_STORE = "private, no-store"

# Closing a response sends request_finished, which checks the database connection.
pytestmark = pytest.mark.django_db


@pytest.mark.parametrize("path", ["/", "/no-such-page/", "/api/v1/no-such-thing/"])
def test_pages_are_private_and_never_stored(client: Client, path: str) -> None:
    response = client.get(path)

    assert response["Cache-Control"] == NO_STORE


def test_a_view_that_sets_its_own_cache_control_keeps_it(rf: RequestFactory) -> None:
    def cached_view(_request: HttpRequest) -> HttpResponse:
        response = HttpResponse("public text")
        response["Cache-Control"] = "public, max-age=300"
        return response

    response = PrivateNoStoreMiddleware(cached_view)(rf.get("/"))

    assert response["Cache-Control"] == "public, max-age=300"


def test_the_admin_login_keeps_its_never_cache_headers(client: Client) -> None:
    response = client.get("/admin/login/")

    assert response["Cache-Control"] != NO_STORE
    assert "no-store" in response["Cache-Control"]


def test_static_files_keep_their_own_caching(client: Client) -> None:
    # WhiteNoise answers with a file stream; the stubs type every test response
    # as a plain one.
    response = cast(StreamingHttpResponse, client.get("/static/css/app.css"))
    response.close()  # WhiteNoise streams the file; closing it releases the handle.

    assert response.status_code == 200
    assert "no-store" not in response["Cache-Control"]
    assert "max-age" in response["Cache-Control"]
