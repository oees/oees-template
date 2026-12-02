"""Our own log event for an admin lockout, and the erasure of old login attempts.

django-axes locks the admin login (the `AXES_*` settings). Its own log lines hold
the username and the client address, so `LOGGING` sets the axes logger to ERROR,
and this module logs the lockout with the user id only.

Each `AccessAttempt` row keeps the username, the address and the browser of a
failed admin login. The `purge_login_attempts` command deletes the rows after a
day. A scheduled job runs that command.
"""

from datetime import datetime, timedelta
from typing import Any

import structlog
from axes.models import AccessAttempt
from axes.signals import user_locked_out
from django.contrib.auth import get_user_model
from django.dispatch import receiver
from django.http import HttpRequest

logger = structlog.get_logger(__name__)

# Longer than AXES_COOLOFF_TIME (1 hour), so a lockout still holds.
LOGIN_ATTEMPT_RETENTION = timedelta(days=1)


@receiver(user_locked_out, dispatch_uid="core.log_admin_login_locked")
def log_admin_login_locked(
    sender: str, request: HttpRequest, username: str | None, **_kwargs: Any
) -> None:
    """Log the user id only: the username and the address are personal data."""
    logger.warning(
        "admin_login_locked",
        user_id=_user_id(username),
        failures=getattr(request, "axes_failures_since_start", None),
    )


def _user_id(username: str | None) -> int | None:
    """The id of the user with this username, or None for an unknown username."""
    if not username:
        return None
    user_model = get_user_model()
    lookup = {user_model.USERNAME_FIELD: username}
    user_id: int | None = (
        user_model.objects.filter(**lookup).values_list("pk", flat=True).first()
    )
    return user_id


def purge_login_attempts(*, now: datetime) -> int:
    """Delete the failed admin logins that are older than the retention period."""
    deleted, _ = AccessAttempt.objects.filter(
        attempt_time__lt=now - LOGIN_ATTEMPT_RETENTION
    ).delete()
    return deleted
