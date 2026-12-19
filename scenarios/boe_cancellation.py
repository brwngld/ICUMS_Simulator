"""Cancellation requests for an assessed BOE (Bernard, 2026-12-18).

The declarant asks from the BOE's Summary tab (Cancellation Request, then the
Register Cancellation pop-up). While the request waits, the BOE leaves Search
BOE for Search Cancellation Request. The instructor, standing in for Customs,
approves or rejects it on the Customs desk:

- approved: the BOE becomes CA - Cancelled and its bills are cancelled, so it
  is no longer tracked, though it still shows in Search BOE;
- rejected: the BOE goes back to Search BOE as it was.

Either way the Customs Response keeps the trail: "Cancellation Received" with
the declarant's reason, then "Cancelled / Approved Cancellation" or
"Cancellation Rejected / Rejected Cancellation" with Customs' remarks.
"""

from django.db import transaction
from django.utils import timezone

# ICUMS's Cancellation Code list (cancelReasonCd), from Bernard on 2026-12-19.
# (code, name) pairs; the pop-up offers "CODE, Name".
CANCELLATION_CODES: list[tuple[str, str]] = [
    ("00", "Change CL Plan or Regime"),
    ("01", "Double Declaration"),
    ("02", "Change of Customs Office"),
    ("03", "Return"),
    ("04", "Abolition"),
    ("05", "Revocation of L/C"),
    ("06", "Postpone/Withhold Shipment"),
    ("99", "Others"),
]

RECEIVED_PROCESS = "Cancellation Received"
APPROVED_PROCESS, APPROVED_ACTION = "Cancelled", "Approved Cancellation"
REJECTED_PROCESS, REJECTED_ACTION = "Cancellation Rejected", "Rejected Cancellation"


class CancellationError(ValueError):
    pass


def open_request(declaration):
    """The request waiting for Customs, or None."""
    return declaration.cancellations.filter(approved__isnull=True).first()


def can_request(declaration):
    """Cancellation Request is offered once the BOE is submitted (2026-12-19), paid or not, until it is cancelled or a request waits."""
    from .models import BoeDeclaration

    return (declaration.status in (BoeDeclaration.Status.SUBMITTED, BoeDeclaration.Status.ASSESSED, BoeDeclaration.Status.ACCEPTED)
            and open_request(declaration) is None)


def request_cancellation(declaration, user, code, reason):
    from .models import BoeCancellationRequest, BoeDeclaration, BoeStageEvent

    code, reason = str(code or "").strip().upper(), str(reason or "").strip()
    if code not in dict(CANCELLATION_CODES):
        raise CancellationError("Select the Cancellation Code.")
    if not reason:
        raise CancellationError("Enter the Reason for Cancellation.")
    with transaction.atomic():
        declaration = BoeDeclaration.objects.select_for_update().get(pk=declaration.pk)
        if not can_request(declaration):
            raise CancellationError("This declaration can't be cancelled now.")
        request = BoeCancellationRequest.objects.create(
            declaration=declaration, code=code, reason=reason[:5000], requested_by=user)
        BoeStageEvent.objects.create(declaration=declaration, process=RECEIVED_PROCESS, remarks=request.reason, created_by=user)
    return request


def decide(declaration, user, approve, remarks=""):
    """Customs' answer to the waiting request. Approval cancels the BOE and its bills."""
    from .models import BoeDeclaration, BoeStageEvent

    remarks = str(remarks or "").strip()[:5000]
    with transaction.atomic():
        declaration = BoeDeclaration.objects.select_for_update().get(pk=declaration.pk)
        request = open_request(declaration)
        if request is None:
            raise CancellationError("This declaration has no cancellation request waiting.")
        now = timezone.now()
        request.approved, request.decision_remarks, request.decided_by, request.decided_at = bool(approve), remarks, user, now
        request.save(update_fields=("approved", "decision_remarks", "decided_by", "decided_at"))
        if approve:
            declaration.bills.filter(cancelled_at__isnull=True).update(cancelled_at=now)
            declaration.status = BoeDeclaration.Status.CANCELLED
            declaration.save(update_fields=("status", "updated_at"))
            BoeStageEvent.objects.create(declaration=declaration, process=APPROVED_PROCESS, name=APPROVED_ACTION, remarks=remarks, created_by=user)
        else:
            BoeStageEvent.objects.create(declaration=declaration, process=REJECTED_PROCESS, name=REJECTED_ACTION, remarks=remarks, created_by=user)
    return request
