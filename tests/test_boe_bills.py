"""After the assessment: Accept and its bills, new rates, and Object with customs' reply."""
from datetime import datetime, timedelta, timezone as datetime_timezone
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from scenarios import currency
from scenarios.models import BoeBill, BoeDeclaration, BoeObjection, BoeStageEvent
from tests.test_boe_assessment_tab import _assess, boe  # noqa: F401

User = get_user_model()


def _url(name, declaration, *args):
    return reverse(name, args=(declaration.pk, *args))


@pytest.fixture
def assessed(client, boe):  # noqa: F811
    boe.form_data = {**boe.form_data, "customs_office": "TMA1 Training Office", "exchange_rate": "10"}
    boe.save(update_fields=("form_data",))
    return _assess(client, boe)


@pytest.fixture
def accepted(client, assessed):
    client.post(_url("boe-accept", assessed))
    return BoeDeclaration.objects.get(pk=assessed.pk)


def _set_rates(user, **rates):
    """New rates, one day after everything recorded so far."""
    BoeBill.objects.update(issued_at=timezone.now() - timedelta(days=1))
    current = {code: Decimal(rate) for code, rate in currency.current_rates().items() if code != "GHS"}
    currency.save_manual({**current, **{code: Decimal(rate) for code, rate in rates.items()}}, user)


@pytest.mark.django_db
def test_accept_issues_the_bills_and_shows_them_on_the_assessment_tab(client, accepted):
    levy, general = accepted.bills.all()
    assert (general.number, general.amount) == (f"TMA1-G-{accepted.declaration_no}-01", accepted.assessment_total)
    assert (levy.number, levy.amount, levy.due_date.isoformat()) == (f"TMA1-L-{accepted.declaration_no}-01", Decimal("30.00"), "2099-12-31")
    assert general.due_date - timezone.localdate(general.issued_at) == timedelta(days=99)

    html = client.get(_url("boe-declaration", accepted)).content.decode()
    assert "Bill Information" in html and general.number in html and "CHA Levy" in html
    assert "Print Assessment Notice" in html and 'id="assess-object"' not in html
    client.post(_url("boe-accept", accepted))
    assert accepted.bills.count() == 2


@pytest.mark.django_db
def test_a_new_rate_replaces_an_unpaid_general_bill(client, accepted):
    first = accepted.bills.get(kind="G")
    page = _url("boe-declaration", accepted)
    _set_rates(accepted.owner, JPY="5")  # another currency changes nothing
    client.get(page)
    assert accepted.bills.count() == 2

    _set_rates(accepted.owner, EUR="20")  # twice the BOE's own rate
    assessment = client.get(page).context["assessment"]
    first.refresh_from_db()
    second = accepted.bills.get(kind="G", version=2)
    assert first.status == "Bill Cancellation" and second.status == "Issued" and second.number.endswith("-02")
    assert accepted.bills.filter(kind="L").count() == 1
    accepted.refresh_from_db()
    # The flat fees, GHS 17, do not follow the rate.
    assert second.amount == accepted.assessment_total == (first.amount - 17) * 2 + 17
    assert assessment["figures"]["totals"]["payable"] == f"{second.amount:,.2f}"
    assert (assessment["values"]["fob_ncy"], assessment["values"]["freight_ncy"]) == ("6,000.00", "600.00")
    assert accepted.form_data["exchange_rate"] == "10"  # what was declared stays

    client.get(page)
    assert accepted.bills.count() == 3
    BoeBill.objects.filter(pk=second.pk).update(received_at=timezone.now())
    _set_rates(accepted.owner, EUR="30")
    client.get(page)
    assert accepted.bills.count() == 3  # a paid bill stands


@pytest.mark.django_db
def test_each_bill_has_a_pdf_until_it_is_cancelled(client, accepted):
    levy, general = accepted.bills.all()
    links = [_url("boe-bill-print", accepted, bill.pk) for bill in (levy, general)]
    html = client.get(_url("boe-declaration", accepted)).content.decode()
    for link in links:
        assert link in html
        response = client.get(link)
        assert response["Content-Type"] == "application/pdf" and response.content.startswith(b"%PDF")

    _set_rates(accepted.owner, EUR="20")
    assert client.get(links[1]).status_code == 404  # the new rate cancelled it
    html = client.get(_url("boe-declaration", accepted)).content.decode()
    assert links[1] not in html and _url("boe-bill-print", accepted, accepted.bills.get(kind="G", version=2).pk) in html

    client.force_login(User.objects.create_user(username="bill-other", email="bill-other@example.test", password="x", is_staff=True))
    assert client.get(links[0]).status_code == 404


