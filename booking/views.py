import io
import json
from datetime import date, datetime, timedelta

import segno
from django.conf import settings
from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponse, HttpResponseBadRequest, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from . import jobs, payments, reports, services
from .forms import SignupForm
from .models import Deposit, Machine, Profile, Waitlist


def home(request):
    if not request.user.is_authenticated:
        return render(request, "booking/landing.html", {"machine_count": Machine.objects.filter(is_active=True).count()})

    today = timezone.localdate()
    active = Machine.objects.filter(is_active=True)
    query = request.GET.get("q", "").strip()
    category = request.GET.get("category", "")
    found = active
    if query:
        found = found.filter(Q(name__icontains=query) | Q(location__icontains=query) | Q(description__icontains=query))
    if category:
        found = found.filter(category=category)
    machines = list(found)
    today_slots = services.slots_for(machines, today, request.user)
    for machine in machines:
        slots = today_slots[machine.pk]
        machine.free_today = sum(s["state"] == "free" for s in slots)
        machine.free_percent = round(100 * machine.free_today / len(slots)) if slots else 0

    upcoming = request.user.bookings.filter(cancelled_at=None, end__gte=timezone.now()).select_related("machine")
    return render(
        request,
        "booking/machines.html",
        {
            "machines": machines,
            "earliest": services.earliest_free(machines, request.user) if category else [],
            "categories": active.values_list("category", flat=True).distinct().order_by("category"),
            "category": category,
            "query": query,
            "next_booking": upcoming.first(),
            "upcoming_count": upcoming.count(),
            "waiting_count": Waitlist.objects.filter(user=request.user, start__gt=timezone.now()).count(),
            "machine_count": active.count(),
            "approved": services.is_approved(request.user),
            "needs_deposit": services.needs_deposit(request.user),
        },
    )


def signup(request):
    form = SignupForm(request.POST or None)
    if form.is_valid():
        with transaction.atomic():
            user = form.save()
            Profile.objects.create(user=user)
            jobs.sync_contact(user)
            jobs.emit("student.signed_up", {"email": user.email, "name": user.first_name})
        login(request, user)
        return redirect("home")
    return render(request, "registration/signup.html", {"form": form})


@login_required
def machine_day(request, pk):
    machine = get_object_or_404(Machine, pk=pk, is_active=True)
    today, last = timezone.localdate(), services.last_bookable_date()
    try:
        day = date.fromisoformat(request.GET.get("date", ""))
    except ValueError:
        day = today
    day = min(max(day, today), last)
    slots = services.day_slots(machine, day, request.user)
    return render(
        request,
        "booking/day.html",
        {
            "machine": machine,
            "day": day,
            "slots": slots,
            "free_count": sum(s["state"] == "free" for s in slots),
            "dates": [today + timedelta(days=n) for n in range((last - today).days + 1)],
        },
    )


def slot_action(request, pk, action, success):
    try:
        start = datetime.fromisoformat(request.POST.get("start", ""))
    except ValueError:
        return HttpResponseBadRequest("Invalid slot.")
    if timezone.is_naive(start):
        return HttpResponseBadRequest("Invalid slot.")
    try:
        action(request.user, pk, start)
        messages.success(request, success)
    except services.BookingError as error:
        messages.error(request, str(error))
    return redirect(f"/machines/{pk}/?date={timezone.localdate(start)}")


@login_required
@require_POST
def book(request, pk):
    return slot_action(request, pk, services.book, "Slot booked.")


@login_required
@require_POST
def wait(request, pk):
    return slot_action(request, pk, services.join_waitlist, "Added to the waitlist. We will email you if you get it.")


@login_required
def my_bookings(request):
    upcoming = request.user.bookings.filter(cancelled_at=None, end__gte=timezone.now()).select_related("machine")
    now = timezone.now()
    waiting = Waitlist.objects.filter(user=request.user, start__gt=now).select_related("machine").order_by("start")
    return render(request, "booking/mine.html", {"bookings": upcoming, "waiting": waiting, "now": now})


@login_required
@require_POST
def cancel(request, pk):
    try:
        services.cancel(request.user, pk)
        messages.success(request, "Booking cancelled.")
    except services.BookingError as error:
        messages.error(request, str(error))
    return redirect("my_bookings")


