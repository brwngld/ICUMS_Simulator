"""After Submit, inside a demonstration recording: Compute Tax, Accept, Objection, Cancellation
Request and Simple Amendment (2026-12-22). Forms are posted from the studio's iframe, as recorded."""
import json
from datetime import timedelta
import re

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from demonstration_world import recording, request_for
from hybrid import demonstrations
from hybrid.conversion import proposals_for
from hybrid.models import DemonstrationSession
from hybrid.views import _screen_path
from scenarios.customs_process import CUSTOMS_STEPS
from scenarios.models import (
    BoeAmendment, BoeDeclaration, BoeObjectionFile, ConsignmentApplication, MdaConsignmentRequest, UcrDeclaration,
)
from tests.test_boe_declaration import _make_idf

FRAME = {"HTTP_SEC_FETCH_DEST": "iframe", "HTTP_SEC_FETCH_SITE": "same-origin"}
JSON = {"content_type": "application/json", "HTTP_ACCEPT": "application/json"}


@pytest.fixture(autouse=True)
def studio(tmp_path):
    with override_settings(DEMONSTRATION_RECORDING_ENABLED=True, DEBUG=True, MEDIA_ROOT=str(tmp_path)):
        yield


def _submitted_boe(client, owner, number, idf_no="CD202609MOTIIDF0000001"):
    client.force_login(owner)
    idf = _make_idf(owner, number, idf_no)
    job = client.post(reverse("boe-create"), {
        "reuse": "IDF", "clearance_plan": "PMD", "idf_number": idf.application_no, "regime": "40", "cpc": "40A00", "zone": "ECO",
    }, content_type="application/json").json()["job_no"]
    boe = BoeDeclaration.objects.get(job_no=job)
    boe.form_data = {**boe.form_data, "items": [{"hs_code": "7318150000", "description": "STEEL BOLTS",
                                                 "fob_ncy": "1000.00", "customs_value_ncy": "1100.00"}]}
    boe.save(update_fields=("form_data",))
    client.post(reverse("boe-submit", args=(boe.pk,)))
    return BoeDeclaration.objects.get(pk=boe.pk)


@pytest.fixture
def world(client, db):
    """A live recording that owns a submitted BOE, and a browser bound to it."""
    world = recording("boe-actions")
    boe = _submitted_boe(client, world["instructor"], "KGHTESTUCR9900000881")
    owned = {"demonstration_session": world["session"]}
    UcrDeclaration.all_objects.filter(pk=boe.ucr_id).update(**owned)
    ConsignmentApplication.all_objects.filter(pk=boe.idf.consignment_application_id).update(**owned)
    MdaConsignmentRequest.all_objects.filter(pk=boe.idf_id).update(**owned)
    BoeDeclaration.all_objects.filter(pk=boe.pk).update(**owned)
    boe.refresh_from_db()
    store = client.session
    store[demonstrations.ACTIVE_SESSION_KEY] = str(world["session"].pk)
    store.save()
    return {**world, "boe": boe}


def _codes(world):
    return list(world["session"].events.filter(record_kind="boe").order_by("sequence").values_list("action_code", flat=True))


def _assess(client, world):
    for step in CUSTOMS_STEPS[3:]:
        client.post(reverse("customs-desk-step", args=(world["boe"].pk,)), {"step": step.number, "risk": "Green"})
    world["boe"].refresh_from_db()
    assert world["boe"].status == "assessed"


def test_compute_tax_answers_while_recording(client, world):
    answer = client.post(reverse("boe-compute-tax", args=(world["boe"].pk,)), "{}", **JSON)
    assert answer.status_code == 200 and "tax" in answer.json()


def test_accept_from_the_studio_frame_is_recorded_once_and_checked(client, world):
    _assess(client, world)
    accept = reverse("boe-accept", args=(world["boe"].pk,))
    client.get(reverse("boe-declaration", args=(world["boe"].pk,)), **FRAME)
    response = client.post(accept, **FRAME)
    assert response.status_code == 302 and response.headers["X-Frame-Options"] == "SAMEORIGIN"
    world["boe"].refresh_from_db()
    assert world["boe"].status == "accepted"
    client.post(accept, **FRAME)  # already accepted: nothing more to record
    assert _codes(world) == ["boe.accepted"]
    [step] = [step for step in proposals_for(world["session"]) if step["has_condition"] and step["condition"]["record_kind"] == "boe"]
    assert step["condition"]["required_status"] == "accepted"


def test_objection_and_its_file_belong_to_the_recording_and_go_on_discard(client, world):
    _assess(client, world)
    url = reverse("boe-object", args=(world["boe"].pk,))
    client.post(url, {"opinion": ""}, **FRAME)  # refused: nothing appealed
    assert _codes(world) == []
    client.post(url, {"freight": "appeal", "opinion": "Freight is lower.",
                      "files": SimpleUploadedFile("note.pdf", b"%PDF-1.4 test", content_type="application/pdf")}, **FRAME)
    assert _codes(world) == ["boe.objected"]
    kept = BoeObjectionFile.objects.get().file
    assert kept.storage.exists(kept.name)


