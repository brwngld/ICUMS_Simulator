"""Simple Amendment of a submitted BOE (2026-12-19).

The declarant may amend a submitted BOE when Customs has sent a Correction
Query, or, with no query, while the BOE is still with the classification
officer (accepted, Register Classification Result not yet recorded). Only the
items' HS, Item Description, Gross Weight and Net Weight change, with a
Modification Request Remark saying why. Submitting adds 1 to the BOE's Ver. and
records "Simple Amendment Received"; the instructor, as Customs, approves it
(the BOE takes the changes) or rejects it. scenarios/customs_process.py keeps
the steps that follow.
"""

import copy

from django.db import transaction
from django.utils import timezone

from .vehicle import VEHICLE_KEYS
from .customs_process import (
    AMENDMENT_RECEIVED, APPROVE_ACTION, CLASSIFICATION_STEP, REJECT_ACTION, VERIFIED, process_state,
)

#: The item fields a Simple Amendment may change: these and the Vehicle Information.
ITEM_FIELDS = ("hs_code", "description", "gross_weight", "net_weight", *VEHICLE_KEYS)


class AmendmentError(ValueError):
    pass


def open_amendment(declaration):
    """The draft or submitted amendment, or None."""
    return declaration.amendments.filter(status__in=("draft", "submitted")).first()


def impossible_reason(declaration):
    """Why this BOE can't be amended now, or "" when it can."""
    if declaration.status != declaration.Status.SUBMITTED:
        if declaration.status == declaration.Status.DRAFT:
            return "This declaration has not been submitted. Correct it and submit it instead."
        return "This declaration has been assessed, so it can't be changed by a Simple Amendment."
    state = process_state(declaration)
    if state["amendment_waiting"]:
        return "A Simple Amendment for this declaration is waiting for Customs."
    if state["query_open"]:
        return ""
    if CLASSIFICATION_STEP in state["done"]:
        return ("Customs has started checking this declaration. A Simple Amendment can be made only "
                "when Customs sends a Correction Query.")
    return ""


def start(declaration, user):
    """Open the BOE's draft amendment, making one from the BOE if there is none."""
    from .models import BoeAmendment, BoeDeclaration

    with transaction.atomic():
        declaration = BoeDeclaration.objects.select_for_update().get(pk=declaration.pk)
        amendment = open_amendment(declaration)
        if amendment and amendment.status == BoeAmendment.Status.DRAFT:
            return amendment
        reason = impossible_reason(declaration)
        if reason:
            raise AmendmentError(reason)
        return BoeAmendment.objects.create(
            declaration=declaration, form_data=copy.deepcopy(declaration.form_data or {}), created_by=user)


def resubmit(amendment, user):
    """Re-Submit a rejected amendment: a new draft that starts from it."""
    from .models import BoeAmendment, BoeDeclaration

    if amendment.status != BoeAmendment.Status.REJECTED:
        raise AmendmentError("Only a rejected Simple Amendment can be submitted again.")
    with transaction.atomic():
        declaration = BoeDeclaration.objects.select_for_update().get(pk=amendment.declaration_id)
        if open_amendment(declaration):
            raise AmendmentError("This declaration already has a Simple Amendment in progress.")
        reason = impossible_reason(declaration)
        if reason:
            raise AmendmentError(reason)
        return BoeAmendment.objects.create(
            declaration=declaration, form_data=copy.deepcopy(amendment.form_data), remark=amendment.remark, created_by=user)


def save(amendment, payload):
    """Save the remark, or one item's amended fields, on a draft."""
    if amendment.status != amendment.Status.DRAFT:
        raise AmendmentError("This Simple Amendment has been submitted and can no longer be changed.")
    section = payload.get("section")
    if section == "remark":
        amendment.remark = str(payload.get("remark") or "").strip()[:5000]
        amendment.save(update_fields=("remark",))
        return
    if section != "item":
        raise AmendmentError("Only the items and the Modification Request Remark can be amended.")
    items = (amendment.form_data or {}).get("items") or []
    index = payload.get("index")
    if not isinstance(index, int) or not 0 <= index < len(items) or not isinstance(items[index], dict):
        raise AmendmentError("That item is not on this declaration.")
    fields = payload.get("fields") or {}
    for name in ITEM_FIELDS:
        if name in fields:
            items[index][name] = str(fields.get(name) or "").strip()
    if not items[index].get("hs_code") or not items[index].get("description"):
        raise AmendmentError("Enter the item's HS and Item Description.")
    amendment.save(update_fields=("form_data",))


