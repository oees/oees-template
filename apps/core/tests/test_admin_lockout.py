"""django-axes locks the admin login after repeated wrong passwords."""

import io
import json
from datetime import timedelta
from typing import TYPE_CHECKING

import pytest
from axes.models import AccessAttempt
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import MD5PasswordHasher
from django.contrib.auth.models import AbstractBaseUser
from django.db.models import F
from django.test import Client

from apps.core.logging import build_logging_config

if TYPE_CHECKING:
    from django.test.client import _MonkeyPatchedWSGIResponse as TestResponse

LOGIN_URL = "/admin/login/"
# Synthetic values only: no real person has them.
USERNAME = "site.editor"
NETWORK = "203.0.113.7"
OTHER_NETWORK = "198.51.100.9"
NOT_AN_ADDRESS = "not-an-address"
WRONG_PASSWORD = "wrong-password"


@pytest.fixture
def staff(db: None, user_password: str) -> AbstractBaseUser:
    return get_user_model().objects.create_user(
        username=USERNAME, password=user_password, is_staff=True
    )


def _sign_in(
    client: Client, password: str, network: str = NETWORK, username: str = USERNAME
) -> "TestResponse":
    return client.post(
        LOGIN_URL,
        {"username": username, "password": password, "next": "/admin/"},
        HTTP_DO_CONNECTING_IP=network,
    )


def _fail(client: Client, times: int, network: str = NETWORK) -> None:
    for _ in range(times):
        _sign_in(client, WRONG_PASSWORD, network)


def _signed_in(client: Client) -> bool:
    return "_auth_user_id" in client.session


