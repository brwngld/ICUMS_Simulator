"""The BOE Assessment tab: its tables, the frozen figures and Accept."""
import re

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from scenarios.models import BoeDeclaration, BoeStageEvent, GhanaHSCode
from tests.test_boe_declaration import _make_idf

User = get_user_model()
HS = "7318150000"


@pytest.fixture
def boe(client):
    owner = User.objects.create_user(username="boe-assess", email="boe-assess@example.test", password="x", is_staff=True)
    client.force_login(owner)
    idf = _make_idf(owner, "KGHTESTUCR9900000888")
    created = client.post(reverse("boe-create"), {
        "reuse": "IDF", "clearance_plan": "PMD", "idf_number": idf.application_no, "regime": "40", "cpc": "40A00", "zone": "ECO",
    }, content_type="application/json").json()
    declaration = BoeDeclaration.objects.get(job_no=created["job_no"])
    GhanaHSCode.objects.update_or_create(code=HS, defaults={"description": "Bolts", "import_duty": "20", "import_vat": "0", "nhil_rate": "0"})
    item = {"hs_code": HS, "cpc": "40A00", "valuation_method": "6. Fall-back Value", "country_of_origin": "DE"}
    declaration.form_data = {**declaration.form_data, "currency": "EUR", "containers": [], "items": [
        {**item, "fob_fcy": "100.00", "fob_ncy": "1000.00", "freight_fcy": "10.00", "freight_ncy": "100.00", "customs_value_fcy": "110.00", "customs_value_ncy": "1100.00"},
        {**item, "fob_fcy": "200.00", "fob_ncy": "2000.00", "freight_fcy": "20.00", "freight_ncy": "200.00", "customs_value_fcy": "220.00", "customs_value_ncy": "2200.00"},
    ]}
    declaration.save(update_fields=("form_data",))
    return declaration


def rate_in_force(declaration):
    """Make the BOE's own exchange rate the rate in force, so Submit accepts it (2026-12-17)."""
    from decimal import Decimal

    from scenarios.models import CurrencyRate

    data = BoeDeclaration.objects.get(pk=declaration.pk).form_data or {}
    code = str(data.get("currency") or "").split(",", 1)[0].strip().upper()
    if code and code != "GHS" and data.get("exchange_rate"):
        CurrencyRate.objects.update_or_create(code=code, defaults={"rate": Decimal(str(data["exchange_rate"]))})


def _assess(client, declaration):
    rate_in_force(declaration)
    client.post(reverse("boe-submit", args=(declaration.pk,)))
    BoeStageEvent.objects.create(declaration=BoeDeclaration.objects.get(pk=declaration.pk), name="Assessment")
    return BoeDeclaration.objects.get(pk=declaration.pk)


@pytest.mark.django_db
def test_totals_cover_all_items_and_each_item_has_its_own_tables(client, boe):
    declaration = _assess(client, boe)
    response = client.get(reverse("boe-declaration", args=(boe.pk,)))
    assessment = response.context["assessment"]
    assert assessment["currency"] == "EUR"
    assert (assessment["values"]["fob_ncy"], assessment["values"]["freight_fcy"], assessment["values"]["customs_value_ncy"]) == ("3,000.00", "30.00", "3,300.00")
    first, second = assessment["items"]
    assert (first["values"]["customs_value_ncy"], second["values"]["customs_value_ncy"]) == ("1,100.00", "2,200.00")
    assert (first["valuation"], first["origin"]) == ("6", "DE")
    assert {row["code"]: row["payable"] for row in first["rows"]}["01"] == "220.00"
    assert {row["code"]: row["payable"] for row in assessment["figures"]["declaration_rows"]}["01"] == "660.00"
    assert assessment["figures"]["totals"]["payable"] == f"{declaration.assessment_total:,.2f}"
    html = response.content.decode()
    assert html.count("data-assess-detail=") == 2
    assert len(re.findall(r'data-assess-detail="\d+" hidden', html)) == 1


@pytest.mark.django_db
def test_a_later_tariff_change_leaves_an_assessed_boe_alone(client, boe):
    _assess(client, boe)
    url = reverse("boe-declaration", args=(boe.pk,))
    before = client.get(url).context["assessment"]["figures"]
    GhanaHSCode.objects.filter(code=HS).update(import_duty="35")
    assert client.get(url).context["assessment"]["figures"] == before


@pytest.mark.django_db
def test_accept_returns_to_the_assessment_tab(client, boe):
    accept = reverse("boe-accept", args=(boe.pk,))
    page = reverse("boe-declaration", args=(boe.pk,))
    assert client.get(accept).status_code == 405
    client.post(accept)
    assert BoeDeclaration.objects.get(pk=boe.pk).status == "draft"

    _assess(client, boe)
    assert b">Accept</button>" in client.get(page).content
    other = User.objects.create_user(username="boe-other", email="boe-other@example.test", password="x", is_staff=True)
    client.force_login(other)
    assert client.post(accept).status_code == 404
    client.force_login(boe.owner)

    response = client.post(accept)
    assert response.url == f"{page}#assessment"
    assert BoeDeclaration.objects.get(pk=boe.pk).status == "accepted"
    html = client.get(page).content
    assert b">Accept</button>" not in html
    assert b"becomes available once" not in html
