import secrets
from datetime import datetime, timedelta

from django.conf import settings
from django.contrib.postgres.constraints import ExclusionConstraint
from django.contrib.postgres.fields import DateTimeRangeField, RangeOperators
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone

def new_checkin_code():
    return secrets.token_urlsafe(12)

class Profile(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="profile")
    created_at = models.DateTimeField(auto_now_add=True)
    approved_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return self.user.get_full_name() or self.user.username

class Machine(models.Model):
    name = models.CharField(max_length=100, unique=True)
    location = models.CharField(max_length=100)
    category = models.CharField(max_length=50, default="General")
    description = models.CharField(max_length=200, blank=True)
    opens = models.TimeField()
    closes = models.TimeField()
    slot_minutes = models.PositiveIntegerField(default=60, validators=[MinValueValidator(15)])
    weekly_limit = models.PositiveIntegerField(default=3, help_text="Bookings per user per week")
    is_active = models.BooleanField(default=True)
    checkin_code = models.CharField(max_length=32, default=new_checkin_code, unique=True, editable=False)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.CheckConstraint(condition=models.Q(closes__gt=models.F("opens")), name="closes_after_opens"),
            models.CheckConstraint(condition=models.Q(slot_minutes__gte=15), name="slot_at_least_15_minutes"),
        ]

    def __str__(self):
        return self.name

    def slot_starts(self, date):
        current = timezone.make_aware(datetime.combine(date, self.opens))
        end = timezone.make_aware(datetime.combine(date, self.closes))
        step = timedelta(minutes=self.slot_minutes)
        while current + step <= end:
            yield current
            current += step

class TsTzRange(models.Func):
    function = "TSTZRANGE"
    output_field = DateTimeRangeField()


class Booking(models.Model):
    machine = models.ForeignKey(Machine, on_delete=models.PROTECT, related_name="bookings")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="bookings")
    start = models.DateTimeField()
    end = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
    checked_in_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    no_show = models.BooleanField(default=False)

    class Meta:
        ordering = ["start"]
        constraints = [
            models.UniqueConstraint(
                fields=["machine", "start"],
                condition=models.Q(cancelled_at__isnull=True),
                name="one_active_booking_per_slot",
            ),
            ExclusionConstraint(
                name="no_overlapping_active_bookings",
                expressions=[
                    ("machine", RangeOperators.EQUAL),
                    (TsTzRange("start", "end"), RangeOperators.OVERLAPS),
                ],
                condition=models.Q(cancelled_at__isnull=True),
            ),
        ]

    def __str__(self):
        return f"{self.machine} | {timezone.localtime(self.start):%d %b %H:%M}"

class Waitlist(models.Model):
    machine = models.ForeignKey(Machine, on_delete=models.CASCADE)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    start = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "pk"]
        constraints = [models.UniqueConstraint(fields=["machine", "start", "user"], name="one_waitlist_entry")]

class Maintenance(models.Model):
    machine = models.ForeignKey(Machine, on_delete=models.CASCADE, related_name="maintenance")
    start = models.DateTimeField()
    end = models.DateTimeField()
    reason = models.CharField(max_length=200)

    class Meta:
        verbose_name_plural = "maintenance"

    def __str__(self):
        return f"{self.machine}: {self.reason}"

    def clean(self):
        if not (self.machine_id and self.start and self.end):
            return
        if self.end <= self.start:
            raise ValidationError("End must be after start.")
        clashes = Booking.objects.filter(
            machine=self.machine_id, cancelled_at=None, start__lt=self.end, end__gt=self.start
        ).count()
        if clashes:
            raise ValidationError(f"{clashes} active booking(s) fall in this window. Cancel them first.")

class Deposit(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="deposit")
    order_id = models.CharField(max_length=64, unique=True, null=True, blank=True)
    payment_id = models.CharField(max_length=64, blank=True)
    amount = models.PositiveIntegerField(help_text="In paise")
    paid_at = models.DateTimeField(null=True, blank=True)
    refunded_at = models.DateTimeField(null=True, blank=True)

    @property
    def is_held(self):
        return bool(self.paid_at and not self.refunded_at)

class Job(models.Model):
    MAX_ATTEMPTS = 5

    kind = models.CharField(max_length=20)
    payload = models.JSONField()
    key = models.CharField(max_length=100, unique=True, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    run_after = models.DateTimeField(default=timezone.now)
    done_at = models.DateTimeField(null=True, blank=True)
    attempts = models.PositiveIntegerField(default=0)
    last_error = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["run_after"], condition=models.Q(done_at=None), name="pending_jobs")]

    @property
    def status(self):
        if self.done_at:
            return "done"
        return "failed" if self.attempts >= self.MAX_ATTEMPTS else "pending"
