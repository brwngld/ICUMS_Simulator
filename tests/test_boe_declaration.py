from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from assessment.service import boe_tax_figures
from scenarios.models import BoeDeclaration, BoeStageEvent, ConsignmentApplication, MdaAgency, MdaApplication, MdaConsignmentRequest, MdaProcess, UcrDeclaration

User = get_user_model()


@pytest.mark.django_db
def _make_idf(owner, ucr_no, idf_no="CD202609MOTIIDF0000001"):
    moti = MdaAgency.objects.get_or_create(code="MOTI", defaults={"name": "Ministry of Trade and Industry"})[0]
    idf_application = MdaApplication.objects.get_or_create(mda=moti, code="IDF", defaults={"name": "Import Duty Form"})[0]
    MdaProcess.objects.get_or_create(application=idf_application, code="NEW", defaults={"name": "New Application"})
    ucr = UcrDeclaration.objects.create(
        owner=owner, regime="IM", goods_description="VEHICLE",
        origin_country="CN", destination_country="GH", transport_mode="10, Sea Transport",
        temp_no="TEMPUCR" + ucr_no[-7:],
        ucr_no=ucr_no, status=UcrDeclaration.Status.SUBMITTED,
    )
    from onboarding.models import Enrolment, Programme, ProgrammeVersion

    programme = Programme.objects.create(name=f"P-{ucr_no}", code=f"p-{ucr_no}")
    version = ProgrammeVersion.objects.create(programme=programme, version=1)
    enrolment = Enrolment.objects.create(student=owner, programme_version=version, enrolled_by=owner)
    consignment = ConsignmentApplication.objects.create(
        owner=owner,
        ucr=ucr,
        application_no=f"CD-{ucr_no}",
        status=ConsignmentApplication.Status.SUBMITTED,
        currency="JPY",
        exchange_rate=0.0696,
        fob_fcy=1534800.00,
        fob_ncy=106822.08,
        freight_ncy=11583.70,
        exporter_name="TRANSGLOBAL, Exporter",
        importer_code="C0000000003, Cedar Simulator Logistics Ltd",
        items=[{"hs_code": "8703240000", "description": "MOTOR CAR", "quantity": "1"}],
    )
    enrolment.delete()  # only the consignment linkage is needed for this test
    # The consignment's rate is the one in force, so a BOE made from it can be submitted
    # (a BOE whose rate has changed is refused until it is saved again, 2026-12-17).
    from scenarios.models import CurrencyRate

    CurrencyRate.objects.update_or_create(code="JPY", defaults={"rate": Decimal("0.0696")})
    return MdaConsignmentRequest.objects.create(
        consignment_application=consignment,
        owner=consignment.owner,
        mda=moti,
        application=idf_application,
        process=MdaProcess.objects.filter(application=idf_application).first(),
        consignment_type="SG",
        application_no=idf_no,
    )


@pytest.mark.django_db
def test_idf_lookup_validates_and_shows_attached_ucr(client):
    staff = User.objects.create_user(username="idf-declarant", email="idf-declarant@example.test", password="x", is_staff=True)
    client.force_login(staff)
    _make_idf(staff, "KGHTESTUCR9900000009")

    missing = client.get(reverse("boe-idf-lookup"), {"number": "CD202609MOTIIDF9999999"})
    assert missing.json()["valid"] is False

    found = client.get(reverse("boe-idf-lookup"), {"number": "cd202609motiidf0000001"})
    assert found.json()["valid"] is True
    assert found.json()["ucr_no"] == "KGHTESTUCR9900000009"


@pytest.mark.django_db
def test_boe_create_enforces_single_ucr_use(client):
    staff = User.objects.create_user(username="idf-declarant2", email="idf-declarant2@example.test", password="x", is_staff=True)
    client.force_login(staff)
    idf = _make_idf(staff, "KGHTESTUCR9900000019")

    # Only the IDF reuse document is available in this training step.
    blocked = client.post(reverse("boe-create"), {"reuse": "NONE"}, content_type="application/json")
    assert blocked.status_code == 400

    created = client.post(reverse("boe-create"), {
        "reuse": "IDF", "clearance_plan": "PMD", "idf_number": idf.application_no,
        "regime": "40", "cpc": "40A00", "zone": "ECO",
    }, content_type="application/json")
    assert created.status_code == 200
    job_no = created.json()["job_no"]
    assert "GCH" in job_no  # job numbers are allocated at creation

    declaration = BoeDeclaration.objects.get(job_no=job_no)
    assert declaration.ucr.ucr_no == "KGHTESTUCR9900000019"
    assert declaration.status == "draft"
    assert declaration.declaration_no == ""  # the BoE number only exists after submission

    # The same UCR can never be declared twice.
    again = client.post(reverse("boe-create"), {
        "reuse": "IDF", "clearance_plan": "PMD", "idf_number": idf.application_no,
        "regime": "40", "cpc": "40A00", "zone": "ECO",
    }, content_type="application/json")
    assert again.status_code == 400
    assert "already been used" in again.json()["error"]

    # A second draft BOE (different UCR/IDF) is created without a number clash.
    idf_two = _make_idf(staff, "KGHTESTUCR9900000029", idf_no="CD202609MOTIIDF0000029")
    second = client.post(reverse("boe-create"), {
        "reuse": "IDF", "clearance_plan": "PMD", "idf_number": idf_two.application_no,
        "regime": "40", "cpc": "40A00", "zone": "ECO",
    }, content_type="application/json")
    assert second.status_code == 200
    second_declaration = BoeDeclaration.objects.get(job_no=second.json()["job_no"])
    assert second_declaration.declaration_no == ""


