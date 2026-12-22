"""Clone, Amend and Delete inside a demonstration recording (2026-12-22).

These buttons run their ordinary views. While the browser holds a recording,
``recorded_action`` gives the view the session (``request.demonstration_session``),
``own_records`` then finds only this instructor's demonstration records, never
an ordinary one, and ``record_action`` adds the event in the same transaction.
A refused action changes nothing and records nothing.
"""

import functools

from django.contrib import messages
from django.db import transaction
from django.shortcuts import redirect


def recorded_action(route, back):
    """Decorate a view that answers with a page. ``back`` is the screen a refusal returns to."""
    def decorate(view):
        @functools.wraps(view)
        def wrapper(request, *args, **kwargs):
            from hybrid import demonstrations

            from .demonstration_mda_boe import demonstration_mda_boe_applies

            if not demonstration_mda_boe_applies(request):
                return view(request, *args, **kwargs)
            if request.method != "POST":
                request.demonstration_session = demonstrations.resolve_bound_session(request)
                return view(request, *args, **kwargs)
            try:
                request.demonstration_session = demonstrations.require_bound_session(request, require_recording=True)
                demonstrations.assert_route_authorized(route, "POST")
                with transaction.atomic():
                    return view(request, *args, **kwargs)
            except demonstrations.DemonstrationError as error:
                messages.error(request, str(error))
                return redirect(back)
        return wrapper
    return decorate


def recording_session(request):
    return getattr(request, "demonstration_session", None)


def own_records(request, model):
    """The records this request may act on: the instructor's demonstration ones, or the ordinary ones."""
    if recording_session(request) is not None:
        return model.all_objects.filter(owner=request.user, demonstration_session__isnull=False)
    return model.objects.filter(owner=request.user)


def record_action(request, kind, record, action_code, *, created=False, result_status="updated", **payload):
    """Add the event of what the view did; outside a recording, nothing. A delete records it first."""
    if recording_session(request) is None:
        return
    from hybrid import demonstrations
    from hybrid.models import DemonstrationEvent

    types = DemonstrationEvent.EventType
    demonstrations.append_record_event(
        request, event_type=types.RECORD_CREATED if created else types.RECORD_UPDATED,
        record_kind=kind, record_id=record.pk, action_code=action_code,
        payload={"result_status": result_status, **{key: value for key, value in payload.items() if value}},
    )
