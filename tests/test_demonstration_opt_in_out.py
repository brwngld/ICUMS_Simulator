"""Opt In/Out in a demonstration recording (2026-12-16): the request and its bill belong to the
recording, only a bound browser sees them, ordinary lookups never do, and Discard removes them."""
import json

import pytest
from django.test import RequestFactory, override_settings
from django.urls import reverse

from demonstration_world import recording
from hybrid import demonstrations
from hybrid.models import DemonstrationEvent
from scenarios import bill_payments, opt_in_out
from scenarios.models import BoeBill, OptInOutRequest, TrainingStakeholder

enabled = override_settings(DEMONSTRATION_RECORDING_ENABLED=True)
FORM = {
    "mda": "GSA", "branch": "TMA1", "importer_code": "C00OPTDEMO1", "importer_name": "Demo Imports Ltd", "type_code": "IM",
    "importer_tel": "", "importer_fax": "", "importer_address": "3 Harbour Road, Tema", "products": ["Food Products"],
}


def _bind(client, world):
    client.force_login(world["instructor"])
    store = client.session
    store[demonstrations.ACTIVE_SESSION_KEY] = str(world["session"].pk)
    store.save()


@pytest.fixture
def world(db):
    TrainingStakeholder.objects.create(code="C00OPTDEMO1", name="Demo Imports Ltd", address="3 Harbour Road, Tema", roles=["importer"])
    return recording("opt-demo")


@pytest.mark.django_db
def test_a_recorded_opt_in_out_request_belongs_to_the_recording(client, world):
    _bind(client, world)
    with enabled:
        made = client.post(reverse("single-window-submit-opt-in-out"), json.dumps(FORM), content_type="application/json")
        assert made.status_code == 200, made.content
        record = OptInOutRequest.all_objects.get(opt_no=made.json()["opt_no"])
        assert record.demonstration_session_id == world["session"].pk
        bill = BoeBill.objects.get(opt_request=record)
        event = DemonstrationEvent.objects.get(session=world["session"], record_kind="opt")
        assert (event.record_id, event.action_code) == (record.pk, "opt.submitted")

        # The bound browser sees it on the request page and in search.
        assert client.get(made.json()["url"]).status_code == 200
        found = client.get(reverse("single-window-search-opt-in-out"), {"opt_no": record.opt_no})
        assert record.opt_no in found.content.decode()

    # Ordinary lookups never see it: not listed, not payable, not a GSA registration.
    assert not OptInOutRequest.objects.exists()
    assert bill_payments.check_bills(world["instructor"], [bill.number])[0][2] == "You have no bill with this number."
    assert not opt_in_out.gsa_registered(world["instructor"], "C00OPTDEMO1")
    store = client.session
    store.pop(demonstrations.ACTIVE_SESSION_KEY)
    store.save()
    assert client.get(made.json()["url"]).status_code == 404


@pytest.mark.django_db
def test_discard_removes_the_recordings_requests_and_bills(client, world):
    _bind(client, world)
    with enabled:
        client.post(reverse("single-window-submit-opt-in-out"), json.dumps(FORM), content_type="application/json")
        request = RequestFactory().post("/")
        request.user = world["instructor"]
        request.session = client.session
        demonstrations.discard_recording(request, str(world["session"].pk))
    assert not OptInOutRequest.all_objects.exists()
    assert not BoeBill.objects.filter(kind=BoeBill.Kind.OPT_IN_OUT).exists()


@pytest.mark.django_db
def test_ordinary_numbers_skip_the_ones_recordings_took(client, world):
    _bind(client, world)
    with enabled:
        first = client.post(reverse("single-window-submit-opt-in-out"), json.dumps(FORM), content_type="application/json").json()
    ordinary = opt_in_out.submit(world["instructor"], FORM)
    assert ordinary.opt_no != first["opt_no"] and ordinary.demonstration_session_id is None