@pytest.mark.django_db
def test_boe_tabs_follow_the_declaration_status(client):
    staff = User.objects.create_user(username="idf-declarant3", email="idf-declarant3@example.test", password="x", is_staff=True)
    client.force_login(staff)
    idf = _make_idf(staff, "KGHTESTUCR9900000029")
    created = client.post(reverse("boe-create"), {
        "reuse": "IDF", "clearance_plan": "PMD", "idf_number": idf.application_no,
        "regime": "40", "cpc": "40A00", "zone": "ECO",
    }, content_type="application/json").json()
    declaration = BoeDeclaration.objects.get(job_no=created["job_no"])
    page_url = reverse("boe-declaration", args=(declaration.pk,))

    # Draft: the Tax tab is present; Customs Response is not.
    draft = client.get(page_url)
    assert b'data-boe-tab="tax"' in draft.content
    assert b"Customs Response" not in draft.content

    # Submission generates the BoE number and opens the customs response stages.
    client.post(reverse("boe-submit", args=(declaration.pk,)))
    submitted = client.get(page_url)
    assert b"BOE Received" in submitted.content
    assert b'data-boe-tab="tax"' not in submitted.content
    refreshed = BoeDeclaration.objects.get(pk=declaration.pk)
    assert refreshed.status == "submitted"
    assert refreshed.declaration_no.startswith("4")

    # The system assesses once the officers register the Assessment stage.
    declaration = BoeDeclaration.objects.get(pk=declaration.pk)
    item = {**declaration.form_data["items"][0], "fob_ncy": "1000.00", "customs_value_ncy": "1100.00"}
    declaration.form_data = {**declaration.form_data, "currency": "USD", "exchange_rate": "12.41", "containers": [{"size": "40G0"}, {"size": "22G1"}],
                             "items": [{**item, "hs_code": "4015190000"}, {**item, "hs_code": "8703231000", "fob_ncy": "2000.00", "customs_value_ncy": "2200.00"}]}
    declaration.save(update_fields=("form_data",))
    BoeStageEvent.objects.create(declaration=declaration, name="Assessment")
    refreshed = BoeDeclaration.objects.get(pk=declaration.pk)
    assert refreshed.status == BoeDeclaration.Status.ASSESSED
    # The assessment is the Tax tab's calculation, tax by tax.
    tax = boe_tax_figures(refreshed.form_data)
    assert f"{refreshed.assessment_total:,.2f}" == tax["totals"]["payable"]
    assert [(row["code"], f"{Decimal(row['amount']):,.2f}") for row in refreshed.assessment_rows] == [(row["code"], row["payable"]) for row in tax["declaration_rows"]]
    rows = {row["code"]: row for row in refreshed.assessment_rows}
    assert (rows["32"]["base"], rows["32"]["tbc"], rows["32"]["rate"], rows["32"]["amount"]) == ("3000.00", "25", "0.40", "12.00")
    assert rows["93"]["base"] == "1100.00"  # vehicles pay no Inspection Fee
    assert rows["63"]["amount"] == "930.75"  # one 40ft and one 20ft at 12.41
    assessed_page = client.get(page_url)
    assert b">Assessment<" in assessed_page.content

    # Bill of Tax stays empty until accepted, then fills with the assessment.
    accepted = client.get(page_url)
    assert b"becomes available once the assessment has been accepted" in accepted.content
    refreshed.status = BoeDeclaration.Status.ACCEPTED
    refreshed.save(update_fields=("status",))
    accepted_page = client.get(page_url)
    assert b"becomes available once" not in accepted_page.content
    assert refreshed.assessment_total.__str__().encode() in accepted_page.content or str(refreshed.assessment_total).encode() in accepted_page.content


