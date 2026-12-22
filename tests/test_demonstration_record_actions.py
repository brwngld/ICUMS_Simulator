"""Clone, Amend, Delete, Copy Application and Create Application By BOE Info inside a demonstration
recording (2026-12-22). Forms are posted from the studio's iframe, as recorded."""
import json

import pytest
from django.test import override_settings
from django.urls import reverse

from demonstration_world import demo_ucr, ordinary_ucr, recording
from hybrid import conversion, demonstrations
from scenarios.models import (
    BoeDeclaration, ConsignmentApplication, MdaAgency, MdaApplication, MdaConsignmentRequest, MdaProcess, UcrDeclaration,
)
from tests.test_boe_declaration import _make_idf
from tests.test_demonstration_conversion import act, clicked, drive

FRAME = {"HTTP_SEC_FETCH_DEST": "iframe", "HTTP_SEC_FETCH_SITE": "same-origin"}
SUBMITTED = UcrDeclaration.Status.SUBMITTED


@pytest.fixture(autouse=True)
def studio(tmp_path):
    with override_settings(DEMONSTRATION_RECORDING_ENABLED=True, DEBUG=True, MEDIA_ROOT=str(tmp_path)):
        yield


@pytest.fixture
def world(client, db):
    world = recording("record-actions")
    client.force_login(world["instructor"])
    store = client.session
    store[demonstrations.ACTIVE_SESSION_KEY] = str(world["session"].pk)
    store.save()
    return world


def _codes(world):
    return list(world["session"].events.filter(event_type__startswith="record_").order_by("sequence")
                .values_list("action_code", flat=True))


def _own(world, *records):
    for record in records:
        type(record)._base_manager.filter(pk=record.pk).update(demonstration_session=world["session"])
        record.refresh_from_db()


def _idf(world, number, idf_no):
    """A recorded UCR, consignment application and draft MDA application."""
    idf = _make_idf(world["instructor"], number, idf_no)
    _own(world, idf.consignment_application.ucr, idf.consignment_application, idf)
    return idf


def _agency(code, application):
    agency = MdaAgency.objects.get_or_create(code=code, defaults={"name": f"{code} agency"})[0]
    application = MdaApplication.objects.create(mda=agency, code=application, name=application)
    process = MdaProcess.objects.create(application=application, code="NEW1", name="New")
    return {"mda_id": agency.pk, "application_id": application.pk, "process_id": process.pk, "consignment_type": "SG"}


def test_clone_makes_a_recorded_draft_and_opens_it(client, world):
    ucr = demo_ucr(world["session"], ucr_no="DEMOCLONE0001", status=SUBMITTED, regime="IM", documents=[{"code": "003"}])
    drive(world, route_name="single-window-search-ucr")
    act(world, clicked("Clone", "sem:button:Clone"), route="single-window-search-ucr")
    response = client.post(reverse("ucr-clone", args=(ucr.pk,)), **FRAME)
    clone = UcrDeclaration.all_objects.get(derivation="clone")
    assert response.url.endswith(f"?draft={clone.pk}")
    assert (clone.demonstration_session_id, clone.status, clone.documents) == (world["session"].pk, "draft", [])
    assert clone.temp_no.startswith(UcrDeclaration.DEMO_TEMP_PREFIX) and clone.exporter_name == "ACME Trading"
    assert clone.temp_no in client.get(response.url, **FRAME).content.decode()
    assert _codes(world) == ["ucr.cloned"]
    steps = conversion.proposals_for(world["session"])
    # The save's step covers the Create UCR screen it opens: no step sends a learner to a blank form.
    assert not [step for step in steps if step["action"] == "open" and step["screen"] == "single-window-create-ucr"]
    assert steps[-1]["title"] == "Click Clone" and steps[-1]["condition"]["required_status"] == "draft"


def test_a_clone_of_an_approved_reference_is_an_ordinary_draft(client, world):
    ucr = demo_ucr(world["session"], ucr_no="DEMOCLONE0002", status=SUBMITTED, reference_state="approved")
    client.post(reverse("ucr-clone", args=(ucr.pk,)), **FRAME)
    assert UcrDeclaration.all_objects.get(derivation="clone").reference_state == UcrDeclaration.ReferenceState.TEMPORARY


def test_amend_opens_and_updates_the_recorded_ucr(client, world):
    ucr = demo_ucr(world["session"], ucr_no="DEMOAMEND0001", status=SUBMITTED, regime="IM")
    url = reverse("ucr-amend", args=(ucr.pk,))
    assert client.get(url, **FRAME).status_code == 200
    client.post(url, {"regime": "EX", "new_documents": "[]"}, **FRAME)  # outside its family: refused
    assert _codes(world) == []
    client.post(url, {"regime": "FI", "new_documents": json.dumps([{"code": "003", "name": "INVOICE", "reference": "INV-1"}])}, **FRAME)
    ucr.refresh_from_db()
    assert ucr.regime == "FI" and ucr.documents[-1]["reference"] == "INV-1"
    assert _codes(world) == ["ucr.amended"]


