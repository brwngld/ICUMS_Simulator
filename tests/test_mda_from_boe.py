"""Create Application By BOE Info (DTRD): the application is found by the assessed BOE's Job No. and filled from it."""
import pytest
from django.urls import reverse

from scenarios.models import BoeDeclaration, ConsignmentApplication, MdaAgency, MdaApplication, MdaConsignmentRequest, MdaProcess
from tests.test_boe_assessment_tab import boe  # noqa: F401
from tests.test_boe_bills import assessed  # noqa: F401


@pytest.fixture
def dtrd(db):
    agency = MdaAgency.objects.get_or_create(code="DTRD", defaults={"name": "Domestic Tax Revenue Division"})[0]
    application = MdaApplication.objects.create(mda=agency, code="DT01", name="Upfront payment by Unregistered VAT Importer Exclusion")
    process = MdaProcess.objects.create(application=application, code="VATUP", name="Upfront payment by Unregistered VAT Importer Exclusion")
    return {"mda_id": agency.pk, "application_id": application.pk, "process_id": process.pk, "consignment_type": "SG"}


@pytest.mark.django_db
def test_dtrd_application_is_filled_from_the_assessed_boe(client, assessed, dtrd):  # noqa: F811
    assert assessed.status == BoeDeclaration.Status.ASSESSED
    options = client.get(reverse("application-mda-options")).json()
    assert options["boe_info_mdas"] == ["DTRD"]

    search = reverse("consignment-application-boe-search")
    assert client.get(search, {"job_no": "NOSUCHJOB"}).json()["error"] == "No assessed BOE found with that Job No."
    found = client.get(search, {"job_no": assessed.job_no.lower()}).json()
    assert (found["boe_no"], found["ucr_no"]) == (assessed.declaration_no, assessed.ucr.ucr_no)

    url = reverse("consignment-application-from-boe")
    made = client.post(url, {**dtrd, "job_no": assessed.job_no}, content_type="application/json")
    assert made.status_code == 200, made.content
    record = MdaConsignmentRequest.objects.get(application_no=made.json()["application_no"])
    assert record.consignment_application.ucr_id == assessed.ucr_id
    assert record.form_data["job_no"] == assessed.job_no and record.form_data["boe_no"] == assessed.declaration_no
    assert record.form_data["currency"] == "EUR" and len(record.form_data["items"]) == 2

    # Only for the DTRD.
    other = MdaAgency.objects.create(code="OTHR", name="Other Authority")
    refused = client.post(url, {**dtrd, "mda_id": other.pk, "job_no": assessed.job_no}, content_type="application/json")
    assert refused.status_code == 400 and "DTRD only" in refused.json()["error"]


@pytest.mark.django_db
def test_draft_boe_is_not_found_and_confirmation_tab_needs_the_same_ucr(client, boe, dtrd):  # noqa: F811
    url = reverse("consignment-application-from-boe")
    assert client.post(url, {**dtrd, "job_no": boe.job_no}, content_type="application/json").status_code == 400

    BoeDeclaration.objects.filter(pk=boe.pk).update(status=BoeDeclaration.Status.ACCEPTED)
    application = ConsignmentApplication.objects.filter(owner=boe.owner, ucr=boe.ucr).first() or ConsignmentApplication.objects.create(
        owner=boe.owner, ucr=boe.ucr, status=ConsignmentApplication.Status.DRAFT)
    create = reverse("application-mda-request-create")
    made = client.post(create, {**dtrd, "consignment_application_id": application.pk, "job_no": boe.job_no}, content_type="application/json")
    assert made.status_code == 201, made.content
    assert MdaConsignmentRequest.objects.get(application_no=made.json()["application_no"]).form_data["job_no"] == boe.job_no