@pytest.mark.django_db
def test_demonstration_pay_approves_and_then_gsa_passes_in_the_recording(client, world):
    from test_demonstration_unrecordable_writes import _choice, _demo_consignment
    from scenarios.models import UcrDeclaration

    _bind(client, world)
    with enabled:
        made = client.post(reverse("single-window-submit-opt-in-out"), json.dumps(FORM), content_type="application/json").json()
        record = OptInOutRequest.all_objects.get(opt_no=made["opt_no"])
        pay = reverse("single-window-opt-in-out-demo-pay", args=[record.pk])

        paid = client.post(pay)
        assert paid.status_code == 200 and paid.json()["status"] == "AP"
        record.refresh_from_db()
        assert record.status == OptInOutRequest.Status.APPROVAL and record.expiry_date.month == 12
        assert BoeBill.objects.get(opt_request=record).received_at is not None
        assert DemonstrationEvent.objects.filter(session=world["session"], action_code="opt.paid", record_id=record.pk).exists()
        assert client.post(pay).json()["code"] == "already_paid"

        # A GSA application for that importer, in the recording, is no longer refused.
        consignment = _demo_consignment(world)
        UcrDeclaration.all_objects.filter(pk=consignment.ucr_id).update(importer_identity="C00OPTDEMO1")
        body = {**_choice("GSA", "GS92"), "consignment_application_id": consignment.pk}
        created = client.post(reverse("application-mda-request-create"), json.dumps(body), content_type="application/json")
        assert created.status_code == 201, created.content

    # Outside a recording there is no demonstration pay, and the paid demonstration is not a real registration.
    store = client.session
    store.pop(demonstrations.ACTIVE_SESSION_KEY)
    store.save()
    with enabled:
        assert client.post(pay).status_code == 404
    assert not opt_in_out.gsa_registered(world["instructor"], "C00OPTDEMO1")


@pytest.mark.django_db
def test_the_bill_offers_pay_demonstration_only_while_recording(client, world):
    """The Product Group Fee Bill popup shows "Pay (Demonstration)" for a recording's own unpaid
    request, and never for an ordinary one (2026-12-16)."""
    client.force_login(world["instructor"])
    ordinary = client.post(reverse("single-window-submit-opt-in-out"), json.dumps(FORM), content_type="application/json").json()
    plain = OptInOutRequest.objects.get(opt_no=ordinary["opt_no"])
    page = client.get(reverse("single-window-opt-in-out-detail", args=[plain.pk])).content.decode()
    assert "Product Group Fee Bill" in page and "Pay (Demonstration)" not in page

    _bind(client, world)
    with enabled:
        made = client.post(reverse("single-window-submit-opt-in-out"), json.dumps(FORM), content_type="application/json").json()
        record = OptInOutRequest.all_objects.get(opt_no=made["opt_no"])
        detail = reverse("single-window-opt-in-out-detail", args=[record.pk])
        page = client.get(detail).content.decode()
        assert ">Pay (Demonstration)</button>" in page
        assert reverse("single-window-opt-in-out-demo-pay", args=[record.pk]) in page
        assert page.index("Print</a>") < page.index("Pay (Demonstration)")
        # The ordinary request, opened while recording, still has no button.
        assert "Pay (Demonstration)" not in client.get(reverse("single-window-opt-in-out-detail", args=[plain.pk])).content.decode()
        client.post(reverse("single-window-opt-in-out-demo-pay", args=[record.pk]))
        assert "Pay (Demonstration)" not in client.get(detail).content.decode()  # paid: no bill to pay

@pytest.mark.django_db
def test_a_recording_with_an_opt_in_out_submit_and_payment_can_be_reviewed(client, world):
    """Regression: the review crashed (KeyError 'submitted') because an Opt In/Out
    request's statuses are SU/AP, not submitted/draft."""
    from test_demonstration_conversion import act, clicked
    from hybrid import conversion

    _bind(client, world)
    with enabled:
        act(world, clicked("Submit", "#submit-opt"), route="single-window-create-opt-in-out")
        made = client.post(reverse("single-window-submit-opt-in-out"), json.dumps(FORM), content_type="application/json").json()
        record = OptInOutRequest.all_objects.get(opt_no=made["opt_no"])
        act(world, clicked("Pay (Demonstration)", "#demo-pay"), route="single-window-opt-in-out-detail")
        assert client.post(reverse("single-window-opt-in-out-demo-pay", args=[record.pk])).status_code == 200

    proposals = conversion.proposals_for(world["session"])
    opt = [p for p in proposals if (p["condition"] or {}).get("record_kind") == "opt"]
    assert [p["condition"]["required_status"] for p in opt] == ["SU", "AP"]
    assert [p["condition_label"] for p in opt] == [
        "A Opt In/Out request saved as “Submit”", "A Opt In/Out request saved as “Approval”",
    ]
