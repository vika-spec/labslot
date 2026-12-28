from datetime import timedelta
from unittest.mock import patch

from django.core import mail
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from booking import jobs
from booking.models import Booking
from booking.views import checkin_url

from .test_booking import make_machine, make_user


class Email(TestCase):
    @override_settings(BREVO_API_KEY="key", DEFAULT_FROM_EMAIL="lab@example.com")
    @patch("booking.jobs.post_json")
    def test_uses_the_api_when_a_key_is_set(self, post_json):
        jobs.send_email("asha@example.com", "Hi", "Body")
        url, data, headers = post_json.call_args.args
        self.assertEqual(url, "https://api.brevo.com/v3/smtp/email")
        self.assertEqual(data["to"], [{"email": "asha@example.com"}])
        self.assertEqual(data["sender"]["email"], "lab@example.com")
        self.assertEqual(headers, {"api-key": "key"})

    @override_settings(BREVO_API_KEY="")
    @patch("booking.jobs.post_json")
    def test_falls_back_to_django_mail(self, post_json):
        jobs.send_email("asha@example.com", "Hi", "Body")
        post_json.assert_not_called()
        self.assertEqual(len(mail.outbox), 1)


class Overlap(TestCase):
    def setUp(self):
        self.machine = make_machine()
        self.user = make_user("asha")
        self.start = timezone.now() + timedelta(days=1)
        self.booking = self.create(0)

    def create(self, minutes):
        start = self.start + timedelta(minutes=minutes)
        return Booking.objects.create(machine=self.machine, user=self.user, start=start, end=start + timedelta(hours=1))

    def test_overlapping_interval_is_rejected_by_the_database(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.create(30)

    def test_back_to_back_and_cancelled_bookings_are_allowed(self):
        self.create(60)
        Booking.objects.filter(pk=self.booking.pk).update(cancelled_at=timezone.now())
        self.create(30 - 60)


class CheckinCode(TestCase):
    def setUp(self):
        self.machine = make_machine()
        self.client.force_login(make_user("asha"))
        self.path = checkin_url(self.machine).split("localhost:8000")[-1]

    def test_fresh_code_opens_the_page(self):
        self.assertContains(self.client.get(self.path), self.machine.name)

    def test_expired_code_is_refused(self):
        with override_settings(CHECKIN_TOKEN_SECONDS=-1):
            self.assertRedirects(self.client.get(self.path), reverse("my_bookings"))

    def test_permanent_code_no_longer_works(self):
        response = self.client.get(f"/checkin/{self.machine.checkin_code}/")
        self.assertRedirects(response, reverse("my_bookings"))
