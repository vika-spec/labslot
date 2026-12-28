import json
import logging
import urllib.error
import urllib.request
from datetime import timedelta

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone

from .models import Job

logger = logging.getLogger(__name__)
LEASE = timedelta(minutes=5)


def enqueue(kind, key=None, **payload):
    if key:
        Job.objects.get_or_create(key=key, defaults={"kind": kind, "payload": payload})
    else:
        Job.objects.create(kind=kind, payload=payload)


def email(user, subject, body, key=None):
    if user.email:
        enqueue("email", key, to=user.email, subject=subject, body=body)


def sync_contact(user):
    if settings.HUBSPOT_TOKEN:
        enqueue("crm", f"crm:{user.pk}", email=user.email, name=user.get_full_name())


def emit(event, data, key=None):
    if settings.AUTOMATION_WEBHOOK_URL:
        enqueue("webhook", key, event=event, data=data)


def post_json(url, data, headers):
    request = urllib.request.Request(
        url, json.dumps(data).encode(), {"Content-Type": "application/json", **headers}, method="POST"
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        return response.read()


def send_email(to, subject, body):
    if not settings.BREVO_API_KEY:
        send_mail(subject, body, None, [to])
        return
    post_json(
        "https://api.brevo.com/v3/smtp/email",
        {
            "sender": {"name": "LabSlot", "email": settings.DEFAULT_FROM_EMAIL},
            "to": [{"email": to}],
            "subject": subject,
            "textContent": body,
        },
        {"api-key": settings.BREVO_API_KEY},
    )


def create_contact(email, name):
    try:
        post_json(
            "https://api.hubapi.com/crm/v3/objects/contacts",
            {"properties": {"email": email, "firstname": name}},
            {"Authorization": f"Bearer {settings.HUBSPOT_TOKEN}"},
        )
    except urllib.error.HTTPError as error:
        if error.code != 409:
            raise


def send_webhook(event, data):
    post_json(
        settings.AUTOMATION_WEBHOOK_URL,
        {"event": event, "data": data},
        {"X-Webhook-Secret": settings.AUTOMATION_WEBHOOK_SECRET},
    )


HANDLERS = {"email": send_email, "crm": create_contact, "webhook": send_webhook}


@transaction.atomic
def claim_next():
    job = (
        Job.objects.select_for_update(skip_locked=True)
        .filter(done_at=None, attempts__lt=Job.MAX_ATTEMPTS, run_after__lte=timezone.now())
        .order_by("run_after")
        .first()
    )
    if job:
        job.attempts += 1
        job.run_after = timezone.now() + LEASE
        job.save(update_fields=["attempts", "run_after"])
    return job


def run_next():
    job = claim_next()
    if job is None:
        return False
    try:
        HANDLERS[job.kind](**job.payload)
    except Exception as error:
        job.last_error = repr(error)[:500]
        job.run_after = timezone.now() + timedelta(minutes=2**job.attempts)
        logger.warning("Job %s failed: %s", job.pk, job.last_error)
    else:
        job.done_at, job.last_error = timezone.now(), ""
    job.save(update_fields=["done_at", "run_after", "last_error"])
    return True
