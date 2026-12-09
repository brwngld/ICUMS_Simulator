"""The consignment application save and submit while recording (2026-12-04).

A recording save runs the ordinary save's own validation, so empty number
fields are accepted and every field of the form is kept, and the record stays
scoped to the recording.
"""
import json

import pytest
from django.test import Client, override_settings
from django.urls import reverse

from demonstration_world import demo_ucr, recording
from hybrid import demonstrations
from hybrid.models import DemonstrationEvent
from scenarios.models import ConsignmentApplication, UcrDeclaration

enabled = override_settings(DEMONSTRATION_RECORDING_ENABLED=True)


def _bound_client(world):
    client = Client()
    client.force_login(world["instructor"])
    store = client.session
    store[demonstrations.ACTIVE_SESSION_KEY] = str(world["session"].pk)
    store.save()
    return client


def _party(name, country):
    return {"same": False, "name": name, "code": name, "physical_country": country,
            "physical_address": "1 Training Road", "tel": "0200000000"}


def _payload(ucr_no, **overrides):
    payload = {
        "ucr_no": ucr_no,
        "exporter": _party("Training Exporter", "IE"),
        "consignor": {"same": True},
        "importer": _party("C0000000007, Training Importer", "GH"),
        "consignee": {"same": True},
        "vessel_name": "MV TRAINING STAR", "port_arrival": "GHTEM", "currency": "",
        "fob_fcy": "", "freight_fcy": "", "insurance_fcy": "", "exchange_rate": "",
        "shipment_date": "2026-12-01",
    }
    payload.update(overrides)
    return payload


def _issued(world):
    return demo_ucr(world["session"], ucr_no="DEMOUCR26TEST1", status=UcrDeclaration.Status.SUBMITTED)


@enabled
@pytest.mark.django_db
def test_a_recording_save_accepts_empty_numbers_and_keeps_every_field(db):
    world = recording("cons-save")
    ucr = _issued(world)

    response = _bound_client(world).post(
        reverse("application-save"), data=json.dumps(_payload(ucr.ucr_no)), content_type="application/json",
    )

    assert response.status_code == 200, response.content
    record = ConsignmentApplication.all_objects.get()
    assert record.demonstration_session_id == world["session"].pk
    assert (record.vessel_name, record.port_arrival, record.fob_fcy) == ("MV TRAINING STAR", "GHTEM", None)
    assert record.consignor_name == "Training Exporter"
    assert str(record.shipment_date) == "2026-12-01"
    assert not ConsignmentApplication.objects.exists()
    assert DemonstrationEvent.objects.filter(action_code="consignment.saved").count() == 1


@enabled
@pytest.mark.django_db
def test_a_recording_save_reports_missing_fields_like_the_ordinary_save(db):
    world = recording("cons-missing")
    ucr = _issued(world)
    payload = _payload(ucr.ucr_no, exporter={"same": False, "name": ""})

    response = _bound_client(world).post(reverse("application-save"), data=json.dumps(payload), content_type="application/json")

    assert response.status_code == 400
    assert "Complete all required General fields" in response.json()["error"]
    assert not ConsignmentApplication.all_objects.exists()


@enabled
@pytest.mark.django_db
def test_a_recording_submit_keeps_the_last_changes(db):
    world = recording("cons-submit")
    ucr = _issued(world)
    client = _bound_client(world)
    saved = client.post(reverse("application-save"), data=json.dumps(_payload(ucr.ucr_no)), content_type="application/json").json()

    response = client.post(
        reverse("application-submit"),
        data=json.dumps(_payload(ucr.ucr_no, app_id=saved["id"], vessel_name="MV CHANGED")),
        content_type="application/json",
    )

    assert response.status_code == 200, response.content
    record = ConsignmentApplication.all_objects.get()
    assert (record.status, record.vessel_name) == (ConsignmentApplication.Status.SUBMITTED, "MV CHANGED")
