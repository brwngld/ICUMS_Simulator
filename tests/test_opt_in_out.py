"""Opt In/Out requests: submitting, the Product Group Fee bill, paying it and undoing the payment."""
import json

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.urls import reverse
from django.utils import timezone

from scenarios.models import BoeBill, BoePayment, OptInOutRequest, TrainingStakeholder

User = get_user_model()
FORM = {
    "mda": "GSA", "branch": "TMA1", "importer_code": "C00OPTTEST1", "importer_name": "Training Imports Ltd", "type_code": "IM",
    "importer_tel": "", "importer_fax": "", "importer_address": "2 Market Street, Tema",
    "products": ["Food Products", "Power Generators and accessories"],
}


@pytest.fixture
def student(db):
    TrainingStakeholder.objects.create(code="C00OPTTEST1", name="Training Imports Ltd", address="2 Market Street, Tema", roles=["importer"])
    user = User.objects.create_superuser(username="opt-student", email="opt-student@example.test", password="x")
    return user


def register_gsa(owner, ucr, approved_at=None):
    """A paid GSA Opt In/Out request for the UCR's importer (given a TIN when it has none)."""
    if not ucr.importer_identity:
        ucr.importer_identity = "C00GSAREG01"
        ucr.save(update_fields=("importer_identity",))
    return OptInOutRequest.objects.create(
        owner=owner, opt_no=f"OPTGSA-TEST-{ucr.pk}", mda="GSA", branch_code="TMA1", branch_name="TEMA",
        importer_code=ucr.importer_identity, importer_name="Training Imports Ltd", importer_address="Tema",
        status=OptInOutRequest.Status.APPROVAL, submitted_at=timezone.now(), approved_at=approved_at or timezone.now(),
    )


def _submit(client, **changes):
    return client.post(reverse("single-window-submit-opt-in-out"), json.dumps({**FORM, **changes}), content_type="application/json")


@pytest.mark.django_db
def test_submit_issues_one_bill_at_the_highest_fee(client, student):
    client.force_login(student)
    answer = _submit(client)
    assert answer.status_code == 200, answer.content
    record = OptInOutRequest.objects.get()
    assert answer.json()["url"] == reverse("single-window-opt-in-out-detail", args=[record.pk])
    assert record.opt_no.startswith(f"OPTGSA{timezone.localdate():%y}") and record.status == "SU" and record.type_code == "IMP"
    assert (record.branch_code, record.branch_name) == ("TMA1", "TEMA")
    fees = [item.fee for item in record.items.all()]
    bill = record.bills.get()
    assert bill.kind == BoeBill.Kind.OPT_IN_OUT and bill.amount == max(fees) and bill.amount < sum(fees)

    page = client.get(answer.json()["url"])
    assert b"SU, Submit" in page.content and b"Product Group Fee Bill" in page.content and b"Payment Receipt" not in page.content
    assert client.get(reverse("single-window-opt-in-out-pdf", args=[record.pk, "bill"]))["Content-Type"] == "application/pdf"
    assert client.get(reverse("single-window-opt-in-out-pdf", args=[record.pk, "receipt"])).status_code == 404


@pytest.mark.django_db
def test_same_fees_are_billed_once(client, student):
    from scenarios.opt_in_out import PRODUCT_CODES, PRODUCTS

    client.force_login(student)
    fee = PRODUCTS[PRODUCT_CODES["Food Products"]][1]
    same = [name for name, price in PRODUCTS.values() if price == fee]
    assert len(same) >= 2
    assert _submit(client, products=same[:2]).status_code == 200
    assert BoeBill.objects.get().amount == fee


@pytest.mark.django_db
@pytest.mark.parametrize("changes, message", [
    ({"mda": "GFZA"}, "Only GSA requests"), ({"branch": "XXX1"}, "MDA Branch"), ({"importer_code": "C00OPTTEST9"}, "Importer Code"),
    ({"products": []}, "at least one"), ({"products": ["Not a group"]}, "from the list"), ({"importer_address": " "}, "Importer Address"),
])
def test_submit_checks_the_form(client, student, changes, message):
    client.force_login(student)
    answer = _submit(client, **changes)
    assert answer.status_code == 400 and message in answer.json()["error"]
    assert not OptInOutRequest.objects.exists()


@pytest.mark.django_db
def test_paying_approves_and_undo_sends_back(client, student):
    client.force_login(student)
    _submit(client)
    record, bill = OptInOutRequest.objects.get(), BoeBill.objects.get()
    check = client.post(reverse("bills-check"), {"bills": bill.number}).json()
    assert check["payable"] and check["bills"][0]["type"] == "Product Group Fee"
    assert client.post(reverse("bills-pay"), {"bills": bill.number}).status_code == 200
    record.refresh_from_db()
    assert record.status == "AP" and record.expiry_date == timezone.localdate().replace(month=12, day=31)
    page = client.get(reverse("single-window-opt-in-out-detail", args=[record.pk]))
    assert b"AP, Approval" in page.content and b"Opt-In" in page.content and b"Payment Receipt" in page.content
    assert client.get(reverse("single-window-opt-in-out-pdf", args=[record.pk, "receipt"]))["Content-Type"] == "application/pdf"

    payment = BoePayment.objects.get()
    answer = client.post(reverse("instructor-payment-undo", args=[payment.pk]), {"reason": "Wrong bill"})
    assert answer.status_code == 302
    record.refresh_from_db()
    assert record.status == "SU" and record.approved_at is None


@pytest.mark.django_db
def test_instructor_records_a_students_payment(client, student):
    from onboarding.models import Enrolment, Programme, ProgrammeVersion

    client.force_login(student)
    _submit(client)
    bill = BoeBill.objects.get()
    instructor = User.objects.create_user(username="opt-instructor", email="opt-instructor@example.test", password="x")
    instructor.groups.add(Group.objects.get_or_create(name="Instructor")[0])
    stranger = User.objects.create_user(username="opt-stranger", email="opt-stranger@example.test", password="x")
    stranger.groups.add(Group.objects.get_or_create(name="Instructor")[0])
    programme = Programme.objects.create(code="p-opt", name="Opt")
    version = ProgrammeVersion.objects.create(programme=programme, version=1)
    Enrolment.objects.create(student=student, programme_version=version, enrolled_by=instructor)

    client.force_login(stranger)
    assert not client.get(reverse("instructor-payments")).context["opt_bills"]
    assert client.post(reverse("instructor-payment-record", args=[bill.pk])).status_code == 404

    client.force_login(instructor)
    assert [row.pk for row in client.get(reverse("instructor-payments")).context["opt_bills"]] == [bill.pk]
    assert client.post(reverse("instructor-payment-record", args=[bill.pk])).status_code == 302
    assert OptInOutRequest.objects.get().status == "AP"


@pytest.mark.django_db
def test_search_lists_only_own_requests(client, student):
    client.force_login(student)
    _submit(client)
    record = OptInOutRequest.objects.get()
    url = reverse("single-window-search-opt-in-out")
    assert client.get(url).context["rows"] is None
    assert [row.pk for row in client.get(url, {"mda": "GSA"}).context["rows"]] == [record.pk]
    other = User.objects.create_superuser(username="opt-other", email="opt-other@example.test", password="x")
    client.force_login(other)
    assert client.get(url, {"mda": "GSA"}).context["rows"] == []
    assert client.get(reverse("single-window-opt-in-out-detail", args=[record.pk])).status_code == 404
