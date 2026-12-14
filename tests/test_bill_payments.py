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
from scenarios.models import BoeBill, BoeDeclaration, BoePayment, UcrDeclaration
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
def test_instructor_opens_a_boe_from_the_list(client, accepted, bills, admin):  # noqa: F811
    general, levy = bills
    url, page = reverse("instructor-payments"), reverse("instructor-payments-boe", args=(accepted.pk,))
    client.force_login(admin)

    def listed(**filters):
        return [row.pk for row in client.get(url, filters).context["page"]]

    def row():
        return client.get(url).context["page"][0]

    total = general.amount + levy.amount
    assert (row().bill_count, row().billed, row().paid, row().outstanding, row().pay_status) == (2, total, 0, total, "unpaid")
    BoeBill.objects.filter(pk=general.pk).update(due_date=timezone.localdate() - timedelta(days=1))
    context = client.get(url).context
    assert {row["key"]: (row["count"], row["amount"]) for row in context["totals"]} == {
        "unpaid": (2, total), "overdue": (1, general.amount), "paid": (0, Decimal("0")),
    }
    assert listed(status="overdue") == [accepted.pk] and not listed(status="unpaid")

    html = client.get(page).content.decode()
    assert general.number in html and levy.number in html and html.count('class="dialog"') == 2  # one breakdown, one undo
    client.post(reverse("instructor-payment-record", args=(general.pk,)), {"next": page})
    payment = BoePayment.objects.get()
    assert (payment.owner, payment.paid_by) == (accepted.owner, admin)
    assert row().pay_status == "part" and (row().paid, row().outstanding) == (general.amount, levy.amount)
    assert payment.reference in client.get(page).content.decode()
    client.post(reverse("instructor-payment-record", args=(levy.pk,)), {"next": page})
    assert row().pay_status == "paid"

    # Another student's BOE, to tell the filters apart.
    other = User.objects.create_user(username="pay-other", email="pay-other@example.test", password="x")
    ucr, second = UcrDeclaration.objects.get(pk=accepted.ucr_id), BoeDeclaration.objects.get(pk=accepted.pk)
    ucr.pk, ucr.ucr_no, ucr.temp_no = None, f"{ucr.ucr_no}X", "TEMP-OTHER"
    ucr.save()
    second.pk, second.ucr, second.owner, second.job_no, second.declaration_no = None, ucr, other, "JOB-OTHER", "4199999999"
    second.save()
    assert set(listed()) == {accepted.pk, second.pk} and listed(student=other.pk) == listed(q="4199999999") == [second.pk]

    # Found by BOE number, by a bill's number and by student.
    assert listed(q=accepted.declaration_no, status="paid") == listed(q=levy.number.lower()) == listed(student=accepted.owner_id) == [accepted.pk]
    assert not listed(q="TMA1-G-9-01") and f'value="{accepted.owner_id}" selected' in client.get(url, {"student": accepted.owner_id}).content.decode()


@pytest.mark.django_db
def test_cancelled_bills_stay_on_the_boe_but_out_of_its_totals(client, accepted, bills, admin):  # noqa: F811
    general, levy = bills
    _set_rates(accepted.owner, EUR="20")
    client.force_login(admin)
    row = client.get(reverse("instructor-payments")).context["page"][0]
    newer = accepted.bills.get(kind="G", version=2)
    assert (row.bill_count, row.billed) == (2, newer.amount + levy.amount)
    page = client.get(reverse("instructor-payments-boe", args=(accepted.pk,)))
    assert {bill.number for bill in page.context["bills"]} == {general.number, newer.number, levy.number}