@pytest.mark.django_db
def test_search_boe_lists_drafts_and_submitted(client):
    from django.test import Client

    staff = User.objects.create_user(username="boe-searcher", email="boe-searcher@example.test", password="x", is_staff=True)
    client.force_login(staff)
    idf = _make_idf(staff, "KGHTESTUCR9900000039")
    created = client.post(reverse("boe-create"), {
        "reuse": "IDF", "clearance_plan": "PMD", "idf_number": idf.application_no,
        "regime": "40", "cpc": "40A00", "zone": "ECO",
    }, content_type="application/json").json()
    declaration = BoeDeclaration.objects.get(job_no=created["job_no"])
    search_url = reverse("search-boe-declaration")
    page_url = reverse("boe-declaration", args=(declaration.pk,))

    # The draft is listed without any search criteria.
    page = client.get(search_url)
    assert page.status_code == 200
    assert created["job_no"].encode() in page.content
    assert b"<td class=\"cell-center\">DR</td>" in page.content

    # Draft tab set: General through Tax; no Bill of Tax, no Customs Response.
    draft_page = client.get(page_url)
    assert b'id="general-user-reference"' in draft_page.content
    assert b'value="importer"' in draft_page.content
    assert b'data-boe-tab="bill"' not in draft_page.content
    assert b"Customs Response" not in draft_page.content

    # The General tab saves the editable draft fields (user reference, taxpayer).
    saved = client.post(reverse("boe-save-draft", args=(declaration.pk,)), {
        "user_reference": "DUTY", "taxpayer": "declarant", "consignee_same": False,
    }, content_type="application/json")
    assert saved.status_code == 200
    declaration.refresh_from_db()
    assert declaration.form_data["user_reference"] == "DUTY"
    assert declaration.form_data["taxpayer"] == "declarant"

    # A draft (no submission date) still matches a Submission Date filter via its created date.
    today = declaration.created_at.strftime("%Y-%m-%d")
    dated = client.get(search_url, {"date_from": today, "date_to": today})
    assert created["job_no"].encode() in dated.content

    # The saved user reference is found by exact match only.
    exact = client.get(search_url, {"user_reference": "DUTY"})
    assert created["job_no"].encode() in exact.content
    partial = client.get(search_url, {"user_reference": "DUT"})
    assert created["job_no"].encode() not in partial.content

    # Submission generates the BoE number and opens the customs response stages.
    client.post(reverse("boe-submit", args=(declaration.pk,)))
    declaration.refresh_from_db()
    assert declaration.status == BoeDeclaration.Status.SUBMITTED
    assert declaration.declaration_no.startswith("4")
    page = client.get(search_url)
    assert declaration.declaration_no.encode() in page.content
    assert b"<td class=\"cell-center\">AP</td>" in page.content
    # SU only until BOE Received issues the number.
    from scenarios.boe_amendment import search_status
    declaration.declaration_no = ""
    assert search_status(declaration) == "SU"
    declaration.refresh_from_db()
    submitted_page = client.get(page_url)
    assert b"BOE Received" in submitted_page.content
    assert b'data-boe-tab="tax"' not in submitted_page.content
    assert b'id="general-user-reference"' not in submitted_page.content  # view mode

    # Staff in review mode see the reviewed student's BOEs.
    student = User.objects.create_user(username="boe-reviewee", email="boe-reviewee@example.test", password="x")
    student_idf = _make_idf(student, "KGHTESTUCR9900000049", idf_no="CD202609MOTIIDF0000049")
    student_boe = BoeDeclaration.objects.create(
        owner=student,
        idf=student_idf,
        ucr=student_idf.consignment_application.ucr,
        job_no="2609250003GCH000003",
        form_data={"fob_ncy": "10000", "items": []},
    )
    iclient = Client()
    iclient.force_login(staff)
    isession = iclient.session
    isession["simulator_review_user_id"] = str(student.pk)
    isession.save()
    review_page = iclient.get(search_url)
    assert student_boe.job_no.encode() in review_page.content

    # Filters narrow the results; another student's records stay private.
    filtered = client.get(search_url, {"boe": declaration.declaration_no})
    assert declaration.declaration_no.encode() in filtered.content
    empty = client.get(search_url, {"boe": "BOE999999"})
    assert b"No data found." in empty.content


