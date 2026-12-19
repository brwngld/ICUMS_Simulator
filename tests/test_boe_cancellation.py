"""Cancellation Request on an assessed BOE, and Customs' answer (2026-12-18)."""

import pytest
from django.urls import reverse

from scenarios import boe_cancellation
from scenarios.models import BoeCancellationRequest, BoeDeclaration, BoeStageEvent
from tests.test_customs_desk import boe, instructor  # noqa: F401  (fixtures)

JSON = {"content_type": "application/json", "HTTP_ACCEPT": "application/json"}
CODES = [("C1", "Sample cancellation code")]


@pytest.fixture(autouse=True)
def codes(monkeypatch):
    monkeypatch.setattr(boe_cancellation, "CANCELLATION_CODES", CODES)


def _assessed(boe):  # noqa: F811
    BoeStageEvent.objects.create(declaration=boe, name="Assessment")
    return BoeDeclaration.objects.get(pk=boe.pk)


def _ask(client, declaration, code="C1", reason="The importer can no longer pay the duty."):
    return client.post(reverse("boe-cancellation-request", args=(declaration.pk,)), {"code": code, "reason": reason}, **JSON)


@pytest.mark.django_db
def test_the_button_shows_once_submitted_and_the_request_moves_the_boe(client, boe):  # noqa: F811
    page = lambda: client.get(reverse("boe-declaration", args=(boe.pk,))).content.decode()  # noqa: E731
    BoeDeclaration.objects.filter(pk=boe.pk).update(status="draft")
    assert "data-cancel-request><svg" not in page()  # a draft is deleted, not cancelled
    assert _ask(client, boe).status_code == 400
    BoeDeclaration.objects.filter(pk=boe.pk).update(status="submitted")
    assert "data-cancel-request><svg" in page()  # offered from submission (2026-12-19)
    declaration = _assessed(boe)
    html = page()
    assert html.count("data-cancel-request><svg") == 2 and "Register Cancellation" in html and "C1, Sample cancellation code" in html
    assert _ask(client, declaration, code="").json()["error"] == "Select the Cancellation Code."
    assert _ask(client, declaration, reason=" ").json()["error"] == "Enter the Reason for Cancellation."
    asked = _ask(client, declaration)
    assert asked.status_code == 200
    # It leaves Search BOE for Search Cancellation Request, and can't be asked twice.
    assert declaration.job_no not in client.get(reverse("search-boe-declaration")).content.decode()
    waiting = client.get(reverse("clearance-reference-page", args=("search-cancellation-request",))).content.decode()
    assert declaration.job_no in waiting and "RQ, Cancel Request" in waiting
    assert "data-cancel-request><svg" not in page()
    assert _ask(client, declaration).status_code == 400
    event = declaration.stage_events.order_by("-pk").first()
    assert (event.process, event.name, event.remarks) == ("Cancellation Received", "", "The importer can no longer pay the duty.")
    # Accepting the assessment waits for Customs' answer.
    client.post(reverse("boe-accept", args=(declaration.pk,)))
    assert BoeDeclaration.objects.get(pk=declaration.pk).status == "assessed"


@pytest.mark.django_db
def test_customs_rejects_and_the_boe_comes_back(client, boe, instructor):  # noqa: F811
    declaration = _assessed(boe)
    _ask(client, declaration)
    student = declaration.owner
    client.force_login(instructor)
    assert "Answer the cancellation request" in client.get(reverse("customs-desk")).content.decode()
    assert "Reason for Cancellation" in client.get(reverse("customs-desk-boe", args=(declaration.pk,))).content.decode()
    client.post(reverse("customs-desk-cancellation", args=(declaration.pk,)), {"decision": "reject", "remarks": "Pay the duty first."})
    assert BoeCancellationRequest.objects.get().approved is False
    event = declaration.stage_events.order_by("-pk").first()
    assert (event.process, event.name, event.remarks) == ("Cancellation Rejected", "Rejected Cancellation", "Pay the duty first.")
    client.force_login(student)
    assert declaration.job_no in client.get(reverse("search-boe-declaration")).content.decode()
    # The request stays on Search Cancellation Request as RJ.
    search = reverse("clearance-reference-page", args=("search-cancellation-request",))
    assert "RJ, Cancel Request Rejected" in client.get(search).content.decode()
    assert declaration.job_no in client.get(search, {"status": "RJ"}).content.decode()
    assert declaration.job_no not in client.get(search, {"status": "RQ"}).content.decode()
    assert BoeDeclaration.objects.get(pk=declaration.pk).status == "assessed"
    assert "data-cancel-request><svg" in client.get(reverse("boe-declaration", args=(declaration.pk,))).content.decode()


