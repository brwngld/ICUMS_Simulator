"""Demonstration-scoped Opt In/Out (2026-12-16).

A browser bound to a live recording submits Opt In/Out requests that belong to the recording: the
same service as the ordinary submit (``opt_in_out.submit``), with the session stamped on the request,
and a record event in the same transaction. Its Product Group Fee bill hangs off the request, so it
is a demonstration bill too: the ordinary Payments page and bill lookups never list it.
"""
import json as _json

from django.db import transaction
from django.http import JsonResponse
from django.urls import reverse

from hybrid.demonstrations import DemonstrationError
from hybrid.models import DemonstrationEvent

from . import opt_in_out
from .demonstration_mda_boe import _bound_session, _with_retry, demonstration_mda_boe_applies

OPT_SUBMIT_ACTION_CODE = "opt.submitted"


def demonstration_opt_in_out_applies(request):
    return demonstration_mda_boe_applies(request)


def demonstration_opt_requests(request):
    """The requests a bound browser may see: those of every recording of this instructor."""
    from .models import OptInOutRequest

    return OptInOutRequest.all_objects.filter(owner=request.user, demonstration_session__isnull=False)


def delete_demonstration_opt_requests(session):
    """Discard: the recording's requests go, and their bills, items and payments with them."""
    from .models import OptInOutRequest

    return OptInOutRequest.all_objects.filter(demonstration_session=session).delete()


def submit_demonstration_opt_in_out(request):
    def _run():
        from hybrid import demonstrations

        session = _bound_session(request)
        demonstrations.assert_route_authorized("single-window-submit-opt-in-out", "POST")
        try:
            data = _json.loads(request.body or b"{}")
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise DemonstrationError("The request could not be read. Please try again.", "payload_invalid", 400)
        with transaction.atomic():
            try:
                record = opt_in_out.submit(request.user, data, session=session)
            except opt_in_out.OptInOutError as error:
                return JsonResponse({"error": str(error)}, status=400)
            demonstrations.append_record_event(
                request,
                event_type=DemonstrationEvent.EventType.RECORD_CREATED,
                record_kind="opt", record_id=record.pk,
                action_code=OPT_SUBMIT_ACTION_CODE,
                payload={"application_no": record.opt_no, "result_status": "submitted"},
            )
        return JsonResponse({"opt_no": record.opt_no, "url": reverse("single-window-opt-in-out-detail", args=[record.pk])})

    return _with_retry(_run)


OPT_PAY_ACTION_CODE = "opt.paid"


def pay_demonstration_opt_in_out(request, request_id):
    """Pay a recording's Product Group Fee bill, as the instructor's Payments page would for a real one:
    a payment, the bill received, the request approved to 31 December. Only while recording, and only
    for a request of this instructor's recordings; anything else is "not found"."""
    def _run():
        import secrets

        from django.utils import timezone

        from hybrid import demonstrations

        from .models import BoeBill, BoePayment, OptInOutRequest

        _bound_session(request)
        demonstrations.assert_route_authorized("single-window-opt-in-out-demo-pay", "POST")
        with transaction.atomic():
            record = (demonstration_opt_requests(request).select_for_update().filter(pk=request_id).first())
            if record is None:
                raise DemonstrationError("No demonstration Opt In/Out request found.", "opt_not_found", 404)
            bills = list(record.bills.filter(received_at__isnull=True, cancelled_at__isnull=True))
            if record.status == OptInOutRequest.Status.APPROVAL or not bills:
                raise DemonstrationError("This request is already paid.", "already_paid", 400)
            now = timezone.now()
            payment = BoePayment.objects.create(
                reference=f"PAY-{timezone.localtime(now):%y%m%d}-{secrets.randbelow(10 ** 8):08d}",
                owner=request.user, paid_by=request.user, paid_at=now, amount=sum(bill.amount for bill in bills),
            )
            payment.bills.set(bills)
            BoeBill.objects.filter(pk__in=[bill.pk for bill in bills]).update(received_at=now)
            OptInOutRequest.all_objects.filter(pk=record.pk).update(
                status=OptInOutRequest.Status.APPROVAL, approved_at=now, updated_at=now)
            demonstrations.append_record_event(
                request,
                event_type=DemonstrationEvent.EventType.RECORD_UPDATED,
                record_kind="opt", record_id=record.pk,
                action_code=OPT_PAY_ACTION_CODE,
                payload={"application_no": record.opt_no, "result_status": "updated"},
            )
        return JsonResponse({"opt_no": record.opt_no, "status": "AP",
                             "url": reverse("single-window-opt-in-out-detail", args=[record.pk])})

    return _with_retry(_run)