@pytest.mark.django_db
def test_boe_delete_is_draft_only_and_owner_scoped(client):
    owner = User.objects.create_user(username="boe-del-owner", email="boe-del-owner@example.test", password="x", is_staff=True)
    other = User.objects.create_user(username="boe-del-other", email="boe-del-other@example.test", password="x", is_staff=True)
    client.force_login(owner)
    draft_idf = _make_idf(owner, "KGHTESTUCR9900000051", idf_no="CD202609MOTIIDF0000051")
    draft = BoeDeclaration.objects.create(
        owner=owner, idf=draft_idf, ucr=draft_idf.consignment_application.ucr,
        job_no="261020GCH0000051", regime="40", form_data={})
    submitted_idf = _make_idf(owner, "KGHTESTUCR9900000052", idf_no="CD202609MOTIIDF0000052")
    submitted = BoeDeclaration.objects.create(
        owner=owner, idf=submitted_idf, ucr=submitted_idf.consignment_application.ucr,
        job_no="261020GCH0000052", regime="40", form_data={},
        status=BoeDeclaration.Status.SUBMITTED, declaration_no="BOE260000052")
    foreign_idf = _make_idf(other, "KGHTESTUCR9900000053", idf_no="CD202609MOTIIDF0000053")
    foreign = BoeDeclaration.objects.create(
        owner=other, idf=foreign_idf, ucr=foreign_idf.consignment_application.ucr,
        job_no="261020GCH0000053", regime="40", form_data={})

    delete_url = reverse("boe-delete")

    # Submitted declarations stay protected.
    assert client.post(delete_url, {"declaration_id": submitted.pk}).status_code == 302
    assert BoeDeclaration.objects.filter(pk=submitted.pk).exists()

    # Another learner's draft is unreachable.
    client.post(delete_url, {"declaration_id": foreign.pk})
    assert BoeDeclaration.objects.filter(pk=foreign.pk).exists()

    # An empty selection reports a message instead of failing.
    assert client.post(delete_url, {"declaration_id": ""}).status_code == 302

    # The owner's own draft goes.
    assert client.post(delete_url, {"declaration_id": draft.pk}).status_code == 302
    assert not BoeDeclaration.objects.filter(pk=draft.pk).exists()

    # The search page carries the radio column and the three row actions.
    page = client.get(reverse("search-boe-declaration"))
    assert b'name="boe-select"' in page.content
    assert b'id="boe-list-submit"' in page.content
    assert b'id="boe-list-print"' in page.content
    assert b'id="boe-list-delete"' in page.content
    assert b'data-status="submitted"' in page.content


@pytest.mark.django_db
def test_bl_awb_tab_edits_and_saves(client):
    from django.test import Client

    staff = User.objects.create_user(username="bl-awb-user", email="bl-awb-user@example.test", password="x", is_staff=True)
    client.force_login(staff)
    idf = _make_idf(staff, "KGHTESTUCR9900000059")
    created = client.post(reverse("boe-create"), {
        "reuse": "IDF", "clearance_plan": "PMD", "idf_number": idf.application_no,
        "regime": "40", "cpc": "40A00", "zone": "ECO",
    }, content_type="application/json").json()
    declaration = BoeDeclaration.objects.get(job_no=created["job_no"])
    page_url = reverse("boe-declaration", args=(declaration.pk,))

    # Draft page renders the reference BL/AWB fields and container controls.
    draft_page = client.get(page_url)
    assert b'id="bl-manifest-no"' in draft_page.content
    assert b'id="bl-location-code"' in draft_page.content
    assert b'Container Indicator (G/F/L)' in draft_page.content
    assert b'container-add' in draft_page.content
    assert b"Number Of Containers Status" in draft_page.content
    # Item weights prefill the gross/net weight totals.
    assert b"200" in draft_page.content

    # Saving the BL/AWB section stores its fields and the container list.
    saved = client.post(reverse("boe-save-draft", args=(declaration.pk,)), {
        "section": "bl_awb",
        "fields": {
            "manifest_no": "MAN-001", "bl_awb_no": "DUTY",
            "customs_office": "TMA1, CEPS TEMA",
            "location_code": "WITMA1GVHE", "location_name": "GOLDEN JUBILEE VEHICLE",
            "vessel_name": "GOLDEN JUBILEE", "voyage_no": "V-9",
            "gross_weight": "126345", "net_weight": "26345",
            "package_unit": "PK", "package_count": "1",
            "consignment_country": "US, United States",
            "container_indicator": "F, F Indicator",
            "marks_numbers": "AS ADD",
        },
        "containers": [{"packing": "PK", "number": "CONT-1", "size": "40", "seal": "SEAL-1"}],
    }, content_type="application/json")
    assert saved.status_code == 200

    declaration.refresh_from_db()
    assert declaration.form_data["bl"]["bl_awb_no"] == "DUTY"
    assert declaration.form_data["bl"]["container_indicator"] == "F, F Indicator"
    assert declaration.form_data["containers"][0]["number"] == "CONT-1"

    # The rendered draft now reflects the saved values.
    rendered = client.get(page_url)
    assert b"CONT-1" in rendered.content
    assert b"F, F Indicator" in rendered.content


