"""The bills of an accepted BOE (Assessment tab, Bill Information).

Accepting the assessment issues a General bill for the payable tax and the
fixed CHA Levy. Until it is paid, the General bill follows the exchange rate:
when a new rate changes the duty, the bill is cancelled and its next version
issued. Payment is in scenarios.bill_payments.
"""

from copy import deepcopy
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.db.models import Max, Q
from django.utils import timezone

from assessment.service import _tax_decimal, compute_boe_assessment

from .currency import current_rates

#: Every company belongs to a customs house association. This one is made up.
CHA_NAME = "Harbour Gate Customs House Association"
CHA_LEVY = Decimal("30.00")
CHA_DUE_YEAR = 2099
DUE_AFTER = timedelta(days=99)
CENT = Decimal("0.01")
VALUE_COLUMNS = ("fob", "freight", "insurance", "other_costs", "customs_value")


def _currency(form_data):
    return str((form_data or {}).get("currency") or "").split(",", 1)[0].strip().upper()


def at_rates(form_data, rates):
    """The declaration's data with its GHS values worked out at other rates.

    ``rates`` is {"exchange_rate": ..., "usd_rate": ...}; nothing changes
    without it, or when the declaration already uses that exchange rate.
    """
    data = deepcopy(form_data or {})
    if not rates:
        return data
    old, new = _tax_decimal(data.get("exchange_rate")), _tax_decimal(rates["exchange_rate"])
    data["usd_rate"] = rates["usd_rate"]
    if not new or new == old:
        return data
    data["exchange_rate"] = rates["exchange_rate"]
    for row in [data, *(item for item in data.get("items") or [] if isinstance(item, dict))]:
        for column in VALUE_COLUMNS:
            foreign, cedis = _tax_decimal(row.get(f"{column}_fcy")), _tax_decimal(row.get(f"{column}_ncy"))
            if foreign:
                cedis = foreign * new
            elif cedis and old:
                cedis = cedis * new / old
            else:
                continue
            row[f"{column}_ncy"] = str(cedis.quantize(CENT, rounding=ROUND_HALF_UP))
    return data


def _issue(declaration, kind, amount, issued_at, due_date):
    from .models import BoeBill

    office = str((declaration.form_data or {}).get("customs_office") or "").replace(",", " ").split(" ", 1)[0].strip().upper()
    version = declaration.bills.filter(kind=kind).count() + 1
    number = "-".join(part for part in (office, kind, declaration.declaration_no, f"{version:02d}") if part)
    return BoeBill.objects.create(
        declaration=declaration, kind=kind, version=version, number=number, amount=amount, issued_at=issued_at, due_date=due_date,
    )


def _issue_general(declaration, issued_at):
    from .models import BoeBill

    _issue(declaration, BoeBill.Kind.GENERAL, declaration.assessment_total or Decimal("0"), issued_at, timezone.localdate(issued_at) + DUE_AFTER)


def update_bills(declaration):
    """Issue an accepted BOE's bills, and replace an unpaid General bill whose duty a new rate changed."""
    from .models import BoeBill, BoeDeclaration, BoeStageEvent, CurrencyRate

    if declaration.status != BoeDeclaration.Status.ACCEPTED:
        return
    with transaction.atomic():
        BoeDeclaration.objects.select_for_update().get(pk=declaration.pk)
        declaration.refresh_from_db(fields=("form_data", "assessment_rows", "assessment_total", "assessment_figures"))
        if not declaration.bills.exists():
            now = timezone.now()
            # The first bills follow the acceptance, so the Customs Response gets it here, however it was accepted.
            BoeStageEvent.objects.create(declaration=declaration, process="Assessed", name="Accept Assessment", created_by=declaration.owner)
            _issue_general(declaration, now)
            _issue(declaration, BoeBill.Kind.ASSOCIATION, CHA_LEVY, now, now.date().replace(year=CHA_DUE_YEAR, month=12, day=31))
            return
        bill = declaration.bills.filter(kind=BoeBill.Kind.GENERAL, cancelled_at__isnull=True, received_at__isnull=True).first()
        if bill is None:
            return
        currency = _currency(declaration.form_data)
        # Only a rate set after the bill was issued counts: the student accepted the one before it.
        changed_at = (CurrencyRate.objects.filter(code__in=(currency, "USD"), updated_at__gt=bill.issued_at)
                      .order_by("-updated_at").values_list("updated_at", flat=True).first())
        if changed_at is None:
            return
        rates = current_rates()
        used = {"exchange_rate": rates.get(currency) or (declaration.form_data or {}).get("exchange_rate"), "usd_rate": rates["USD"]}
        from .boe_officer import assessed_form_data

        rows, total, figures = compute_boe_assessment(at_rates(assessed_form_data(declaration), used))
        if total == bill.amount:
            return
        bill.cancelled_at = changed_at
        bill.save(update_fields=("cancelled_at",))
        # The assessment now shows the new bill's figures, and the rates behind them.
        declaration.assessment_rows, declaration.assessment_total = rows, total
        declaration.assessment_figures = {**figures, "rates": used}
        declaration.save(update_fields=("assessment_rows", "assessment_total", "assessment_figures", "updated_at"))
        _issue_general(declaration, changed_at)


def bill_taxes(bill):
    """The taxes behind a General bill, as shown where it is paid.

    The assessment carries its newest bill's figures, so a cancelled bill has
    none. Fees charged on the whole BOE have no base, TBC or rate.
    """
    if bill.kind != bill.Kind.GENERAL or bill.cancelled_at:
        return []

    def money(value):
        return f"{_tax_decimal(value):,.2f}"

    return [
        {"code": row["code"], "name": row["name"], "base": money(row["base"]) if row["tbc"] else "",
         "tbc": row["tbc"], "rate": row["rate"], "amount": money(row["amount"])}
        for row in bill.declaration.assessment_rows or []
    ]


def update_stale_bills(declarations):
    """update_bills for those of ``declarations`` with no bills yet, or a rate newer than an unpaid General bill."""
    from .models import BoeBill, BoeDeclaration, CurrencyRate

    latest = CurrencyRate.objects.aggregate(latest=Max("updated_at"))["latest"]
    due = Q(bills__isnull=True)
    if latest:
        due |= Q(bills__kind=BoeBill.Kind.GENERAL, bills__cancelled_at__isnull=True, bills__received_at__isnull=True, bills__issued_at__lt=latest)
    for declaration in declarations.filter(due, status=BoeDeclaration.Status.ACCEPTED).distinct():
        update_bills(declaration)
