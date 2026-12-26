from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.utils import timezone

from . import jobs, reports, services
from .models import Booking


def send_reminders():
    now = timezone.now()
    due = Booking.objects.filter(
        cancelled_at=None, start__gt=now, start__lte=now + timedelta(hours=1)
    ).select_related("machine", "user")
    for booking in due:
        jobs.email(
            booking.user,
            "Your slot starts soon",
            f"{services.describe(booking)}\nScan the QR code at the machine to check in.",
            key=f"reminder:{booking.pk}",
        )


def weekly_report():
    year, week, _ = timezone.localdate().isocalendar()
    key = f"report:{year}-{week}"
    data = reports.summary(7)
    jobs.emit("weekly.report", data, key=key)
    body = f"Sign-ups: {data['signups']}\nAwaiting approval: {data['pending']}\n" + "\n".join(
        f"{row['name']}: {row['bookings']} bookings, {row['no_shows']} no-shows" for row in data["usage"]
    )
    for user in get_user_model().objects.filter(is_staff=True, is_active=True):
        jobs.email(user, "LabSlot weekly report", f"{body}\n{settings.SITE_URL}/staff/report/", key=f"{key}:{user.pk}")


def tick():
    services.release_no_shows()
    send_reminders()
    weekly_report()
    while jobs.run_next():
        pass
