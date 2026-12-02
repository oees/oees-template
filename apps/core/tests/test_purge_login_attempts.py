"""The failed admin logins hold a username and an address: they go after a day."""

import logging
from datetime import timedelta

import pytest
from axes.models import AccessAttempt
from django.core.management import call_command
from django.utils import timezone

pytestmark = pytest.mark.django_db


def _attempt(age: timedelta, number: int) -> None:
    attempt = AccessAttempt.objects.create(
        username=f"probe-{number}",
        ip_address="203.0.113.7",
        user_agent="probe",
        http_accept="*/*",
        path_info="/admin/login/",
        get_data="",
        post_data="",
        failures_since_start=1,
    )
    # attempt_time is auto_now_add: set the age after the insert.
    AccessAttempt.objects.filter(pk=attempt.pk).update(
        attempt_time=timezone.now() - age
    )


def test_the_purge_deletes_attempts_older_than_a_day() -> None:
    _attempt(timedelta(days=1, minutes=1), 1)
    _attempt(timedelta(days=3), 2)

    call_command("purge_login_attempts")

    assert AccessAttempt.objects.count() == 0


def test_the_purge_keeps_attempts_younger_than_a_day() -> None:
    """A lockout lasts an hour, so a younger row can still hold one."""
    _attempt(timedelta(hours=23), 1)
    _attempt(timedelta(minutes=5), 2)
    _attempt(timedelta(days=2), 3)

    call_command("purge_login_attempts")

    kept = AccessAttempt.objects.order_by("username")
    assert list(kept.values_list("username", flat=True)) == ["probe-1", "probe-2"]


def test_the_purge_logs_one_summary_with_the_count(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    _attempt(timedelta(days=2), 1)

    call_command("purge_login_attempts")

    events = [
        record.msg
        for record in caplog.records
        if isinstance(record.msg, dict)
        and record.msg.get("event") == "login_attempts_purged"
    ]
    assert [event["deleted"] for event in events] == [1]
