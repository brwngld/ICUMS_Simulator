"""Classification & Valuation on the Customs desk (2026-12-19)."""

from decimal import Decimal

import pytest
from django.urls import reverse

from scenarios.boe_officer import assessed_form_data
from scenarios.models import BoeDeclaration, GhanaHSCode
from tests.test_customs_desk import boe, instructor  # noqa: F401  (fixtures)


def _priced(boe):  # noqa: F811
    GhanaHSCode.objects.update_or_create(code="7318150000", defaults={"description": "Bolts", "import_duty": "10", "import_vat": "0", "nhil_rate": "0"})
    GhanaHSCode.objects.update_or_create(code="7318160000", defaults={"description": "Nuts", "import_duty": "20", "import_vat": "0", "nhil_rate": "0"})
    data = boe.form_data
    data.update({"currency": "USD", "exchange_rate": "10"})
    data["items"][0].update({"fob_fcy": "100.00", "fob_ncy": "1000.00", "freight_fcy": "0", "insurance_fcy": "0", "other_costs_fcy": "0",
                             "customs_value_fcy": "100.00", "customs_value_ncy": "1000.00", "valuation_method": "1. Transaction Value"})
    BoeDeclaration.objects.filter(pk=boe.pk).update(form_data=data)
    return BoeDeclaration.objects.get(pk=boe.pk)


def _value(client, boe, **fields):  # noqa: F811
    return client.post(reverse("customs-desk-valuation", args=(boe.pk,)), {"index": 0, **fields})


@pytest.mark.django_db
def test_officers_change_hs_and_value_and_the_duty_follows(client, boe, instructor):  # noqa: F811
    boe = _priced(boe)
    client.force_login(instructor)
    page = client.get(reverse("customs-desk-boe", args=(boe.pk,))).content.decode()
    assert "Classification &amp; Valuation" in page and 'data-lookup="hs"' in page
    # Unknown HS codes and bad numbers are refused.
    _value(client, boe, hs_code="0000000001")
    _value(client, boe, fob="-5")
    assert BoeDeclaration.objects.get(pk=boe.pk).officer_values == {}
    # The same figures as declared are not a change.
    _value(client, boe, hs_code="7318150000", fob="100", freight="0", insurance="0", other_costs="0")
    assert BoeDeclaration.objects.get(pk=boe.pk).officer_values == {}
    _value(client, boe, hs_code="7318160000", fob="150", freight="10", insurance="0", other_costs="0")
    boe.refresh_from_db()
    item = assessed_form_data(boe)["items"][0]
    assert (item["hs_code"], item["customs_value_fcy"], item["customs_value_ncy"], item["valuation_method"]) == ("7318160000", "160.00", "1600.00", "6. Fall-back Value")
    assert boe.form_data["items"][0]["hs_code"] == "7318150000"  # the declaration keeps what was declared
    for number in range(4, 9):
        client.post(reverse("customs-desk-step", args=(boe.pk,)), {"step": number, "risk": "Green"})
    client.post(reverse("customs-desk-step", args=(boe.pk,)), {"step": 9})
    boe.refresh_from_db()
    assert boe.status == "assessed"
    duty = next(row for row in boe.assessment_figures["items"][0]["rows"] if row["code"] == "01")
    assert Decimal(duty["payable"]) == Decimal("320.00")  # 20% of 1,600
    # Locked once assessed; the learner sees declared beside assessed.
    _value(client, boe, hs_code="7318150000")
    assert BoeDeclaration.objects.get(pk=boe.pk).officer_values["0"]["hs_code"] == "7318160000"
    client.force_login(boe.owner)
    assessment = client.get(reverse("boe-declaration", args=(boe.pk,))).context["assessment"]
    row = assessment["items"][0]
    assert (row["declared"]["hs_code"], row["assessed"]["hs_code"]) == ("7318150000", "7318160000")
    assert (row["declared"]["valuation"], row["assessed"]["valuation"]) == ("1", "6")
    assert (assessment["declared_values"]["customs_value_ncy"], assessment["values"]["customs_value_ncy"]) == ("1,000.00", "1,600.00")


@pytest.mark.django_db
def test_reset_brings_back_the_declared_figures(client, boe, instructor):  # noqa: F811
    boe = _priced(boe)
    client.force_login(instructor)
    _value(client, boe, fob="200")
    assert BoeDeclaration.objects.get(pk=boe.pk).officer_values["0"]["fob_fcy"] == "200.00"
    _value(client, boe, action="reset")
    assert BoeDeclaration.objects.get(pk=boe.pk).officer_values == {}


@pytest.mark.django_db
def test_vehicle_values_and_save_and_next(client, boe, instructor):  # noqa: F811
    """HDV, discount and depreciation are kept for vehicle items only; Save and next opens the next item."""
    boe = _priced(boe)
    data = boe.form_data
    data["items"].append({**data["items"][0], "hs_code": "8703239000", "description": "USED SALOON CAR"})
    BoeDeclaration.objects.filter(pk=boe.pk).update(form_data=data)
    GhanaHSCode.objects.update_or_create(code="8703239000", defaults={"description": "Cars", "import_duty": "20", "import_vat": "0", "nhil_rate": "0"})
    client.force_login(instructor)
    page = client.get(reverse("customs-desk-boe", args=(boe.pk,))).content.decode()
    assert 'name="hdv"' in page and page.count('class="cdx-item" data-editor=') == 2 and "Save and next item" in page
    # Not on ordinary goods.
    _value(client, boe, hdv="5000")
    assert BoeDeclaration.objects.get(pk=boe.pk).officer_values == {}
    response = client.post(reverse("customs-desk-valuation", args=(boe.pk,)), {"index": 1, "hdv": "5000", "vehicle_discount": "10", "depreciation": "150"})
    assert BoeDeclaration.objects.get(pk=boe.pk).officer_values == {}  # 150% is refused
    response = client.post(reverse("customs-desk-valuation", args=(boe.pk,)), {"index": 0, "fob": "120", "next": "1"})
    assert response.url.endswith("?item=1#customs-item")
    client.post(reverse("customs-desk-valuation", args=(boe.pk,)), {"index": 1, "hdv": "5000", "vehicle_discount": "10", "depreciation": "20"})
    saved = BoeDeclaration.objects.get(pk=boe.pk).officer_values["1"]
    assert (saved["hdv"], saved["vehicle_discount"], saved["depreciation"]) == ("5000.00", "10.00", "20.00")
    assert "hs_code" not in saved and "fob_fcy" not in saved  # the vehicle values alone do not change the valuation
    page = client.get(reverse("customs-desk-boe", args=(boe.pk,)) + "?item=1").content.decode()
    assert 'data-editor="1" method="post"' in page and 'value="5000.00"' in page
    for number in range(4, 9):
        client.post(reverse("customs-desk-step", args=(boe.pk,)), {"step": number, "risk": "Green"})
    client.post(reverse("customs-desk-step", args=(boe.pk,)), {"step": 9})
    client.force_login(boe.owner)
    vehicle = client.get(reverse("boe-declaration", args=(boe.pk,))).context["assessment"]["items"][1]["vehicle"]
    assert vehicle == {"hdv": "5,000.00", "discount": "10", "depreciation": "20", "discount_amount": "500.00", "depreciation_amount": "1,000.00"}
