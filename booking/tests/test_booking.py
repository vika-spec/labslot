import hashlib
import hmac
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import time, timedelta
from io import StringIO
from threading import Barrier
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth.models import User
from django.core import mail
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import connection
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from booking import jobs, schedule, services
from booking.models import Booking, Deposit, Job, Machine, Maintenance, Profile, Waitlist
from booking.views import checkin_url


def make_machine(**extra):
    return Machine.objects.create(name="UV-Vis", location="Lab 1", opens=time(9), closes=time(17), **extra)


def make_user(name, approved=True):
    user = User.objects.create_user(name, email=f"{name}@example.com")
    Profile.objects.create(user=user, approved_at=timezone.now() if approved else None)
    return user


def tomorrow_slot(machine, index=0):
    return list(machine.slot_starts(timezone.localdate() + timedelta(days=1)))[index]


def running_booking(machine, user, minutes_ago=20):
    start = timezone.now() - timedelta(minutes=minutes_ago)
    booking = Booking.objects.create(machine=machine, user=user, start=start, end=start + timedelta(hours=1))
    Booking.objects.filter(pk=booking.pk).update(created_at=start)
    return booking


class BookingRules(TestCase):
    def setUp(self):
        self.machine = make_machine(weekly_limit=1)
        self.user = make_user("asha")
        self.other = make_user("ravi")
        self.start = tomorrow_slot(self.machine)

    def test_taken_slot_is_refused(self):
        services.book(self.user, self.machine.pk, self.start)
        with self.assertRaises(services.BookingError):
            services.book(self.other, self.machine.pk, self.start)

    def test_unapproved_user_cannot_book(self):
        with self.assertRaisesMessage(services.BookingError, "approval"):
            services.book(make_user("new", approved=False), self.machine.pk, self.start)

    def test_weekly_limit(self):
        services.book(self.user, self.machine.pk, self.start)
        with self.assertRaisesMessage(services.BookingError, "Weekly limit"):
            services.book(self.user, self.machine.pk, tomorrow_slot(self.machine, 1))

    def test_time_outside_the_grid_is_refused(self):
        with self.assertRaises(services.BookingError):
            services.book(self.user, self.machine.pk, self.start + timedelta(minutes=7))

    def test_cancellation_gives_slot_to_first_in_waitlist(self):
        booking = services.book(self.user, self.machine.pk, self.start)
        services.join_waitlist(self.other, self.machine.pk, self.start)
        services.cancel(self.user, booking.pk)
        self.assertTrue(Booking.objects.filter(user=self.other, cancelled_at=None).exists())
        self.assertFalse(Waitlist.objects.exists())

    def test_cannot_cancel_someone_elses_booking(self):
        booking = services.book(self.user, self.machine.pk, self.start)
        with self.assertRaises(services.BookingError):
            services.cancel(self.other, booking.pk)

    def test_no_show_is_released(self):
        booking = running_booking(self.machine, self.user)
        services.release_no_shows()
        booking.refresh_from_db()
        self.assertTrue(booking.no_show)
        self.assertIsNotNone(booking.cancelled_at)

    def test_checked_in_booking_is_kept(self):
        booking = running_booking(self.machine, self.user, minutes_ago=5)
        services.check_in(self.user, self.machine)
        earlier = timezone.now() - timedelta(minutes=20)
        Booking.objects.filter(pk=booking.pk).update(start=earlier, created_at=earlier)
        services.release_no_shows()
        booking.refresh_from_db()
        self.assertIsNone(booking.cancelled_at)

    def test_check_in_wins_over_a_stale_no_show_release(self):
        booking = running_booking(self.machine, self.user, minutes_ago=5)
        services.check_in(self.user, self.machine)
        self.assertFalse(services.release(booking, no_show=True))
        booking.refresh_from_db()
        self.assertIsNone(booking.cancelled_at)

    def test_late_check_in_is_refused(self):
        running_booking(self.machine, self.user, minutes_ago=11)
        with self.assertRaises(services.BookingError):
            services.check_in(self.user, self.machine)

    def test_walk_in_gets_the_full_check_in_window(self):
        booking = running_booking(self.machine, self.user, minutes_ago=30)
        Booking.objects.filter(pk=booking.pk).update(created_at=timezone.now())
        services.check_in(self.user, self.machine)

    def test_maintenance_and_bookings_do_not_overlap(self):
        block = Maintenance(
            machine=self.machine, start=self.start, end=self.start + timedelta(hours=1), reason="Service"
        )
        block.save()
        with self.assertRaises(services.BookingError):
            services.book(self.user, self.machine.pk, self.start)
        block.delete()
        services.book(self.user, self.machine.pk, self.start)
        with self.assertRaises(ValidationError):
            block.full_clean()


