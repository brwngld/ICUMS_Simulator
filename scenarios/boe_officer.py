"""Classification & Valuation on the Customs desk (2026-12-19).

The instructor, standing in for the classification officer, the valuation
officer and the verification approval supervisor, may change each item's HS
code and its values (FOB, Freight, Insurance, Other Costs, in the invoice
currency) from Accepted until Assessment. The declarant's form keeps what was
declared; the officers' figures are the assessed ones: the duty, the bills and
the Assessment tab's "Assessed" side are worked out from
``assessed_form_data``. A changed value sets the Valuation Method to 6.
"""

import copy
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.db import transaction

from .customs_process import ACCEPTED_STEP, process_state

VALUE_FIELDS = ("fob", "freight", "insurance", "other_costs")
#: Vehicle items only (Bernard, 2026-12-19): recorded and shown on the Assessment tab; not yet in the duty.
VEHICLE_FIELDS = ("hdv", "vehicle_discount", "depreciation")
FALL_BACK_METHOD = "6. Fall-back Value"
CENT = Decimal("0.01")


class OfficerError(ValueError):
    pass


def _number(value):
    try:
        return Decimal(str(value).replace(",", "").strip())
    except (InvalidOperation, ValueError):
        return None


def can_edit(declaration, state=None):
    if declaration.status != declaration.Status.SUBMITTED:
        return False
    state = state or process_state(declaration)
    return ACCEPTED_STEP in state["done"]


def assessed_form_data(declaration):
    """The BOE's form with the officers' HS codes and values in place of the declared ones."""
    data = copy.deepcopy(declaration.form_data or {})
    overrides = declaration.officer_values or {}
    if not overrides:
        return data
    rate = _number(data.get("exchange_rate")) or Decimal("0")
    items = data.get("items") or []
    for key, change in overrides.items():
        index = int(key) if str(key).isdigit() else -1
        if not 0 <= index < len(items) or not isinstance(items[index], dict) or not isinstance(change, dict):
            continue
        item = items[index]
        if change.get("hs_code"):
            item["hs_code"] = change["hs_code"]
        for field in VEHICLE_FIELDS:
            if field in change:
                item[field] = change[field]
        if any(f"{field}_fcy" in change for field in VALUE_FIELDS):
            total = Decimal("0")
            for field in VALUE_FIELDS:
                foreign = _number(change.get(f"{field}_fcy", item.get(f"{field}_fcy"))) or Decimal("0")
                item[f"{field}_fcy"] = str(foreign.quantize(CENT, rounding=ROUND_HALF_UP))
                item[f"{field}_ncy"] = str((foreign * rate).quantize(CENT, rounding=ROUND_HALF_UP))
                total += foreign
            item["customs_value_fcy"] = str(total.quantize(CENT, rounding=ROUND_HALF_UP))
            item["customs_value_ncy"] = str((total * rate).quantize(CENT, rounding=ROUND_HALF_UP))
            item["valuation_method"] = FALL_BACK_METHOD
    return data


def save_item(declaration_id, index, hs_code, values, user):
    """Record the officers' HS code and values for one item; a value equal to the declared one is not a change."""
    from .models import BoeDeclaration, GhanaHSCode

    with transaction.atomic():
        declaration = BoeDeclaration.objects.select_for_update().get(pk=declaration_id)
        if not can_edit(declaration):
            raise OfficerError("The HS code and values can be changed only from Accepted until Assessment.")
        items = (declaration.form_data or {}).get("items") or []
        if not 0 <= index < len(items) or not isinstance(items[index], dict):
            raise OfficerError("That item is not on this declaration.")
        item = items[index]
        change = {}
        hs_code = "".join(ch for ch in str(hs_code or "") if ch.isdigit())
        if hs_code and hs_code != "".join(ch for ch in str(item.get("hs_code") or "") if ch.isdigit()):
            if not GhanaHSCode.objects.filter(code=hs_code).exists():
                raise OfficerError(f"HS code {hs_code} is not in the tariff.")
            change["hs_code"] = hs_code
        declared = {field: _number(item.get(f"{field}_fcy")) or Decimal("0") for field in VALUE_FIELDS}
        typed = {}
        for field in VALUE_FIELDS:
            raw = str((values or {}).get(field, "")).strip()
            if not raw:
                continue
            number = _number(raw)
            if number is None or number < 0:
                raise OfficerError("Enter the values as numbers of 0 or more.")
            typed[field] = number
        if any(typed[field].quantize(CENT) != declared[field].quantize(CENT) for field in typed):
            for field in VALUE_FIELDS:
                change[f"{field}_fcy"] = str(typed.get(field, declared[field]).quantize(CENT, rounding=ROUND_HALF_UP))
        from .vehicle import is_vehicle_hs

        if is_vehicle_hs(change.get("hs_code") or item.get("hs_code")):
            for field in VEHICLE_FIELDS:
                raw = str((values or {}).get(field, "")).strip()
                if not raw:
                    continue
                number = _number(raw)
                if number is None or number < 0 or (field != "hdv" and number > 100):
                    raise OfficerError("Enter HDV as an amount, and the discount and depreciation as a percentage from 0 to 100.")
                if number:
                    change[field] = str(number.quantize(CENT, rounding=ROUND_HALF_UP))
        overrides = dict(declaration.officer_values or {})
        if change:
            overrides[str(index)] = {**change, "by": str(user.pk)}
        else:
            overrides.pop(str(index), None)
        declaration.officer_values = overrides
        declaration.save(update_fields=("officer_values",))
    return change


