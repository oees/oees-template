"""AxiomHandler ships the JSON log lines to Axiom and never blocks or breaks the caller.

A real HTTP server on a thread stands in for Axiom and records each request.
"""

import io
import json
import logging
import logging.config
import os
import socket
import subprocess
import sys
import threading
import time
import warnings
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
import structlog

from apps.core.log_shipping import AxiomHandler, with_axiom_handler
from apps.core.logging import REDACTED, build_logging_config, json_formatter
from apps.core.tests.log_helpers import log_in_every_way

TOKEN = "test-axiom-token-0123"
DATASET = "SiteTest"
REPO_ROOT = Path(__file__).resolve().parents[3]


@dataclass(frozen=True)
class CapturedRequest:
    path: str
    headers: dict[str, str]
    body: bytes

    @property
    def lines(self) -> list[dict[str, Any]]:
        return [json.loads(line) for line in self.body.decode().splitlines()]


class IngestServer(ThreadingHTTPServer):
    """Accepts ingest requests like Axiom does and keeps each one for the test."""

    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _IngestRequestHandler)
        self.requests: list[CapturedRequest] = []
        self.status = 200
        self.location: str | None = None
        self.stalled = False
        self.release = threading.Event()
        self.failed = 0

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_port}/v1/ingest/{DATASET}"

    def events(self) -> list[str]:
        return [line["event"] for request in self.requests for line in request.lines]

    def handle_error(self, request: Any, client_address: Any) -> None:
        """A client that timed out closes the socket early; the tests expect that."""


class _IngestRequestHandler(BaseHTTPRequestHandler):
    server: IngestServer

    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        headers = {key.lower(): value for key, value in self.headers.items()}
        self.server.requests.append(CapturedRequest(self.path, headers, body))
        if self.server.stalled:
            self.server.release.wait(timeout=10)
        payload = json.dumps({"ingested": 1, "failed": self.server.failed}).encode()
        self.send_response(self.server.status)
        if self.server.location is not None:
            self.send_header("Location", self.server.location)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self) -> None:
        """A redirect that urllib follows arrives as a GET."""
        self.do_POST()

    def log_message(self, format: str, *args: Any) -> None:
        """Keep the access line off stderr, which the tests read."""


@pytest.fixture
def server() -> Iterator[IngestServer]:
    ingest = IngestServer()
    thread = threading.Thread(
        target=ingest.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
    )
    thread.start()
    yield ingest
    ingest.release.set()
    ingest.shutdown()
    ingest.server_close()
    thread.join(timeout=5)


@pytest.fixture
def make_handler(server: IngestServer) -> Iterator[Callable[..., AxiomHandler]]:
    """Build handlers that send to the test server; every one is closed afterwards."""
    handlers: list[AxiomHandler] = []

    def make(**options: Any) -> AxiomHandler:
        options.setdefault("url", server.url)
        options.setdefault("token", TOKEN)
        handler = AxiomHandler(allow_loopback_for_tests=True, **options)
        handlers.append(handler)
        return handler

    yield make
    for handler in handlers:
        handler.close()


@pytest.fixture
def logger() -> Iterator[logging.Logger]:
    log = logging.getLogger("tests.axiom")
    log.propagate = False
    log.setLevel(logging.DEBUG)
    yield log
    for handler in list(log.handlers):
        log.removeHandler(handler)
    log.propagate = True


def _wait_for(condition: Callable[[], bool], timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            pytest.fail("the condition did not become true in time")
        time.sleep(0.01)


def _stderr_lines(err: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in err.splitlines()]


def _closed_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]
    return port


