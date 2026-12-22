"""Simple Amendment: Correction Query, the declarant's amendment, Customs' answer and Ver. (2026-12-19)."""

import pytest
from django.urls import reverse

from scenarios.customs_process import process_state
from scenarios.models import BoeAmendment, BoeDeclaration
from tests.test_customs_desk import boe, instructor  # noqa: F401  (fixtures)

JSON = {"content_type": "application/json", "HTTP_ACCEPT": "application/json"}



def _step(client, boe, number, **extra):  # noqa: F811
    return client.post(reverse("customs-desk-step", args=(boe.pk,)), {"step": number, **extra})


def _start(client, boe):  # noqa: F811
    response = client.post(reverse("boe-amendment-start", args=(boe.pk,)))
    return BoeAmendment.objects.filter(declaration=boe).order_by("-pk").first(), response


def _amend(client, amendment, hs="7318160000", remark="CORRECTION"):
    client.post(reverse("boe-amendment-save", args=(amendment.pk,)), {"section": "item", "index": 0, "fields": {
        "hs_code": hs, "description": "STEEL NUTS", "gross_weight": "120", "net_weight": "110"}}, **JSON)
    client.post(reverse("boe-amendment-save", args=(amendment.pk,)), {"section": "remark", "remark": remark}, **JSON)
    return client.post(reverse("boe-amendment-action", args=(amendment.pk, "submit")))


@pytest.mark.django_db
def test_declarant_amends_while_with_the_classification_officer(client, boe, instructor):  # noqa: F811
    student = boe.owner
    create = client.get(reverse("create-simple-amendment")).content.decode()
    assert boe.job_no in create and 'data-boe-lookup="regime"' in create and 'data-reason=""' in create
    amendment, response = _start(client, boe)
    assert response.url == reverse("boe-amendment", args=(boe.pk, amendment.pk))
    page = client.get(response.url).content.decode()
    assert 'id="amendment-remark"' in page and 'data-amendment-submit' in page
    # Submit needs the remark.
    client.post(reverse("boe-amendment-action", args=(amendment.pk, "submit")))
    assert BoeAmendment.objects.get(pk=amendment.pk).status == "draft"
    _amend(client, amendment)
    amendment.refresh_from_db()
    boe.refresh_from_db()
    assert (amendment.status, amendment.version, boe.version) == ("submitted", 1, 1)
    assert boe.form_data["items"][0]["hs_code"] == "7318150000"  # unchanged until Customs approves
    assert ">SR</td>" in client.get(reverse("search-simple-amendment")).content.decode()
    # The BOE before the amendment is deactivated (Bernard, 2026-12-19).
    assert ">DE</td>" in client.get(reverse("search-boe-declaration")).content.decode()
    assert ">DE</td>" in client.get(reverse("search-boe-declaration"), {"status": "DE"}).content.decode()
    assert boe.job_no not in client.get(reverse("search-boe-declaration"), {"status": "SU"}).content.decode()
    # Customs answers before carrying on.
    client.force_login(instructor)
    assert "Answer the Simple Amendment" in client.get(reverse("customs-desk")).content.decode()
    detail = client.get(reverse("customs-desk-boe", args=(boe.pk,))).content.decode()
    assert "STEEL NUTS" in detail and "Complete this step" not in detail
    client.post(reverse("customs-desk-amendment", args=(boe.pk,)), {"decision": "approve"})
    boe.refresh_from_db()
    assert boe.form_data["items"][0]["hs_code"] == "7318160000" and boe.form_data["items"][0]["net_weight"] == "110"
    actions = list(boe.stage_events.order_by("created_at", "pk").values_list("name", flat=True))
    assert actions[-2:] == ["Simple Amendment Received", "Approve Simple Amendment"]
    # Carry on from Register Classification Result; now only a query opens an amendment.
    _step(client, boe, 4)
    client.force_login(student)
    assert "Correction Query" in client.get(reverse("create-simple-amendment")).content.decode()
    assert _start(client, boe)[0].status == "approved"


@pytest.mark.django_db
def test_query_after_pick_makes_the_officers_register_again(client, boe, instructor):  # noqa: F811
    student = boe.owner
    client.force_login(instructor)
    for number in (4, 5, 6, 7):
        _step(client, boe, number)
    _step(client, boe, 8, risk="Red")
    client.post(reverse("customs-desk-pick", args=(boe.pk,)))
    client.post(reverse("customs-desk-query", args=(boe.pk,)), {"remarks": "KINDLY PROVIDE SPECIFIC DESCRIPTION OF ITEM NO. 1"})
    state = process_state(BoeDeclaration.objects.get(pk=boe.pk))
    assert state["query_open"] and state["picked"]
    assert "Waiting for the student" in client.get(reverse("customs-desk")).content.decode()
    # The declarant sees the query and amends; a rejection lets them try again.
    client.force_login(student)
    page = client.get(reverse("boe-declaration", args=(boe.pk,))).content.decode()
    assert "KINDLY PROVIDE SPECIFIC DESCRIPTION" in page and ">Details</button>" in page
    first, _ = _start(client, boe)
    _amend(client, first)
    client.force_login(instructor)
    client.post(reverse("customs-desk-amendment", args=(boe.pk,)), {"decision": "reject", "remarks": "Still vague."})
    client.force_login(student)
    client.post(reverse("boe-amendment-action", args=(first.pk, "resubmit")))
    second = BoeAmendment.objects.filter(declaration=boe).order_by("-pk").first()
    assert second.pk != first.pk and second.status == "draft" and second.remark == "CORRECTION"
    _amend(client, second, remark="CORRECTION AGAIN")
    boe.refresh_from_db()
    assert boe.version == 2
    client.force_login(instructor)
    client.post(reverse("customs-desk-amendment", args=(boe.pk,)), {"decision": "approve"})
    # Registered again: classification, verification, supervisor, then Re-Selectivity.
    for number in (4, 6, 7):
        assert _step(client, boe, number).status_code == 302
    _step(client, boe, 8, risk="Red")
    risk = boe.stage_events.filter(name="Risk Selectivity").order_by("-created_at", "-pk").first()
    assert risk.remarks == "[Re-Selectivity] Red"
    _step(client, boe, 9)
    assert BoeDeclaration.objects.get(pk=boe.pk).status == "assessed"
    names = list(boe.stage_events.order_by("created_at", "pk").values_list("name", flat=True))
    assert names.count("Register Classification Result") == 2 and names.count("Assign Valuation Officer") == 1


