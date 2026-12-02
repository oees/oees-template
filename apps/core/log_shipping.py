"""Ship the JSON log lines to Axiom, in addition to stdout.

App Platform cannot forward logs to Axiom, so each process sends its own lines.
`AxiomHandler` renders every record with `apps.core.logging.json_formatter` and the
same extra keys as stdout (`LOG_SENSITIVE_KEYS`), so Axiom receives the same
redacted line as stdout. The caller only puts the line
on a bounded queue. A daemon thread sends the queue in NDJSON batches.

What Axiom's ingest API expects (https://axiom.co/docs/restapi/ingest):

- `POST https://<edge domain>/v1/ingest/<dataset>`. The edge domain must match
  the region of the dataset (https://axiom.co/docs/reference/edge-deployments).
- `Authorization: Bearer <API token>`. A personal access token does not work.
- `Content-Type: application/x-ndjson`.
- The `timestamp-field` query parameter names the field with the event time.
  Our lines keep it in `timestamp`, not in `_time`. Without the parameter, Axiom
  stores the time of ingest instead.

The destination is pinned: the handler accepts only
`https://eu-central-1.aws.edge.axiom.co/v1/ingest/<dataset>`. OEES logs stay in
EU Central 1, and a typo in the host never sends the token or the lines to
another host. The dataset name is case-sensitive: a wrong name gets HTTP 404 for
every batch.

The environment variables, which only App Platform holds:

- `AXIOM_TOKEN`: an ingest-only API token for the one dataset of this site. The
  handler reads it itself, so it never sits in `settings.LOGGING`, where
  `diffsettings` or a debug page could show it.
- `AXIOM_URL`: the ingest URL of that dataset.

`config.settings.production` adds the handler with `with_axiom_handler()` when
both have a value. Nothing else ships: the shared `build_logging_config`, the
gunicorn master, and the local and test settings stay on stdout.
"""

import atexit
import contextlib
import copy
import json
import logging
import math
import os
import queue
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from http.client import HTTPMessage
from typing import IO, Any

from apps.core.logging import json_formatter

# The key that structlog's TimeStamper writes in apps.core.logging.
TIMESTAMP_FIELD = "timestamp"
# The only host that gets the token and the lines: the EU Central 1 edge.
AXIOM_EU_INGEST_HOST = "eu-central-1.aws.edge.axiom.co"
_INGEST_PATH = re.compile(r"^/v1/ingest/[A-Za-z0-9]([A-Za-z0-9_.-]*[A-Za-z0-9])?$")
# Plain http to this machine is only for the tests' local server.
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
# How long close() waits, after its deadline, for the thread to report and stop.
_JOIN_GRACE = 0.5


def with_axiom_handler(
    config: Mapping[str, Any], *, url: str, token: str
) -> dict[str, Any]:
    """A copy of a `LOGGING` dict that also ships to Axiom, if Axiom is set up.

    Axiom is set up when `url` (AXIOM_URL) and `token` (AXIOM_TOKEN) both have a
    value. The token is only checked here: the handler reads it from the
    environment. The handler gets the extra keys of the json formatter, so the
    Axiom lines have the same redaction as stdout. A URL outside the EU edge
    raises ValueError here, so a wrong value stops the deploy.
    """
    shipped = copy.deepcopy(dict(config))
    url = url.strip()
    if not url or not token.strip():
        return shipped
    _ingest_url(url)
    entry: dict[str, Any] = {"class": "apps.core.log_shipping.AxiomHandler", "url": url}
    # Index, do not fall back: without this formatter Axiom would lose the site's keys.
    keys = config["formatters"]["json"].get("sensitive_keys", [])
    if keys:
        entry["sensitive_keys"] = list(keys)
    shipped["handlers"]["axiom"] = entry
    shipped["root"]["handlers"].append("axiom")
    return shipped