def test_lines_arrive_as_ndjson_with_the_bearer_token(
    server: IngestServer,
    make_handler: Callable[..., AxiomHandler],
    logger: logging.Logger,
) -> None:
    handler = make_handler(flush_interval=60)
    logger.addHandler(handler)

    structlog.get_logger("tests.axiom").info("page_opened", item=1)
    structlog.get_logger("tests.axiom").info("page_opened", item=2)
    handler.close()

    [request] = server.requests
    url = urlsplit(request.path)
    assert url.path == f"/v1/ingest/{DATASET}"
    assert request.headers["authorization"] == f"Bearer {TOKEN}"
    assert request.headers["content-type"] == "application/x-ndjson"
    assert [line["item"] for line in request.lines] == [1, 2]
    # Axiom reads the event time from the field that the formatter writes.
    [timestamp_field] = parse_qs(url.query)["timestamp-field"]
    assert all(timestamp_field in line for line in request.lines)


def test_lines_go_out_after_the_flush_interval(
    server: IngestServer,
    make_handler: Callable[..., AxiomHandler],
    logger: logging.Logger,
) -> None:
    logger.addHandler(make_handler(flush_interval=0.05))

    logger.info("page_opened")

    _wait_for(lambda: server.events() == ["page_opened"])


def test_lines_go_out_as_soon_as_a_batch_is_full(
    server: IngestServer,
    make_handler: Callable[..., AxiomHandler],
    logger: logging.Logger,
) -> None:
    logger.addHandler(make_handler(flush_interval=60, batch_size=2))

    for item in range(4):
        logger.info("item_%s", item)

    _wait_for(lambda: len(server.events()) == 4)
    assert all(len(request.lines) <= 2 for request in server.requests)


def test_close_ships_the_queued_lines(
    server: IngestServer,
    make_handler: Callable[..., AxiomHandler],
    logger: logging.Logger,
) -> None:
    handler = make_handler(flush_interval=60)
    logger.addHandler(handler)

    for item in range(3):
        logger.info("item_%s", item)
    assert server.requests == []
    handler.close()

    assert server.events() == ["item_0", "item_1", "item_2"]


def test_redacted_values_never_reach_axiom(
    server: IngestServer,
    make_handler: Callable[..., AxiomHandler],
    logger: logging.Logger,
) -> None:
    handler = make_handler(flush_interval=60)
    logger.addHandler(handler)

    structlog.get_logger("tests.axiom").info(
        "customer_called",
        phone="+34 600 123 456",
        email="lucia.perez@example.com",
        customer={"phone": "+34 699 000 111"},
        password="hunter2",
    )
    handler.close()

    [request] = server.requests
    for value in (b"600 123 456", b"lucia.perez", b"699 000 111", b"hunter2"):
        assert value not in request.body
    [line] = request.lines
    assert line["phone"] == REDACTED
    assert line["customer"] == {"phone": REDACTED}


def test_axiom_receives_the_same_line_as_stdout(
    server: IngestServer,
    make_handler: Callable[..., AxiomHandler],
    logger: logging.Logger,
) -> None:
    stdout = io.StringIO()
    stdout_handler = logging.StreamHandler(stdout)
    stdout_handler.setFormatter(json_formatter())
    axiom = make_handler(flush_interval=60)
    logger.addHandler(stdout_handler)
    logger.addHandler(axiom)

    structlog.get_logger("tests.axiom").info(
        "customer_called", name="Lucía Pérez", phone="+34 600 123 456", item=7
    )
    axiom.close()

    [request] = server.requests
    assert request.body.decode() == stdout.getvalue()


def test_a_formatter_set_on_the_handler_cannot_bypass_the_json_formatter(
    server: IngestServer,
    make_handler: Callable[..., AxiomHandler],
    logger: logging.Logger,
) -> None:
    handler = make_handler(flush_interval=60)
    handler.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(handler)

    logger.info("page_opened")
    handler.close()

    [request] = server.requests
    [line] = request.lines
    assert line["event"] == "page_opened"
    assert line["logger"] == "tests.axiom"


