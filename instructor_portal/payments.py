"""The Payments pages: the BOEs of an instructor's students that have tax bills, the bills of each one,
and their Opt In/Out Product Group Fee bills."""

from decimal import Decimal

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Case, CharField, Count, Max, Q, Sum, Value, When
from django.db.models.functions import Coalesce
from django.http import HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_POST

from core.admin_dashboard import render_student_page
from scenarios.bill_payments import PaymentError, pay_bills, undo_payment
from scenarios.boe_bills import bill_taxes, update_stale_bills
from scenarios.models import BoeBill, BoePayment, BoePaymentUndo, OptInOutRequest

from .customs_desk import _boes
from .views import _instructor_enrolments, _require_instructor

PAGE_SIZE = 25
STATUSES = (("unpaid", "Unpaid"), ("part", "Part paid"), ("overdue", "Overdue"), ("paid", "Paid"))


def _opt_requests(user):
    """The Opt In/Out requests of this person's students, and their own."""
    rows = OptInOutRequest.objects.select_related("owner")
    if user.is_superuser or user.groups.filter(name="Administrator").exists():
        return rows
    return rows.filter(Q(owner=user) | Q(owner__in=_instructor_enrolments(user).order_by().values("student_id")))


def _scoped_bills(user):
    """Bills this person may record and undo payments of."""
    return Q(declaration__in=_boes(user).order_by().values("pk")) | Q(opt_request__in=_opt_requests(user).order_by().values("pk"))


def _opt_bills(requests, status):
    """The Product Group Fee bills of these requests, with their standing payment."""
    bills = BoeBill.objects.filter(opt_request__in=requests.order_by().values("pk")).select_related("opt_request__owner")
    today = timezone.localdate()
    if status == "paid":
        bills = bills.filter(received_at__isnull=False)
    elif status == "overdue":
        bills = bills.filter(received_at__isnull=True, due_date__lt=today)
    elif status == "unpaid":
        bills = bills.filter(received_at__isnull=True)
    elif status:
        bills = bills.none()
    bills = list(bills.prefetch_related("payments__paid_by", "payments__undos", "payments__bills__declaration", "payments__bills__opt_request")
                 .order_by("-issued_at", "-pk")[:200])
    for bill in bills:
        _payment_of(bill)
        bill.overdue = not bill.received_at and bill.due_date < today
    return bills


def _payment_of(bill):
    """A paid bill's standing payment, and the other bills it still pays."""
    # A bill is paid again only after an undo, so a paid bill's newest payment is the one that stands.
    bill.payment = bill.payments.all()[0] if bill.received_at and bill.payments.all() else None
    if bill.payment:
        undone = {undo.bill_id for undo in bill.payment.undos.all()}
        bill.paid_together = [paid for paid in bill.payment.bills.all() if paid.pk not in undone]
        bill.other_boes = sorted({paid.source_no for paid in bill.paid_together if paid.pk != bill.pk and paid.source_no != bill.source_no})


def _billed(boes):
    """The BOEs that have bills, with what is billed, paid and owed. Cancelled bills do not count."""
    live = Q(bills__cancelled_at__isnull=True)
    owed, paid = live & Q(bills__received_at__isnull=True), live & Q(bills__received_at__isnull=False)

    def total(which):
        return Coalesce(Sum("bills__amount", filter=which), Decimal("0"))

    return (
        boes.select_related(None).select_related("owner").defer("form_data", "assessment_rows", "assessment_figures")
        .filter(bills__isnull=False)
        .annotate(
            bill_count=Count("bills", filter=live), billed=total(live), paid=total(paid), outstanding=total(owed),
            owed_count=Count("bills", filter=owed), paid_count=Count("bills", filter=paid),
            overdue_count=Count("bills", filter=owed & Q(bills__due_date__lt=timezone.localdate())),
            last_bill=Max("bills__issued_at"),
        )
        .annotate(pay_status=Case(
            When(overdue_count__gt=0, then=Value("overdue")),
            When(owed_count=0, then=Value("paid")),
            When(paid_count__gt=0, then=Value("part")),
            default=Value("unpaid"), output_field=CharField(),
        ))
        .order_by("-last_bill", "-pk")
    )


def _totals(bills):
    """Unpaid, overdue and paid money across these bills."""
    unpaid = Q(received_at__isnull=True, cancelled_at__isnull=True)
    rows = []
    for key, label, which in (
        ("unpaid", "Unpaid", unpaid),
        ("overdue", "Overdue", unpaid & Q(due_date__lt=timezone.localdate())),
        ("paid", "Paid", Q(received_at__isnull=False, cancelled_at__isnull=True)),
    ):
        found = bills.filter(which).aggregate(count=Count("pk"), amount=Sum("amount"))
        rows.append({"key": key, "label": label, "count": found["count"], "amount": found["amount"] or Decimal("0")})
    return rows