@pytest.mark.django_db
def test_invoice_and_documents_draft_sections_persist_new_fields(client):
    staff = User.objects.create_user(username="inv-doc-user", email="inv-doc-user@example.test", password="x", is_staff=True)
    client.force_login(staff)
    idf = _make_idf(staff, "KGHTESTUCR9900000109")
    created = client.post(reverse("boe-create"), {
        "reuse": "IDF", "clearance_plan": "PMD", "idf_number": idf.application_no,
        "regime": "40", "cpc": "40A00", "zone": "ECO",
    }, content_type="application/json").json()
    declaration = BoeDeclaration.objects.get(job_no=created["job_no"])
    page_url = reverse("boe-declaration", args=(declaration.pk,))

    # The Invoice tab persists the delivery term dropdown alongside its fields.
    saved = client.post(reverse("boe-save-draft", args=(declaration.pk,)), {
        "section": "invoice",
        "fields": {"country_of_delivery": "GH", "delivery_place": "TEMA", "mode_of_payment_cd": "07", "delivery_term": "CIF"},
    }, content_type="application/json")
    assert saved.status_code == 200
    declaration.refresh_from_db()
    assert declaration.form_data["delivery_term"] == "CIF"

    # The Documents tab persists manually added user-defined document rows.
    saved = client.post(reverse("boe-save-draft", args=(declaration.pk,)), {
        "section": "documents",
        "fields": {"income_tax_reference": "NA"},
        "user_rows": [{"description": "Supplier Certificate", "requirement": "Y", "reference": "SUP-001"}],
    }, content_type="application/json")
    assert saved.status_code == 200
    declaration.refresh_from_db()
    assert declaration.form_data["user_documents_manual"][0]["reference"] == "SUP-001"

    # The saved manual row renders in the declaration's user documents list.
    rendered = client.get(page_url)
    assert b"Supplier Certificate" in rendered.content
    assert b"SUP-001" in rendered.content


@pytest.mark.django_db
def test_boe_create_requires_cpc_and_zone(client):
    """An IDF-backed declaration cannot be created with a blank or invalid
    CPC code or zone."""
    staff = User.objects.create_user(username="boe-required", email="boe-required@example.test", password="x", is_staff=True)
    client.force_login(staff)
    idf = _make_idf(staff, "KGHTESTUCR9900000099")

    blank_cpc = client.post(reverse("boe-create"), {
        "reuse": "IDF", "clearance_plan": "PMD", "idf_number": idf.application_no,
        "regime": "40", "cpc": "", "zone": "ECO",
    }, content_type="application/json")
    assert blank_cpc.status_code == 400
    assert "CPC" in blank_cpc.json()["error"]
    assert not BoeDeclaration.objects.exists()

    blank_zone = client.post(reverse("boe-create"), {
        "reuse": "IDF", "clearance_plan": "PMD", "idf_number": idf.application_no,
        "regime": "40", "cpc": "40A00", "zone": "",
    }, content_type="application/json")
    assert blank_zone.status_code == 400
    assert "zone" in blank_zone.json()["error"].lower()
    assert not BoeDeclaration.objects.exists()

    wrong_cpc = client.post(reverse("boe-create"), {
        "reuse": "IDF", "clearance_plan": "PMD", "idf_number": idf.application_no,
        "regime": "40", "cpc": "9999999", "zone": "ECO",
    }, content_type="application/json")
    assert wrong_cpc.status_code == 400
    assert "not valid for the selected regime" in wrong_cpc.json()["error"]

    wrong_zone = client.post(reverse("boe-create"), {
        "reuse": "IDF", "clearance_plan": "PMD", "idf_number": idf.application_no,
        "regime": "40", "cpc": "40A00", "zone": "ZZZ",
    }, content_type="application/json")
    assert wrong_zone.status_code == 400
    assert "zone is not valid" in wrong_zone.json()["error"]

    unknown_regime = client.post(reverse("boe-create"), {
        "reuse": "IDF", "clearance_plan": "PMD", "idf_number": idf.application_no,
        "regime": "IM", "cpc": "40A00", "zone": "ECO",
    }, content_type="application/json")
    assert unknown_regime.status_code == 400
    assert "regime" in unknown_regime.json()["error"].lower()

    created = client.post(reverse("boe-create"), {
        "reuse": "IDF", "clearance_plan": "PMD", "idf_number": idf.application_no,
        "regime": "40", "cpc": "40A00", "zone": "ECO",
    }, content_type="application/json")
    assert created.status_code == 200