def test_a_failing_server_is_reported_on_stderr_without_the_token_or_payload(
    server: IngestServer,
    make_handler: Callable[..., AxiomHandler],
    logger: logging.Logger,
    capsys: pytest.CaptureFixture[str],
) -> None:
    server.status = 500
    handler = make_handler(flush_interval=60)
    logger.addHandler(handler)

    logger.info("page_opened")
    logger.info("page_closed")
    handler.close()

    err = capsys.readouterr().err
    [report] = _stderr_lines(err)
    assert report["event"] == "axiom_send_failed"
    assert report["error"] == "HTTP 500"
    assert report["dropped"] == 2
    assert handler.dropped == 2
    assert TOKEN not in err
    assert "page_opened" not in err


def test_a_redirect_is_not_followed_so_the_token_stays_with_axiom(
    server: IngestServer,
    make_handler: Callable[..., AxiomHandler],
    logger: logging.Logger,
    capsys: pytest.CaptureFixture[str],
) -> None:
    server.status = 302
    server.location = "/elsewhere"
    handler = make_handler(flush_interval=60)
    logger.addHandler(handler)

    logger.info("page_opened")
    handler.close()

    assert [urlsplit(request.path).path for request in server.requests] == [
        f"/v1/ingest/{DATASET}"
    ]
    [report] = _stderr_lines(capsys.readouterr().err)
    assert report["error"] == "HTTP 302"


def test_an_unreachable_server_never_raises(
    make_handler: Callable[..., AxiomHandler],
    logger: logging.Logger,
    capsys: pytest.CaptureFixture[str],
) -> None:
    handler = make_handler(
        url=f"http://127.0.0.1:{_closed_port()}/v1/ingest/{DATASET}",
        flush_interval=60,
    )
    logger.addHandler(handler)

    logger.info("page_opened")
    handler.close()

    [report] = _stderr_lines(capsys.readouterr().err)
    assert report["error"] == "URLError"
    assert report["dropped"] == 1


def test_a_stalled_server_never_blocks_emit(
    server: IngestServer,
    make_handler: Callable[..., AxiomHandler],
    logger: logging.Logger,
) -> None:
    server.stalled = True
    handler = make_handler(flush_interval=60, batch_size=1, max_queue_size=50)
    logger.addHandler(handler)
    logger.info("first")
    _wait_for(lambda: len(server.requests) == 1)

    started = time.monotonic()
    for item in range(200):
        logger.info("item_%s", item)
    elapsed = time.monotonic() - started

    assert elapsed < 1.0
    assert handler.dropped == 150
    server.stalled = False
    server.release.set()
    handler.close()
    assert len(server.events()) == 51


def test_a_full_queue_drops_lines_and_counts_them(
    server: IngestServer,
    make_handler: Callable[..., AxiomHandler],
    logger: logging.Logger,
    capsys: pytest.CaptureFixture[str],
) -> None:
    handler = make_handler(flush_interval=60, max_queue_size=3)
    logger.addHandler(handler)

    for item in range(5):
        logger.info("item_%s", item)
    assert handler.dropped == 2
    handler.close()

    assert server.events() == ["item_0", "item_1", "item_2"]
    [report] = _stderr_lines(capsys.readouterr().err)
    assert report["event"] == "axiom_queue_full"
    assert report["dropped"] == 2


def test_close_keeps_to_its_deadline_when_the_server_stalls(
    server: IngestServer,
    make_handler: Callable[..., AxiomHandler],
    logger: logging.Logger,
    capsys: pytest.CaptureFixture[str],
) -> None:
    server.stalled = True
    handler = make_handler(flush_interval=60, timeout=5, close_timeout=0.3)
    logger.addHandler(handler)
    logger.info("page_opened")

    started = time.monotonic()
    handler.close()

    assert time.monotonic() - started < 2.0
    [report] = _stderr_lines(capsys.readouterr().err)
    assert report["error"] == "TimeoutError"


def test_emit_never_raises_when_a_record_cannot_be_formatted(
    make_handler: Callable[..., AxiomHandler],
    capsys: pytest.CaptureFixture[str],
) -> None:
    handler = make_handler()
    broken = logging.LogRecord(
        "tests.axiom", logging.INFO, __file__, 1, "item %s %s", ("secret-arg",), None
    )

    handler.emit(broken)

    err = capsys.readouterr().err
    [report] = _stderr_lines(err)
    assert report["event"] == "axiom_emit_failed"
    assert report["error"] == "TypeError"
    assert "secret-arg" not in err


@pytest.mark.skipif(not hasattr(os, "fork"), reason="needs os.fork")
def test_a_forked_worker_ships_its_own_lines_and_not_its_parents(
    server: IngestServer,
    make_handler: Callable[..., AxiomHandler],
    logger: logging.Logger,
) -> None:
    handler = make_handler(flush_interval=60)
    logger.addHandler(handler)
    logger.info("before_fork")

    with warnings.catch_warnings():
        # The parent runs threads (the shipper, the test server), as a gunicorn
        # master does; the child must touch only the state that it makes itself.
        warnings.simplefilter("ignore", DeprecationWarning)
        pid = os.fork()
    if pid == 0:
        exit_code = 1
        try:
            logger.info("in_child")
            handler.close()
            exit_code = 0
        finally:
            os._exit(exit_code)

    _, status = os.waitpid(pid, 0)
    assert os.waitstatus_to_exitcode(status) == 0
    assert server.events() == ["in_child"]
    handler.close()
    assert sorted(server.events()) == ["before_fork", "in_child"]


_SHORT_JOB = """
import logging
import logging.config
import os

logging.config.dictConfig(
    {
        "version": 1,
        "handlers": {
            "axiom": {
                "class": "apps.core.log_shipping.AxiomHandler",
                "url": os.environ["AXIOM_URL"],
                "allow_loopback_for_tests": True,
            }
        },
        "root": {"handlers": ["axiom"], "level": "INFO"},
    }
)
logging.getLogger("apps.core.jobs").info("job_finished")
"""