@pytest.mark.django_db
def test_customs_approves_even_after_payment_and_the_bills_are_cancelled(client, boe, instructor):  # noqa: F811
    declaration = _assessed(boe)
    client.post(reverse("boe-accept", args=(declaration.pk,)))
    declaration.refresh_from_db()
    assert declaration.status == "accepted" and declaration.bills.exists()
    declaration.bills.update(received_at=declaration.bills.first().issued_at)  # paid: the button still shows
    assert "data-cancel-request><svg" in client.get(reverse("boe-declaration", args=(declaration.pk,))).content.decode()
    _ask(client, declaration)
    student = declaration.owner
    client.force_login(instructor)
    client.post(reverse("customs-desk-cancellation", args=(declaration.pk,)), {"decision": "approve", "remarks": "Approved as confirmed."})
    declaration.refresh_from_db()
    assert declaration.status == "cancelled" and declaration.status_code_display == "CA - Cancelled"
    assert not declaration.bills.filter(cancelled_at__isnull=True).exists()
    event = declaration.stage_events.order_by("-pk").first()
    assert (event.process, event.name) == ("Cancelled", "Approved Cancellation")
    client.force_login(student)
    listed = client.get(reverse("search-boe-declaration")).content.decode()
    assert declaration.job_no in listed and "CA - Cancelled" in listed
    assert "data-cancel-request><svg" not in client.get(reverse("boe-declaration", args=(declaration.pk,))).content.decode()


@pytest.mark.django_db
def test_a_submitted_boe_reads_through_general_to_item_and_locks_bl_awb(client, boe):  # noqa: F811
    html = client.get(reverse("boe-declaration", args=(boe.pk,))).content.decode()
    for button in ('id="go-next-tab"', 'id="bl-back-general"', 'id="go-invoice"', 'id="item-back-documents"', 'id="go-summary"'):
        assert button in html
    assert 'document.querySelectorAll("#boe-tab-blawb :is(input, textarea)")' in html
    assert 'id="save-bl-draft"' not in html


@pytest.mark.django_db
def test_a_submitted_boes_item_no_opens_the_item_read_only(client, boe):  # noqa: F811
    html = client.get(reverse("boe-declaration", args=(boe.pk,))).content.decode()
    assert 'class="boe-item-link item-open" data-index="0">0001</button>' in html
    assert 'data-item-detail="0" hidden' in html
    assert "A submitted BOE's items are read only" in html
    # A draft has no such lock.
    boe.status = "draft"
    boe.save(update_fields=("status",))
    assert "A submitted BOE's items are read only" not in client.get(reverse("boe-declaration", args=(boe.pk,))).content.decode()


def test_the_cancellation_codes_are_icums_list(monkeypatch):
    monkeypatch.undo()
    codes = dict(boe_cancellation.CANCELLATION_CODES)
    assert list(codes) == ["00", "01", "02", "03", "04", "05", "06", "99"]
    assert codes["00"] == "Change CL Plan or Regime" and codes["99"] == "Others"


@pytest.mark.django_db
def test_search_cancellation_request_filters_like_icums(client, boe):  # noqa: F811
    _ask(client, boe)
    search = reverse("clearance-reference-page", args=("search-cancellation-request",))
    html = client.get(search).content.decode()
    # Opened without a search: the last month, as ICUMS fills the Creation Date.
    assert boe.job_no in html and 'data-boe-lookup="regime"' in html
    for label in ("CP, Cancel Pending", "EFD, Ex FZ/SS/DFS Declaration", "Penalty Bill No", "IMP. CODE/<br>EXP. CODE"):
        assert label in html
    plan = boe.form_data.get("clearance_plan") or "DPM"
    assert boe.job_no in client.get(search, {"cl_plan": plan}).content.decode()
    assert boe.job_no not in client.get(search, {"cl_plan": "EXD"}).content.decode()
    assert boe.job_no in client.get(search, {"regime": boe.regime}).content.decode()
    assert boe.job_no not in client.get(search, {"job": "NOPE"}).content.decode()
    assert boe.job_no not in client.get(search, {"status": "CP"}).content.decode()
    assert boe.job_no not in client.get(search, {"date_from": "2000-01-01", "date_to": "2000-01-31"}).content.decode()
