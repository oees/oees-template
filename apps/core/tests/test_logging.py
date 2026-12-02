import io
import json
import logging
from collections.abc import Iterator

import pytest
import structlog
from django.conf import settings
from pytest_django import Settings
from structlog.contextvars import bind_contextvars

from apps.core.logging import (
    REDACTED,
    SENSITIVE_KEYS,
    build_logging_config,
    json_formatter,
    mask_personal_text,
    redact_sensitive,
)
from apps.core.tests.log_helpers import assert_never_logged, rendered_logs


@pytest.fixture
def output() -> Iterator[io.StringIO]:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(json_formatter())
    logger = logging.getLogger("tests.json")
    logger.addHandler(handler)
    logger.propagate = False
    logger.setLevel(logging.DEBUG)
    yield stream
    logger.removeHandler(handler)


def _lines(stream: io.StringIO) -> list[dict[str, object]]:
    return [json.loads(line) for line in stream.getvalue().splitlines()]


def test_structlog_events_render_as_json_with_the_bound_context(
    output: io.StringIO,
) -> None:
    bind_contextvars(request_id="req-9")

    structlog.get_logger("tests.json").info("invoice_sent", invoice_id=7)

    [line] = _lines(output)
    assert line["event"] == "invoice_sent"
    assert line["invoice_id"] == 7
    assert line["request_id"] == "req-9"
    assert line["level"] == "info"
    assert line["logger"] == "tests.json"
    assert "timestamp" in line


def test_stdlib_records_render_as_json_with_a_structured_traceback(
    output: io.StringIO,
) -> None:
    bind_contextvars(request_id="req-10")

    try:
        raise ValueError("bad input")
    except ValueError:
        logging.getLogger("tests.json").exception("import_failed")

    [line] = _lines(output)
    assert line["event"] == "import_failed"
    assert line["request_id"] == "req-10"
    assert line["level"] == "error"
    assert isinstance(line["exception"], list)


def test_tracebacks_leave_out_frame_locals(output: io.StringIO) -> None:
    def connect(password: str) -> None:
        raise ConnectionError("refused")

    try:
        connect(password="hunter2")
    except ConnectionError:
        structlog.get_logger("tests.json").exception("connect_failed")

    assert "refused" in output.getvalue()
    assert "hunter2" not in output.getvalue()


def test_sensitive_values_never_reach_the_output(output: io.StringIO) -> None:
    structlog.get_logger("tests.json").info(
        "login",
        password="hunter2",
        Authorization="Bearer abc",
        payload={"refresh_token": "xyz"},
    )

    rendered = output.getvalue()
    assert "hunter2" not in rendered
    assert "Bearer abc" not in rendered
    assert "xyz" not in rendered


def test_redaction_covers_nested_keys_and_personal_data() -> None:
    event = redact_sensitive(
        None,
        "info",
        {
            "event": "customer_updated",
            "customer": {
                "id": 3,
                "Email": "ana@example.com",
                "contacts": [{"phone": "600"}],
            },
            "db_password": "x",
        },
    )

    assert event == {
        "event": "customer_updated",
        "customer": {"id": 3, "Email": REDACTED, "contacts": [{"phone": REDACTED}]},
        "db_password": REDACTED,
    }


def test_logging_config_writes_json_to_stdout_only() -> None:
    config = build_logging_config("WARNING")

    assert config["root"] == {"handlers": ["stdout"], "level": "WARNING"}
    assert config["handlers"]["stdout"]["stream"] == "ext://sys.stdout"
    assert config["handlers"]["stdout"]["formatter"] == "json"


