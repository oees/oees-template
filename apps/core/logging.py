"""Structured JSON logging to stdout, shared by every process of the service.

structlog loggers and stdlib loggers (Django, gunicorn) go through the same
processor chain, so every line is one JSON object carrying the bound context
(`request_id`, `task_id`, `task_name`) with secrets and personal data redacted.

The JSON formatter is the one redaction boundary. It replaces the value of each
sensitive key, and it masks personal values, such as phone numbers, in every
string of the event. Each handler that uses the formatter gets both.
"""

import logging
import re
from collections.abc import Iterable, Mapping
from typing import Any

import structlog
import structlog.tracebacks
from structlog.typing import EventDict, Processor, WrappedLogger

REDACTED = "[REDACTED]"

# Keys whose values never reach the logs, matched case-insensitively. A site adds
# its own keys in the LOG_SENSITIVE_KEYS setting, not here.
SENSITIVE_KEYS = frozenset(
    {
        "account_number",
        "address",
        "dni",
        "email",
        "first_name",
        "full_name",
        "iban",
        "ip",
        "ip_address",
        "last_name",
        "name",
        "nie",
        "nif",
        "phone",
        "phone_number",
        "remote_addr",
        "user_agent",
        "username",
    }
)

# Any key containing one of these fragments is redacted too (`refresh_token`,
# `db_password`, ...).
SENSITIVE_FRAGMENTS = (
    "api_key",
    "apikey",
    "authorization",
    "cookie",
    "password",
    "secret",
    "session",
    "token",
)


class RedactSensitiveKeys:
    """Replace the value of every sensitive key, at any nesting depth, with a marker.

    A key is sensitive when it is in SENSITIVE_KEYS or in `extra_keys`, or when it
    holds one of SENSITIVE_FRAGMENTS.
    """

    def __init__(self, extra_keys: Iterable[str] = ()) -> None:
        self.keys = SENSITIVE_KEYS | {key.lower() for key in extra_keys}

    def __call__(
        self, _logger: WrappedLogger, _method_name: str, event_dict: EventDict
    ) -> EventDict:
        return {
            key: REDACTED if self._is_sensitive(key) else self._redact(value)
            for key, value in event_dict.items()
        }

    def _is_sensitive(self, key: str) -> bool:
        lowered = key.lower()
        return lowered in self.keys or any(
            fragment in lowered for fragment in SENSITIVE_FRAGMENTS
        )

    def _redact(self, value: Any) -> Any:
        if isinstance(value, Mapping):
            return {
                key: REDACTED if self._is_sensitive(str(key)) else self._redact(item)
                for key, item in value.items()
            }
        if isinstance(value, list):
            return [self._redact(item) for item in value]
        # A tuple stays a tuple: the exception renderer reads exc_info as one.
        if isinstance(value, tuple):
            return tuple(self._redact(item) for item in value)
        return value


redact_sensitive = RedactSensitiveKeys()


# Values that identify a person under any key, for example inside a database
# error. Add a pattern, with a test, for each other kind of value that the site
# stores: an email, an IBAN, a DNI or NIE, a CUPS.
PERSONAL_PATTERNS = (
    # A Spanish phone: 9 digits from 6 to 9, with an optional +34 or 0034.
    re.compile(r"(?<![\w+])(?:(?:\+|00)?34[ .-]?)?[6-9](?:[ .-]?\d){8}(?!\w)"),
    # A phone of any country, with + or 00, and 7 to 17 digits.
    re.compile(r"(?<![\w+])(?:\+|00)[1-9](?:[ .-]?\d){6,16}(?!\w)"),
    # An Octopus account number: A- and 6 to 10 letters or digits.
    re.compile(r"(?<![\w-])[Aa]-[A-Za-z0-9]{6,10}(?![\w-])"),
)


def mask_personal_text(text: str) -> str:
    for pattern in PERSONAL_PATTERNS:
        text = pattern.sub(REDACTED, text)
    return text


def _mask(value: Any) -> Any:
    if isinstance(value, str):
        return mask_personal_text(value)
    if isinstance(value, Mapping):
        return {key: _mask(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_mask(item) for item in value]
    return value


def mask_personal_values(
    _logger: WrappedLogger, _method_name: str, event_dict: EventDict
) -> EventDict:
    """Mask personal values in every string: the event, the fields, the exception.

    Runs after the exception renderer, so the exception messages are text by then.
    """
    return {key: _mask(value) for key, value in event_dict.items()}


SHARED_PROCESSORS: tuple[Processor, ...] = (
    structlog.contextvars.merge_contextvars,
    structlog.stdlib.add_log_level,
    structlog.stdlib.add_logger_name,
    structlog.processors.TimeStamper(fmt="iso", utc=True),
)


def json_formatter(
    sensitive_keys: Iterable[str] = (),
) -> structlog.stdlib.ProcessorFormatter:
    """Render any log record, structlog or stdlib, as one JSON line.

    `sensitive_keys` adds keys to SENSITIVE_KEYS. The redaction and the masks run
    here, so they cover every record that the handler writes.
    """
    return structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=SHARED_PROCESSORS,
        processors=[
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            RedactSensitiveKeys(sensitive_keys),
            # Structured tracebacks without frame locals, which hold passwords and PII.
            structlog.processors.ExceptionRenderer(
                structlog.tracebacks.ExceptionDictTransformer(show_locals=False)
            ),
            mask_personal_values,
            structlog.processors.JSONRenderer(),
        ],
    )


class WarningWithoutTraceback(logging.Filter):
    """Turn an ERROR with a stack trace into one WARNING line.

    Django logs each request with an unknown Host header at ERROR, with the trace.
    Scanners send the default hostname of the platform all day, so this is noise.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        if record.levelno > logging.WARNING:
            record.levelno = logging.WARNING
            record.levelname = logging.getLevelName(logging.WARNING)
        record.exc_info = None
        record.exc_text = None
        return True


def build_logging_config(
    level: str, *, sensitive_keys: Iterable[str] = ()
) -> dict[str, Any]:
    """The `LOGGING` dict for Django settings: one stdout handler, JSON lines.

    `sensitive_keys` are the extra keys of the site (`LOG_SENSITIVE_KEYS`).
    """
    formatter: dict[str, Any] = {"()": "apps.core.logging.json_formatter"}
    if sensitive_keys := list(sensitive_keys):
        formatter["sensitive_keys"] = sensitive_keys
    return {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {"json": formatter},
        "filters": {
            "warning_without_traceback": {
                "()": "apps.core.logging.WarningWithoutTraceback"
            },
        },
        "handlers": {
            "stdout": {
                "class": "logging.StreamHandler",
                "stream": "ext://sys.stdout",
                "formatter": "json",
            },
        },
        "root": {"handlers": ["stdout"], "level": level},
        "loggers": {
            # RequestIdMiddleware logs every request once; runserver's lines repeat it.
            "django.server": {"level": "WARNING"},
            # django-axes puts the username and the client address in its messages.
            # apps.core.admin_lockout logs the lockout without them.
            "axes": {"level": "ERROR"},
            "django.security.DisallowedHost": {
                "filters": ["warning_without_traceback"],
            },
        },
    }


def clear_log_context(**_kwargs: Any) -> None:
    """Connected to `request_finished`, after Django's response logging used the id."""
    structlog.contextvars.clear_contextvars()


def configure_structlog() -> None:
    """Route structlog through stdlib logging so the `LOGGING` handlers render it."""
    structlog.configure(
        processors=[
            *SHARED_PROCESSORS,
            structlog.processors.StackInfoRenderer(),
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )
