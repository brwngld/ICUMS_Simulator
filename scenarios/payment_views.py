"""The Pay bills popup in the learning menu (templates/core/_pay_bills.html).

It sits outside the simulator, so it needs the student's own sign-in but not
their simulator credentials. Only their own bills can be checked or paid.
"""

from decimal import Decimal

from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_POST

from .bill_payments import MAX_BILLS, PaymentError, bill_numbers, check_bills, pay_bills


def _breakdown(bill):
    """The taxes behind a General bill; the assessment always carries its newest bill's figures."""
    if bill.kind != bill.Kind.GENERAL:
        return []

    def money(value):
        return f"{Decimal(value or 0):,.2f}"

    return [
        {"code": row["code"], "name": row["name"], "tbc": row["tbc"], "rate": row["rate"],
         # A flat fee has no base to work from.
         "base": money(row["base"]) if row["tbc"] else "", "amount": money(row["amount"])}
        for row in bill.declaration.assessment_rows or []
    ]


@login_required
@require_POST
def bills_check(request):
    numbers = bill_numbers(request.POST.get("bills"))
    if not numbers or len(numbers) > MAX_BILLS:
        message = f"Pay up to {MAX_BILLS} bills at a time." if numbers else "Enter a bill number."
        return JsonResponse({"error": message}, status=400)
    rows = check_bills(request.user, numbers)
    return JsonResponse({
        "bills": [
            {"number": number, "problem": problem, "type": bill.get_kind_display() if bill else "",
             "due": f"{bill.due_date:%d/%m/%Y}" if bill else "", "amount": f"{bill.amount:,.2f}" if bill else "",
             "taxes": _breakdown(bill) if bill and not problem else []}
            for number, bill, problem in rows
        ],
        "total": f"{sum(bill.amount for _, bill, problem in rows if not problem):,.2f}",
        "payable": all(not problem for _, _, problem in rows),
    })


@login_required
@require_POST
def bills_pay(request):
    try:
        payment = pay_bills(request.user, bill_numbers(request.POST.get("bills")), request.user)
    except PaymentError as error:
        return JsonResponse({"error": str(error)}, status=400)
    return JsonResponse({
        "reference": payment.reference, "amount": f"{payment.amount:,.2f}", "paid_at": f"{timezone.localtime(payment.paid_at):%d/%m/%Y %H:%M}",
    })