def reset_item(declaration_id, index):
    from .models import BoeDeclaration

    with transaction.atomic():
        declaration = BoeDeclaration.objects.select_for_update().get(pk=declaration_id)
        if not can_edit(declaration):
            raise OfficerError("The HS code and values can be changed only from Accepted until Assessment.")
        overrides = dict(declaration.officer_values or {})
        overrides.pop(str(index), None)
        declaration.officer_values = overrides
        declaration.save(update_fields=("officer_values",))


def _tax_by_index(form_data):
    from assessment.service import boe_tax_figures

    figures = boe_tax_figures(form_data)
    return figures, {figure["index"]: figure for figure in figures["items"]}


def desk_rows(declaration):
    """Each item, declared beside assessed, for the desk's Classification & Valuation section."""
    from .models import GhanaHSCode
    from .vehicle import is_vehicle_hs

    declared_items = (declaration.form_data or {}).get("items") or []
    assessed_data = assessed_form_data(declaration)
    assessed_items = assessed_data.get("items") or []
    _, declared_tax = _tax_by_index(declaration.form_data)
    _, assessed_tax = _tax_by_index(assessed_data)

    def duty(figure):
        return next((row["rate"] for row in (figure or {}).get("rows", []) if row["code"] == "01"), "")
    overrides = declaration.officer_values or {}
    codes = {str(item.get("hs_code") or "") for item in [*declared_items, *assessed_items] if isinstance(item, dict)}
    tariff = dict(GhanaHSCode.objects.filter(code__in=codes).values_list("code", "description"))
    rows = []
    for index, item in enumerate(declared_items):
        if not isinstance(item, dict):
            continue
        assessed = assessed_items[index]
        rows.append({
            "index": index,
            "item_no": f"{index + 1:04d}",
            "description": str(item.get("description") or item.get("goods_description") or ""),
            "quantity": " ".join(str(part) for part in (item.get("quantity"), str(item.get("quantity_unit") or "").split(",", 1)[0]) if part),
            "origin": str(item.get("country_of_origin") or item.get("origin_country") or "").split(",", 1)[0].strip().upper(),
            "is_vehicle": is_vehicle_hs(assessed.get("hs_code")) or is_vehicle_hs(item.get("hs_code")),
            "vehicle": {field: assessed.get(field) or "" for field in VEHICLE_FIELDS},
            "declared_tax": (declared_tax.get(index) or {}).get("payable", "0.00"),
            "assessed_tax": (assessed_tax.get(index) or {}).get("payable", "0.00"),
            "declared_duty": duty(declared_tax.get(index)),
            "assessed_duty": duty(assessed_tax.get(index)),
            "changed": str(index) in overrides,
            "declared": {"hs_code": item.get("hs_code") or "", "hs_name": tariff.get(str(item.get("hs_code") or ""), ""),
                         "valuation": item.get("valuation_method") or "",
                         "cif_ncy": item.get("customs_value_ncy") or "0.00",
                         **{field: item.get(f"{field}_fcy") or "0.00" for field in (*VALUE_FIELDS, "customs_value")}},
            "assessed": {"hs_code": assessed.get("hs_code") or "", "hs_name": tariff.get(str(assessed.get("hs_code") or ""), ""),
                         "valuation": assessed.get("valuation_method") or "",
                         "cif_ncy": assessed.get("customs_value_ncy") or "0.00",
                         **{field: assessed.get(f"{field}_fcy") or "0.00" for field in (*VALUE_FIELDS, "customs_value")}},
        })
    return rows
