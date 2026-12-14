"""The Pay bills popup in the learning menu (templates/core/_pay_bills.html).

It sits outside the simulator, so it needs the student's own sign-in but not
their simulator credentials. Only their own bills can be checked or paid.
"""

from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_POST

from .bill_payments import MAX_BILLS, PaymentError, bill_numbers, check_bills, pay_bills
from .boe_bills import bill_taxes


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
             "taxes": bill_taxes(bill) if bill and not problem else []}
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
