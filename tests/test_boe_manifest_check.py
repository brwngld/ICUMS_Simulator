"""The BOE checks its BL/AWB against Cargo Tracking under its CL. Plan (2026-12-17).

A BL is manifested once it reaches Carry In Terminal (final destination
WTTMA1MPS3) or Gate In Confirm (every other final destination). DPM needs a manifested BL; PMD goes
ahead without one, but once the BL is manifested the Manifest No. is needed.
"""

from datetime import date
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from scenarios.cargo_tracking import bl_stages
from scenarios.models import BoeDeclaration, CargoBl, CargoManifest, CargoTrackingEvent
from tests.test_boe_assessment_tab import rate_in_force
from tests.test_boe_declaration import _make_idf

User = get_user_model()
JSON = {"content_type": "application/json", "HTTP_ACCEPT": "application/json"}


def _boe(client, plan, ucr_no):
    user = User.objects.create_user(username=f"manifest-{ucr_no[-4:]}", password="x", is_staff=True)
    client.force_login(user)
    idf = _make_idf(user, ucr_no)
    created = client.post(reverse("boe-create"), {
        "reuse": "IDF", "clearance_plan": plan, "idf_number": idf.application_no, "regime": "40", "cpc": "40A00", "zone": "GEN",
    }, content_type="application/json")
    assert created.status_code == 200, created.content
    return user, BoeDeclaration.objects.get(job_no=created.json()["job_no"])


def _cargo_bl(owner, delivery="WITMA1GVHE", number="MAEU26000001"):
    manifest = CargoManifest.objects.create(
        number="26MAE000001", carrier_code="MAE", vessel_name="MV Sample Star", voyage_no="001", port_of_loading="CNSHA",
        port_of_discharge="GHTEM", customs_office="TMA1", estimated_arrival=date(2026, 12, 20), carrier="Sample Line",
        created_by=owner,
    )
    return CargoBl.objects.create(
        manifest=manifest, sequence=1, number=number, gross_weight=Decimal("100"), description="Sample goods",
        terminal_code="WTTMA1MPS3", terminal_name="Terminal", delivery_code=delivery, delivery_name="Delivery place",
    )


def _reach(bl, *stages):
    for stage in stages:
        CargoTrackingEvent.objects.create(bl=bl, stage=stage, at=timezone.now())


def _save_bl(client, declaration, bl_no, manifest_no=""):
    return client.post(reverse("boe-save-draft", args=(declaration.pk,)),
                       {"section": "bl_awb", "fields": {"bl_awb_no": bl_no, "manifest_no": manifest_no}}, **JSON)


@pytest.mark.django_db
def test_create_needs_a_cl_plan_and_the_boe_shows_it(client):
    user = User.objects.create_user(username="manifest-plan", password="x", is_staff=True)
    client.force_login(user)
    idf = _make_idf(user, "KGHTESTUCR9902000001")
    body = {"reuse": "IDF", "idf_number": idf.application_no, "regime": "40", "cpc": "40A00", "zone": "GEN"}
    refused = client.post(reverse("boe-create"), body, content_type="application/json")
    assert refused.status_code == 400 and refused.json()["error"] == "Select the CL. Plan before creating the declaration."
    made = client.post(reverse("boe-create"), {**body, "clearance_plan": "PMD"}, content_type="application/json").json()
    page = client.get(made["url"]).content.decode()
    assert "PMD, Pre-Manifest Declaration" in page and "Post-Arrival" not in page


@pytest.mark.django_db
def test_dpm_needs_a_manifested_bl(client):
    user, declaration = _boe(client, "DPM", "KGHTESTUCR9902000002")
    page = client.get(reverse("boe-declaration", args=(declaration.pk,))).content.decode()
    assert 'id="boe-bl-filter-mn" style="width:100%;" required>' in page  # the pop-up needs the Manifest No. under DPM
    bl = _cargo_bl(user)
    _reach(bl, 1, 2, 5, 6)
    for number in (bl.number, "NOT-ON-ANY-MANIFEST"):
        refused = _save_bl(client, declaration, number)
        assert refused.status_code == 400 and "can't use DPM. Use PMD instead" in refused.json()["error"]
    assert bl.cargo_reference in _save_bl(client, declaration, bl.number).json()["error"]
    _reach(bl, 7, 8, 9)  # Gate In Confirm
    blank = _save_bl(client, declaration, bl.number).json()["error"]
    assert "has been submitted" in blank and f"Its Cargo Reference No. is {bl.cargo_reference}: enter 26MAE000001" in blank
    assert "is not the manifest" in _save_bl(client, declaration, bl.number, "26MAE000002").json()["error"]
    assert _save_bl(client, declaration, bl.number, "26mae000001").status_code == 200


@pytest.mark.django_db
def test_pmd_goes_ahead_until_the_bl_is_manifested_then_needs_the_manifest_no(client):
    user, declaration = _boe(client, "PMD", "KGHTESTUCR9902000003")
    bl = _cargo_bl(user)
    _reach(bl, 1, 2, 5, 6)
    assert _save_bl(client, declaration, bl.number).status_code == 200
    _reach(bl, 7, 8, 9)
    # Submit, as well as the next save, now asks for the Manifest No.
    rate_in_force(declaration)
    submitted = client.post(reverse("boe-submit", args=(declaration.pk,)), HTTP_ACCEPT="application/json")
    assert submitted.status_code == 400 and "has been submitted" in submitted.json()["error"]
    assert _save_bl(client, declaration, bl.number).status_code == 400
    assert _save_bl(client, declaration, bl.number, "26MAE000001").status_code == 200