def test_a_short_lived_process_ships_its_lines_before_it_exits(
    server: IngestServer,
) -> None:
    env = {
        **os.environ,
        "AXIOM_TOKEN": TOKEN,
        "AXIOM_URL": server.url,
    }

    # A fixed interpreter and script, like a scheduled `manage.py` job.
    result = subprocess.run(  # noqa: S603
        [sys.executable, "-c", _SHORT_JOB],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert server.events() == ["job_finished"]
    [request] = server.requests
    assert request.headers["authorization"] == f"Bearer {TOKEN}"


EU_URL = f"https://eu-central-1.aws.edge.axiom.co/v1/ingest/{DATASET}"


@pytest.mark.parametrize(
    ("token", "url"),
    [("", ""), (TOKEN, ""), ("", EU_URL), (TOKEN, " "), (" ", EU_URL)],
)
def test_no_axiom_handler_without_the_token_and_the_ingest_url(
    token: str, url: str
) -> None:
    config = build_logging_config("INFO")

    shipped = with_axiom_handler(config, url=url, token=token)

    assert shipped == config
    assert shipped is not config


def test_the_axiom_handler_goes_on_a_copy_with_the_keys_of_the_site() -> None:
    config = build_logging_config("INFO", sensitive_keys=["cups"])

    shipped = with_axiom_handler(config, url=EU_URL, token=TOKEN)

    assert shipped["root"]["handlers"] == ["stdout", "axiom"]
    assert shipped["handlers"]["axiom"] == {
        "class": "apps.core.log_shipping.AxiomHandler",
        "url": EU_URL,
        "sensitive_keys": ["cups"],
    }
    # The handler reads AXIOM_TOKEN itself, so no settings dump can show it.
    assert TOKEN not in repr(shipped)
    # base.LOGGING is the same object that the test settings import.
    assert config["root"]["handlers"] == ["stdout"]
    assert "axiom" not in config["handlers"]


def test_a_logging_config_without_the_json_formatter_stops_the_start() -> None:
    """Without it, Axiom would lose the keys of the site, and stdout would keep them."""
    config = build_logging_config("INFO", sensitive_keys=["cups"])
    del config["formatters"]["json"]

    with pytest.raises(KeyError):
        with_axiom_handler(config, url=EU_URL, token=TOKEN)


@pytest.mark.parametrize(
    "url",
    [
        f"https://us-east-1.aws.edge.axiom.co/v1/ingest/{DATASET}",
        f"https://api.axiom.co/v1/datasets/{DATASET}/ingest",
        f"https://eu-central-1.aws.edge.axiom.co.example.com/v1/ingest/{DATASET}",
        f"https://eu-central-1.aws.edge.axiom.com/v1/ingest/{DATASET}",
        f"https://someone:secret@eu-central-1.aws.edge.axiom.co/v1/ingest/{DATASET}",
        f"https://eu-central-1.aws.edge.axiom.co:8443/v1/ingest/{DATASET}",
        f"http://eu-central-1.aws.edge.axiom.co/v1/ingest/{DATASET}",
        "https://eu-central-1.aws.edge.axiom.co/v1/ingest/",
        f"https://eu-central-1.aws.edge.axiom.co/v1/ingest/{DATASET}/more",
        f"http://127.0.0.1:9/v1/ingest/{DATASET}",
        "ftp://127.0.0.1/v1/ingest/site",
        "file:///etc/passwd",
    ],
)
def test_only_the_eu_ingest_url_gets_the_token_and_the_logs(url: str) -> None:
    """OEES logs stay in EU Central 1, and a typo never sends the token elsewhere."""
    with pytest.raises(ValueError, match="eu-central-1"):
        AxiomHandler(url=url, token=TOKEN)
    with pytest.raises(ValueError, match="eu-central-1"):
        with_axiom_handler(build_logging_config("INFO"), url=url, token=TOKEN)


def test_the_eu_ingest_url_is_accepted() -> None:
    handler = AxiomHandler(url=EU_URL, token=TOKEN)

    handler.close()


def test_the_handler_reads_its_token_from_the_environment(
    server: IngestServer,
    make_handler: Callable[..., AxiomHandler],
    logger: logging.Logger,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AXIOM_TOKEN", "token-from-the-environment")
    handler = make_handler(token=None, flush_interval=60)
    logger.addHandler(handler)

    logger.info("page_opened")
    handler.close()

    [request] = server.requests
    assert request.headers["authorization"] == "Bearer token-from-the-environment"


def test_a_handler_without_a_token_refuses_to_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("AXIOM_TOKEN", raising=False)

    with pytest.raises(ValueError, match="AXIOM_TOKEN"):
        AxiomHandler(url=EU_URL)


# Synthetic values only: no real person has them.
PERSONAL_PROBES = ["+34 600 000 001", "+44 7900 000001", "A-0B1C2D3E"]


def test_the_production_logging_config_never_sends_personal_data_to_axiom(
    server: IngestServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real pipeline: dictConfig builds the handler from the production entry.

    The only change from production is the destination: the local test server.
    Only the handler is built, so the logging of the test process stays as it is.
    """
    monkeypatch.setenv("AXIOM_TOKEN", TOKEN)
    config = with_axiom_handler(
        build_logging_config("INFO", sensitive_keys=["cups"]), url=EU_URL, token=TOKEN
    )
    entry = {
        **config["handlers"]["axiom"],
        "url": server.url,
        "allow_loopback_for_tests": True,
    }
    handler = logging.config.DictConfigurator(config).configure_handler(entry)
    root = logging.getLogger()
    saved_level = root.level
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    try:
        for value in PERSONAL_PROBES:
            log_in_every_way(value)
        structlog.get_logger("tests.axiom").info(
            "supply_checked", cups="ES0021000000000001AB"
        )
    finally:
        root.removeHandler(handler)
        root.setLevel(saved_level)
        handler.close()

    body = b"".join(request.body for request in server.requests)
    assert b"probe_failed" in body, "nothing reached the test server"
    for value in [*PERSONAL_PROBES, "ES0021000000000001AB"]:
        assert value.encode() not in body


def test_a_queue_full_of_bytes_drops_lines_and_counts_them(
    server: IngestServer,
    make_handler: Callable[..., AxiomHandler],
    logger: logging.Logger,
) -> None:
    """A traceback storm must not fill the memory of a worker: the cap is in bytes."""
    handler = make_handler(flush_interval=60, max_queue_bytes=1_000)
    logger.addHandler(handler)

    for item in range(3):
        logger.info("item_%s %s", item, "x" * 600)
    assert handler.dropped == 2
    handler.close()

    assert [event.split()[0] for event in server.events()] == ["item_0"]


def test_a_batch_never_holds_more_than_its_byte_cap(
    server: IngestServer,
    make_handler: Callable[..., AxiomHandler],
    logger: logging.Logger,
) -> None:
    handler = make_handler(flush_interval=60, max_batch_bytes=1_600)
    logger.addHandler(handler)

    for item in range(3):
        logger.info("item_%s %s", item, "x" * 600)
    handler.close()

    assert [len(request.lines) for request in server.requests] == [2, 1]
    assert [event.split()[0] for event in server.events()] == [
        "item_0",
        "item_1",
        "item_2",
    ]
    assert handler.dropped == 0


def test_lines_that_axiom_refuses_are_counted_and_reported(
    server: IngestServer,
    make_handler: Callable[..., AxiomHandler],
    logger: logging.Logger,
    capsys: pytest.CaptureFixture[str],
) -> None:
    server.failed = 2
    handler = make_handler(flush_interval=60)
    logger.addHandler(handler)

    logger.info("page_opened")
    handler.close()

    assert handler.dropped == 2
    [report] = _stderr_lines(capsys.readouterr().err)
    assert report["event"] == "axiom_ingest_failed"
    assert report["failed"] == 2


def test_drops_are_reported_during_a_long_backlog(
    server: IngestServer,
    make_handler: Callable[..., AxiomHandler],
    logger: logging.Logger,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A slow Axiom keeps the sender busy: the drops still reach stderr meanwhile."""
    server.stalled = True
    handler = make_handler(
        flush_interval=0.01, timeout=0.2, max_queue_size=1, report_interval=0
    )
    logger.addHandler(handler)

    logger.info("first")
    _wait_for(lambda: len(server.requests) == 1)
    logger.info("queued")
    logger.info("dropped")
    _wait_for(lambda: "axiom_queue_full" in capsys.readouterr().err, timeout=3.0)


def test_an_error_in_the_sender_is_reported_and_the_same_thread_keeps_shipping(
    server: IngestServer,
    make_handler: Callable[..., AxiomHandler],
    logger: logging.Logger,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A dead sender would let the queue fill until the worker recycles."""
    handler = make_handler(flush_interval=0.01)
    logger.addHandler(handler)
    real_ship = handler._ship
    calls: list[int] = []

    def ship_that_fails_once(state: Any) -> None:
        calls.append(1)
        if len(calls) == 1:
            raise MemoryError
        real_ship(state)

    monkeypatch.setattr(handler, "_ship", ship_that_fails_once)
    logger.info("before_the_error")
    _wait_for(lambda: "before_the_error" in server.events())
    sender = handler._state.thread if handler._state else None

    logger.info("after_the_error")
    _wait_for(lambda: "after_the_error" in server.events())

    assert "axiom_shipper_failed" in capsys.readouterr().err
    assert handler._state is not None
    assert handler._state.thread is sender


def test_extra_sensitive_keys_of_the_site_never_reach_axiom(
    server: IngestServer,
    make_handler: Callable[..., AxiomHandler],
    logger: logging.Logger,
) -> None:
    """LOG_SENSITIVE_KEYS redacts the same keys in Axiom as in stdout."""
    handler = make_handler(flush_interval=60, sensitive_keys=["cups"])
    logger.addHandler(handler)

    structlog.get_logger("tests.axiom").info(
        "supply_checked", cups="ES0021000000000001AB"
    )
    handler.close()

    [request] = server.requests
    assert b"ES0021000000000001AB" not in request.body
    [line] = request.lines
    assert line["cups"] == REDACTED
