import importlib
import sys
from types import ModuleType

import pytest

from config import gunicorn

GUNICORN = "config.gunicorn"


def _load_gunicorn(monkeypatch: pytest.MonkeyPatch, **env: str | None) -> ModuleType:
    for key, value in env.items():
        if value is None:
            monkeypatch.delenv(key, raising=False)
        else:
            monkeypatch.setenv(key, value)
    monkeypatch.delitem(sys.modules, GUNICORN, raising=False)
    return importlib.import_module(GUNICORN)


def test_gunicorn_logs_json_through_the_app_logging_config() -> None:
    config = gunicorn.logconfig_dict

    assert config["formatters"]["json"] == {"()": "apps.core.logging.json_formatter"}
    assert config["root"]["handlers"] == ["stdout"]


def test_gunicorn_own_lines_use_the_json_handler() -> None:
    error = gunicorn.logconfig_dict["loggers"]["gunicorn.error"]

    assert error["handlers"] == ["stdout"]
    assert error["propagate"] is False


def test_gunicorn_leaves_request_logging_to_the_middleware() -> None:
    access = gunicorn.logconfig_dict["loggers"]["gunicorn.access"]

    assert access["handlers"] == []
    assert access["level"] == "WARNING"


def test_gunicorn_serves_the_container_port_behind_the_platform_proxy() -> None:
    assert gunicorn.bind == "0.0.0.0:8000"
    assert gunicorn.forwarded_allow_ips == "*"


def test_gunicorn_runs_sync_workers() -> None:
    """One request at a time in each worker: one database connection for each worker."""
    assert gunicorn.worker_class == "sync"


def test_gunicorn_defaults_to_three_workers(monkeypatch: pytest.MonkeyPatch) -> None:
    config = _load_gunicorn(monkeypatch, WEB_CONCURRENCY=None)

    assert config.workers == 3


def test_gunicorn_reads_the_workers_from_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = _load_gunicorn(monkeypatch, WEB_CONCURRENCY="2")

    assert config.workers == 2


def test_gunicorn_logging_never_ships_to_axiom(monkeypatch: pytest.MonkeyPatch) -> None:
    """The workers ship through the Django settings; the master must start no thread."""
    loaded = _load_gunicorn(
        monkeypatch,
        AXIOM_TOKEN="placeholder-token",
        AXIOM_URL="https://eu-central-1.aws.edge.axiom.co/v1/ingest/SiteProd",
    )

    assert "axiom" not in loaded.logconfig_dict["handlers"]