@dataclass(eq=False)
class _ProcessState:
    """What one process owns. A forked child makes its own and never uses these."""

    pid: int
    lines: queue.Queue[str]
    wake: threading.Event = field(default_factory=threading.Event)
    closing: threading.Event = field(default_factory=threading.Event)
    deadline: float = math.inf
    thread: threading.Thread | None = None
    dropped: int = field(default=0, init=False)
    # Only the sender (or close(), once the sender stopped) touches these two.
    carry: str | None = field(default=None, init=False)
    last_report: float = field(default=0.0, init=False)
    _queued_bytes: int = field(default=0, init=False)
    _unreported_full_queue_drops: int = field(default=0, init=False)
    _counter_lock: threading.Lock = field(default_factory=threading.Lock, init=False)

    def reserve(self, size: int, limit: int) -> bool:
        """Count a line of this size into the queue, if the queue has the room."""
        with self._counter_lock:
            if self._queued_bytes + size > limit:
                return False
            self._queued_bytes += size
            return True

    def release(self, size: int) -> None:
        with self._counter_lock:
            self._queued_bytes -= size

    def count_dropped(self, count: int, *, from_full_queue: bool = False) -> int:
        """Add to the dropped lines and return the total."""
        with self._counter_lock:
            self.dropped += count
            if from_full_queue:
                self._unreported_full_queue_drops += count
            return self.dropped

    def take_unreported_full_queue_drops(self) -> tuple[int, int]:
        """The lines dropped for a full queue since the last call, and the total."""
        with self._counter_lock:
            count, self._unreported_full_queue_drops = (
                self._unreported_full_queue_drops,
                0,
            )
            return count, self.dropped