@pytest.mark.django_db
def test_bls_bound_for_wttma1mps3_use_carry_in_terminal_instead_of_gate_in(client):
    user, declaration = _boe(client, "DPM", "KGHTESTUCR9902000004")
    bl = _cargo_bl(user, delivery="WTTMA1MPS3")
    assert [stage.number for stage in bl_stages(bl)] == [1, 2, 5, 6, 10]
    assert [stage.name for stage in bl_stages(bl)][-1] == "Carry In Terminal"
    _reach(bl, 1, 2, 5, 6, 9)  # Gate In Confirm does not count at this terminal
    assert "can't use DPM" in _save_bl(client, declaration, bl.number).json()["error"]
    _reach(bl, 10)
    assert "has been submitted" in _save_bl(client, declaration, bl.number).json()["error"]
    assert _save_bl(client, declaration, bl.number, "26MAE000001").status_code == 200


@pytest.mark.django_db
def test_nbd_is_not_checked_against_cargo_tracking(client):
    _user, declaration = _boe(client, "NBD", "KGHTESTUCR9902000005")
    assert _save_bl(client, declaration, "NOT-ON-ANY-MANIFEST").status_code == 200


@pytest.mark.django_db
def test_submit_releases_the_bl_only_when_the_boe_carries_its_manifest(client):
    user, declaration = _boe(client, "DPM", "KGHTESTUCR9902000006")
    bl = _cargo_bl(user)
    _reach(bl, 1, 2, 5, 6, 7, 8, 9)
    assert _save_bl(client, declaration, bl.number, "26MAE000001").status_code == 200
    rate_in_force(declaration)
    assert client.post(reverse("boe-submit", args=(declaration.pk,)), HTTP_ACCEPT="application/json").status_code in (200, 302)
    assert list(bl.events.values_list("stage", flat=True)) == [1, 2, 5, 6, 7, 8, 9, 11]
    # The instructor then records the two gate outs at the final destination.
    from scenarios.cargo_tracking import bl_stages, progress

    assert progress(bl_stages(bl), bl.events.all())[0].name == "Gate Out Confirm"


@pytest.mark.django_db
def test_a_pmd_boe_without_the_manifest_does_not_release_the_bl(client):
    user, declaration = _boe(client, "PMD", "KGHTESTUCR9902000007")
    bl = _cargo_bl(user)
    _reach(bl, 1, 2, 5, 6)
    assert _save_bl(client, declaration, bl.number).status_code == 200
    rate_in_force(declaration)
    client.post(reverse("boe-submit", args=(declaration.pk,)), HTTP_ACCEPT="application/json")
    assert not bl.events.filter(stage=11).exists()


@pytest.mark.django_db
def test_gate_out_reports_the_carry_in_and_a_new_final_destination_keeps_the_stages(client):
    from scenarios.cargo_tracking import record_stage, undo_stage, update_bl

    user = User.objects.create_user(username="manifest-gate", password="x", is_staff=True)
    bl = _cargo_bl(user)
    _reach(bl, 1, 2, 5, 6)
    record_stage(bl.pk, user, 7)
    assert list(bl.events.values_list("stage", flat=True)) == [1, 2, 5, 6, 7, 8]
    undo_stage(bl.pk, 7)
    assert list(bl.events.values_list("stage", flat=True)) == [1, 2, 5, 6]
    # Bound for MPS3 first, then sent elsewhere after leaving the terminal: nothing is cleared,
    # and the carry in at the new final destination is reported.
    bl.delivery_code = "WTTMA1MPS3"
    update_bl(bl)
    CargoTrackingEvent.objects.create(bl=bl, stage=7, at=timezone.now())
    bl.delivery_code = "WITMA1REET"
    update_bl(bl)
    assert list(bl.events.values_list("stage", flat=True)) == [1, 2, 5, 6, 7, 8]


@pytest.mark.django_db
def test_click_to_select_lists_submitted_bls_and_what_they_fill(client):
    user, declaration = _boe(client, "PMD", "KGHTESTUCR9902000008")
    bl = _cargo_bl(user)
    lookup = lambda **params: client.get(reverse("boe-bl-lookup"), params).json()["results"]
    assert lookup(bl="MAEU26") == []  # not submitted yet
    _reach(bl, 1)
    [row] = lookup(bl="maeu26", mn="26MAE")
    assert (row["bl_no"], row["manifest_no"], row["warehouse"]) == ("MAEU26000001", "26MAE000001", "WITMA1GVHE, Delivery place")
    assert row["fill"]["port_of_loading"][0] == "CNSHA" and row["fill"]["location"] == ["WITMA1GVHE", "Delivery place"]
    assert lookup() == [] and lookup(mn="26MAE") == [] and lookup(bl="NOPE") == []
    page = client.get(reverse("boe-declaration", args=(declaration.pk,))).content.decode()
    # PMD: only BL No. is required in the pop-up; DPM needs the Manifest No. too.
    assert 'id="boe-bl-select" type="button" >' in page and "Transportation Information List" in page
    assert 'id="boe-bl-filter-bl" style="width:100%;" required>' in page and 'id="boe-bl-filter-mn" style="width:100%;">' in page
