"""Exchange rates: manual and automatic, and saved work keeping its own rate."""
import io
import json
from datetime import timedelta
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.urls import reverse
from django.utils import timezone

from assessment.service import boe_tax_figures
from scenarios import currency
from scenarios.models import BoeDeclaration, ConsignmentApplication, CurrencyRate, CurrencySettings
from tests.test_boe_declaration import _make_idf

User = get_user_model()
PAGE = "currency-rates"


@pytest.fixture
def instructor(client, db):
    user = User.objects.create_user(username="rates-instructor", email="rates-instructor@example.test", password="x", is_staff=True)
    user.groups.add(Group.objects.get_or_create(name="Instructor")[0])
    client.force_login(user)
    return user


def _typed(**changes):
    rates = {code: rate for code, rate in currency.current_rates().items() if code != "GHS"}
    return {"mode": "manual", **{f"rate_{code}": rate for code, rate in {**rates, **changes}.items()}}


def _feed(monkeypatch, usd="11.5000"):
    calls = []

    def fetch():
        calls.append(1)
        return {**{code: Decimal(rate) for code, rate in currency.STARTING_RATES.items() if code != "GHS"}, "USD": Decimal(usd)}, timezone.now()

    monkeypatch.setattr(currency, "fetch_rates", fetch)
    return calls


def _broken_feed(monkeypatch):
    def fetch():
        raise currency.CurrencyFeedError("down")

    monkeypatch.setattr(currency, "fetch_rates", fetch)


@pytest.mark.django_db
def test_manual_rates_are_saved_together_or_not_at_all(client, instructor):
    page = client.get(reverse(PAGE)).content.decode()
    assert 'name="rate_USD" value="12.41"' in page and 'name="rate_GHS"' not in page

    refused = client.post(reverse(PAGE), _typed(USD="13.5", EUR="0", JPY="abc", XOF="0.00001"))
    html = refused.content.decode()
    assert "Enter a rate above 0 for EUR, JPY, XOF." in html
    assert 'name="rate_USD" value="13.5"' in html  # what was typed is kept on the page
    assert currency.current_rates()["USD"] == "12.41"

    assert client.post(reverse(PAGE), _typed(USD="13.5")).status_code == 302
    assert currency.current_rates()["USD"] == "13.5"
    assert currency.current_rates()["GHS"] == "1"
    assert CurrencySettings.load().changed_by == instructor


@pytest.mark.django_db
def test_automatic_follows_the_feed_every_tuesday(client, instructor, monkeypatch):
    calls = _feed(monkeypatch)
    client.post(reverse(PAGE), {"mode": "automatic", "rate_USD": "99"})
    assert currency.current_rates()["USD"] == "11.5"
    assert CurrencySettings.load().mode == "automatic"

    client.get(reverse(PAGE))
    assert len(calls) == 1  # fresh rates are not asked for again
    old = timezone.now() - timedelta(days=8)
    CurrencySettings.objects.update(fetched_at=old, attempted_at=old)
    _feed(monkeypatch, usd="11.7500")
    client.get(reverse(PAGE))
    assert currency.current_rates()["USD"] == "11.75"

    # A feed that is down keeps the last rates and waits before trying again.
    CurrencySettings.objects.update(fetched_at=old, attempted_at=old)
    _broken_feed(monkeypatch)
    assert client.get(reverse(PAGE)).status_code == 200
    calls = _feed(monkeypatch, usd="1.0000")
    client.get(reverse(PAGE))
    assert calls == [] and currency.current_rates()["USD"] == "11.75"

    # Manual stops the updates.
    client.post(reverse(PAGE), _typed(USD="12"))
    CurrencySettings.objects.update(fetched_at=old, attempted_at=old)
    client.get(reverse(PAGE))
    assert calls == [] and currency.current_rates()["USD"] == "12"


@pytest.mark.django_db
def test_automatic_is_refused_when_the_feed_is_down(client, instructor, monkeypatch):
    _broken_feed(monkeypatch)
    html = client.post(reverse(PAGE), {"mode": "automatic"}, follow=True).content.decode()
    assert "Nothing was changed" in html
    assert CurrencySettings.load().mode == "manual" and not CurrencyRate.objects.exists()