class AxiomHandler(logging.Handler):
    """Send each record, as the project's JSON line, to Axiom from a daemon thread.

    `emit` never blocks and never raises. When the queue is full, the line is
    dropped and counted. A failed send drops its batch and writes one JSON line
    to stderr with the HTTP status or the exception class and the count. That
    line never holds the token or a log line. The handler never logs through
    `logging`, so a failure cannot loop back into it.

    The thread starts on the first emit of each process. After a fork, as in
    a gunicorn worker, the child makes a new queue and thread and leaves the
    lines of the parent to the parent. `close()`, which also runs at exit,
    sends what is queued and gives up after about `close_timeout` seconds.

    A formatter set on the handler has no effect: every line goes through
    `json_formatter`, so nothing reaches Axiom without the redaction.
    """

    def __init__(
        self,
        url: str,
        token: str | None = None,
        *,
        sensitive_keys: Iterable[str] = (),
        allow_loopback_for_tests: bool = False,
        max_queue_size: int = 10_000,
        max_queue_bytes: int = 16 * 1024 * 1024,
        batch_size: int = 1_000,
        max_batch_bytes: int = 4 * 1024 * 1024,
        flush_interval: float = 2.0,
        timeout: float = 5.0,
        close_timeout: float = 3.0,
        report_interval: float = 10.0,
    ) -> None:
        super().__init__()
        if token is None:
            token = os.environ.get("AXIOM_TOKEN", "")
        if not token.strip():
            raise ValueError("AXIOM_TOKEN is empty: the Axiom handler has no token.")
        self._client = _IngestClient(url, token.strip(), allow_loopback_for_tests)
        self._json = json_formatter(sensitive_keys)
        self._max_queue_size = max_queue_size
        # A structured traceback is 10 to 15 KB: a cap in lines alone could hold
        # 150 MB in each worker while Axiom is slow during an error storm.
        self._max_queue_bytes = max_queue_bytes
        self._batch_size = batch_size
        self._max_batch_bytes = max_batch_bytes
        self._report_interval = report_interval
        self._flush_interval = flush_interval
        self._timeout = timeout
        self._close_timeout = close_timeout
        self._state: _ProcessState | None = None
        self._stopped = False

    @property
    def dropped(self) -> int:
        """The lines that this process dropped: full queue, failed send or deadline."""
        state = self._state
        if state is None or state.pid != os.getpid():
            return 0
        return state.dropped

    def emit(self, record: logging.LogRecord) -> None:
        try:
            line = self._json.format(record)
            state = self._state_of_this_process()
            if state is None:
                return
            if not state.reserve(len(line), self._max_queue_bytes):
                state.count_dropped(1, from_full_queue=True)
                return
            try:
                state.lines.put_nowait(line)
            except queue.Full:
                state.release(len(line))
                state.count_dropped(1, from_full_queue=True)
                return
            if state.lines.qsize() >= self._batch_size:
                state.wake.set()
        except Exception as exc:
            # Never handleError(): it prints the record's arguments to stderr.
            _report("axiom_emit_failed", error=type(exc).__name__)

    def close(self) -> None:
        """Send the queued lines within `close_timeout`, then stop the thread."""
        self.acquire()
        try:
            already_stopped, self._stopped = self._stopped, True
            state = self._state
        finally:
            self.release()
        if not already_stopped:
            atexit.unregister(self.close)
            # A state from before a fork belongs to the parent, which ships it.
            if state is not None and state.pid == os.getpid():
                self._stop(state)
        super().close()

    def _state_of_this_process(self) -> _ProcessState | None:
        self.acquire()
        try:
            if self._stopped:
                return None
            state = self._state
            if state is None or state.pid != os.getpid():
                state = self._state = self._start()
            return state
        finally:
            self.release()

    def _start(self) -> _ProcessState:
        state = _ProcessState(pid=os.getpid(), lines=queue.Queue(self._max_queue_size))
        if self._start_thread(state):
            atexit.register(self.close)
        return state

    def _start_thread(self, state: _ProcessState) -> bool:
        thread = threading.Thread(
            target=self._run, args=(state,), name="axiom-log-shipper", daemon=True
        )
        try:
            thread.start()
        except RuntimeError:
            # Too late in the interpreter shutdown for a thread: close() sends.
            return False
        state.thread = thread
        return True

    def _stop(self, state: _ProcessState) -> None:
        state.deadline = time.monotonic() + self._close_timeout
        state.closing.set()
        state.wake.set()
        if state.thread is not None:
            state.thread.join(self._close_timeout + _JOIN_GRACE)
            if state.thread.is_alive():
                _report("axiom_close_timed_out", queued=state.lines.qsize())
                return
        # The thread has stopped, or never started: send what is left from here.
        self._ship(state)

    def _run(self, state: _ProcessState) -> None:
        while True:
            state.wake.wait(self._flush_interval)
            state.wake.clear()
            try:
                self._ship(state)
            except Exception as exc:
                # Report and go on: a dead sender lets the queue fill, and every
                # line is dropped until the worker recycles. The wait above keeps
                # a repeated error to one report for each flush interval.
                _report("axiom_shipper_failed", error=type(exc).__name__)
            if state.closing.is_set():
                return

    def _ship(self, state: _ProcessState) -> None:
        """Send the queue in batches. After close() starts, stop at its deadline."""
        while batch := _take(state, self._batch_size, self._max_batch_bytes):
            timeout = self._timeout
            if state.closing.is_set():
                timeout = min(timeout, state.deadline - time.monotonic())
            if timeout <= 0:
                count = len(batch) + len(_take(state, self._max_queue_size, math.inf))
                total = state.count_dropped(count)
                _report(
                    "axiom_close_deadline_passed", dropped=count, dropped_total=total
                )
                break
            try:
                failed = self._client.send(batch, timeout)
            except _IngestError as failure:
                total = state.count_dropped(len(batch))
                _report(
                    "axiom_send_failed",
                    error=failure.reason,
                    dropped=len(batch),
                    dropped_total=total,
                )
            else:
                if failed:
                    total = state.count_dropped(failed)
                    _report("axiom_ingest_failed", failed=failed, dropped_total=total)
            # A slow Axiom keeps this loop busy: report the drops on the way.
            if time.monotonic() - state.last_report >= self._report_interval:
                self._report_full_queue_drops(state)
        self._report_full_queue_drops(state)

    def _report_full_queue_drops(self, state: _ProcessState) -> None:
        state.last_report = time.monotonic()
        count, total = state.take_unreported_full_queue_drops()
        if count:
            _report("axiom_queue_full", dropped=count, dropped_total=total)