def test_cancellation_request_is_recorded(client, world):
    url = reverse("boe-cancellation-request", args=(world["boe"].pk,))
    assert client.post(url, json.dumps({"code": "", "reason": ""}), **JSON).status_code == 400
    assert _codes(world) == []
    assert client.post(url, json.dumps({"code": "01", "reason": "Entered twice"}), **JSON).status_code == 200
    assert _codes(world) == ["boe.cancellation_requested"]
    client.get(reverse("clearance-reference-page", args=("search-cancellation-request",)), **FRAME)
    assert world["session"].events.filter(event_type="navigation").last().route_name == "search-cancellation-request"


def test_simple_amendment_is_recorded_from_create_to_submit(client, world):
    boe = world["boe"]
    opened = client.post(reverse("boe-amendment-start", args=(boe.pk,)), **FRAME)
    amendment = BoeAmendment.objects.get(declaration=boe)
    assert opened.url == reverse("boe-amendment", args=(boe.pk, amendment.pk))
    assert client.get(opened.url, **FRAME).status_code == 200
    save, act = reverse("boe-amendment-save", args=(amendment.pk,)), "boe-amendment-action"
    client.post(save, json.dumps({"section": "item", "index": 0, "fields": {"hs_code": "7318160000", "description": "STEEL NUTS"}}), **JSON)
    assert client.post(reverse("boe-amendment-compute-tax", args=(amendment.pk,)), "{}", **JSON).status_code == 200
    client.post(reverse(act, args=(amendment.pk, "submit")), **FRAME)  # no remark yet: refused
    client.post(save, json.dumps({"section": "remark", "remark": "Correction"}), **JSON)
    client.post(reverse(act, args=(amendment.pk, "submit")), **FRAME)
    assert BoeAmendment.objects.get().status == "submitted"
    assert _codes(world) == ["boe.amendment_started", "boe.amendment_saved", "boe.amendment_saved", "boe.amendment_submitted"]
    # The guide recognises the form for any learner's BOE and amendment.
    assert re.search(_screen_path("boe-amendment"), opened.url)
    assert not re.search(_screen_path("boe-declaration"), opened.url)


def test_a_recording_never_reaches_an_ordinary_boe(client, world):
    store = client.session
    del store[demonstrations.ACTIVE_SESSION_KEY]
    store.save()
    real = _submitted_boe(client, world["instructor"], "KGHTESTUCR9900000882", "CD202609MOTIIDF0000002")
    store = client.session
    store[demonstrations.ACTIVE_SESSION_KEY] = str(world["session"].pk)
    store.save()
    client.post(reverse("boe-amendment-start", args=(real.pk,)), **FRAME)
    refused = client.post(reverse("boe-cancellation-request", args=(real.pk,)), json.dumps({"code": "01", "reason": "x"}), **JSON)
    assert refused.status_code == 404
    assert not real.amendments.exists() and not real.cancellations.exists() and _codes(world) == []


def test_the_frame_still_refuses_forms_without_a_recording(client, world):
    store = client.session
    del store[demonstrations.ACTIVE_SESSION_KEY]
    store.save()
    assert client.post(reverse("boe-amendment-start", args=(world["boe"].pk,)), **FRAME).status_code == 405


def test_discard_removes_the_boe_with_its_objection_file(client, world, django_capture_on_commit_callbacks):
    _assess(client, world)
    client.post(reverse("boe-object", args=(world["boe"].pk,)), {
        "freight": "appeal", "opinion": "Lower.",
        "files": SimpleUploadedFile("note.pdf", b"%PDF-1.4 test", content_type="application/pdf")}, **FRAME)
    kept = BoeObjectionFile.objects.get().file
    session = DemonstrationSession.objects.get(pk=world["session"].pk)
    with django_capture_on_commit_callbacks(execute=True):  # the file goes once the discard commits
        demonstrations.discard_recording(request_for(world["instructor"], bound=session.pk), session.pk)
    assert not BoeDeclaration.all_objects.filter(pk=world["boe"].pk).exists()
    assert not UcrDeclaration.all_objects.filter(pk=world["boe"].ucr_id).exists()
    assert not kept.storage.exists(kept.name)


def test_discard_keeps_what_a_later_recordings_boe_builds_on(client, world):
    later = DemonstrationSession.objects.create(
        lesson=world["lesson"], instructor=world["instructor"], state=DemonstrationSession.State.STOPPED,
        started_at=timezone.now(), stopped_at=timezone.now(), retention_expires_at=timezone.now() + timedelta(days=30))
    BoeDeclaration.all_objects.filter(pk=world["boe"].pk).update(demonstration_session=later)
    session = DemonstrationSession.objects.get(pk=world["session"].pk)
    demonstrations.discard_recording(request_for(world["instructor"], bound=session.pk), session.pk)
    boe = BoeDeclaration.all_objects.get(pk=world["boe"].pk)
    chain = (boe.ucr, boe.idf, boe.idf.consignment_application)
    assert {record.demonstration_session_id for record in chain} == {later.pk}