def _back(request):
    """The list as it was filtered, or the plain page."""
    target = request.POST.get("next", "")
    safe = url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}, require_https=request.is_secure())
    return redirect(target if safe else "instructor-payments")


@login_required
@require_GET
def payments(request):
    """The BOEs with tax bills, one row each."""
    _require_instructor(request.user)
    boes = _boes(request.user)
    update_stale_bills(boes)
    opts = _opt_requests(request.user).filter(bills__isnull=False).distinct()
    students = get_user_model().objects.filter(
        Q(pk__in=BoeBill.objects.filter(declaration__in=boes.order_by().values("pk")).order_by().values("declaration__owner"))
        | Q(pk__in=opts.order_by().values("owner")),
    ).order_by("first_name", "last_name", "username")
    student, status, query = (request.GET.get(name, "").strip() for name in ("student", "status", "q"))
    if student in {str(person.pk) for person in students}:
        boes, opts = boes.filter(owner_id=student), opts.filter(owner_id=student)
    if query:
        boes = boes.filter(Q(declaration_no__icontains=query) | Q(pk__in=BoeBill.objects.filter(number__icontains=query).order_by().values("declaration")))
        opts = opts.filter(Q(opt_no__icontains=query) | Q(bills__number__icontains=query))
    totals = _totals(BoeBill.objects.filter(Q(declaration__in=boes.order_by().values("pk")) | Q(opt_request__in=opts.order_by().values("pk"))))
    rows = _billed(boes)
    if status in dict(STATUSES):
        rows = rows.filter(pay_status=status)
    filters = request.GET.copy()
    filters.pop("page", None)
    return render_student_page(request, "instructor_portal/payments.html", {
        "page": Paginator(rows, PAGE_SIZE).get_page(request.GET.get("page")), "totals": totals, "students": students,
        "opt_bills": _opt_bills(opts, status if status in dict(STATUSES) else ""),
        "statuses": STATUSES, "student": student, "status": status, "query": query, "filters": filters.urlencode(),
    })


@login_required
@require_GET
def payments_boe(request, declaration_id):
    """One BOE's tax bills, cancelled ones included, and the payments undone on it."""
    _require_instructor(request.user)
    boes = _boes(request.user).filter(pk=declaration_id)
    update_stale_bills(boes)
    declaration = get_object_or_404(_billed(boes))
    bills = list(declaration.bills.select_related("declaration").prefetch_related(
        "payments__paid_by", "payments__undos", "payments__bills__declaration", "payments__bills__opt_request"))
    today = timezone.localdate()
    for bill in bills:
        _payment_of(bill)
        bill.taxes = bill_taxes(bill)
        bill.overdue = not bill.received_at and not bill.cancelled_at and bill.due_date < today
    return render_student_page(request, "instructor_portal/payments_boe.html", {
        "declaration": declaration, "bills": bills,
        "undone": BoePaymentUndo.objects.filter(bill__declaration=declaration).select_related("payment", "bill", "undone_by"),
    })


@login_required
@require_POST
def payment_record(request, bill_id):
    """Record a student's payment of one bill."""
    _require_instructor(request.user)
    bill = get_object_or_404(BoeBill.objects.select_related("declaration__owner", "opt_request__owner").filter(_scoped_bills(request.user)), pk=bill_id)
    try:
        payment = pay_bills(bill.owner, [bill.number], request.user)
    except PaymentError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, f"The payment of {bill.number} was recorded. Reference {payment.reference}.")
    return _back(request)


@login_required
@require_POST
def payment_undo(request, payment_id):
    """Undo a payment for the bill named in ``bill``, or for every bill it still pays."""
    _require_instructor(request.user)
    bill = request.POST.get("bill", "")
    if bill and not bill.isdecimal():
        return HttpResponseBadRequest("Unknown bill.")
    payment = get_object_or_404(
        BoePayment.objects.filter(bills__in=BoeBill.objects.filter(_scoped_bills(request.user))).distinct(), pk=payment_id,
    )
    try:
        _, numbers = undo_payment(payment.pk, request.user, request.POST.get("reason", ""), int(bill) if bill else None)
    except PaymentError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, f"Payment {payment.reference} was undone for {', '.join(numbers)}.")
    return _back(request)
