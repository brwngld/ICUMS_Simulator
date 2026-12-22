"""The customs steps: the student's Customs Response tab and the Customs desk."""
import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.files.base import ContentFile
from django.urls import reverse

from onboarding.models import Enrolment, ProgrammeVersion
from scenarios.customs_process import CUSTOMS_STEPS
from scenarios.models import BoeDeclaration, BoeStageEvent, UcrDocumentAttachment
from tests.test_boe_declaration import _make_idf

User = get_user_model()


def _instructor(name):
    user = User.objects.create_user(username=name, email=f"{name}@example.test", password="x")
    user.groups.add(Group.objects.get_or_create(name="Instructor")[0])
    return user


@pytest.fixture
def instructor(db):
    return _instructor("desk-instructor")


@pytest.fixture
def boe(client, instructor):
    """A student's submitted BOE; the instructor enrolled the student."""
    student = User.objects.create_user(username="desk-student", email="desk-student@example.test", password="x", is_staff=True)
    client.force_login(student)
    idf = _make_idf(student, "KGHTESTUCR9900000999")
    Enrolment.objects.create(student=student, programme_version=ProgrammeVersion.objects.get(programme__code="p-KGHTESTUCR9900000999"), enrolled_by=instructor)
    created = client.post(reverse("boe-create"), {
        "reuse": "IDF", "clearance_plan": "PMD", "idf_number": idf.application_no, "regime": "40", "cpc": "40A00", "zone": "ECO",
    }, content_type="application/json").json()
    declaration = BoeDeclaration.objects.get(job_no=created["job_no"])
    declaration.form_data = {**declaration.form_data, "items": [{"hs_code": "7318150000", "description": "STEEL BOLTS", "fob_ncy": "1000.00", "customs_value_ncy": "1100.00"}]}
    declaration.save(update_fields=("form_data",))
    client.post(reverse("boe-submit", args=(declaration.pk,)))
    return BoeDeclaration.objects.get(pk=declaration.pk)


def _record(client, boe, step, **extra):
    return client.post(reverse("customs-desk-step", args=(boe.pk,)), {"step": step, **extra}, follow=True)


@pytest.mark.django_db
def test_submit_records_the_automatic_steps_newest_first(client, boe):
    response = client.get(reverse("boe-declaration", args=(boe.pk,)))
    rows = response.context["customs_history"]
    assert [(row["number"], row["process"], row["action"]) for row in rows] == [
        (3, "Accepted", ""), (2, "Assigned", "Assign Classification Officer"), (1, "BOE Received", "BOE Received"),
    ]
    assert boe.status == "submitted"
    assert boe.current_state == "Accepted by Customs"
    assert 'data-response-go="bill"' in response.content.decode()


@pytest.mark.django_db
def test_instructor_takes_a_boe_through_every_step_to_assessment(client, boe, instructor):
    client.force_login(instructor)
    listing = client.get(reverse("customs-desk")).content.decode()
    assert boe.declaration_no in listing and "Register Classification Result" in listing
    detail = client.get(reverse("customs-desk-boe", args=(boe.pk,))).content.decode()
    assert "STEEL BOLTS" in detail and "7318150000" in detail

    for step in CUSTOMS_STEPS[3:7]:
        _record(client, boe, step.number)
    # The risk colour is required and only the three colours are taken.
    _record(client, boe, 8)
    _record(client, boe, 8, risk="Purple")
    assert boe.stage_events.count() == 7
    _record(client, boe, 8, risk="Red")
    assert BoeDeclaration.objects.get(pk=boe.pk).status == "submitted"
    _record(client, boe, 9)

    assert [(event.process, event.name) for event in boe.stage_events.all()] == [(step.process, step.action) for step in CUSTOMS_STEPS]
    assert boe.stage_events.get(name="Risk Selectivity").remarks == "Red"
    assert boe.stage_events.get(name="Assessment").created_by == instructor
    refreshed = BoeDeclaration.objects.get(pk=boe.pk)
    assert refreshed.status == "assessed" and refreshed.assessment_total

    client.force_login(boe.owner)
    page = client.get(reverse("boe-declaration", args=(boe.pk,))).content.decode()
    assert 'data-boe-tab="assessment"' in page and 'data-response-go="assessment"' in page


