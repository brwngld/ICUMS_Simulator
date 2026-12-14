"""Paying the tax bills of an accepted BOE.

Payment happens outside the simulator, as it does outside ICUMS. It is training
money: nothing asks for, or stores, a card, bank or mobile money detail. Bills
are paid in full. A payment can be undone, which makes its bills unpaid again.
"""

import re
import secrets

from django.db import transaction
from django.utils import timezone

from .boe_bills import update_bills

MAX_BILLS = 20


class PaymentError(Exception):
    """The payment cannot go through; the message is shown to the person paying."""


def bill_numbers(text):
    """The bill numbers in what was typed, each once, in the order given."""
    return list(dict.fromkeys(re.findall(r"[A-Z0-9-]+", str(text or "").upper())))


def check_bills(owner, numbers):
    """[(number, bill or None, problem)] for the owner's bills; an empty problem means it can be paid."""
    from .models import BoeBill, BoeDeclaration

    # A rate may have replaced a bill since its owner last looked at the BOE.
    for declaration in BoeDeclaration.objects.filter(owner=owner, bills__number__in=numbers).distinct().order_by("pk"):
        update_bills(declaration)
    found = {bill.number: bill for bill in BoeBill.objects.filter(declaration__owner=owner, number__in=numbers)}
    rows = []
    for number in numbers:
        bill = found.get(number)
        if bill is None:
            problem = "You have no bill with this number."
        elif bill.cancelled_at:
            latest = bill.declaration.bills.filter(kind=bill.kind, cancelled_at__isnull=True).first()
            problem = "This bill was cancelled." + (f" Use {latest.number}." if latest else "")
        elif bill.received_at:
            problem = "This bill is already paid."
        else:
            problem = ""
        rows.append((number, bill, problem))
    return rows


def pay_bills(owner, numbers, paid_by):
    """Pay the owner's bills in full, all together or not at all."""
    from .models import BoeBill, BoeDeclaration, BoePayment

    if not numbers:
        raise PaymentError("Enter a bill number.")
    if len(numbers) > MAX_BILLS:
        raise PaymentError(f"Pay up to {MAX_BILLS} bills at a time.")
    with transaction.atomic():
        # Declarations first, as update_bills does, so the two never wait on each other.
        declarations = BoeDeclaration.objects.filter(owner=owner, pk__in=BoeBill.objects.filter(number__in=numbers).values("declaration"))
        list(declarations.select_for_update().order_by("pk"))
        rows = check_bills(owner, numbers)
        problem = next((f"{number}: {problem}" for number, _, problem in rows if problem), "")
        if not problem:
            now = timezone.now()
            bills = [bill for _, bill, _ in rows]
            payment = BoePayment.objects.create(
                reference=f"PAY-{timezone.localtime(now):%y%m%d}-{secrets.randbelow(10 ** 8):08d}",
                owner=owner, paid_by=paid_by, paid_at=now, amount=sum(bill.amount for bill in bills),
            )
            payment.bills.set(bills)
            BoeBill.objects.filter(pk__in=[bill.pk for bill in bills]).update(received_at=now)
            return payment
    # Raised outside the transaction, so a bill replaced by the check stays replaced.
    raise PaymentError(problem)


def undo_payment(payment_id, user, reason):
    """Undo a payment: every bill it paid is unpaid again."""
    from audit.models import AuditEvent

    from .models import BoeBill, BoeDeclaration, BoePayment

    reason = str(reason or "").strip()[:300]
    if not reason:
        raise PaymentError("Enter the reason for undoing this payment.")
    with transaction.atomic():
        list(BoeDeclaration.objects.filter(bills__payments=payment_id).select_for_update(of=("self",)).order_by("pk"))
        payment = BoePayment.objects.select_for_update(of=("self",)).get(pk=payment_id)
        if payment.undone_at:
            raise PaymentError("This payment was already undone.")
        payment.undone_at, payment.undone_by, payment.undo_reason = timezone.now(), user, reason
        payment.save(update_fields=("undone_at", "undone_by", "undo_reason"))
        BoeBill.objects.filter(payments=payment).update(received_at=None)
        AuditEvent.objects.create(
            actor=user, action_code="simulator.payment.undone", target_type="scenarios.BoePayment", target_id=str(payment.pk),
            summary=f"Payment {payment.reference} was undone.", metadata={"reason": reason},
        )
    return payment
