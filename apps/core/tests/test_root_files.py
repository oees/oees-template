"""WhiteNoise answers /robots.txt and the favicon before Django renders a 404."""

from typing import cast

import pytest
from django.http import StreamingHttpResponse
from django.test import Client

# Closing a response sends request_finished, which checks the database connection.
pytestmark = pytest.mark.django_db

FAVICON_LINK = '<link rel="icon" href="/favicon.svg" type="image/svg+xml">'


def _get(client: Client, path: str) -> tuple[int, str, str, bytes]:
    # WhiteNoise answers with a file stream; the stubs type every test response
    # as a plain one.
    response = cast(StreamingHttpResponse, client.get(path))
    body = response.getvalue()
    response.close()  # WhiteNoise streams the file; closing it releases the handle.
    return (
        response.status_code,
        response["Content-Type"],
        response["Cache-Control"],
        body,
    )


def test_robots_txt_allows_the_site_and_keeps_crawlers_out_of_the_admin(
    client: Client,
) -> None:
    status, content_type, cache_control, body = _get(client, "/robots.txt")

    assert status == 200
    assert content_type.startswith("text/plain")
    assert "no-store" not in cache_control
    lines = body.decode().splitlines()
    assert "Allow: /" in lines
    assert "Disallow: /admin/" in lines


def test_the_favicon_is_served_from_the_root(client: Client) -> None:
    status, content_type, _cache_control, body = _get(client, "/favicon.svg")

    assert status == 200
    assert content_type == "image/svg+xml"
    assert body.startswith(b"<svg")


@pytest.mark.parametrize("path", ["/", "/no-such-page/"])
def test_pages_link_the_favicon(client: Client, path: str) -> None:
    assert FAVICON_LINK in client.get(path).content.decode()