@pytest.mark.django_db
def test_invoice_tab_saves_currency_and_typed_amounts(client):
    staff = User.objects.create_user(username="inv-amount-user", email="inv-amount-user@example.test", password="x", is_staff=True)
    client.force_login(staff)
    idf = _make_idf(staff, "KGHTESTUCR9900000110")
    created = client.post(reverse("boe-create"), {
        "reuse": "IDF", "clearance_plan": "PMD", "idf_number": idf.application_no,
        "regime": "40", "cpc": "40A00", "zone": "ECO",
    }, content_type="application/json").json()
    declaration = BoeDeclaration.objects.get(job_no=created["job_no"])
    save_url = reverse("boe-save-draft", args=(declaration.pk,))

    saved = client.post(save_url, {"section": "invoice", "fields": {
        "currency": "eur", "delivery_term": "CIF", "fob_fcy": "1,000", "freight_fcy": "100", "insurance_fcy": "10",
        "other_costs_fcy": "0",
    }}, content_type="application/json")
    assert saved.status_code == 200
    declaration.refresh_from_db()
    data = declaration.form_data
    assert data["currency"] == "EUR" and data["exchange_rate"] == "14.08"
    assert data["fob_fcy"] == "1000.00" and data["fob_ncy"] == "14080.00"
    assert data["boe_invoice_fcy"] == "1110.00" and data["boe_invoice_ncy"] == "15628.80"
    page = client.get(reverse("boe-declaration", args=(declaration.pk,))).content.decode()
    assert 'id="inv-currency-code" class="input boe-code-box" value="EUR"' in page
    assert 'value="1110.00"' in page

    refused = client.post(save_url, {"section": "invoice", "fields": {"currency": "XXX"}}, content_type="application/json")
    assert refused.status_code == 400
    refused = client.post(save_url, {"section": "invoice", "fields": {"fob_fcy": "lots"}}, content_type="application/json")
    assert refused.status_code == 400


@pytest.mark.django_db
def test_invoice_amounts_follow_the_delivery_term(client):
    staff = User.objects.create_user(username="inv-term-user", email="inv-term-user@example.test", password="x", is_staff=True)
    client.force_login(staff)
    idf = _make_idf(staff, "KGHTESTUCR9900000111")
    created = client.post(reverse("boe-create"), {
        "reuse": "IDF", "clearance_plan": "PMD", "idf_number": idf.application_no,
        "regime": "40", "cpc": "40A00", "zone": "ECO",
    }, content_type="application/json").json()
    declaration = BoeDeclaration.objects.get(job_no=created["job_no"])
    save_url = reverse("boe-save-draft", args=(declaration.pk,))
    amounts = {"currency": "USD", "fob_fcy": "1000", "freight_fcy": "100", "insurance_fcy": "10", "other_costs_fcy": "5", "invoice_fcy": "9999"}

    # FOB opens FOB only: the other amounts are 0 and the total is the FOB.
    client.post(save_url, {"section": "invoice", "fields": {**amounts, "delivery_term": "FOB"}}, content_type="application/json")
    declaration.refresh_from_db()
    data = declaration.form_data
    assert (data["fob_fcy"], data["freight_fcy"], data["insurance_fcy"], data["other_costs_fcy"], data["boe_invoice_fcy"]) == ("1000.00", "0.00", "0.00", "0.00", "1000.00")

    # CFR opens FOB and Freight.
    client.post(save_url, {"section": "invoice", "fields": {**amounts, "delivery_term": "CFR"}}, content_type="application/json")
    declaration.refresh_from_db()
    data = declaration.form_data
    assert (data["freight_fcy"], data["insurance_fcy"], data["boe_invoice_fcy"]) == ("100.00", "0.00", "1100.00")

    # CIF opens FOB, Freight and Insurance.
    client.post(save_url, {"section": "invoice", "fields": {**amounts, "delivery_term": "CIF"}}, content_type="application/json")
    declaration.refresh_from_db()
    data = declaration.form_data
    assert (data["insurance_fcy"], data["other_costs_fcy"], data["boe_invoice_fcy"]) == ("10.00", "0.00", "1110.00")

    # Any other term opens all four; the typed total is still ignored.
    client.post(save_url, {"section": "invoice", "fields": {**amounts, "delivery_term": "EXW"}}, content_type="application/json")
    declaration.refresh_from_db()
    data = declaration.form_data
    assert (data["other_costs_fcy"], data["boe_invoice_fcy"]) == ("5.00", "1115.00")


