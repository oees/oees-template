"""The attempt limiter: at most N tries of one kind from one key inside a window."""

import logging
import threading
from collections.abc import Callable
from datetime import datetime, timedelta

import pytest
from django.db import connections
from django.utils import timezone

from apps.core.attempts import Limit, allow_attempt, purge_attempts
from apps.core.models import KIND_MAX_LENGTH, Attempt

NOW = timezone.make_aware(datetime(2026, 3, 2, 12))
KEY = "203.0.113.7"
FORM = Limit(kind="contact_form", count=10, window=timedelta(hours=1))
DAILY = Limit(kind="newsletter", count=3, window=timedelta(days=1))


@pytest.mark.django_db
def test_the_limit_lets_count_tries_pass_inside_the_window() -> None:
    answers = [allow_attempt(KEY, FORM, now=NOW) for _ in range(FORM.count + 1)]

    assert answers == [True] * FORM.count + [False]


@pytest.mark.django_db
def test_a_try_passes_again_when_the_window_has_passed() -> None:
    for _ in range(FORM.count):
        allow_attempt(KEY, FORM, now=NOW)

    assert not allow_attempt(KEY, FORM, now=NOW + FORM.window - timedelta(seconds=1))
    assert allow_attempt(KEY, FORM, now=NOW + FORM.window)


@pytest.mark.django_db
def test_each_key_and_each_kind_has_its_own_count() -> None:
    for _ in range(FORM.count):
        allow_attempt(KEY, FORM, now=NOW)

    assert allow_attempt("198.51.100.9", FORM, now=NOW)
    assert allow_attempt(KEY, DAILY, now=NOW)


@pytest.mark.django_db
def test_a_refused_try_is_not_counted() -> None:
    """A person behind a shared address who tries again does not wait longer."""
    for _ in range(FORM.count + 5):
        allow_attempt(KEY, FORM, now=NOW)

    assert Attempt.objects.count() == FORM.count


@pytest.mark.django_db
def test_the_key_is_never_stored() -> None:
    allow_attempt(KEY, FORM, now=NOW)

    row = Attempt.objects.values().get()
    assert KEY not in str(row)
    assert len(row["key_hash"]) == 64


@pytest.mark.django_db
def test_a_refused_try_logs_a_warning_without_the_key(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    for _ in range(FORM.count + 1):
        allow_attempt(KEY, FORM, now=NOW)

    # structlog hands stdlib the event dict as the record's message.
    [(level, event)] = [
        (record.levelno, record.msg)
        for record in caplog.records
        if isinstance(record.msg, dict) and record.msg["event"] == "attempt_limited"
    ]
    assert level == logging.WARNING
    assert event["kind"] == FORM.kind
    assert KEY not in str(event)


@pytest.mark.django_db
def test_the_purge_removes_the_rows_older_than_the_longest_window() -> None:
    allow_attempt(KEY, FORM, now=NOW - DAILY.window - timedelta(seconds=1))
    allow_attempt(KEY, DAILY, now=NOW - DAILY.window - timedelta(seconds=1))
    allow_attempt(KEY, FORM, now=NOW - FORM.window - timedelta(minutes=1))
    allow_attempt(KEY, DAILY, now=NOW - timedelta(hours=23))

    assert purge_attempts([FORM, DAILY], now=NOW) == 2
    assert Attempt.objects.count() == 2


@pytest.mark.django_db
def test_the_purge_keeps_every_row_that_a_limit_still_counts() -> None:
    for _ in range(DAILY.count):
        allow_attempt(KEY, DAILY, now=NOW - timedelta(hours=23))

    purge_attempts([FORM, DAILY], now=NOW)

    assert not allow_attempt(KEY, DAILY, now=NOW)


def test_the_purge_needs_the_limits_of_the_site() -> None:
    with pytest.raises(ValueError, match="limit"):
        purge_attempts([], now=NOW)


@pytest.mark.parametrize(
    ("kind", "count", "window"),
    [
        ("", 10, timedelta(hours=1)),
        ("k" * (KIND_MAX_LENGTH + 1), 10, timedelta(hours=1)),
        ("contact_form", 0, timedelta(hours=1)),
        ("contact_form", 10, timedelta(0)),
    ],
)
def test_a_limit_refuses_values_that_cannot_work(
    kind: str, count: int, window: timedelta
) -> None:
    with pytest.raises(ValueError, match="Limit"):
        Limit(kind=kind, count=count, window=window)


def run_together[T](count: int, work: Callable[[], T]) -> list[T]:
    """Start the same work in many threads at once, as a parallel burst does."""
    barrier = threading.Barrier(count)
    answers: list[T] = []

    def one() -> None:
        try:
            barrier.wait()
            answers.append(work())
        finally:
            connections.close_all()

    threads = [threading.Thread(target=one) for _ in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return answers


def test_a_parallel_burst_cannot_pass_the_limit_together(
    transactional_db: None,
) -> None:
    """Without the advisory lock, the threads count the same rows at the same moment.

    The first site saw 18 of 25 parallel tries pass a limit of 10.
    """
    answers = run_together(25, lambda: allow_attempt(KEY, FORM, now=NOW))

    assert len(answers) == 25
    assert answers.count(True) == FORM.count
    assert Attempt.objects.count() == FORM.count
