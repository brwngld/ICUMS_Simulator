"""The Payments page: the tax bills of an instructor's students, paid and unpaid."""

from decimal import Decimal

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Prefetch, Q, Sum
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_POST

from core.admin_dashboard import render_student_page
from scenarios.bill_payments import PaymentError, pay_bills, undo_payment
from scenarios.boe_bills import bill_taxes, update_stale_bills
from scenarios.models import BoeBill, BoePayment

from .customs_desk import _boes
from .views import _require_instructor

PAGE_SIZE = 25
STATUSES = (("unpaid", "Unpaid"), ("overdue", "Overdue"), ("paid", "Paid"), ("cancelled", "Cancelled"))


def _with_status(bills, status):
    unpaid = Q(received_at__isnull=True, cancelled_at__isnull=True)
    return bills.filter({
        "unpaid": unpaid, "overdue": unpaid & Q(due_date__lt=timezone.localdate()),
        "paid": Q(received_at__isnull=False), "cancelled": Q(cancelled_at__isnull=False),
    }[status])


def _back(request):
    """The list as it was filtered, or the plain page."""
    target = request.POST.get("next", "")
    safe = url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}, require_https=request.is_secure())
    return redirect(target if safe else "instructor-payments")


@login_required
@require_GET
def payments(request):
    _require_instructor(request.user)
    boes = _boes(request.user)
    update_stale_bills(boes)
    bills = BoeBill.objects.filter(declaration__in=boes.order_by().values("pk"))
    students = get_user_model().objects.filter(pk__in=bills.order_by().values("declaration__owner")).order_by("first_name", "last_name", "username")
    student, status, query = (request.GET.get(name, "").strip() for name in ("student", "status", "q"))
    if student.isdecimal():
        bills = bills.filter(declaration__owner_id=student)
    if query:
        bills = bills.filter(number__icontains=query)
    totals = []
    for key, label in STATUSES[:3]:
        rows = _with_status(bills, key)
        totals.append({"key": key, "label": label, "count": rows.count(), "amount": rows.aggregate(total=Sum("amount"))["total"] or Decimal("0")})
    if status in dict(STATUSES):
        bills = _with_status(bills, status)
    payments_made = BoePayment.objects.filter(undone_at__isnull=True).select_related("paid_by").prefetch_related("bills")
    page = Paginator(
        bills.select_related("declaration__owner").prefetch_related(Prefetch("payments", queryset=payments_made, to_attr="current_payments")), PAGE_SIZE,
    ).get_page(request.GET.get("page"))
    today = timezone.localdate()
    for bill in page:
        bill.payment = bill.current_payments[0] if bill.current_payments else None
        bill.taxes = bill_taxes(bill)
        bill.overdue = not bill.received_at and not bill.cancelled_at and bill.due_date < today
    filters = request.GET.copy()
    filters.pop("page", None)
    undone = (BoePayment.objects.filter(undone_at__isnull=False, bills__declaration__in=boes.order_by().values("pk")).distinct()
              .select_related("owner", "undone_by").prefetch_related("bills").order_by("-undone_at")[:10])
    return render_student_page(request, "instructor_portal/payments.html", {
        "page": page, "totals": totals, "students": students, "statuses": STATUSES, "undone": undone,
        "student": student, "status": status, "query": query, "filters": filters.urlencode(),
    })


@login_required
@require_POST
def payment_record(request, bill_id):
    """Record a student's payment of one bill."""
    _require_instructor(request.user)
    bill = get_object_or_404(BoeBill.objects.select_related("declaration__owner"), pk=bill_id, declaration__in=_boes(request.user).order_by().values("pk"))
    try:
        payment = pay_bills(bill.declaration.owner, [bill.number], request.user)
    except PaymentError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, f"The payment of {bill.number} was recorded. Reference {payment.reference}.")
    return _back(request)


@login_required
@require_POST
def payment_undo(request, payment_id):
    _require_instructor(request.user)
    payment = get_object_or_404(
        BoePayment.objects.filter(bills__declaration__in=_boes(request.user).order_by().values("pk")).distinct(), pk=payment_id,
    )
    try:
        undo_payment(payment.pk, request.user, request.POST.get("reason", ""))
    except PaymentError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, f"Payment {payment.reference} was undone.")
    return _back(request)
