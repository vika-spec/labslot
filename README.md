# LabSlot

**Automated laboratory booking and resource management system** built with Django and PostgreSQL.

LabSlot replaces informal booking of shared college laboratory machines with a structured workflow: students register, staff approve accounts, students reserve available slots, and QR-based check-in helps release unused reservations.

## Screenshots

### Landing page

![LabSlot landing page](screenshots/landing-desktop.webp)

### Machine availability and booking

![LabSlot machine slots](screenshots/slots-desktop.webp)

## Features

- Student sign-up with staff approval and welcome email
- Live machine availability and slot booking
- Waitlist with automatic assignment when a slot is released
- QR-code check-in; unused slots are released after 10 minutes
- Weekly booking limits, maintenance windows, admin panel and usage reports
- Email confirmations, reminders and weekly reports through a retrying job queue
- Optional Razorpay refundable deposit, HubSpot contact sync and Make/n8n webhooks

## Tech stack

- **Backend:** Python, Django
- **Database:** PostgreSQL
- **Frontend:** Django templates, HTML, CSS and JavaScript
- **Deployment:** Docker / Docker Compose
- **Integrations:** SMTP, Razorpay, HubSpot, Make and n8n

## Architecture

LabSlot separates the web application from background job processing:

- The **web service** handles pages, authentication, booking rules and check-in.
- The **worker** processes queued emails, reminders, reports and external integrations.
- Both services use the same PostgreSQL database.

This keeps slower external operations, such as email delivery, from blocking normal booking requests.

## Automated workflow

1. A student creates an account.
2. A staff member approves the account.
3. The student selects a machine, date and available slot.
4. The system confirms the booking and queues relevant notifications.
5. The student checks in by scanning the machine's QR code.
6. If the student does not check in within the allowed 10-minute window, the booking is released and the waitlist can be processed.

## Engineering highlights

- A partial unique constraint prevents duplicate active bookings for the same machine and start time.
- `book()` locks the user row so concurrent requests cannot both pass the weekly booking limit.
- Emails and sync operations are recorded as jobs in the same transaction as the associated change, then retried with backoff. Delivery is at least once.
- Payment webhooks are signature-checked and designed to be safe to replay.

## Getting started

### Requirements

- Docker Desktop / Docker Engine
- Docker Compose

### Run locally

```bash
cp .env.example .env
```

Set a Django `SECRET_KEY` in `.env`, then start the services:

```bash
docker compose up --build
```

In another terminal, create demo data:

```bash
docker compose exec web python manage.py seed_demo --password 'choose-one'
```

This creates sample machines and the following demo accounts:

- `staff@demo.local`
- `student@demo.local`
- `friend@demo.local`
- `new@demo.local` (awaiting approval)

Use these accounts for local demonstrations only. For a real deployment, create an administrator with:

```bash
docker compose exec web python manage.py createsuperuser
```

If email settings are not configured, messages are printed in the `worker` logs.

## Tests

Run the test suite with:

```bash
docker compose run --rm -e DEBUG=1 web python manage.py test
```

The project currently has **26 tests passing against PostgreSQL** (as reported during local development).

## Optional integrations

Each integration is disabled until its corresponding variables are configured in `.env`.

| Integration | Configuration |
|---|---|
| Email | `EMAIL_HOST`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD` |
| HubSpot | Service key with `crm.objects.contacts.write`; set `HUBSPOT_TOKEN` |
| Make / n8n | Set `AUTOMATION_WEBHOOK_URL`; verify the `X-Webhook-Secret` header in the webhook workflow |
| Razorpay | Configure test-mode keys and add an `order.paid` webhook pointing to `https://<host>/webhooks/razorpay/` |

Events sent to Make / n8n include `student.signed_up`, `student.approved` and `weekly.report`.

## Deployment

Run the Docker image as a web service and run a second copy with:

```bash
python manage.py run_jobs --loop
```

Both processes must use the same PostgreSQL database. Configure `ALLOWED_HOSTS`, `SITE_URL`, `HTTPS=1` and the relevant `DB_*` variables for the deployment environment.

### Free demo hosting

A possible demo setup is a Render Docker web service with a Neon PostgreSQL database. Configure `PGSSLMODE=require` for Neon. `RUN_WORKER=1` can run the worker in the same container for a small demo, but the worker pauses while a free web service sleeps. Render free services may also restrict outbound SMTP, so use a supported email API/provider for production email delivery.

## Known limitations

- A photographed static QR code can be used to attempt check-in from another location.
- Sign-up does not verify email ownership; staff approval is the account gate.
- The booking constraint prevents duplicate active bookings at the same machine and start time; it should not be described as full protection against every possible overlapping time interval.
- Keep a machine's slot length fixed once it has bookings.
- Optional third-party integrations should be tested with their real provider accounts before production use.

## Future improvements

- Dynamic, short-lived QR codes to reduce QR-code replay.
- Stronger interval-overlap protection for bookings.
- Production monitoring and integration health checks.
