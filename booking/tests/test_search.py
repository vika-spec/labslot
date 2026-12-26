from datetime import time, timedelta

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from booking import services
from booking.models import Machine, Maintenance

from .test_booking import make_user


def make(name, **extra):
    return Machine.objects.create(name=name, location="Lab", category="Spectroscopy", opens=time(9), closes=time(17), **extra)


def block(machine, days=1, hours=8):
    start = next(machine.slot_starts(timezone.localdate() + timedelta(days=days)))
    Maintenance.objects.create(machine=machine, start=start, end=start + timedelta(hours=hours), reason="Service")


class Search(TestCase):
    def setUp(self):
        self.user = make_user("asha")
        self.ftir, self.uv = make("FTIR"), make("UV")
        for machine in (self.ftir, self.uv):
            block(machine, days=0, hours=24)
        self.day = timezone.localdate() + timedelta(days=1)

    def first(self):
        return services.earliest_free([self.ftir, self.uv], self.user)

    def test_results_are_in_time_order_across_machines(self):
        block(self.ftir, hours=1)
        found = self.first()
        self.assertEqual([slot["machine"] for slot in found], [self.uv, self.ftir, self.uv])
        self.assertEqual([slot["start"] for slot in found], sorted(slot["start"] for slot in found))

    def test_skips_a_fully_blocked_machine(self):
        block(self.ftir)
        self.assertEqual({slot["machine"] for slot in self.first()}, {self.uv})

    def test_moves_to_the_next_day(self):
        block(self.ftir)
        block(self.uv)
        self.assertEqual(timezone.localdate(self.first()[0]["start"]), self.day + timedelta(days=1))

    def test_nothing_free(self):
        with self.settings(BOOKING_DAYS_AHEAD=0):
            self.assertEqual(self.first(), [])

    def test_booked_slot_is_not_offered(self):
        start = next(self.ftir.slot_starts(self.day))
        services.book(self.user, self.ftir.pk, start)
        self.assertNotIn((start, self.ftir), [(s["start"], s["machine"]) for s in self.first()])

    def test_three_queries_for_any_number_of_machines(self):
        machines = [self.ftir, self.uv] + [make(f"M{n}") for n in range(8)]
        with self.assertNumQueries(3):
            services.slots_for(machines, self.day, self.user)

    def test_home_queries_do_not_grow_with_machines(self):
        self.client.force_login(self.user)

        def count():
            with CaptureQueriesContext(connection) as queries:
                self.assertEqual(self.client.get(reverse("home")).status_code, 200)
            return len(queries)

        before = count()
        for n in range(8):
            make(f"M{n}")
        self.assertEqual(count(), before)

    def test_category_page_offers_slots(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("home"), {"category": "Spectroscopy"})
        self.assertContains(response, "Earliest free in Spectroscopy")