@pytest.mark.django_db
def test_idf_form_has_mode_of_payment_and_the_boe_takes_it(client):
    staff = User.objects.create_user(username="idf-payment-user", email="idf-payment-user@example.test", password="x", is_staff=True)
    client.force_login(staff)
    idf = _make_idf(staff, "KGHTESTUCR9900000112")
    page = client.get(reverse("mda-consignment-application", args=(idf.pk,))).content.decode()
    assert 'data-app-field="mode_of_payment_cd"' in page and "Additional Info." in page
    # The Consignment Document form has no Additional Info.
    cd_page = client.get(reverse("consignment-application-create")).content.decode()
    assert 'data-app-field="mode_of_payment_cd"' not in cd_page

    idf.form_data = {**(idf.form_data or {}), "mode_of_payment_cd": "08"}
    idf.save(update_fields=("form_data",))
    created = client.post(reverse("boe-create"), {
        "reuse": "IDF", "clearance_plan": "PMD", "idf_number": idf.application_no,
        "regime": "40", "cpc": "40A00", "zone": "ECO",
    }, content_type="application/json").json()
    declaration = BoeDeclaration.objects.get(job_no=created["job_no"])
    assert declaration.form_data["mode_of_payment_cd"] == "08"


@pytest.mark.django_db
def test_general_tab_saves_customs_office_and_form_type(client):
    from scenarios.models import CustomsOfficeCode

    CustomsOfficeCode.objects.update_or_create(code="TMA1", defaults={"name": "CEPS TEMA", "is_active": True})
    staff = User.objects.create_user(username="gen-office-user", email="gen-office-user@example.test", password="x", is_staff=True)
    client.force_login(staff)
    idf = _make_idf(staff, "KGHTESTUCR9900000113")
    created = client.post(reverse("boe-create"), {
        "reuse": "IDF", "clearance_plan": "PMD", "idf_number": idf.application_no,
        "regime": "40", "cpc": "40A00", "zone": "ECO",
    }, content_type="application/json").json()
    declaration = BoeDeclaration.objects.get(job_no=created["job_no"])
    save_url = reverse("boe-save-draft", args=(declaration.pk,))

    page = client.get(reverse("boe-declaration", args=(declaration.pk,))).content.decode()
    assert 'id="general-office-code"' in page and "R, Release Prior to BOE" in page

    assert client.post(save_url, {"customs_office": "tma1", "declaration_form_type": "R"}, content_type="application/json").status_code == 200
    declaration.refresh_from_db()
    assert declaration.form_data["customs_office"] == "TMA1 CEPS TEMA"
    assert declaration.form_data["declaration_form_type"] == "R"
    page = client.get(reverse("boe-declaration", args=(declaration.pk,))).content.decode()
    assert 'value="TMA1"' in page and '<option value="R" selected>' in page

    refused = client.post(save_url, {"customs_office": "ZZ9"}, content_type="application/json")
    assert refused.status_code == 400
    declaration.refresh_from_db()
    assert declaration.form_data["customs_office"] == "TMA1 CEPS TEMA"


@pytest.mark.django_db
def test_documents_tab_saves_references_and_user_documents(client):
    staff = User.objects.create_user(username="doc-tab-user", email="doc-tab-user@example.test", password="x", is_staff=True)
    client.force_login(staff)
    idf = _make_idf(staff, "KGHTESTUCR9900000114")
    created = client.post(reverse("boe-create"), {
        "reuse": "IDF", "clearance_plan": "PMD", "idf_number": idf.application_no,
        "regime": "40", "cpc": "40A00", "zone": "ECO",
    }, content_type="application/json").json()
    declaration = BoeDeclaration.objects.get(job_no=created["job_no"])
    save_url = reverse("boe-save-draft", args=(declaration.pk,))
    saved = client.post(save_url, {"section": "documents", "fields": {
        "income_tax_reference": "NA",
        "references": [{"code": "003", "reference": "IN-77"}, {"code": "025", "reference": "ignored"}],
    }, "user_rows": [{"code": "027", "description": "GHANA STANDARDS AUTHORITY PERMIT", "requirement": "Y", "reference": "CD-GSA-1"}]},
        content_type="application/json")
    assert saved.status_code == 200
    declaration.refresh_from_db()
    assert declaration.form_data["system_document_refs"] == {"003": "IN-77"}
    assert declaration.form_data["user_documents_manual"][0]["code"] == "027"
    page = client.get(reverse("boe-declaration", args=(declaration.pk,))).content.decode()
    assert 'value="IN-77"' in page and 'value="027"' in page and 'value="CD-GSA-1"' in page
    assert '"027", "GHANA STANDARDS AUTHORITY PERMIT"' in page


