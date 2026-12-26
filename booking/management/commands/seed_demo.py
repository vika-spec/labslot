from datetime import time, timedelta
from random import Random

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from booking.models import Booking, Machine, Maintenance, Profile

MACHINES = [
    ("UV-Vis Spectrophotometer", "Spectroscopy", "Chemistry Lab", "Absorbance of liquid samples", 60),
    ("FTIR Spectrometer", "Spectroscopy", "Chemistry Lab", "Identify functional groups", 60),
    ("HPLC System", "Chromatography", "Analytical Lab", "Separate and measure mixtures", 120),
    ("GC-MS", "Chromatography", "Analytical Lab", "Volatile compound analysis", 120),
    ("3D Printer", "Fabrication", "Workshop", "Print prototypes in PLA", 120),
    ("Laser Cutter", "Fabrication", "Workshop", "Cut acrylic and plywood", 30),
    ("GPU Workstation", "Computing", "AI Lab", "Model training and inference", 120),
    ("Oscilloscope", "Electronics", "Electronics Lab", "Inspect electrical signals", 60),
    ("Washing Machine A", "Hostel", "Hostel Block A", "Laundry, ground floor", 60),
    ("Washing Machine B", "Hostel", "Hostel Block B", "Laundry, first floor", 60),
]

USERS = [
    ("staff@demo.local", "Lab Staff", True, True),
    ("student@demo.local", "Demo Student", False, True),
    ("friend@demo.local", "Second Student", False, True),
    ("new@demo.local", "New Student", False, False),
]


class Command(BaseCommand):
    help = "Create sample machines, accounts and bookings."

    def add_arguments(self, parser):
        parser.add_argument("--password", required=True, help="Password for the demo accounts")

    @transaction.atomic
    def handle(self, *args, password, **options):
        User = get_user_model()
        if User.objects.filter(username__endswith="@demo.local").exists():
            self.stdout.write("Demo data already exists.")
            return

        machines = [
            Machine.objects.get_or_create(
                name=name,
                defaults={
                    "category": category,
                    "location": location,
                    "description": description,
                    "slot_minutes": minutes,
                    "opens": time(8),
                    "closes": time(22),
                },
            )[0]
            for name, category, location, description, minutes in MACHINES
        ]

        users = {}
        for email, name, staff, approved in USERS:
            user = User.objects.create_user(email, email=email, password=password, first_name=name)
            user.is_staff = user.is_superuser = staff
            user.save()
            Profile.objects.create(user=user, approved_at=timezone.now() if approved else None)
            users[email] = user

        student, friend = users["student@demo.local"], users["friend@demo.local"]
        today = timezone.localdate()

        def add(machine, user, day, index, **extra):
            start = list(machine.slot_starts(today + timedelta(days=day)))[index]
            end = start + timedelta(minutes=machine.slot_minutes)
            if not Booking.objects.filter(machine=machine, start=start, cancelled_at=None).exists():
                Booking.objects.create(machine=machine, user=user, start=start, end=end, **extra)

        random = Random(7)
        for number, machine in enumerate(machines):
            slot_count = len(list(machine.slot_starts(today)))
            for day in range(-13, 0):
                for index in random.sample(range(slot_count), random.randint(0, 3)):
                    missed = random.random() < 0.12
                    outcome = (
                        {"cancelled_at": timezone.now(), "no_show": True} if missed else {"checked_in_at": timezone.now()}
                    )
                    add(machine, random.choice([student, friend]), day, index, **outcome)
            add(machine, friend, 1, number % 4 + 1)
        add(machines[0], student, 1, 4)
        add(machines[6], student, 2, 2)

        start = list(machines[3].slot_starts(today + timedelta(days=1)))[4]
        Maintenance.objects.create(machine=machines[3], start=start, end=start + timedelta(hours=4), reason="Calibration")
        self.stdout.write(f"Demo accounts: {', '.join(users)}")
