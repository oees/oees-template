"""Visitors see a Spanish error page, even when the database is down."""

import pytest
from django.template import loader
from django.test import Client

SPANISH_HEADING = "Algo ha fallado por nuestra parte"


@pytest.mark.django_db
@pytest.mark.urls("apps.core.tests.error_urls")
def test_an_unhandled_error_shows_the_spanish_page() -> None:
    client = Client(raise_request_exception=False)

    response = client.get("/broken/")

    assert response.status_code == 500
    body = response.content.decode()
    assert SPANISH_HEADING in body
    assert "a bug in a view" not in body


def test_the_page_renders_without_a_request_or_the_database() -> None:
    # Django renders 500.html with an empty Context: no request, no context
    # processors. With no db mark, any query fails this test.
    html = loader.get_template("500.html").render()

    assert SPANISH_HEADING in html
    assert 'lang="es"' in html
    assert 'href="/"' in html