@pytest.mark.django_db
def test_user_defined_documents_start_from_the_ucr_edocuments(client):
    staff = User.objects.create_user(username="doc-ucr-user", email="doc-ucr-user@example.test", password="x", is_staff=True)
    client.force_login(staff)
    idf = _make_idf(staff, "KGHTESTUCR9900000115")
    ucr = idf.consignment_application.ucr
    ucr.documents = [{"code": "003", "name": "Invoice", "reference": "IN-1"},
                     {"code": "027", "name": "Ghana Standards Authority Permit", "reference": "CD-GSA-9"}]
    ucr.save(update_fields=("documents",))
    created = client.post(reverse("boe-create"), {
        "reuse": "IDF", "clearance_plan": "PMD", "idf_number": idf.application_no,
        "regime": "40", "cpc": "40A00", "zone": "ECO",
    }, content_type="application/json").json()
    declaration = BoeDeclaration.objects.get(job_no=created["job_no"])
    page = client.get(reverse("boe-declaration", args=(declaration.pk,))).content.decode()
    # 003 is a system document; 027 starts as a user-defined row.
    assert 'id="doc-user-code-1" class="input boe-code-box doc-user-code" value="027"' in page
    assert 'value="CD-GSA-9"' in page
    assert '["027", "GHANA STANDARDS AUTHORITY PERMIT", "CD-GSA-9"]' in page
    assert 'id="boe-ucrdoc-dialog"' in page
    # Taken when the BOE was created: an eDocument attached later is not added.
    assert declaration.form_data["user_documents_manual"][0]["reference"] == "CD-GSA-9"
    ucr.documents = ucr.documents + [{"code": "030", "name": "Later", "reference": "LATE-1"}]
    ucr.save(update_fields=("documents",))
    page = client.get(reverse("boe-declaration", args=(declaration.pk,))).content.decode()
    assert 'class="input doc-user-reference" id="doc-user-ref-2"' not in page


@pytest.mark.django_db
def test_invoice_freight_and_insurance_are_shared_by_item_weight(client):
    staff = User.objects.create_user(username="share-cost-user", email="share-cost-user@example.test", password="x", is_staff=True)
    client.force_login(staff)
    idf = _make_idf(staff, "KGHTESTUCR9900000116")
    created = client.post(reverse("boe-create"), {
        "reuse": "IDF", "clearance_plan": "PMD", "idf_number": idf.application_no,
        "regime": "40", "cpc": "40A00", "zone": "ECO",
    }, content_type="application/json").json()
    declaration = BoeDeclaration.objects.get(job_no=created["job_no"])
    declaration.form_data["items"] = [
        {"item_no": "0001", "gross_weight": "3000", "fob_fcy": "600", "fob_ncy": "6000"},
        {"item_no": "0002", "gross_weight": "1000", "fob_fcy": "400", "fob_ncy": "4000"},
        {"item_no": "0003", "gross_weight": "2000", "fob_fcy": "100", "fob_ncy": "1000"},
    ]
    declaration.save(update_fields=("form_data",))
    save_url = reverse("boe-save-draft", args=(declaration.pk,))
    assert client.post(save_url, {"section": "invoice", "fields": {
        "currency": "usd", "delivery_term": "CIF", "fob_fcy": "1100", "freight_fcy": "100", "insurance_fcy": "10",
    }}, content_type="application/json").status_code == 200
    declaration.refresh_from_db()
    items = declaration.form_data["items"]
    # 3000 / 1000 / 2000 kg of 6000: 1/2, 1/6, 1/3; the last item takes the remainder.
    assert [item["freight_fcy"] for item in items] == ["50.00", "16.67", "33.33"]
    assert [item["insurance_fcy"] for item in items] == ["5.00", "1.67", "3.33"]
    assert [item["other_costs_fcy"] for item in items] == ["0.00", "0.00", "0.00"]
    assert items[0]["customs_value_fcy"] == "655.00"


@pytest.mark.django_db
def test_boe_numbers_follow_the_regime_month_year_and_shared_count(monkeypatch):
    from datetime import datetime, timezone as dt_timezone

    from django.utils import timezone

    from scenarios.models import allocate_boe_number

    monkeypatch.setattr(timezone, "now", lambda: datetime(2026, 12, 14, 12, tzinfo=dt_timezone.utc))
    assert allocate_boe_number("40") == "4122600001"
    # 47 keeps both digits and carries on from the last import number.
    assert allocate_boe_number("47") == "4712260002"
    assert allocate_boe_number("40") == "4122600003"
    # Warehousing runs its own count.
    assert allocate_boe_number("70") == "7122600001"

    # The count carries on into the next month and year.
    monkeypatch.setattr(timezone, "now", lambda: datetime(2027, 1, 5, 12, tzinfo=dt_timezone.utc))
    assert allocate_boe_number("40") == "4012700004"
