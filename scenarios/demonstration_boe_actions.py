"""What a declarant does to a submitted BOE, inside a demonstration recording (2026-12-22).

Accept, Objection, Cancellation Request and Simple Amendment run their ordinary
views. While the browser holds a recording, ``recorded_boe_action`` lets a view
reach only a BOE of this instructor's own recordings, never an ordinary one,
and adds a record event, in the same transaction, when the view changed
something. A refused action (a missing remark, a BOE already accepted) changes
nothing and records nothing.
"""

import functools

from django.contrib import messages
from django.db import transaction
from django.shortcuts import redirect

#: The event of each Simple Amendment button (``boe-amendment-action``'s ``action``).
AMENDMENT_ACTION_CODES = {
    "submit": "boe.amendment_submitted",
    "resubmit": "boe.amendment_started",
    "delete": "boe.amendment_deleted",
}


def _demonstration_boe(request, kwargs):
    """This instructor's demonstration BOE the address names, by its own id or its amendment's."""
    from .models import BoeAmendment, BoeDeclaration

    boes = BoeDeclaration.all_objects.filter(owner=request.user, demonstration_session__isnull=False)
    if "amendment_id" in kwargs:
        return boes.filter(pk__in=BoeAmendment.objects.filter(pk=kwargs["amendment_id"]).values("declaration_id")).first()
    return boes.filter(pk=kwargs["declaration_id"]).first()


def _state(boe_id):
    """What these actions change on a BOE, to tell a done action from a refused one."""
    from .models import BoeDeclaration

    boe = BoeDeclaration.all_objects.get(pk=boe_id)
    return (boe.status, boe.version, boe.objections.count(), boe.cancellations.count(),
            tuple(boe.amendments.order_by("pk").values_list("pk", "status")))


def _wants_json(request):
    return request.content_type == "application/json" or "application/json" in request.headers.get("Accept", "")


def recorded_boe_action(route, action_code="", result_status="updated"):
    """Decorate a BOE view so a recording can own what it does. ``action_code`` may be left out when
    the address names the action (``AMENDMENT_ACTION_CODES``)."""
    def decorate(view):
        @functools.wraps(view)
        def wrapper(request, *args, **kwargs):
            from .demonstration_mda_boe import demonstration_mda_boe_applies

            if not demonstration_mda_boe_applies(request):
                return view(request, *args, **kwargs)
            return _record(request, view, args, kwargs, route, action_code, result_status)
        return wrapper
    return decorate


def _record(request, view, args, kwargs, route, action_code, result_status):
    from hybrid import demonstrations
    from hybrid.models import DemonstrationEvent

    from .demonstration_mda_boe import _bound_session, _with_retry

    code = action_code or AMENDMENT_ACTION_CODES.get(kwargs.get("action"), "")

    def _run():
        _bound_session(request)
        demonstrations.assert_route_authorized(route, "POST")
        boe = _demonstration_boe(request, kwargs)
        if boe is None:
            raise demonstrations.DemonstrationError("No demonstration BOE found.", "boe_not_found", 404)
        with transaction.atomic():
            before = _state(boe.pk)
            response = view(request, *args, **kwargs)
            # Saving a draft amendment changes only its form, so its answer says whether it was kept.
            done = response.status_code == 200 if route == "boe-amendment-save" else _state(boe.pk) != before
            if done and code:
                demonstrations.append_record_event(
                    request, event_type=DemonstrationEvent.EventType.RECORD_UPDATED,
                    record_kind="boe", record_id=boe.pk, action_code=code,
                    payload={"job_no": boe.job_no,
                             "result_status": "submitted" if code == "boe.amendment_submitted" else result_status},
                )
        return response

    def _framed_refusal(error):
        # A form post answers with a page: say why there, as the ordinary views do.
        messages.error(request, str(error))
        return redirect("search-boe-declaration")

    if _wants_json(request):
        return _with_retry(_run)
    try:
        return _run()
    except demonstrations.DemonstrationError as error:
        return _framed_refusal(error)