def test_the_shared_builder_never_ships_to_axiom(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only production adds Axiom: a new settings module or script stays on stdout."""
    monkeypatch.setenv("AXIOM_TOKEN", "placeholder-token")
    monkeypatch.setenv(
        "AXIOM_URL", "https://eu-central-1.aws.edge.axiom.co/v1/ingest/SiteProd"
    )

    config = build_logging_config("INFO", sensitive_keys=["cups"])

    assert config["root"]["handlers"] == ["stdout"]
    assert "axiom" not in config["handlers"]


# Synthetic values only: no real person has them.
PERSONAL_FIELDS = {
    "name": "Ana Ejemplo",
    "first_name": "Ana",
    "last_name": "Ejemplo",
    "full_name": "Ana Ejemplo Prueba",
    "phone_number": "+34 600 000 001",
    "username": "ana.ejemplo",
    "ip": "203.0.113.7",
    "ip_address": "2001:db8::7",
    "remote_addr": "198.51.100.9",
    "user_agent": "Mozilla/5.0 (probe browser)",
    "account_number": "A-0B1C2D3E",
}


def test_the_defaults_hold_every_key_that_names_a_person() -> None:
    assert set(PERSONAL_FIELDS) <= SENSITIVE_KEYS
    assert {"address", "dni", "email", "iban", "nie", "nif", "phone"} <= SENSITIVE_KEYS


def test_personal_keys_never_reach_the_production_output() -> None:
    with rendered_logs() as output:
        structlog.get_logger("tests.keys").warning("probe_keys", **PERSONAL_FIELDS)

    rendered = output.getvalue()
    for value in PERSONAL_FIELDS.values():
        assert value not in rendered
    [line] = _lines(output)
    assert {line[key] for key in PERSONAL_FIELDS} == {REDACTED}


def test_the_settings_build_the_formatter_with_the_extra_keys_of_the_site() -> None:
    formatter = settings.LOGGING["formatters"]["json"]

    assert formatter.get("sensitive_keys", []) == settings.LOG_SENSITIVE_KEYS


def test_the_extra_keys_reach_the_formatter_config() -> None:
    config = build_logging_config("INFO", sensitive_keys=("cups", "meter_serial"))

    assert config["formatters"]["json"] == {
        "()": "apps.core.logging.json_formatter",
        "sensitive_keys": ["cups", "meter_serial"],
    }


def test_a_site_adds_its_own_keys_in_one_setting(settings: Settings) -> None:
    settings.LOGGING = build_logging_config("INFO", sensitive_keys=["cups"])

    with rendered_logs() as output:
        structlog.get_logger("tests.keys").info(
            "supply_updated", supply_id=4, CUPS="ES0000000000000000AB", meta={"cups": 1}
        )

    [line] = _lines(output)
    assert line["supply_id"] == 4
    assert line["CUPS"] == REDACTED
    assert line["meta"] == {"cups": REDACTED}


@pytest.mark.parametrize(
    "value",
    [
        "600000001",
        "+34 600 000 001",
        "0034 711-00-00-01",
        "+351910000001",
        "+44 7900 000001",
        "A-0B1C2D3E",
    ],
)
def test_personal_values_never_reach_the_production_output(value: str) -> None:
    """A database error carries the value in its message, under no key."""
    assert_never_logged(value)


def test_the_probe_finds_a_value_that_no_mask_covers() -> None:
    """The helper is not empty: an unmasked value fails it."""
    with pytest.raises(AssertionError):
        assert_never_logged("probe-value-with-no-mask")


@pytest.mark.parametrize(
    "text",
    [
        "Key (phone)=(600000001) already exists.",
        "call 711000001 now",
        "+34600000001",
        "0034 600 00 00 01",
        "34 911-00-00-01",
        "Key (phone)=(+351910000001) already exists.",
        "+44 7900 000001",
        "0049 170 0000001",
        "call +1 202-555-0100",
        "+49300000000000001",
        "the account A-0B1C2D3E",
        "a-12345678",
        "A-ABC123",
    ],
)
def test_phone_and_account_numbers_are_masked_in_text(text: str) -> None:
    masked = mask_personal_text(text)

    assert REDACTED in masked
    assert not any(character.isdigit() for character in masked.split(REDACTED)[1][:1])


@pytest.mark.parametrize(
    "text",
    [
        "2026-11-30T12:43:14.218880Z",
        "2026-12-02T10:00:00+00:00",
        "page 24, object_id 512345678901",
        "5001122334 is not a Spanish phone",
        "request 6a00112233b",
        "A-12345 is too short",
        "took 0.0012345 s",
        "+15 points",
    ],
)
def test_other_numbers_and_codes_stay_readable(text: str) -> None:
    assert mask_personal_text(text) == text


def test_masking_keeps_the_rest_of_the_line(json_log: io.StringIO) -> None:
    bind_contextvars(request_id="req-mask")

    structlog.get_logger("tests.mask").info(
        "import_failed", row_id=12, reason="Key (phone)=(600000001) already exists."
    )

    [line] = _lines(json_log)
    assert line["row_id"] == 12
    assert line["request_id"] == "req-mask"
    assert line["reason"] == f"Key (phone)=({REDACTED}) already exists."
