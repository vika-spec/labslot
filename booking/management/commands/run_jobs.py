import logging
import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections

from booking.schedule import tick


class Command(BaseCommand):
    help = "Send queued emails and syncs, reminders, reports and release no-shows."

    def add_arguments(self, parser):
        parser.add_argument("--loop", action="store_true")

    def handle(self, *args, loop, **options):
        while True:
            close_old_connections()
            try:
                tick()
            except Exception:
                if not loop:
                    raise
                logging.exception("Worker tick failed")
            if not loop:
                return
            time.sleep(30)