def test_the_feed_answer_is_turned_into_cedis_and_checked(monkeypatch):
    per_dollar = {code: 2 for code in currency.CURRENCY_NAMES} | {"GHS": 12, "USD": 1}
    answer = {"time_last_update_unix": 1797206551, "rates": per_dollar}
    monkeypatch.setattr(currency.urllib.request, "urlopen", lambda *args, **kwargs: io.BytesIO(json.dumps(answer).encode()))
    rates, published = currency.fetch_rates()
    assert rates["USD"] == Decimal("12") and rates["EUR"] == Decimal("6") and "GHS" not in rates
    assert published.year == 2026
    for bad in (0, None, "x"):
        per_dollar["EUR"] = bad
        with pytest.raises(currency.CurrencyFeedError):
            currency.fetch_rates()
    del per_dollar["EUR"]
    with pytest.raises(currency.CurrencyFeedError):
        currency.fetch_rates()


@pytest.mark.django_db
def test_students_cannot_open_or_change_the_rates(client):
    client.force_login(User.objects.create_user(username="rates-student", email="rates-student@example.test", password="x"))
    assert client.get(reverse(PAGE)).status_code == 302
    client.post(reverse(PAGE), _typed(USD="1"))
    assert currency.current_rates()["USD"] == "12.41"


@pytest.mark.django_db
def test_a_saved_application_keeps_its_rate_until_its_currency_changes(client, instructor):
    ucr = _make_idf(instructor, "KGHTESTUCR9900000661").consignment_application.ucr
    party = {"physical_country": "GH", "physical_address": "Training address", "tel": "233"}
    payload = {
        "ucr_no": ucr.ucr_no, "exporter": {"name": "Fictional Exporter", **party}, "consignor": {"same": True},
        "importer": {"code": "Fictional Importer", **party}, "consignee": {"same": True},
        "shipment_date": "2026-12-14", "delivery_term": "FOB", "currency": "USD", "fob_fcy": "100", "items": [],
    }

    def save(**changes):
        answer = client.post(reverse("application-save"), {**payload, **changes}, content_type="application/json")
        assert answer.status_code == 200, answer.content
        return ConsignmentApplication.objects.get(pk=answer.json()["id"])

    record = save()
    client.post(reverse(PAGE), _typed(USD="20", EUR="30"))
    again = save(app_id=record.pk, fob_fcy="200")
    assert (again.exchange_rate, again.fob_ncy) == (Decimal("12.41"), Decimal("2482.00"))
    page = client.get(reverse("consignment-application-create"), {"app": record.pk})
    offered = {code: rate for code, _, rate in page.context["currency_items"]}
    assert (offered["USD"], offered["EUR"]) == ("12.41", "30")
    # The MDA application page uses the same form.
    mda_page = client.get(reverse("mda-consignment-application", args=(ConsignmentApplication.objects.get(ucr=ucr, status="submitted").mda_requests.get().pk,)))
    assert {code: rate for code, _, rate in mda_page.context["currency_items"]}["EUR"] == "30"

    assert save(app_id=record.pk, currency="EUR").exchange_rate == Decimal("30")
    assert save(app_id=record.pk, currency="USD").exchange_rate == Decimal("20")


@pytest.mark.django_db
def test_a_boe_keeps_the_rates_of_the_day_it_was_created(client, instructor):
    idf = _make_idf(instructor, "KGHTESTUCR9900000662")
    created = client.post(reverse("boe-create"), {
        "reuse": "IDF", "clearance_plan": "PMD", "idf_number": idf.application_no, "regime": "40", "cpc": "40A00", "zone": "ECO",
    }, content_type="application/json").json()
    declaration = BoeDeclaration.objects.get(job_no=created["job_no"])
    own_rate = declaration.form_data["exchange_rate"]
    save_url = reverse("boe-save-draft", args=(declaration.pk,))
    client.post(reverse(PAGE), _typed(USD="20", JPY="5", EUR="30"))

    client.post(save_url, {"section": "invoice", "fields": {"currency": "JPY", "fob_fcy": "100"}}, content_type="application/json")
    declaration.refresh_from_db()
    assert Decimal(declaration.form_data["exchange_rate"]) == Decimal(str(own_rate))
    # A yen BOE still prices the USD charge at that day's dollar.
    fee = boe_tax_figures({**declaration.form_data, "containers": [{"size": "40G0"}]})["declaration_rows"]
    assert next(row["payable"] for row in fee if row["code"] == "63") == "620.50"

    client.post(save_url, {"section": "invoice", "fields": {"currency": "EUR", "fob_fcy": "100"}}, content_type="application/json")
    declaration.refresh_from_db()
    assert (declaration.form_data["exchange_rate"], declaration.form_data["fob_ncy"]) == ("30", "3000.00")