def submit(amendment, user):
    from .models import BoeDeclaration, BoeStageEvent

    if not amendment.remark.strip():
        raise AmendmentError("Enter the Modification Request Remark on the General tab.")
    with transaction.atomic():
        declaration = BoeDeclaration.objects.select_for_update().get(pk=amendment.declaration_id)
        amendment.refresh_from_db()
        if amendment.status != amendment.Status.DRAFT:
            raise AmendmentError("This Simple Amendment has already been submitted.")
        reason = impossible_reason(declaration)
        if reason:
            raise AmendmentError(reason)
        declaration.version += 1
        declaration.save(update_fields=("version",))
        amendment.status, amendment.version, amendment.submitted_at = amendment.Status.SUBMITTED, declaration.version, timezone.now()
        amendment.save(update_fields=("status", "version", "submitted_at"))
        BoeStageEvent.objects.create(declaration=declaration, process=AMENDMENT_RECEIVED, name=AMENDMENT_RECEIVED, created_by=user)
    return amendment


def delete(amendment):
    if amendment.status != amendment.Status.DRAFT:
        raise AmendmentError("Only a draft Simple Amendment can be deleted.")
    amendment.delete()


def changes(amendment):
    """Each changed item field, for Customs: (item no., field, before, after)."""
    from .vehicle import VEHICLE_FIELDS

    labels = {"hs_code": "HS", "description": "Item Description", "gross_weight": "Gross Weight(Kgs)", "net_weight": "Net Weight(Kgs)"}
    for key, label, coded in VEHICLE_FIELDS:
        labels[key] = label
        if coded:
            labels[f"{key}_name"] = f"{label} (name)"
    before = (amendment.declaration.form_data or {}).get("items") or []
    after = (amendment.form_data or {}).get("items") or []
    rows = []
    for index, item in enumerate(after):
        old = before[index] if index < len(before) and isinstance(before[index], dict) else {}
        for name in ITEM_FIELDS:
            if isinstance(item, dict) and str(item.get(name) or "") != str(old.get(name) or ""):
                rows.append({"item": f"{index + 1:04d}", "field": labels[name], "before": old.get(name) or "", "after": item.get(name) or ""})
    return rows


def decide(declaration, user, approve, remarks=""):
    """Customs' answer. Approval copies the amended item fields onto the BOE."""
    from .models import BoeAmendment, BoeDeclaration, BoeStageEvent

    remarks = str(remarks or "").strip()[:5000]
    with transaction.atomic():
        declaration = BoeDeclaration.objects.select_for_update().get(pk=declaration.pk)
        amendment = declaration.amendments.filter(status=BoeAmendment.Status.SUBMITTED).first()
        if amendment is None:
            raise AmendmentError("This declaration has no Simple Amendment waiting.")
        amendment.status = BoeAmendment.Status.APPROVED if approve else BoeAmendment.Status.REJECTED
        amendment.decision_remarks, amendment.decided_by, amendment.decided_at = remarks, user, timezone.now()
        amendment.save(update_fields=("status", "decision_remarks", "decided_by", "decided_at"))
        if approve:
            data = declaration.form_data or {}
            items = data.get("items") or []
            for index, item in enumerate((amendment.form_data or {}).get("items") or []):
                if index < len(items) and isinstance(items[index], dict) and isinstance(item, dict):
                    for name in ITEM_FIELDS:
                        items[index][name] = item.get(name, items[index].get(name))
            declaration.form_data = {**data, "items": items}
            declaration.save(update_fields=("form_data",))
        BoeStageEvent.objects.create(declaration=declaration, process=VERIFIED,
                                     name=APPROVE_ACTION if approve else REJECT_ACTION, remarks=remarks, created_by=user)
    return amendment


def search_status(declaration, amendment=None):
    """The status code on Search BOE / Search Simple Amendment (Bernard, 2026-12-19).

    Each submission is a new version; every version before the latest submitted
    one shows DE, Deactivated. The latest shows its own code from the shared
    ICUMS list (views.DECLARATION_SEARCH_STATUSES).
    """
    versions = [row.version for row in declaration.amendments.all() if row.version is not None]
    latest = max(versions, default=0)
    if amendment is not None and amendment.version is None:
        return "DR"
    if (amendment.version if amendment is not None else 0) < latest:
        return "DE"
    if declaration.status == declaration.Status.CANCELLED:
        return "CA"
    if amendment is not None:
        return {"submitted": "SR", "approved": "AP", "rejected": "RJ"}.get(amendment.status, "")
    if declaration.status == declaration.Status.DRAFT:
        return "DR"
    # SU only until BOE Received issues the BOE number; AP from then on (Bernard, 2026-12-19).
    return "AP" if declaration.declaration_no else "SU"
