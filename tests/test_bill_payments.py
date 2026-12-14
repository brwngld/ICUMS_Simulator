"""Paying tax bills: the student's Pay bills popup and the instructor's Payments page."""
from datetime import timedelta
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.urls import reverse
from django.utils import timezone

from audit.models import AuditEvent
from scenarios.bill_payments import bill_numbers
from scenarios.models import BoeBill, BoePayment
from tests.test_boe_assessment_tab import boe  # noqa: F401
from tests.test_boe_bills import _set_rates, _url, accepted, assessed  # noqa: F401

User = get_user_model()


def _pay(client, *numbers):
    return client.post(reverse("bills-pay"), {"bills": "\n".join(numbers)})


def _problems(client, *numbers):
    answer = client.post(reverse("bills-check"), {"bills": "\n".join(numbers)}).json()
    return {row["number"]: row["problem"] for row in answer["bills"]}


@pytest.fixture
def bills(accepted):  # noqa: F811
    levy, general = accepted.bills.all()
    return general, levy


@pytest.fixture
def admin(db):
    user = User.objects.create_user(username="pay-admin", email="pay-admin@example.test", password="x", is_staff=True)
    user.groups.add(Group.objects.get_or_create(name="Administrator")[0])
    return user


def test_numbers_are_read_however_they_are_typed():
    assert bill_numbers(" tma1-g-1-01, TMA1-L-1-01\nTMA1-G-1-01;") == ["TMA1-G-1-01", "TMA1-L-1-01"]


@pytest.mark.django_db
def test_student_checks_then_pays_both_bills(client, accepted, bills):  # noqa: F811
    general, levy = bills
    answer = client.post(reverse("bills-check"), {"bills": f"{general.number.lower()}, {levy.number}"}).json()
    assert answer["payable"] and answer["total"] == f"{general.amount + levy.amount:,.2f}"
    assert [row["type"] for row in answer["bills"]] == ["General", "CHA Levy"]
    assert not BoePayment.objects.exists()
    # The duty bill comes with its taxes, which add up to it; the levy has none.
    duty, association = answer["bills"]
    assert sum(Decimal(tax["amount"].replace(",", "")) for tax in duty["taxes"]) == general.amount and not association["taxes"]
    assert next(tax for tax in duty["taxes"] if tax["code"] == "01") == {
        "code": "01", "name": "Import Duty", "base": "3,300.00", "tbc": "24", "rate": "20.00", "amount": "660.00"}

    paid = _pay(client, general.number, levy.number)
    payment = BoePayment.objects.get()
    assert paid.json()["reference"] == payment.reference
    assert payment.amount == general.amount + levy.amount and payment.bills.count() == 2
    assert "already paid" in _pay(client, general.number).json()["error"]
    assert BoePayment.objects.count() == 1

    html = client.get(_url("boe-declaration", accepted)).content.decode()
    assert html.count("<td>Receipt</td>") == 2 and f"<td>{timezone.localdate():%d/%m/%Y}</td>" in html
    assert client.get(_url("boe-bill-print", accepted, general.pk)).content.startswith(b"%PDF")
    # A paid bill no longer follows the exchange rate.
    _set_rates(accepted.owner, EUR="20")
    client.get(_url("boe-declaration", accepted))
    assert accepted.bills.count() == 2


@pytest.mark.django_db
def test_one_bad_number_stops_the_whole_payment(client, accepted, bills, admin):  # noqa: F811
    general, levy = bills
    assert "no bill" in _pay(client, levy.number, "TMA1-G-9-01").json()["error"]
    assert _pay(client, " ").status_code == 400
    _set_rates(accepted.owner, EUR="20")
    # The old number is refused and the new one named, even before the BOE is opened again.
    assert _pay(client, levy.number, general.number).status_code == 400
    newer = accepted.bills.get(kind="G", version=2)
    assert newer.number in _problems(client, general.number)[general.number]
    assert not BoeBill.objects.filter(received_at__isnull=False).exists()
    assert _pay(client, newer.number).status_code == 200

    client.force_login(admin)  # another person's number looks like any wrong number
    assert _problems(client, levy.number)[levy.number] == _problems(client, "X")["X"]
    client.logout()
    assert _pay(client, levy.number).status_code == 302


@pytest.mark.django_db
def test_pay_bills_is_in_the_learning_menu_only(client, accepted):  # noqa: F811
    page = client.get(reverse("dashboard")).content.decode()
    assert "data-pay-open>Pay bills</a>" in page and 'id="pay-bills-dialog"' in page
    assert "pay-bills-dialog" not in client.get(_url("boe-declaration", accepted)).content.decode()


@pytest.mark.django_db
def test_instructor_lists_records_and_undoes_payments(client, accepted, bills, admin):  # noqa: F811
    general, levy = bills
    url = reverse("instructor-payments")
    client.force_login(admin)
    BoeBill.objects.filter(pk=general.pk).update(due_date=timezone.localdate() - timedelta(days=1))
    context = client.get(url).context
    assert {row["key"]: (row["count"], row["amount"]) for row in context["totals"]} == {
        "unpaid": (2, general.amount + levy.amount), "overdue": (1, general.amount), "paid": (0, Decimal("0")),
    }

    by_kind = {bill.kind: bill.taxes for bill in context["page"]}
    assert sum(Decimal(tax["amount"].replace(",", "")) for tax in by_kind["G"]) == general.amount and by_kind["L"] == []

    client.post(reverse("instructor-payment-record", args=(general.pk,)), {"next": f"{url}?status=unpaid"})
    payment = BoePayment.objects.get()
    assert (payment.owner, payment.paid_by) == (accepted.owner, admin)
    rows = client.get(url, {"status": "paid", "q": "-g-", "student": accepted.owner_id})
    assert [bill.pk for bill in rows.context["page"]] == [general.pk] and payment.reference in rows.content.decode()
    assert not client.get(url, {"status": "overdue"}).context["page"].paginator.count

    undo = reverse("instructor-payment-undo", args=(payment.pk,))
    client.post(undo, {"reason": " "})
    general.refresh_from_db()
    assert general.received_at
    back = client.post(undo, {"reason": "Wrong bill", "next": "https://example.com/"})
    assert back.url == url
    general.refresh_from_db()
    assert general.received_at is None and AuditEvent.objects.filter(action_code="simulator.payment.undone", actor=admin).count() == 1
    assert "Wrong bill" in client.get(url).content.decode()
    client.post(undo, {"reason": "Again"})
    assert AuditEvent.objects.filter(action_code="simulator.payment.undone").count() == 1

    client.force_login(accepted.owner)  # the bill can be paid again
    assert _pay(client, general.number).status_code == 200


@pytest.mark.django_db
def test_payments_page_covers_only_the_instructors_students(client, accepted, bills):  # noqa: F811
    general, _ = bills
    url = reverse("instructor-payments")
    client.force_login(User.objects.create_user(username="pay-student", email="pay-student@example.test", password="x"))
    assert client.get(url).status_code == 302
    stranger = User.objects.create_user(username="pay-instructor", email="pay-instructor@example.test", password="x")
    stranger.groups.add(Group.objects.get_or_create(name="Instructor")[0])
    client.force_login(stranger)
    assert not client.get(url).context["page"].paginator.count
    assert client.post(reverse("instructor-payment-record", args=(general.pk,))).status_code == 404
    assert not BoePayment.objects.exists()