def _count_hashes(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record each call to the hasher of the test settings.

    Patch the hasher class: AbstractBaseUser imported check_password and
    make_password at load time, so a patch of the hashers module never runs.
    """
    hashes: list[str] = []
    real_verify = MD5PasswordHasher.verify
    real_encode = MD5PasswordHasher.encode

    def counting_verify(self: MD5PasswordHasher, password: str, encoded: str) -> bool:
        hashes.append("verify")
        return real_verify(self, password, encoded)

    def counting_encode(self: MD5PasswordHasher, password: str, salt: str) -> str:
        hashes.append("encode")
        return real_encode(self, password, salt)

    monkeypatch.setattr(MD5PasswordHasher, "verify", counting_verify)
    monkeypatch.setattr(MD5PasswordHasher, "encode", counting_encode)
    return hashes


def test_the_sixth_wrong_password_answers_429(
    staff: AbstractBaseUser, client: Client
) -> None:
    _fail(client, 5)

    response = _sign_in(client, WRONG_PASSWORD)

    assert response.status_code == 429
    assert "Cuenta bloqueada" in response.content.decode()


def test_five_wrong_passwords_lock_out_the_right_password(
    staff: AbstractBaseUser, user_password: str, client: Client
) -> None:
    _fail(client, 5)

    response = _sign_in(client, user_password)

    assert response.status_code == 429
    assert not _signed_in(client)


def test_four_wrong_passwords_do_not_lock_the_account(
    staff: AbstractBaseUser, user_password: str, client: Client
) -> None:
    _fail(client, 4)

    response = _sign_in(client, user_password)

    assert response.status_code == 302
    assert _signed_in(client)


def test_the_lockout_is_for_one_network_only(
    staff: AbstractBaseUser, user_password: str, client: Client
) -> None:
    _fail(client, 5)

    response = _sign_in(Client(), user_password, network=OTHER_NETWORK)

    # Both requests share REMOTE_ADDR, so this also proves axes reads DO-Connecting-IP.
    assert response.status_code == 302


def test_a_successful_sign_in_resets_the_failures(
    staff: AbstractBaseUser, user_password: str, client: Client
) -> None:
    _fail(client, 4)
    _sign_in(Client(), user_password)
    _fail(client, 4)

    response = _sign_in(client, user_password)

    assert response.status_code == 302


def test_wrong_passwords_for_many_usernames_lock_the_network(
    staff: AbstractBaseUser, user_password: str, client: Client
) -> None:
    """A spray of usernames from one network must stop after 5 tries."""
    for number in range(5):
        _sign_in(client, WRONG_PASSWORD, username=f"guess-{number}")

    response = _sign_in(client, user_password)

    assert response.status_code == 429


def test_wrong_passwords_from_many_addresses_of_one_ipv6_network_lock_it(
    staff: AbstractBaseUser, user_password: str, client: Client
) -> None:
    """A carrier gives each customer a /64: a new address for each try counts once."""
    for host in range(1, 6):
        _sign_in(client, WRONG_PASSWORD, network=f"2001:db8:1:2::{host}")

    response = _sign_in(client, user_password, network="2001:db8:1:2::99")

    assert response.status_code == 429


def test_tries_during_a_lockout_do_not_restart_the_hour(
    staff: AbstractBaseUser, user_password: str, client: Client
) -> None:
    """The lock lasts 1 hour from the 5th failure, as the message says."""
    _fail(client, 5)
    _sign_in(client, WRONG_PASSWORD)
    AccessAttempt.objects.update(attempt_time=F("attempt_time") - timedelta(minutes=50))
    _sign_in(client, WRONG_PASSWORD)
    AccessAttempt.objects.update(attempt_time=F("attempt_time") - timedelta(minutes=50))

    response = _sign_in(client, user_password)

    assert response.status_code == 302


def test_a_locked_network_costs_no_password_hash(
    staff: AbstractBaseUser, client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each hash costs about 0.2 s of CPU: a locked network must not spend any."""
    hashes = _count_hashes(monkeypatch)
    _fail(client, 1)
    # Control: the counter sees the hash of a wrong try before the lock.
    assert hashes
    _fail(client, 4)
    hashes.clear()

    _sign_in(client, WRONG_PASSWORD)

    assert hashes == []


def test_a_platform_header_that_is_not_an_address_does_not_break_the_login(
    staff: AbstractBaseUser, client: Client
) -> None:
    response = _sign_in(client, WRONG_PASSWORD, network=NOT_AN_ADDRESS)

    assert response.status_code == 200


def test_the_lockout_logs_the_user_id_only(
    staff: AbstractBaseUser, user_password: str, json_log: io.StringIO, client: Client
) -> None:
    _fail(client, 5)
    _sign_in(client, user_password)

    output = json_log.getvalue()
    events = [json.loads(line) for line in output.splitlines()]
    locked = [event for event in events if event["event"] == "admin_login_locked"]
    assert locked
    assert {event["level"] for event in locked} == {"warning"}
    assert {event["user_id"] for event in locked} == {staff.pk}
    assert USERNAME not in output
    assert NETWORK not in output


def test_a_lockout_for_an_unknown_username_logs_no_user_id(
    db: None, json_log: io.StringIO, client: Client
) -> None:
    _fail(client, 5)

    events = [json.loads(line) for line in json_log.getvalue().splitlines()]
    locked = [event for event in events if event["event"] == "admin_login_locked"]
    assert locked
    assert {event["user_id"] for event in locked} == {None}


def test_the_axes_logger_writes_errors_only() -> None:
    """django-axes puts the username and the address in its own messages."""
    assert build_logging_config("DEBUG")["loggers"]["axes"] == {"level": "ERROR"}


def test_axes_runs_first_among_the_backends_and_last_among_the_middleware() -> None:
    assert "axes" in settings.INSTALLED_APPS
    assert settings.AUTHENTICATION_BACKENDS[0] == (
        "axes.backends.AxesStandaloneBackend"
    )
    assert settings.MIDDLEWARE[-1] == "axes.middleware.AxesMiddleware"


def test_axes_keeps_no_access_log_and_writes_no_personal_data() -> None:
    assert settings.AXES_DISABLE_ACCESS_LOG is True
    assert settings.AXES_ENABLE_ACCESS_FAILURE_LOG is False
    assert settings.AXES_VERBOSE is False
    assert settings.AXES_SENSITIVE_PARAMETERS == ["username", "ip_address"]
    assert settings.AXES_CLIENT_IP_CALLABLE == "apps.core.client_ip.client_ip"