class Automation(TestCase):
    def setUp(self):
        self.machine = make_machine()
        self.user = make_user("asha")

    def test_approval_sends_one_welcome_email(self):
        profile = make_user("new", approved=False).profile
        services.approve(profile)
        services.approve(profile)
        while jobs.run_next():
            pass
        self.assertEqual(len(mail.outbox), 1)

    def test_reminder_is_queued_once(self):
        start = timezone.now() + timedelta(minutes=30)
        Booking.objects.create(machine=self.machine, user=self.user, start=start, end=start + timedelta(hours=1))
        schedule.send_reminders()
        schedule.send_reminders()
        self.assertEqual(Job.objects.count(), 1)

    def test_job_is_leased_while_it_runs(self):
        jobs.email(self.user, "Hi", "Body")
        self.assertIsNotNone(jobs.claim_next())
        self.assertIsNone(jobs.claim_next())
        Job.objects.update(run_after=timezone.now())
        self.assertTrue(jobs.run_next())
        self.assertEqual(Job.objects.get().status, "done")

    def test_failed_job_is_recorded_and_backed_off(self):
        jobs.email(self.user, "Hi", "Body")
        with patch("booking.jobs.send_mail", side_effect=OSError("down")):
            self.assertTrue(jobs.run_next())
            self.assertFalse(jobs.run_next())
        job = Job.objects.get()
        self.assertEqual((job.attempts, job.status), (1, "pending"))
        self.assertIn("down", job.last_error)


@override_settings(RAZORPAY_KEY_ID="key", RAZORPAY_WEBHOOK_SECRET="secret")
class Payments(TestCase):
    def setUp(self):
        self.user = make_user("asha")
        self.deposit = Deposit.objects.create(user=self.user, order_id="order_1", amount=20000)

    def post(self, signature=None, amount=20000):
        body = json.dumps(
            {
                "event": "order.paid",
                "payload": {
                    "order": {"entity": {"id": "order_1", "amount_paid": amount}},
                    "payment": {"entity": {"id": "pay_1"}},
                },
            }
        ).encode()
        signature = signature or hmac.new(b"secret", body, hashlib.sha256).hexdigest()
        return self.client.post(
            reverse("razorpay_webhook"), body, content_type="application/json", HTTP_X_RAZORPAY_SIGNATURE=signature
        )

    def test_forged_webhook_is_rejected(self):
        self.assertEqual(self.post("forged").status_code, 403)
        self.assertTrue(services.needs_deposit(self.user))

    def test_underpaid_order_is_ignored(self):
        self.post(amount=100)
        self.assertTrue(services.needs_deposit(self.user))

    @override_settings(RAZORPAY_KEY_SECRET="key-secret")
    def test_callback_for_another_users_order_is_rejected(self):
        self.client.force_login(make_user("ravi"))
        signature = hmac.new(b"key-secret", b"order_1|pay_1", hashlib.sha256).hexdigest()
        response = self.client.post(
            reverse("deposit_callback"),
            {"razorpay_order_id": "order_1", "razorpay_payment_id": "pay_1", "razorpay_signature": signature},
        )
        self.assertEqual(response.status_code, 403)
        self.assertTrue(services.needs_deposit(self.user))

    def test_replayed_webhook_changes_nothing(self):
        self.post()
        self.deposit.refresh_from_db()
        first_paid = self.deposit.paid_at
        self.assertEqual(self.post().status_code, 200)
        self.deposit.refresh_from_db()
        self.assertEqual(self.deposit.paid_at, first_paid)
        self.assertFalse(services.needs_deposit(self.user))