@pytest.mark.django_db
def test_a_rate_set_before_accepting_does_not_replace_the_bill(client, assessed):
    _set_rates(assessed.owner, EUR="20")
    client.post(_url("boe-accept", assessed))
    client.get(_url("boe-declaration", assessed))
    assert assessed.bills.get(kind="G").amount == assessed.assessment_total


def test_the_rates_change_on_tuesdays():
    friday = datetime(2026, 8, 14, 9, tzinfo=datetime_timezone.utc)
    tuesday = datetime(2026, 8, 18, 9, tzinfo=datetime_timezone.utc)
    assert currency.last_change_day(friday).date().isoformat() == "2026-08-11"
    assert currency.last_change_day(tuesday).date().isoformat() == "2026-08-18"


@pytest.mark.django_db
def test_assessment_notice_is_for_the_owner_of_an_accepted_boe(client, assessed):
    url = _url("boe-assessment-notice", assessed)
    assert client.get(url).status_code == 404
    client.post(_url("boe-accept", assessed))
    response = client.get(url)
    assert response["Content-Type"] == "application/pdf" and response.content.startswith(b"%PDF")
    client.force_login(User.objects.create_user(username="notice-other", email="notice-other@example.test", password="x", is_staff=True))
    assert client.get(url).status_code == 404


@pytest.mark.django_db
def test_summary_buttons_after_submit(client, accepted):
    html = client.get(_url("boe-declaration", accepted)).content.decode()
    for button in ("print", "back", "next"):
        assert f'id="summary-{button}"' in html and f'id="summary-{button}-bottom"' in html
    assert 'id="summary-submit"' not in html


@pytest.mark.django_db
def test_object_then_reply_then_accept(client, assessed, settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path)
    url, desk = _url("boe-object", assessed), _url("customs-desk-boe", assessed)
    for wrong in ({"opinion": "Agree with all"}, {"freight": "appeal", "opinion": " "}, {"valuation_3": "appeal", "opinion": "No such item"}):
        client.post(url, wrong)
    client.post(url, {"freight": "appeal", "opinion": "x", "files": SimpleUploadedFile("a.pdf", b"not a pdf")})
    assert not BoeObjection.objects.exists()

    evidence = SimpleUploadedFile("freight-invoice.pdf", b"%PDF-1.4 sample")
    client.post(url, {"freight": "appeal", "insurance": "agree", "valuation_1": "agree", "valuation_2": "appeal",
                      "opinion": "The freight is too high.", "files": evidence})
    objection = assessed.objections.get()
    assert objection.appealed == ["Freight", "Valuation of item 2"]
    file_url = _url("boe-objection-file", assessed, objection.files.get().pk)
    assert b"".join(client.get(file_url).streaming_content) == b"%PDF-1.4 sample"

    # Nothing more can be done until customs replies.
    client.post(url, {"freight": "appeal", "opinion": "Again"})
    client.post(_url("boe-accept", assessed))
    assert assessed.objections.count() == 1 and not assessed.bills.exists()
    html = client.get(_url("boe-declaration", assessed)).content.decode()
    assert "The freight is too high." in html and 'id="assess-object"' not in html and ">Accept</button>" not in html

    student = assessed.owner
    instructor = User.objects.create_user(username="reply-admin", email="reply-admin@example.test", password="x", is_staff=True)
    instructor.groups.add(Group.objects.get_or_create(name="Administrator")[0], Group.objects.get_or_create(name="Instructor")[0])
    client.force_login(instructor)
    assert client.get(file_url).status_code == 404
    waiting = client.get(reverse("customs-desk")).context
    assert [row.pk for row in waiting["waiting"]] == [assessed.pk] and not waiting["done"]
    assert "The freight is too high." in client.get(desk).content.decode()
    client.post(_url("customs-desk-reply", assessed), {"objection": objection.pk, "reply": " "})
    objection.refresh_from_db()
    assert objection.replied_at is None
    for _ in range(2):  # a second click records nothing more
        client.post(_url("customs-desk-reply", assessed), {"objection": objection.pk, "reply": "The freight follows the BL."})
    assert BoeStageEvent.objects.filter(declaration=assessed, name="Assessment").count() == 2

    client.force_login(student)
    html = client.get(_url("boe-declaration", assessed)).content.decode()
    assert "The freight follows the BL." in html and 'id="assess-object"' in html
    client.post(_url("boe-accept", assessed))
    assert [bill.status for bill in assessed.bills.all()] == ["Issued", "Issued"]  # no bill existed to cancel


@pytest.mark.django_db
def test_only_the_owner_can_object(client, assessed):
    client.force_login(User.objects.create_user(username="object-other", email="object-other@example.test", password="x", is_staff=True))
    assert client.post(_url("boe-object", assessed), {"freight": "appeal", "opinion": "x"}).status_code == 404
    assert not assessed.objections.exists()