@pytest.mark.django_db
def test_a_second_click_or_a_skipped_step_records_nothing(client, boe, instructor):
    client.force_login(instructor)
    _record(client, boe, 4)
    for number in (4, 6, 9, "x"):
        _record(client, boe, number)
    assert BoeStageEvent.objects.filter(declaration=boe).count() == 4


@pytest.mark.django_db
def test_only_the_students_own_instructor_and_administrators_reach_a_boe(client, boe, instructor):
    attachment = UcrDocumentAttachment.objects.create(ucr=boe.ucr, row_index=0, original_name="invoice.txt", file=ContentFile(b"invoice", "invoice.txt"))
    pages = [reverse(name, args=(boe.pk,)) for name in ("customs-desk-boe", "customs-desk-print")]
    pages.append(reverse("customs-desk-document", args=(boe.pk, attachment.pk)))
    step = reverse("customs-desk-step", args=(boe.pk,))
    try:
        # The student is sent back to the dashboard (core.views.permission_denied).
        assert [client.get(page).status_code for page in pages] == [302, 302, 302]
        assert client.post(step, {"step": 4}).status_code == 302

        client.force_login(_instructor("desk-other"))
        assert client.get(reverse("customs-desk")).context["waiting"] == []
        assert [client.get(page).status_code for page in pages] == [404, 404, 404]
        assert client.post(step, {"step": 4}).status_code == 404

        admin = User.objects.create_superuser(username="desk-admin", email="desk-admin@example.test", password="x")
        for user in (instructor, admin):
            client.force_login(user)
            responses = [client.get(page) for page in pages]
            assert [response.status_code for response in responses] == [200, 200, 200]
            assert b"".join(responses[2].streaming_content) == b"invoice"
        assert boe.stage_events.count() == 3

        change = client.get(reverse("admin:scenarios_boedeclaration_change", args=(boe.pk,))).content.decode()
        assert pages[0] in change
    finally:
        attachment.file.delete(save=False)


@pytest.mark.django_db
def test_drafts_never_reach_the_customs_desk(client, boe, instructor):
    BoeDeclaration.objects.filter(pk=boe.pk).update(status="draft")
    client.force_login(instructor)
    assert client.get(reverse("customs-desk-boe", args=(boe.pk,))).status_code == 404


@pytest.mark.django_db
def test_own_demonstration_boes_are_on_the_desk_marked(client, boe, instructor):
    """Bernard 2026-12-19: the customs side of a demonstration is processed on the desk too."""
    from django.utils import timezone

    from hybrid.models import DemonstrationSession
    from tests.demonstration_world import draft_world

    world = draft_world("desk-demo")
    session = DemonstrationSession.objects.create(lesson=world["lesson"], instructor=instructor,
                                                  state=DemonstrationSession.State.RECORDING, started_at=timezone.now())
    # A student's BOE in someone's demonstration stays out.
    BoeDeclaration.objects.filter(pk=boe.pk).update(demonstration_session=session)
    client.force_login(instructor)
    assert f"<strong>{boe.declaration_no}</strong>" not in client.get(reverse("customs-desk")).content.decode()
    # The instructor's own demonstration BOE is in, marked, and can be processed.
    BoeDeclaration.objects.filter(pk=boe.pk).update(owner=instructor)
    listing = client.get(reverse("customs-desk")).content.decode()
    assert f"<strong>{boe.declaration_no}</strong> <span class=\"pill pill--brand\">Demonstration</span>" in listing
    assert "Demonstration</span>" in client.get(reverse("customs-desk-boe", args=(boe.pk,))).content.decode()
    _record(client, boe, 4)
    assert boe.stage_events.filter(name="Register Classification Result").exists()
    # Another instructor does not see it.
    client.force_login(_instructor("desk-other"))
    assert client.get(reverse("customs-desk-boe", args=(boe.pk,))).status_code == 404
