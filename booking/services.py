import heapq
from collections import defaultdict
from datetime import timedelta
from itertools import islice

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from . import jobs
from .models import Booking, Deposit, Machine, Maintenance, Profile, Waitlist

GRACE = timedelta(minutes=10)


class BookingError(Exception):
    pass


def is_approved(user):
    return user.is_staff or Profile.objects.filter(user=user, approved_at__isnull=False).exists()


def needs_deposit(user):
    if not settings.RAZORPAY_KEY_ID or user.is_staff:
        return False
    return not Deposit.objects.filter(user=user, paid_at__isnull=False, refunded_at=None).exists()


def last_bookable_date():
    return timezone.localdate() + timedelta(days=settings.BOOKING_DAYS_AHEAD)


def describe(booking):
    return f"{booking.machine.name}, {timezone.localtime(booking.start):%a %d %b at %H:%M}"


@transaction.atomic
def approve(profile):
    updated = Profile.objects.filter(pk=profile.pk, approved_at=None).update(approved_at=timezone.now())
    if updated:
        jobs.email(
            profile.user,
            "Your LabSlot account is approved",
            f"You can now book machines: {settings.SITE_URL}\n\n"
            "Scan the QR code on the machine within 10 minutes of your slot, or the slot is released.",
            key=f"welcome:{profile.pk}",
        )
        jobs.emit("student.approved", {"email": profile.user.email}, key=f"approved:{profile.pk}")


def slots_for(machines, date, user):
    starts = {machine.pk: list(machine.slot_starts(date)) for machine in machines}
    steps = {machine.pk: timedelta(minutes=machine.slot_minutes) for machine in machines}
    every = [start for found in starts.values() for start in found]
    if not every:
        return {pk: [] for pk in starts}
    first = min(every)
    last = max(found[-1] + steps[pk] for pk, found in starts.items() if found)

    bookings, blocks, waiting = defaultdict(list), defaultdict(list), defaultdict(set)
    for booking in Booking.objects.filter(machine__in=machines, cancelled_at=None, start__lt=last, end__gt=first):
        bookings[booking.machine_id].append(booking)
    for block in Maintenance.objects.filter(machine__in=machines, start__lt=last, end__gt=first):
        blocks[block.machine_id].append(block)
    for pk, start in Waitlist.objects.filter(machine__in=machines, user=user, start__in=every).values_list(
        "machine_id", "start"
    ):
        waiting[pk].add(start)
    now = timezone.now()

    def state(pk, start):
        end = start + steps[pk]
        booking = next((b for b in bookings[pk] if b.start < end and b.end > start), None)
        if booking:
            if booking.user_id == user.id:
                return "mine"
            return "waiting" if start in waiting[pk] else "booked"
        if any(m.start < end and m.end > start for m in blocks[pk]):
            return "maintenance"
        return "free" if end - now > GRACE else "past"

    return {
        pk: [{"start": start, "state": state(pk, start), "upcoming": start > now} for start in found]
        for pk, found in starts.items()
    }


def day_slots(machine, date, user):
    return slots_for([machine], date, user)[machine.pk]


def earliest_free(machines, user, limit=3):
    day, found = timezone.localdate(), []
    while day <= last_bookable_date() and len(found) < limit:
        slots = slots_for(machines, day, user)
        streams = [
            [(slot["start"], machine.name, machine) for slot in slots[machine.pk] if slot["state"] == "free"]
            for machine in machines
        ]
        found += islice(heapq.merge(*streams), limit - len(found))
        day += timedelta(days=1)
    return [{"start": start, "machine": machine} for start, _, machine in found]


def slot_state(machine, start, user):
    date = timezone.localdate(start)
    if date > last_bookable_date() or start not in machine.slot_starts(date):
        raise BookingError("That is not a bookable slot.")
    return next(s["state"] for s in day_slots(machine, date, user) if s["start"] == start)


def active_machine(machine_id):
    machine = Machine.objects.filter(pk=machine_id, is_active=True).first()
    if machine is None:
        raise BookingError("This machine is not available.")
    return machine


