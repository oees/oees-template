"""The site serves no public API: the token, schema and docs routes do not exist.

A marketing site has no API client. A token route would be a second login to the
staff accounts, with no lockout. DRF stays for the error envelope and pagination.
"""

import pytest
from django.conf import settings
from django.test import Client


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", "/api/v1/"),
        ("post", "/api/v1/auth/token/"),
        ("post", "/api/v1/auth/token/refresh/"),
        ("post", "/api/v1/auth/token/blacklist/"),
        ("get", "/api/v1/schema/"),
        ("get", "/api/v1/docs/"),
    ],
)
def test_the_removed_api_routes_are_not_found(
    client: Client, admin_client: Client, method: str, path: str
) -> None:
    assert getattr(client, method)(path).status_code == 404
    assert getattr(admin_client, method)(path).status_code == 404


def test_drf_authenticates_with_the_session_only() -> None:
    assert settings.REST_FRAMEWORK["DEFAULT_AUTHENTICATION_CLASSES"] == [
        "rest_framework.authentication.SessionAuthentication"
    ]
