"""Delete the failed admin logins that are older than a day.

Run it once a day from a scheduled job: `python manage.py purge_login_attempts`.
"""

from typing import Any

import structlog
from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.core.admin_lockout import purge_login_attempts

logger = structlog.get_logger(__name__)


class Command(BaseCommand):
    help = "Delete the failed admin logins that are older than a day."

    def handle(self, *args: Any, **options: Any) -> None:
        deleted = purge_login_attempts(now=timezone.now())
        logger.info("login_attempts_purged", deleted=deleted)