class Pages(TestCase):
    def test_signup_to_staff_report(self):
        machine = make_machine()
        self.client.post(
            "/signup/",
            {"full_name": "Asha", "email": "Asha@Example.com", "password1": "s3cure-pass!", "password2": "s3cure-pass!"},
        )
        user = User.objects.get(username="asha@example.com")
        services.approve(user.profile)
        start = tomorrow_slot(machine)
        self.client.post(reverse("book", args=[machine.pk]), {"start": start.isoformat()})
        self.assertEqual(Booking.objects.count(), 1)
        for url in ["/", f"/machines/{machine.pk}/", "/bookings/", checkin_url(machine)[len(settings.SITE_URL):]]:
            self.assertEqual(self.client.get(url).status_code, 200, url)

        self.client.force_login(User.objects.create_superuser("boss", "boss@example.com", "x"))
        admin_pages = [f"/admin/booking/{m}/" for m in ["profile", "machine", "booking", "deposit", "job", "maintenance"]]
        for url in ["/staff/report/", f"/staff/machines/{machine.pk}/qr/", f"/staff/machines/{machine.pk}/checkin/", *admin_pages]:
            self.assertEqual(self.client.get(url).status_code, 200, url)
        booking = Booking.objects.get()
        self.client.post("/admin/booking/booking/", {"action": "cancel", "_selected_action": [booking.pk]})
        booking.refresh_from_db()
        self.assertIsNotNone(booking.cancelled_at)


class ConcurrentBooking(TransactionTestCase):
    def test_100_requests_for_one_slot_give_one_booking(self):
        machine = make_machine()
        users = User.objects.bulk_create(User(username=f"user{i}") for i in range(100))
        Profile.objects.bulk_create(Profile(user=user, approved_at=timezone.now()) for user in users)
        start = tomorrow_slot(machine)
        workers = 20
        barrier = Barrier(workers)

        def attempt(batch):
            barrier.wait()
            won = 0
            try:
                for user in batch:
                    try:
                        services.book(user, machine.pk, start)
                        won += 1
                    except services.BookingError:
                        pass
            finally:
                connection.close()
            return won

        with ThreadPoolExecutor(workers) as pool:
            winners = sum(pool.map(attempt, [users[i::workers] for i in range(workers)]))

        self.assertEqual(winners, 1)
        self.assertEqual(Booking.objects.count(), 1)


class Screens(TestCase):
    def setUp(self):
        call_command("seed_demo", password="Demo-pass-123", stdout=StringIO())
        self.client.login(username="student@demo.local", password="Demo-pass-123")

    def test_search_and_category_filter(self):
        names = lambda query: [m.name for m in self.client.get("/", query).context["machines"]]
        self.assertEqual(names({"q": "laser"}), ["Laser Cutter"])
        self.assertEqual(len(names({"category": "Hostel"})), 2)

    def test_student_pages(self):
        for url in ["/profile/", "/bookings/", "/password/change/"]:
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_only_staff_can_approve(self):
        pending = Profile.objects.get(user__username="new@demo.local")
        self.assertEqual(self.client.post("/staff/approvals/", {"profile": pending.pk}).status_code, 302)
        pending.refresh_from_db()
        self.assertIsNone(pending.approved_at)

        self.client.login(username="staff@demo.local", password="Demo-pass-123")
        self.client.post("/staff/approvals/", {"profile": pending.pk})
        pending.refresh_from_db()
        self.assertIsNotNone(pending.approved_at)

    def test_password_reset_sends_link(self):
        self.client.logout()
        self.client.post("/password/reset/", {"email": "student@demo.local"})
        self.assertIn("/password/reset/", mail.outbox[0].body)