@pytest.mark.django_db
def test_undo_one_bill_or_the_whole_payment(client, accepted, bills, admin):  # noqa: F811
    general, levy = bills
    page = reverse("instructor-payments-boe", args=(accepted.pk,))
    events = AuditEvent.objects.filter(action_code="simulator.payment.undone", actor=admin)

    def paid():
        return set(BoeBill.objects.filter(received_at__isnull=False).values_list("pk", flat=True))

    assert _pay(client, general.number, levy.number).status_code == 200
    first = BoePayment.objects.get()
    undo = reverse("instructor-payment-undo", args=(first.pk,))
    client.force_login(admin)
    assert f'data-undo-all="{levy.number}, {general.number}"' in client.get(page).content.decode()
    client.post(undo, {"bill": levy.pk, "reason": " "})
    assert paid() == {general.pk, levy.pk}
    assert client.post(undo, {"bill": "x", "reason": "Wrong"}).status_code == 400

    # One bill: the other stays paid, and there is no longer a group to choose.
    assert client.post(undo, {"bill": levy.pk, "reason": "Wrong bill", "next": "https://example.com/"}).url == reverse("instructor-payments")
    assert paid() == {general.pk} and events.get().metadata["bills"] == [levy.number]
    html = client.get(page).content.decode()
    assert "Wrong bill" in html and "data-undo-all=" not in html
    client.post(undo, {"bill": levy.pk, "reason": "Again"})
    assert events.count() == 1

    # Paid again on a new payment, undoing the rest of the first leaves it alone.
    client.force_login(accepted.owner)
    assert _pay(client, levy.number).status_code == 200
    client.force_login(admin)
    by_number = {bill.number: bill.payment for bill in client.get(page).context["bills"]}
    assert by_number[general.number] == first and by_number[levy.number] != first
    client.post(undo, {"reason": "Wrong student"})
    assert paid() == {levy.pk}

    second = by_number[levy.number]
    client.post(reverse("instructor-payment-undo", args=(second.pk,)), {"reason": "Wrong student"})
    client.force_login(accepted.owner)
    assert not paid() and _pay(client, general.number, levy.number).status_code == 200
    # The whole payment at once.
    client.force_login(admin)
    client.post(reverse("instructor-payment-undo", args=(BoePayment.objects.first().pk,)), {"reason": "All of it"})
    assert not paid() and sorted(len(event.metadata["bills"]) for event in events) == [1, 1, 1, 2]


@pytest.mark.django_db
def test_paid_bills_show_in_the_customs_response(client, accepted, bills, admin):  # noqa: F811
    general, levy = bills

    def history():
        return client.get(_url("boe-declaration", accepted)).context["customs_history"]

    steps = len(history())
    # Accepting the assessment is recorded once, before any payment.
    top = history()[0]
    assert (top["process"], top["action"], top["remarks"], top["by"]) == ("Assessed", "Accept Assessment", "", accepted.owner)
    assert accepted.stage_events.filter(name="Accept Assessment").count() == 1
    assert _pay(client, general.number, levy.number).status_code == 200
    rows = history()
    assert len(rows) == steps + 2 and [row["number"] for row in rows[:2]] == [steps + 2, steps + 1]
    assert [(row["process"], row["action"], row["remarks"]) for row in rows[:2]] == [
        ("Paid", "", f"[CHA Association Levy] [{levy.number}] [30]"),
        ("Paid", "", f"[General] [{general.number}] [{general.amount:,.2f}]".replace(".00]", "]")),
    ]
    client.force_login(admin)
    assert f"[{general.number}]" in client.get(reverse("customs-desk-boe", args=(accepted.pk,))).content.decode()
    # Undoing one bill takes its line away; recording it puts a new one in.
    client.post(reverse("instructor-payment-undo", args=(BoePayment.objects.get().pk,)), {"bill": levy.pk, "reason": "Wrong bill"})
    client.force_login(accepted.owner)
    assert len(history()) == steps + 1 and general.number in history()[0]["remarks"]
    client.force_login(admin)
    client.post(reverse("instructor-payment-record", args=(levy.pk,)))
    client.force_login(accepted.owner)
    assert levy.number in history()[0]["remarks"] and history()[0]["by"] == admin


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
    assert client.get(reverse("instructor-payments-boe", args=(accepted.pk,))).status_code == 404
    assert client.post(reverse("instructor-payment-record", args=(general.pk,))).status_code == 404
    assert not BoePayment.objects.exists()