@pytest.mark.django_db
def test_amendment_is_impossible_without_a_query_once_classified(client, boe, instructor):  # noqa: F811
    student = boe.owner
    client.force_login(instructor)
    _step(client, boe, 4)
    client.force_login(student)
    html = client.get(reverse("create-simple-amendment")).content.decode()
    assert "A Simple Amendment can be made only when Customs sends a Correction Query." in html
    _start(client, boe)
    assert not BoeAmendment.objects.exists()
    # Only HS, description and weights change; a draft can be deleted.
    client.force_login(instructor)
    client.post(reverse("customs-desk-query", args=(boe.pk,)), {"remarks": "Correct the HS."})
    client.force_login(student)
    amendment, _ = _start(client, boe)
    client.post(reverse("boe-amendment-save", args=(amendment.pk,)), {"section": "item", "index": 0, "fields": {"cpc": "99999", "description": "X"}}, **JSON)
    amendment.refresh_from_db()
    assert amendment.form_data["items"][0].get("cpc") != "99999" and amendment.form_data["items"][0]["description"] == "X"
    client.post(reverse("boe-amendment-action", args=(amendment.pk, "delete")))
    assert not BoeAmendment.objects.exists()


def test_vehicle_hs_codes():
    from scenarios.vehicle import VEHICLE_KEYS, is_vehicle_hs
    assert is_vehicle_hs("8703.24.00.00") and is_vehicle_hs("8711100000") and not is_vehicle_hs("8706000000")
    assert "vehicle_make_name" in VEHICLE_KEYS and "chassis_number" in VEHICLE_KEYS


@pytest.mark.django_db
def test_vehicle_information_is_saved_shown_and_amendable(client, boe, instructor):  # noqa: F811
    data = boe.form_data
    data["items"][0]["hs_code"] = "8703240000"
    BoeDeclaration.objects.filter(pk=boe.pk).update(form_data=data, status="draft")
    client.post(reverse("boe-save-draft", args=(boe.pk,)), {"section": "item", "index": 0, "fields": {
        "chassis_number": "TRN-CHASSIS-001", "vehicle_make": "00001", "vehicle_make_name": "TRAINING MAKE"}}, **JSON)
    boe.refresh_from_db()
    assert boe.form_data["items"][0]["chassis_number"] == "TRN-CHASSIS-001"
    html = client.get(reverse("boe-declaration", args=(boe.pk,))).content.decode()
    assert "Vehicle Information" in html and "TRN-CHASSIS-001" in html and "data-vehicle-section data-vehicle-values" in html
    BoeDeclaration.objects.filter(pk=boe.pk).update(status="submitted")
    amendment, _ = _start(client, boe)
    client.post(reverse("boe-amendment-save", args=(amendment.pk,)), {"section": "item", "index": 0, "fields": {"chassis_number": "TRN-CHASSIS-002"}}, **JSON)
    amendment.refresh_from_db()
    assert amendment.form_data["items"][0]["chassis_number"] == "TRN-CHASSIS-002"
    assert {"field": "Chassis Number", "before": "TRN-CHASSIS-001", "after": "TRN-CHASSIS-002", "item": "0001"} in __import__("scenarios.boe_amendment", fromlist=["changes"]).changes(amendment)


@pytest.mark.django_db
def test_draft_amendment_has_tax_tab_and_submitted_one_shows_response(client, boe, instructor):  # noqa: F811
    """Bernard 2026-12-19: Tax while a draft; Customs Response and Bill of Tax once submitted."""
    amendment, _ = _start(client, boe)
    page = client.get(reverse("boe-amendment", args=(boe.pk, amendment.pk))).content.decode()
    assert 'data-boe-tab="tax"' in page and 'class="boe-tab" data-boe-tab="response"' not in page and 'class="boe-tab" data-boe-tab="bill"' not in page
    assert reverse("boe-amendment-compute-tax", args=(amendment.pk,)) in page
    assert "tax" in client.post(reverse("boe-amendment-compute-tax", args=(amendment.pk,))).json()
    _amend(client, amendment)
    page = client.get(reverse("boe-amendment", args=(boe.pk, amendment.pk))).content.decode()
    assert 'class="boe-tab" data-boe-tab="response"' in page and 'class="boe-tab" data-boe-tab="bill"' in page
    assert 'class="boe-tab" data-boe-tab="tax"' not in page
