"""A BOE follows the exchange rate in force until it is paid (2026-12-17).

Submit refuses a draft whose rate has changed; the General tab's Save as
Draft brings it to the current rate; Expiry Date For First Payment is the
Monday before the next Tuesday's rates, and stops moving once paid.
"""

from datetime import datetime
from decimal import Decimal
from unittest import mock

import pytest
from django.urls import reverse
from django.utils import timezone

from scenarios.currency import rate_valid_until
from scenarios.models import BoeBill, BoeDeclaration, CurrencyRate
from scenarios.views import BOE_RATE_CHANGED
from test_boe_item_tab import _make_draft_boe

JSON = {"content_type": "application/json", "HTTP_ACCEPT": "application/json"}


def _at(year, month, day):
    return timezone.make_aware(datetime(year, month, day, 10, 0))


@pytest.mark.parametrize("today, until", [
    ((2026, 12, 17), (2026, 12, 21)),  # Thursday → Monday
    ((2026, 12, 21), (2026, 12, 21)),  # Monday is the last day
    ((2026, 12, 22), (2026, 12, 28)),  # Tuesday brings a new week
])
def test_a_rate_applies_until_the_monday_before_the_next_tuesday(today, until):
    assert rate_valid_until(_at(*today)).date() == datetime(*until).date()


def _usd_draft(client, username, rate="11.8648"):
    CurrencyRate.objects.update_or_create(code="USD", defaults={"rate": Decimal(rate)})
    user, declaration = _make_draft_boe(client, "KGHTESTUCR99010" + str(abs(hash(username)) % 100000).zfill(5), username=username)
    save = client.post(reverse("boe-save-draft", args=(declaration.pk,)), {
        "section": "invoice", "fields": {"currency": "USD", "delivery_term": "FOB", "fob_fcy": "1000"},
    }, **JSON)
    assert save.status_code == 200, save.content
    declaration.refresh_from_db()
    assert declaration.form_data["exchange_rate"] == "11.8648"
    return declaration


@pytest.mark.django_db
def test_submit_refuses_a_draft_whose_rate_has_changed_until_general_save(client):
    declaration = _usd_draft(client, "rate-track-user")
    CurrencyRate.objects.filter(code="USD").update(rate=Decimal("11.9678"))
    submit = reverse("boe-submit", args=(declaration.pk,))
    save = reverse("boe-save-draft", args=(declaration.pk,))

    refused = client.post(submit, HTTP_ACCEPT="application/json")
    assert refused.status_code == 400 and refused.json()["error"] == BOE_RATE_CHANGED
    declaration.refresh_from_db()
    assert declaration.status == BoeDeclaration.Status.DRAFT

    # The Summary tab's save (no refresh_rate) leaves the rate alone.
    client.post(save, {"section": "general", "user_reference": ""}, **JSON)
    declaration.refresh_from_db()
    assert declaration.form_data["exchange_rate"] == "11.8648"

    # The General tab's Save as Draft brings it, and its amounts, to the current rate.
    answer = client.post(save, {"refresh_rate": True, "user_reference": "", "taxpayer": "importer"}, **JSON)
    assert answer.status_code == 200 and answer.json()["rate_updated"] is True
    declaration.refresh_from_db()
    data = declaration.form_data
    assert Decimal(data["exchange_rate"]) == Decimal("11.9678")
    assert Decimal(data["fob_ncy"]) == Decimal("11967.80")
    assert Decimal(data["boe_invoice_ncy"]) == Decimal("11967.80")

    # Saving again changes nothing more, and Submit now goes through.
    assert client.post(save, {"refresh_rate": True, "user_reference": "", "taxpayer": "importer"}, **JSON).json()["rate_updated"] is False
    assert client.post(submit, HTTP_ACCEPT="application/json").status_code in (200, 302)
    declaration.refresh_from_db()
    assert declaration.status == BoeDeclaration.Status.SUBMITTED


@pytest.mark.django_db
def test_expiry_moves_weekly_until_paid_then_stays(client):
    declaration = _usd_draft(client, "rate-expiry-user")
    page = reverse("boe-declaration", args=(declaration.pk,))

    with mock.patch("scenarios.views.timezone.now", return_value=_at(2026, 12, 17)):
        assert b"21/12/2026" in client.get(page).content
    with mock.patch("scenarios.views.timezone.now", return_value=_at(2026, 12, 23)):
        assert b"28/12/2026" in client.get(page).content

    # Paid in an earlier week: the date stays at that week's Monday, whatever today is.
    BoeBill.objects.create(declaration=declaration, kind=BoeBill.Kind.GENERAL, version=1, number="TESTBILL1",
                           amount=Decimal("1.00"), issued_at=_at(2026, 11, 3), due_date=_at(2026, 11, 9).date(),
                           received_at=_at(2026, 11, 4))
    content = client.get(page).content
    assert b"09/11/2026" in content
    assert rate_valid_until(timezone.now()).strftime("%d/%m/%Y").encode() not in content
