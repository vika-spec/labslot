from datetime import timedelta

from django.conf import settings
from django.db import connection
from django.utils import timezone

from .models import Profile

USAGE_SQL = """
    SELECT m.name,
           COUNT(b.id) FILTER (WHERE b.cancelled_at IS NULL) AS bookings,
           COUNT(b.id) FILTER (WHERE b.no_show) AS no_shows
    FROM booking_machine m
    LEFT JOIN booking_booking b ON b.machine_id = m.id AND b.start BETWEEN %s AND %s
    GROUP BY m.id, m.name
    ORDER BY bookings DESC, m.name
"""

HOURS_SQL = """
    SELECT EXTRACT(HOUR FROM start AT TIME ZONE %s)::int AS hour, COUNT(*) AS bookings
    FROM booking_booking
    WHERE cancelled_at IS NULL AND start BETWEEN %s AND %s
    GROUP BY hour
    ORDER BY bookings DESC, hour
    LIMIT 5
"""


DAILY_SQL = """
    SELECT to_char(d.day, 'DD Mon') AS label, COUNT(b.id) AS bookings
    FROM generate_series(%s::date - 13, %s::date, interval '1 day') AS d(day)
    LEFT JOIN booking_booking b ON (b.start AT TIME ZONE %s)::date = d.day::date AND b.cancelled_at IS NULL
    GROUP BY d.day
    ORDER BY d.day
"""


def with_share(items):
    peak = max((row["bookings"] for row in items), default=0) or 1
    for row in items:
        row["share"] = round(100 * row["bookings"] / peak)
    return items


def rows(sql, params):
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        columns = [column.name for column in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]


def summary(days):
    now = timezone.now()
    since = now - timedelta(days=days)
    today = timezone.localdate()
    usage = with_share(rows(USAGE_SQL, [since, now]))
    total = sum(row["bookings"] for row in usage)
    no_shows = sum(row["no_shows"] for row in usage)
    return {
        "days": days,
        "signups": Profile.objects.filter(created_at__gte=since).count(),
        "pending": Profile.objects.filter(approved_at=None).count(),
        "total": total,
        "no_show_rate": round(100 * no_shows / (total + no_shows)) if total + no_shows else 0,
        "usage": usage,
        "daily": with_share(rows(DAILY_SQL, [today, today, settings.TIME_ZONE])),
        "busy_hours": with_share(rows(HOURS_SQL, [settings.TIME_ZONE, since, now])),
    }
