import importlib
import os
import secrets
import subprocess
import sys
from types import ModuleType

import pytest
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

PRODUCTION = "config.settings.production"
ONE_YEAR = 31_536_000
PRODUCTION_ENV = {
    "DJANGO_SECRET_KEY": "placeholder-for-tests",
    "DJANGO_ALLOWED_HOSTS": "api.example.com,app.example.com",
    "DJANGO_CSRF_TRUSTED_ORIGINS": "https://app.example.com",
}


def _load_production(
    monkeypatch: pytest.MonkeyPatch, **overrides: str | None
) -> ModuleType:
    for key, value in {**PRODUCTION_ENV, **overrides}.items():
        if value is None:
            monkeypatch.delenv(key, raising=False)
        else:
            monkeypatch.setenv(key, value)
    monkeypatch.delitem(sys.modules, PRODUCTION, raising=False)
    return importlib.import_module(PRODUCTION)


def test_production_is_never_in_debug(monkeypatch: pytest.MonkeyPatch) -> None:
    production = _load_production(monkeypatch, DJANGO_DEBUG="True")

    assert production.DEBUG is False


def test_production_trusts_the_platform_proxy_and_forces_https(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    production = _load_production(monkeypatch)

    assert production.SECURE_PROXY_SSL_HEADER == ("HTTP_X_FORWARDED_PROTO", "https")
    assert production.SECURE_SSL_REDIRECT is True
    assert production.SECURE_HSTS_SECONDS >= 31_536_000
    assert production.SESSION_COOKIE_SECURE is True
    assert production.CSRF_COOKIE_SECURE is True


def test_production_reads_hosts_and_origins_from_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    production = _load_production(monkeypatch)

    assert production.ALLOWED_HOSTS == ["api.example.com", "app.example.com"]
    assert production.CSRF_TRUSTED_ORIGINS == ["https://app.example.com"]


@pytest.mark.parametrize("missing", sorted(PRODUCTION_ENV))
def test_production_refuses_to_start_without_required_settings(
    monkeypatch: pytest.MonkeyPatch, missing: str
) -> None:
    with pytest.raises(ImproperlyConfigured):
        _load_production(monkeypatch, **{missing: None})


def test_production_sends_hsts_for_one_year_by_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    production = _load_production(monkeypatch, DJANGO_SECURE_HSTS_SECONDS=None)

    assert production.SECURE_HSTS_SECONDS == ONE_YEAR


def test_production_reads_the_hsts_duration_from_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    production = _load_production(monkeypatch, DJANGO_SECURE_HSTS_SECONDS="86400")

    assert production.SECURE_HSTS_SECONDS == 86_400


def test_production_silences_only_the_hsts_preload_check(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    production = _load_production(monkeypatch)

    assert production.SILENCED_SYSTEM_CHECKS == ["security.W021"]


def test_production_passes_the_deploy_checks() -> None:
    # A new process: the deploy checks must read the real production module, not the
    # test settings that this process already loaded.
    env = {
        **os.environ,
        "DJANGO_SETTINGS_MODULE": PRODUCTION,
        # token_urlsafe: a key from get_random_secret_key() can start with "$",
        # which django-environ reads as a reference to another variable.
        "DJANGO_SECRET_KEY": secrets.token_urlsafe(50),
        "DJANGO_ALLOWED_HOSTS": "localhost",
        "DJANGO_CSRF_TRUSTED_ORIGINS": "https://localhost",
    }
    env.pop("DJANGO_SECURE_HSTS_SECONDS", None)
    # A test run never ships: a developer's exported Axiom settings stay out.
    env.pop("AXIOM_TOKEN", None)
    env.pop("AXIOM_URL", None)
    command = [sys.executable, "manage.py", "check", "--deploy"]
    command += ["--fail-level", "WARNING"]

    # The command is a fixed list with no shell and no outside input.
    result = subprocess.run(  # noqa: S603
        command,
        cwd=settings.BASE_DIR,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )

    assert result.returncode == 0, result.stdout + result.stderr


AXIOM_EU_URL = "https://eu-central-1.aws.edge.axiom.co/v1/ingest/SiteProd"


def test_production_ships_to_axiom_when_both_settings_are_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    production = _load_production(
        monkeypatch, AXIOM_TOKEN="placeholder-token", AXIOM_URL=AXIOM_EU_URL
    )

    assert production.LOGGING["root"]["handlers"] == ["stdout", "axiom"]
    axiom = production.LOGGING["handlers"]["axiom"]
    assert axiom["url"] == AXIOM_EU_URL
    # Axiom gets the same extra keys as stdout.
    formatter = production.LOGGING["formatters"]["json"]
    assert axiom.get("sensitive_keys", []) == formatter.get("sensitive_keys", [])
    # The handler reads the token itself: settings dumps never show it.
    assert "placeholder-token" not in repr(production.LOGGING)


@pytest.mark.parametrize(
    ("token", "url"),
    [(None, AXIOM_EU_URL), ("placeholder-token", None), ("", ""), (None, None)],
)
def test_production_stays_on_stdout_without_both_axiom_settings(
    monkeypatch: pytest.MonkeyPatch, token: str | None, url: str | None
) -> None:
    production = _load_production(monkeypatch, AXIOM_TOKEN=token, AXIOM_URL=url)

    assert production.LOGGING["root"]["handlers"] == ["stdout"]


def test_production_refuses_to_start_with_an_axiom_url_outside_the_eu_edge(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A wrong host would get the token; another region holds OEES data unapproved."""
    with pytest.raises(ValueError, match="eu-central-1"):
        _load_production(
            monkeypatch,
            AXIOM_TOKEN="placeholder-token",
            AXIOM_URL="https://us-east-1.aws.edge.axiom.co/v1/ingest/SiteProd",
        )
