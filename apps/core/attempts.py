"""An attempt limiter for public forms: at most N tries of one kind from one key.

Nothing in the template calls it. A site uses it when it limits a public form,
for example a contact form or a sign-up.

How a site uses it:

1. Declare one `Limit` for each form, in the module of the form, and collect
   every limit of the site in one tuple::

       CONTACT = Limit(kind="contact_form", count=10, window=timedelta(hours=1))
       SITE_LIMITS = (CONTACT,)

2. In the view, ask before the work, and answer 429 when the limit refuses::

       if not allow_attempt(client_ip(request) or "unknown", CONTACT):
           return render(request, "too_many.html", status=429)

3. In a scheduled job, once a day, erase the old rows::

       purge_attempts(SITE_LIMITS)

The key is often the client address from `apps.core.client_ip`. Mobile carriers
and offices put many people behind one address, so size the count to stop a
script, not a family. A row keeps a keyed hash of the key, never the key. The
hash uses `SECRET_KEY`, so a new secret key starts every count again.

`allow_attempt` counts and writes one try in one transaction, under a Postgres
advisory lock on the kind and the key. Without the lock, a parallel burst counts
the same rows at the same moment, and every request passes together. If the
caller is inside a transaction already, the lock holds until that one ends.
"""

import hashlib
import hmac
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

import structlog
from django.conf import settings
from django.db import connection, transaction
from django.utils import timezone

from apps.core.models import KIND_MAX_LENGTH, Attempt

logger = structlog.get_logger(__name__)

# Enough of the hash to group the events of one key in the logs.
LOG_KEY_LENGTH = 8
# Hex digits of a hash for the advisory lock: 60 bits, inside a Postgres bigint.
LOCK_ID_DIGITS = 15


@dataclass(frozen=True)
class Limit:
    """At most `count` tries of `kind` from one key inside `window`."""

    kind: str
    count: int
    window: timedelta

    def __post_init__(self) -> None:
        if not 0 < len(self.kind) <= KIND_MAX_LENGTH:
            raise ValueError(f"Limit kind needs 1 to {KIND_MAX_LENGTH} characters.")
        if self.count < 1:
            raise ValueError("Limit count must be 1 or more.")
        if self.window <= timedelta(0):
            raise ValueError("Limit window must be longer than zero.")


def allow_attempt(key: str, limit: Limit, *, now: datetime | None = None) -> bool:
    """Count one try of this kind from this key, if the limit lets it pass.

    A refused try is not counted, so a person who tries again behind a shared
    address does not wait longer.
    """
    now = now or timezone.now()
    key_hash = _hash(key)
    with transaction.atomic():
        _lock(limit.kind, key_hash)
        tries = Attempt.objects.filter(
            key_hash=key_hash, kind=limit.kind, created_at__gt=now - limit.window
        ).count()
        if tries >= limit.count:
            logger.warning(
                "attempt_limited", kind=limit.kind, key=key_hash[:LOG_KEY_LENGTH]
            )
            return False
        Attempt.objects.create(key_hash=key_hash, kind=limit.kind, created_at=now)
    return True


def purge_attempts(limits: Iterable[Limit], *, now: datetime | None = None) -> int:
    """Delete the rows of every kind that are older than the longest window.

    Pass every limit of the site: a row that no limit counts any more is personal
    data with no use.
    """
    windows = [limit.window for limit in limits]
    if not windows:
        raise ValueError("purge_attempts needs every limit of the site.")
    cutoff = (now or timezone.now()) - max(windows)
    deleted, _ = Attempt.objects.filter(created_at__lt=cutoff).delete()
    logger.info("attempts_purged", deleted=deleted)
    return deleted


def _hash(key: str) -> str:
    """A keyed hash of the key: it counts the tries, and nobody can read it."""
    return hmac.new(
        settings.SECRET_KEY.encode(), key.encode(), hashlib.sha256
    ).hexdigest()


def _lock(kind: str, key_hash: str) -> None:
    """Queue the tries of one kind and one key until the transaction ends."""
    lock_hash = hashlib.sha256(f"{kind}:{key_hash}".encode()).hexdigest()
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_advisory_xact_lock(%s)", [int(lock_hash[:LOCK_ID_DIGITS], 16)]
        )
