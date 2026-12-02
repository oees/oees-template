"""Render log records as production renders them, to prove that a value never leaks.

The data protection rule asks for a test that sends a known value through the
real pipeline. These helpers use the formatters that `settings.LOGGING` names,
so a test checks the same redaction as the production log.
"""

import io
import logging
import logging.config
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import structlog
from django.conf import settings
from django.db import IntegrityError

PROBE_LOGGER = "tests.log_probe"


def settings_formatters() -> list[logging.Formatter]:
    """The formatter of each root handler in `settings.LOGGING`, built by dictConfig.

    A handler with no formatter prints the plain message, so it gets the default.
    """
    config: dict[str, Any] = settings.LOGGING
    configurator = logging.config.DictConfigurator(config)
    formatters: list[logging.Formatter] = []
    for handler_name in config["root"]["handlers"]:
        formatter_name = config["handlers"][handler_name].get("formatter")
        if formatter_name is None:
            formatters.append(logging.Formatter())
            continue
        # configure_formatter() takes the factory out of the dict: give it a copy.
        formatter_config = dict(config["formatters"][formatter_name])
        formatters.append(configurator.configure_formatter(formatter_config))
    return formatters


@contextmanager
def rendered_logs() -> Iterator[io.StringIO]:
    """Each record that reaches the root logger, rendered by `settings_formatters()`."""
    stream = io.StringIO()
    handlers: list[logging.Handler] = []
    for formatter in settings_formatters():
        handler = logging.StreamHandler(stream)
        handler.setFormatter(formatter)
        handlers.append(handler)
    root = logging.getLogger()
    level = root.level
    for each in handlers:
        root.addHandler(each)
    root.setLevel(logging.DEBUG)
    try:
        yield stream
    finally:
        for each in handlers:
            root.removeHandler(each)
        root.setLevel(level)


def log_in_every_way(value: str) -> None:
    """Log `value` in the ways that a site leaks a value by accident.

    The value goes in a field with a neutral name, in a stdlib message argument,
    and in an exception message, as a database error carries it.
    """
    structlog.get_logger(PROBE_LOGGER).info("probe_event", detail=value)
    logging.getLogger(PROBE_LOGGER).warning("Probe message for %s", value)
    try:
        raise IntegrityError(f"DETAIL:  Key (probe)=({value}) already exists.")
    except IntegrityError:
        structlog.get_logger(PROBE_LOGGER).exception("probe_failed")


def assert_never_logged(value: str) -> None:
    """Log `value` in every way, and assert that the rendered output never holds it."""
    with rendered_logs() as output:
        log_in_every_way(value)

    rendered = output.getvalue()
    assert "probe_failed" in rendered, "the probe logged nothing"
    assert value not in rendered
