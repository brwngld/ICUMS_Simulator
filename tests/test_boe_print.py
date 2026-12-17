"""The training Bill of Entry printout."""
from io import BytesIO

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from pypdf import PdfReader

from scenarios.models import BoeDeclaration, BoeStageEvent
from tests.test_boe_declaration import _make_idf

User = get_user_model()


def _user(name):
    return User.objects.create_user(username=name, email=f"{name}@example.test", password="x", is_staff=True)


def _declaration(client, owner):
    client.force_login(owner)
    idf = _make_idf(owner, "KGHTESTUCR9900000777")
    created = client.post(reverse("boe-create"), {
        "reuse": "IDF", "clearance_plan": "PMD", "idf_number": idf.application_no, "regime": "40", "cpc": "40A00", "zone": "ECO",
    }, content_type="application/json").json()
    return BoeDeclaration.objects.get(job_no=created["job_no"])


def _pages(client, declaration):
    response = client.get(reverse("boe-print", args=(declaration.pk,)))
    assert response.status_code == 200
    assert response["Content-Type"] == "application/pdf"
    return [page.extract_text() for page in PdfReader(BytesIO(response.content)).pages]


@pytest.mark.django_db
def test_print_is_a_draft_copy_then_shows_the_current_state(client):
    declaration = _declaration(client, _user("boe-print"))
    pages = _pages(client, declaration)
    assert all("DRAFT COPY" in page and "TRAINING SAMPLE" in page for page in pages)
    assert "Issued on Submit" in pages[0]

    client.post(reverse("boe-submit", args=(declaration.pk,)))
    declaration = BoeDeclaration.objects.get(pk=declaration.pk)
    pages = _pages(client, declaration)
    assert all("ACCEPTED BY CUSTOMS" in page and declaration.declaration_no in page for page in pages)
    assert "DRAFT COPY" not in "".join(pages)

    # Every stage the officers record becomes the state printed.
    BoeStageEvent.objects.create(declaration=declaration, name="Document Verification", created_by=declaration.owner)
    assert "DOCUMENT VERIFICATION" in _pages(client, declaration)[0]
    BoeStageEvent.objects.create(declaration=declaration, name="Assessment", created_by=declaration.owner)
    assert "ASSESSED" in _pages(client, declaration)[0]


@pytest.mark.django_db
def test_print_handles_awkward_text_and_many_items(client):
    declaration = _declaration(client, _user("boe-print-long"))
    item = {**declaration.form_data["items"][0], "description": "A & B <parts>\n" + "SPARE PARTS " * 18}
    declaration.form_data = {**declaration.form_data, "items": [dict(item) for _ in range(17)]}
    declaration.save(update_fields=("form_data",))
    text = "".join(_pages(client, declaration))
    assert "A & B <parts>" in text
    assert "Item 0017" in text


@pytest.mark.django_db
def test_print_is_only_for_the_owner(client):
    declaration = _declaration(client, _user("boe-print-owner"))
    client.force_login(_user("boe-print-other"))
    assert client.get(reverse("boe-print", args=(declaration.pk,))).status_code == 404
