# LabSlot

Booking and onboarding system for shared college machines. Django and PostgreSQL.

## Features

- Sign-up with staff approval and welcome email
- Live slot grid showing what is free, with a waitlist that auto-assigns released slots
- QR check-in at the machine; unused slots are released after 10 minutes
- Weekly limit per user, maintenance windows, admin panel and usage report
- Email confirmations, reminders and weekly report through a retrying job queue
- Optional Razorpay refundable deposit, HubSpot contacts and Make/n8n webhooks

## Run

```bash
cp .env.example .env               # set SECRET_KEY
docker compose up --build
docker compose exec web python manage.py seed_demo --password 'choose-one'
```

This creates sample machines and the accounts `staff@demo.local`, `student@demo.local`, `friend@demo.local`
and `new@demo.local` (awaiting approval). Use it for local demos only.
For real use, run `createsuperuser` instead.
Without email settings, messages are printed in the `worker` logs.

## Test

```bash
docker compose run --rm -e DEBUG=1 web python manage.py test
```

## Integrations

Each one is off until its variables in `.env` are set.

| Integration | Setup |
|---|---|
| Email | Any SMTP account: `EMAIL_HOST`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD` |
| HubSpot | Service key with `crm.objects.contacts.write`: `HUBSPOT_TOKEN` |
| Make / n8n | Create a webhook trigger, set `AUTOMATION_WEBHOOK_URL`, and check the `X-Webhook-Secret` header there |
| Razorpay | Test mode keys. Add a webhook for `order.paid` pointing to `https://<host>/webhooks/razorpay/` |

Events sent to Make / n8n: `student.signed_up`, `student.approved`, `weekly.report`.

## Design

- A partial unique constraint stops two active bookings for one slot.
- `book()` locks the user row, so parallel requests cannot pass the weekly limit.
- Emails and syncs are saved as jobs in the same transaction as the change, then retried with backoff. Delivery is at least once.
- Payment webhooks are signature-checked and safe to replay.

## Deploy

Run the image as a web service and a second copy with `python manage.py run_jobs --loop`, both against one PostgreSQL database.
Set `ALLOWED_HOSTS`, `SITE_URL=https://<host>`, `HTTPS=1` and the `DB_*` variables.

## Free demo hosting

Render web service (Docker) with a Neon database. Set `RUN_WORKER=1` to run the job worker in the same
container and `PGSSLMODE=require` for Neon. The worker pauses while the free service sleeps, and Render
free services cannot send SMTP email.

## Limits

- A photographed QR code allows check-in from elsewhere.
- Sign-up does not verify email ownership; staff approval is the gate.
- Keep a machine's slot length fixed once it has bookings.
