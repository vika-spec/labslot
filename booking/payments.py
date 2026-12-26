import base64
import hashlib
import hmac
import json

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from .jobs import post_json
from .models import Deposit


@transaction.atomic
def pending_deposit(user):
    get_user_model().objects.select_for_update().get(pk=user.pk)
    deposit = Deposit.objects.filter(user=user).first() or Deposit(user=user, amount=settings.DEPOSIT_PAISE)
    if deposit.is_held or (deposit.order_id and not deposit.paid_at):
        return deposit

    credentials = base64.b64encode(f"{settings.RAZORPAY_KEY_ID}:{settings.RAZORPAY_KEY_SECRET}".encode()).decode()
    order = json.loads(
        post_json(
            "https://api.razorpay.com/v1/orders",
            {"amount": settings.DEPOSIT_PAISE, "currency": "INR", "receipt": f"deposit-{user.pk}"},
            {"Authorization": f"Basic {credentials}"},
        )
    )
    deposit.order_id, deposit.amount = order["id"], settings.DEPOSIT_PAISE
    deposit.payment_id, deposit.paid_at, deposit.refunded_at = "", None, None
    deposit.save()
    return deposit


def valid_signature(message, signature, secret):
    if not secret:
        return False
    expected = hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected.encode(), signature.encode())


def mark_paid(order_id, payment_id, **conditions):
    Deposit.objects.filter(order_id=order_id, paid_at=None, **conditions).update(
        paid_at=timezone.now(), payment_id=payment_id
    )