@transaction.atomic
def book(user, machine_id, start):
    get_user_model().objects.select_for_update().get(pk=user.pk)
    if not is_approved(user):
        raise BookingError("Your account is waiting for approval.")
    if needs_deposit(user):
        raise BookingError("Pay the refundable deposit before booking.")

    machine = active_machine(machine_id)
    if slot_state(machine, start, user) != "free":
        raise BookingError("That slot is no longer free. Please pick another.")

    date = timezone.localdate(start)
    week_start = date - timedelta(days=date.weekday())
    used = Booking.objects.filter(
        Q(cancelled_at=None) | Q(no_show=True),
        user=user,
        machine=machine,
        start__date__gte=week_start,
        start__date__lt=week_start + timedelta(days=7),
    ).count()
    if used >= machine.weekly_limit:
        raise BookingError(f"Weekly limit of {machine.weekly_limit} reached for this machine.")

    try:
        with transaction.atomic():
            booking = Booking.objects.create(
                machine=machine,
                user=user,
                start=start,
                end=start + timedelta(minutes=machine.slot_minutes),
            )
    except IntegrityError:
        raise BookingError("Someone just took that slot. Please pick another.")

    Waitlist.objects.filter(user=user, machine=machine, start=start).delete()
    jobs.email(user, "Booking confirmed", f"Confirmed: {describe(booking)}\n{settings.SITE_URL}/bookings/")
    return booking


@transaction.atomic
def join_waitlist(user, machine_id, start):
    machine = active_machine(machine_id)
    if not is_approved(user):
        raise BookingError("Your account is waiting for approval.")
    if start <= timezone.now() or slot_state(machine, start, user) not in {"booked", "waiting"}:
        raise BookingError("You can only wait for a booked, upcoming slot.")
    Waitlist.objects.get_or_create(user=user, machine=machine, start=start)


def promote(machine, start):
    for entry in Waitlist.objects.filter(machine=machine, start=start).select_related("user"):
        try:
            return book(entry.user, machine.pk, start)
        except BookingError:
            continue


@transaction.atomic
def release(booking, no_show=False):
    target = Booking.objects.filter(pk=booking.pk, cancelled_at=None)
    if no_show:
        target = target.filter(checked_in_at=None)
    updated = target.update(cancelled_at=timezone.now(), no_show=no_show)
    if updated:
        if no_show:
            jobs.email(booking.user, "Slot released", f"You did not check in: {describe(booking)}")
        if booking.start > timezone.now():
            promote(booking.machine, booking.start)
    return bool(updated)


def cancel(user, booking_id):
    booking = Booking.objects.filter(pk=booking_id, user=user, start__gt=timezone.now()).first()
    if booking is None or not release(booking):
        raise BookingError("This booking cannot be cancelled.")


@transaction.atomic
def cancel_by_staff(booking):
    if Booking.objects.filter(pk=booking.pk, cancelled_at=None).update(cancelled_at=timezone.now()):
        Waitlist.objects.filter(machine=booking.machine, start=booking.start).delete()
        jobs.email(booking.user, "Booking cancelled by staff", f"Cancelled: {describe(booking)}")


def check_in(user, machine):
    now = timezone.now()
    updated = Booking.objects.filter(
        Q(start__gt=now - GRACE) | Q(created_at__gt=now - GRACE),
        user=user,
        machine=machine,
        cancelled_at=None,
        start__lte=now + GRACE,
        end__gt=now,
    ).update(checked_in_at=now)
    if not updated:
        raise BookingError("No booking is open for check-in on this machine right now.")


def release_no_shows():
    now = timezone.now()
    late = Booking.objects.filter(
        cancelled_at=None,
        checked_in_at=None,
        start__lte=now - GRACE,
        created_at__lte=now - GRACE,
        end__gt=now,
    ).select_related("machine", "user")
    for booking in late:
        release(booking, no_show=True)