class _IngestError(Exception):
    """A batch did not reach Axiom. The reason holds no token and no log line."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class _RefuseRedirects(urllib.request.HTTPRedirectHandler):
    """Axiom does not redirect an ingest; urllib would resend the token elsewhere."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: HTTPMessage,
        newurl: str,
    ) -> None:
        return None


class _IngestClient:
    """POST a batch of lines as NDJSON to one Axiom ingest URL."""

    def __init__(self, url: str, token: str, allow_loopback: bool = False) -> None:
        self._url = _ingest_url(url, allow_loopback=allow_loopback)
        self._headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/x-ndjson",
        }
        self._opener = urllib.request.build_opener(_RefuseRedirects)

    def send(self, lines: list[str], timeout: float) -> int:
        """Send one batch. Return the number of lines that Axiom did not ingest."""
        try:
            body = "".join(f"{line}\n" for line in lines).encode()
            # _ingest_url() allows only https, or http to this machine.
            request = urllib.request.Request(  # noqa: S310
                self._url, data=body, headers=self._headers, method="POST"
            )
            with self._opener.open(request, timeout=timeout) as response:
                payload = response.read()
        except urllib.error.HTTPError as exc:
            exc.close()
            raise _IngestError(f"HTTP {exc.code}") from None
        except Exception as exc:
            raise _IngestError(type(exc).__name__) from None
        return _failed_lines(payload)


def _failed_lines(payload: bytes) -> int:
    """The "failed" count of Axiom's ingest answer; its messages are never read."""
    try:
        answer = json.loads(payload)
        return max(int(answer.get("failed", 0)), 0) if isinstance(answer, dict) else 0
    except (ValueError, TypeError):
        return 0


def _ingest_url(url: str, *, allow_loopback: bool = False) -> str:
    """Check that the URL is the EU ingest URL; add the `timestamp-field` parameter.

    `allow_loopback` lets the tests use a local http server. The settings never
    pass it, so production accepts only the EU edge, over https.
    """
    parts = urllib.parse.urlsplit(url.strip())
    eu_edge = parts.scheme == "https" and parts.netloc == AXIOM_EU_INGEST_HOST
    local = (
        allow_loopback
        and parts.scheme == "http"
        and parts.hostname in _LOOPBACK_HOSTS
        and parts.username is None
    )
    if not (eu_edge or local) or not _INGEST_PATH.match(parts.path) or parts.fragment:
        raise ValueError(
            f"AXIOM_URL must be https://{AXIOM_EU_INGEST_HOST}/v1/ingest/<dataset>: "
            "OEES logs stay in EU Central 1, and the token goes to no other host."
        )
    query = [
        (key, value)
        for key, value in urllib.parse.parse_qsl(parts.query)
        if key != "timestamp-field"
    ]
    query.append(("timestamp-field", TIMESTAMP_FIELD))
    return urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(query)))


def _take(state: _ProcessState, limit: int, max_bytes: float) -> list[str]:
    """Up to `limit` lines and `max_bytes` characters; a batch has one line at least.

    A line that does not fit waits in `carry` for the next batch.
    """
    batch: list[str] = []
    size = 0
    if state.carry is not None:
        batch.append(state.carry)
        size, state.carry = len(state.carry), None
    with contextlib.suppress(queue.Empty):
        while len(batch) < limit:
            line = state.lines.get_nowait()
            if batch and size + len(line) > max_bytes:
                state.carry = line
                break
            batch.append(line)
            size += len(line)
    state.release(size)
    return batch


def _report(event: str, **fields: str | int) -> None:
    """Write one JSON line to stderr, never through `logging`."""
    line = {
        "timestamp": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "level": "warning",
        "logger": __name__,
        "event": event,
        **fields,
    }
    # If stderr itself is gone, at exit, there is nowhere left to report.
    with contextlib.suppress(Exception):
        sys.stderr.write(json.dumps(line) + "\n")
        sys.stderr.flush()