@login_required
@require_POST
def leave_waitlist(request, pk):
    Waitlist.objects.filter(pk=pk, user=request.user).delete()
    messages.success(request, "Removed from the waitlist.")
    return redirect("my_bookings")


@login_required
def profile(request):
    history = (
        request.user.bookings.filter(Q(end__lt=timezone.now()) | Q(cancelled_at__isnull=False))
        .select_related("machine")
        .order_by("-start")[:20]
    )
    return render(
        request,
        "booking/profile.html",
        {
            "history": history,
            "approved": services.is_approved(request.user),
            "deposit": Deposit.objects.filter(user=request.user).first(),
        },
    )


@staff_member_required
def approvals(request):
    if not request.user.has_perm("booking.change_profile"):
        return HttpResponseForbidden("You cannot approve accounts.")
    pending = Profile.objects.filter(approved_at=None).select_related("user").order_by("created_at")
    if request.method == "POST":
        services.approve(get_object_or_404(pending, pk=request.POST.get("profile")))
        messages.success(request, "Account approved.")
        return redirect("approvals")
    return render(request, "booking/approvals.html", {"pending": pending})


def checkin_url(machine):
    token = signing.TimestampSigner(salt="checkin").sign(machine.checkin_code)
    return f"{settings.SITE_URL}/checkin/{token}/"


@login_required
def checkin(request, token):
    try:
        code = signing.TimestampSigner(salt="checkin").unsign(token, max_age=settings.CHECKIN_TOKEN_SECONDS)
    except signing.BadSignature:
        messages.error(request, "That QR code has expired. Scan the current one on the machine screen.")
        return redirect("my_bookings")
    machine = get_object_or_404(Machine, checkin_code=code)
    if request.method == "POST":
        try:
            services.check_in(request.user, machine)
            messages.success(request, "Checked in.")
        except services.BookingError as error:
            messages.error(request, str(error))
        return redirect("my_bookings")
    return render(request, "booking/checkin.html", {"machine": machine})


@staff_member_required
def qr(request, pk):
    machine = get_object_or_404(Machine, pk=pk)
    image = io.BytesIO()
    segno.make(checkin_url(machine)).save(image, kind="svg", scale=10)
    return HttpResponse(image.getvalue(), content_type="image/svg+xml")


@staff_member_required
def kiosk(request, pk):
    return render(request, "booking/kiosk.html", {"machine": get_object_or_404(Machine, pk=pk)})


@staff_member_required
def report(request):
    return render(request, "booking/report.html", reports.summary(30))


@login_required
def deposit(request):
    if not services.needs_deposit(request.user):
        return redirect("home")
    try:
        pending = payments.pending_deposit(request.user)
    except OSError:
        messages.error(request, "The payment service is unavailable. Try again shortly.")
        return redirect("home")
    return render(
        request,
        "booking/deposit.html",
        {"deposit": pending, "key_id": settings.RAZORPAY_KEY_ID, "rupees": pending.amount / 100},
    )


@login_required
@require_POST
def deposit_callback(request):
    order_id = request.POST.get("razorpay_order_id", "")
    payment_id = request.POST.get("razorpay_payment_id", "")
    signature = request.POST.get("razorpay_signature", "")
    if not payments.valid_signature(f"{order_id}|{payment_id}".encode(), signature, settings.RAZORPAY_KEY_SECRET):
        return HttpResponseForbidden("Invalid signature.")
    if not Deposit.objects.filter(user=request.user, order_id=order_id).exists():
        return HttpResponseForbidden("This order belongs to another account.")
    payments.mark_paid(order_id, payment_id, user=request.user)
    messages.success(request, "Deposit received.")
    return redirect("home")


@csrf_exempt
@require_POST
def razorpay_webhook(request):
    signature = request.headers.get("X-Razorpay-Signature", "")
    if not payments.valid_signature(request.body, signature, settings.RAZORPAY_WEBHOOK_SECRET):
        return HttpResponseForbidden("Invalid signature.")
    try:
        event = json.loads(request.body)
        if event["event"] == "order.paid":
            order = event["payload"]["order"]["entity"]
            payment_id = event["payload"]["payment"]["entity"]["id"]
            payments.mark_paid(order["id"], payment_id, amount__lte=int(order["amount_paid"]))
    except (KeyError, TypeError, ValueError):
        return HttpResponseBadRequest("Invalid payload.")
    return HttpResponse("ok")