def test_deletes_are_recorded_and_remove_only_drafts(client, world):
    idf = _idf(world, "KGHTESTUCR9900000771", "CD202612MOTIIDF0000071")
    consignment = idf.consignment_application
    ConsignmentApplication.all_objects.filter(pk=consignment.pk).update(status="draft")
    boe = BoeDeclaration.objects.create(owner=world["instructor"], ucr=consignment.ucr, idf=idf, job_no="JOBDEL0001",
                                        demonstration_session=world["session"], status="submitted")

    def delete(route, **data):
        client.post(reverse(route), data, **FRAME)

    delete("boe-delete", declaration_id=boe.pk)  # submitted: refused
    delete("application-delete", application_id=consignment.pk)  # a BOE is built on it: refused, not an error
    assert _codes(world) == [] and MdaConsignmentRequest.objects.filter(pk=idf.pk).exists()
    BoeDeclaration.objects.filter(pk=boe.pk).update(status="draft")
    delete("boe-delete", declaration_id=boe.pk)
    delete("mda-request-delete", mda_request_id=idf.pk)
    delete("application-delete", application_id=consignment.pk)
    assert _codes(world) == ["boe.deleted", "mda.deleted", "consignment.deleted"]
    assert not BoeDeclaration.objects.exists() and not ConsignmentApplication.all_objects.exists()
    assert {"JOBDEL0001", "CD202612MOTIIDF0000071"} <= conversion._issued_numbers(world["session"])


def test_a_recording_never_reaches_ordinary_records(client, world):
    ucr = ordinary_ucr(world["instructor"], ucr_no="REALUCR0001", status=SUBMITTED, regime="IM")
    assert client.post(reverse("ucr-clone", args=(ucr.pk,)), **FRAME).status_code == 404
    assert client.post(reverse("ucr-amend", args=(ucr.pk,)), {"regime": "FI"}, **FRAME).status_code == 404
    idf = _make_idf(world["instructor"], "KGHTESTUCR9900000772", "CD202612MOTIIDF0000072")
    client.post(reverse("mda-request-delete"), {"mda_request_id": idf.pk}, **FRAME)
    assert MdaConsignmentRequest.objects.filter(pk=idf.pk).exists()
    assert client.get(reverse("consignment-application-copy-search"), {"application_no": idf.application_no}).status_code == 404
    assert _codes(world) == []


def test_copy_application_copies_a_recorded_one(client, world):
    source = _idf(world, "KGHTESTUCR9900000773", "CD202612MOTIIDF0000073")
    MdaConsignmentRequest.objects.filter(pk=source.pk).update(form_data={"vessel_name": "MV SAMPLE"})
    target = demo_ucr(world["session"], ucr_no="DEMOCOPY0001", status=SUBMITTED)
    found = client.get(reverse("consignment-application-copy-search"), {"application_no": source.application_no})
    assert found.json()["ucr_no"] == "KGHTESTUCR9900000773"
    made = client.post(reverse("consignment-application-copy"),
                       {**_agency("MOTI", "COPY"), "ucr_no": target.ucr_no, "source_no": source.application_no},
                       content_type="application/json")
    assert made.status_code == 200, made.content
    copy = MdaConsignmentRequest.objects.get(application_no=made.json()["application_no"])
    assert copy.demonstration_session_id == world["session"].pk
    assert copy.form_data == {"vessel_name": "MV SAMPLE"} and copy.consignment_application.ucr_id == target.pk
    assert _codes(world) == ["consignment.saved", "mda.saved"]


def test_create_application_by_boe_info_uses_a_recorded_assessed_boe(client, world):
    idf = _idf(world, "KGHTESTUCR9900000774", "CD202612MOTIIDF0000074")
    boe = BoeDeclaration.objects.create(owner=world["instructor"], ucr=idf.consignment_application.ucr, idf=idf,
                                        job_no="JOBINFO0001", declaration_no="40000000001", status="assessed",
                                        form_data={"currency": "EUR"}, demonstration_session=world["session"])
    assert client.get(reverse("consignment-application-boe-search"), {"job_no": boe.job_no}).json()["boe_no"] == "40000000001"
    url = reverse("consignment-application-from-boe")
    body = {**_agency("DTRD", "DT01"), "job_no": boe.job_no}
    assert client.post(url, {**body, "job_no": "NOPE"}, content_type="application/json").status_code == 400
    made = client.post(url, body, content_type="application/json")
    assert made.status_code == 200, made.content
    record = MdaConsignmentRequest.objects.get(application_no=made.json()["application_no"])
    assert record.demonstration_session_id == world["session"].pk
    assert record.form_data["job_no"] == boe.job_no and record.form_data["currency"] == "EUR"
    # The same choice on the application's own Confirmation tab.
    again = client.post(reverse("application-mda-request-create"),
                        {**body, "consignment_application_id": record.consignment_application_id}, content_type="application/json")
    assert again.status_code == 201, again.content


def test_a_row_chosen_in_a_list_becomes_the_learners_own_row(world):
    route = "single-window-search-consignment-application"
    idf = _idf(world, "KGHTESTUCR9900000775", "CD202612MOTIIDF0000075")
    drive(world, route_name=route)
    act(world, {"action": "toggle", "control_kind": "radio", "control_id": "[name=mda-request-select]",
                "label": f"Select MDA application {idf.application_no}", "selection": str(idf.pk)},
        clicked("Delete", "#mda-delete"), route=route)
    row, delete = conversion.proposals_for(world["session"])[-2:]
    assert (row["title"], row["value"]) == ("Select your MDA application", "")
    assert idf.application_no not in row["instruction"] and delete["title"] == "Click Delete"
