"""Models of the shared core app."""

from django.db import models

# apps.core.attempts checks that each limit kind fits this column.
KIND_MAX_LENGTH = 32


class Attempt(models.Model):
    """One try of one kind from one key, for an attempt limit.

    `apps.core.attempts` writes and counts these rows. The key can be personal
    data, such as an address, so a row keeps only a keyed hash of it. The purge
    removes each row after the longest window of the site.
    """

    key_hash = models.CharField(max_length=64)
    kind = models.CharField(max_length=KIND_MAX_LENGTH)
    created_at = models.DateTimeField(db_index=True)

    class Meta:
        indexes = [
            models.Index(
                fields=("key_hash", "kind", "created_at"), name="core_attempt_lookup"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.kind} {self.created_at:%Y-%m-%d %H:%M}"
