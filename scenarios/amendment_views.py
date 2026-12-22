"""Create / Search Simple Amendment, Create Post Entry, and the Simple Amendment form (2026-12-19).

Simple Amendment works end to end (scenarios/boe_amendment.py); Post Entry has
its search pages only, until its process is built.
"""

import json

from django.contrib import messages
from django.db.models.functions import Coalesce
from django.http import Http404
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views.decorators.http import require_POST

from core.admin_dashboard import render_student_page

from . import boe_amendment
from .demonstration_boe_actions import recorded_boe_action
from .models import BoeAmendment, BoeDeclaration, CustomsRegime
from .views import (
    CANCEL_SEARCH_CL_PLANS, DECLARATION_SEARCH_STATUSES, _boe_declaration_context, _effective_owner,
    boe_search_filters, filter_boes, simulator_access_required,
)



def _regimes():
    return list(CustomsRegime.objects.filter(is_active=True).values_list("code", "name"))


def _regime_name(code):
    return CustomsRegime.objects.filter(code=code).values_list("name", flat=True).first() or "" if code else ""


def _date_filter(records, filters, field):
    if filters.get("date_from"):
        records = records.filter(**{f"{field}__date__gte": filters["date_from"]})
    if filters.get("date_to"):
        records = records.filter(**{f"{field}__date__lte": filters["date_to"]})
    return records


@simulator_access_required
def declaration_create(request, create_kind):
    """Create Simple Amendment / Create Post Entry Declaration: the learner's submitted BOEs to choose from."""
    titles = {"simple-amendment": "Simple Amendment Request", "post-entry": "Post Entry Request"}
    page_titles = {"simple-amendment": "Create Simple Amendment", "post-entry": "Create Post Entry Declaration"}
    filters = boe_search_filters(request)
    records = (BoeDeclaration.objects.filter(owner=_effective_owner(request)).exclude(status=BoeDeclaration.Status.DRAFT)
               .select_related("ucr").prefetch_related("stage_events").order_by("-submitted_at", "-pk"))
    records = _date_filter(filter_boes(records, filters), filters, "submitted_at")
    records = list(records)
    for record in records:
        record.impossible = boe_amendment.impossible_reason(record) if create_kind == "simple-amendment" else ""
    return render_student_page(request, "scenarios/declaration_create.html", {
        "page_title": page_titles[create_kind],
        "section_title": titles[create_kind],
        "create_kind": create_kind,
        "records": records,
        "filters": filters,
        "regime_name": _regime_name(filters["regime"]),
        "boe_regimes": _regimes(),
    })


def simple_amendment_search_context(request):
    """Search Simple Amendment: the learner's Simple Amendments, newest first."""
    filters = boe_search_filters(request)
    rows = (BoeAmendment.objects.filter(declaration__owner=_effective_owner(request))
            .select_related("declaration__ucr", "declaration__owner").prefetch_related("declaration__amendments")
            .order_by("-created_at", "-pk"))
    rows = filter_boes(rows, filters, prefix="declaration__")
    rows = _date_filter(rows.annotate(relevant_date=Coalesce("submitted_at", "created_at")), filters, "relevant_date")
    rows = list(rows)
    for row in rows:
        row.cl_plan = str((row.declaration.form_data or {}).get("clearance_plan") or "DPM")
        row.status_code = boe_amendment.search_status(row.declaration, row)
    if filters["status"]:
        rows = [row for row in rows if row.status_code == filters["status"]]
    return {"amendments": rows, "amendment_search": True, "filters": filters, "status_options": DECLARATION_SEARCH_STATUSES}


@simulator_access_required
@require_POST
@recorded_boe_action("boe-amendment-start", "boe.amendment_started")
def amendment_start(request, declaration_id):
    """"create" on Create Simple Amendment: open the BOE's draft amendment."""
    declaration = get_object_or_404(BoeDeclaration, pk=declaration_id, owner=request.user)
    try:
        amendment = boe_amendment.start(declaration, request.user)
    except boe_amendment.AmendmentError as error:
        messages.error(request, str(error))
        return redirect("create-simple-amendment")
    return redirect("boe-amendment", declaration_id=declaration.pk, amendment_id=amendment.pk)


def _own_amendment(request, amendment_id):
    return get_object_or_404(BoeAmendment.objects.select_related("declaration"), pk=amendment_id, declaration__owner=request.user)


@simulator_access_required
def amendment_page(request, declaration_id, amendment_id):
    """The Simple Amendment form: the BOE as amended, read only but for the items' HS, description and weights."""
    amendment = _own_amendment(request, amendment_id)
    if amendment.declaration_id != declaration_id:
        raise Http404
    declaration = get_object_or_404(BoeDeclaration.objects.select_related("ucr", "idf__consignment_application"),
                                    pk=declaration_id, owner=request.user)
    declaration.form_data = amendment.form_data  # shown, never saved: the BOE keeps its own form until Customs approves
    context = _boe_declaration_context(declaration)
    context.update({
        "amendment": amendment,
        "amendment_editable": amendment.status == BoeAmendment.Status.DRAFT,
        "can_request_cancellation": False,
    })
    return render_student_page(request, "scenarios/boe_declaration.html", context)


@simulator_access_required
@require_POST
@recorded_boe_action("boe-amendment-save", "boe.amendment_saved", "saved")
def amendment_save(request, amendment_id):
    amendment = _own_amendment(request, amendment_id)
    try:
        payload = json.loads(request.body or b"{}")
    except ValueError:
        payload = {}
    try:
        boe_amendment.save(amendment, payload if isinstance(payload, dict) else {})
    except boe_amendment.AmendmentError as error:
        return JsonResponse({"error": str(error)}, status=400)
    return JsonResponse({"ok": True})


@simulator_access_required
@require_POST
@recorded_boe_action("boe-amendment-action")
def amendment_action(request, amendment_id, action):
    """Submit, Re-Submit or Delete, from Search Simple Amendment or the form."""
    amendment = _own_amendment(request, amendment_id)
    search = reverse("search-simple-amendment")
    try:
        if action == "submit":
            boe_amendment.submit(amendment, request.user)
            messages.success(request, f"The Simple Amendment of {amendment.declaration.job_no} was submitted (Ver. {amendment.version}).")
        elif action == "resubmit":
            draft = boe_amendment.resubmit(amendment, request.user)
            return redirect("boe-amendment", declaration_id=draft.declaration_id, amendment_id=draft.pk)
        elif action == "delete":
            boe_amendment.delete(amendment)
            messages.success(request, "The draft Simple Amendment was deleted.")
    except boe_amendment.AmendmentError as error:
        messages.error(request, str(error))
    return redirect(search)


@simulator_access_required
@require_POST
def amendment_compute_tax(request, amendment_id):
    """The Tax tab's Compute Tax on a draft Simple Amendment: the duty on the amended form."""
    from assessment.service import boe_tax_figures

    amendment = _own_amendment(request, amendment_id)
    return JsonResponse({"tax": boe_tax_figures(amendment.form_data)})
