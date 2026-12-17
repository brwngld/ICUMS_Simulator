"""The BOE checks its BL/AWB against Cargo Tracking under its CL. Plan (2026-12-17).

A BL is manifested once it reaches Carry In Terminal (terminal WTTMA1MPS3) or
Gate In Confirm (every other terminal). DPM needs a manifested BL; PMD goes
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


def _cargo_bl(owner, terminal="TRNTERM1", number="MAEU26000001"):
    manifest = CargoManifest.objects.create(
        number="26MAE000001", carrier_code="MAE", vessel_name="MV Sample Star", voyage_no="001", port_of_loading="CNSHA",
        port_of_discharge="GHTEM", customs_office="TMA1", estimated_arrival=date(2026, 12, 20), carrier="Sample Line",
        created_by=owner,
    )
    return CargoBl.objects.create(
        manifest=manifest, sequence=1, number=number, gross_weight=Decimal("100"), description="Sample goods",
        terminal_code=terminal, terminal_name="Terminal", delivery_code="DEL1", delivery_name="Delivery place",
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
    bl = _cargo_bl(user)
    _reach(bl, 1, 2, 5, 6)
    for number in (bl.number, "NOT-ON-ANY-MANIFEST"):
        refused = _save_bl(client, declaration, number)
        assert refused.status_code == 400 and "can't use DPM. Use PMD instead" in refused.json()["error"]
    _reach(bl, 7, 8, 9)  # Gate In Confirm
    assert "has been submitted" in _save_bl(client, declaration, bl.number).json()["error"]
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
def test_wttma1mps3_bls_use_carry_in_terminal_instead_of_gate_in(client):
    user, declaration = _boe(client, "DPM", "KGHTESTUCR9902000004")
    bl = _cargo_bl(user, terminal="WTTMA1MPS3")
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
