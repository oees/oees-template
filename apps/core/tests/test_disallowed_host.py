"""Scanners send unknown Host headers all day: one warning line each, no stack trace."""

import io
import json
import logging

import pytest
from django.test import Client

SECURITY_LOGGER = "django.security.DisallowedHost"


def test_a_bad_host_logs_a_warning_without_a_stack_trace(
    client: Client, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)

    response = client.get("/", HTTP_HOST="scanner.example")

    assert response.status_code == 400
    [record] = [r for r in caplog.records if r.name == SECURITY_LOGGER]
    assert record.levelno == logging.WARNING
    assert record.exc_info is None
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


def test_a_bad_host_is_one_json_line_in_production(
    client: Client, json_log: io.StringIO
) -> None:
    client.get("/", HTTP_HOST="scanner.example")

    lines = [json.loads(line) for line in json_log.getvalue().splitlines()]
    [line] = [line for line in lines if line["logger"] == SECURITY_LOGGER]
    assert line["level"] == "warning"
    assert "exception" not in line


def test_other_security_errors_keep_their_level(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)

    logging.getLogger("django.security.SuspiciousSession").error("probe")

    [record] = [r for r in caplog.records if r.getMessage() == "probe"]
    assert record.levelno == logging.ERROR
