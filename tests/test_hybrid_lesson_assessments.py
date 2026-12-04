"""Theory + guided practical lesson assessments (2026-12-03).

A lesson has as many assessments as the instructor adds. Each holds a pool of
versions; a version is recorded once in the studio with the values learners
must enter, gets a task and optional documents, and copies the marked values
out of the recording so they outlive it.
"""
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone

from demonstration_world import demo_ucr, recording
from hybrid.models import AssessmentDocument, AssessmentVersion, DemonstrationSession, HybridLesson, LessonAssessment
from hybrid.publishing import clone_to_draft, lesson_issues
from onboarding.models import ProgrammeVersion

enabled = override_settings(DEMONSTRATION_RECORDING_ENABLED=True)


def _client(world):
    client = Client()
    client.force_login(world["instructor"])
    return client


def _editor(world):
    return reverse("hybrid-lesson-edit", args=[world["lesson"].pk])


def _studio(world, version):
    return reverse("hybrid-lesson-demonstration-studio", args=[world["lesson"].pk]) + f"?version={version.pk}"


def _stopped(world):
    session = world["session"]
    session.state = DemonstrationSession.State.STOPPED
    session.stopped_at = timezone.now()
    session.save(update_fields=("state", "stopped_at"))
    return session


# --- Assessments in the lesson editor -------------------------------------------


@pytest.mark.django_db
def test_assessments_are_added_timed_and_removed(db):
    world = recording("assess-editor")
    client = _client(world)

    client.post(_editor(world), {"action": "add_assessment"})
    client.post(_editor(world), {"action": "add_assessment"})
    first, second = world["lesson"].assessments.order_by("order")
    assert (first.order, second.order, first.time_limit_minutes) == (1, 2, 60)

    client.post(_editor(world), {"action": "set_time_limit", "assessment_id": first.pk, "time_limit_minutes": "45"})
    client.post(_editor(world), {"action": "set_time_limit", "assessment_id": second.pk, "time_limit_minutes": "2"})
    first.refresh_from_db()
    second.refresh_from_db()
    assert (first.time_limit_minutes, second.time_limit_minutes) == (45, 60)

    client.post(_editor(world), {"action": "delete_assessment", "assessment_id": first.pk})
    second.refresh_from_db()
    assert list(world["lesson"].assessments.all()) == [second]
    assert second.order == 1


@pytest.mark.django_db
def test_adding_a_version_opens_it_in_the_studio(db):
    world = recording("assess-version")
    assessment = LessonAssessment.objects.create(lesson=world["lesson"])
    client = _client(world)

    response = client.post(_editor(world), {"action": "add_version", "assessment_id": assessment.pk})

    version = assessment.versions.get()
    assert response.url == _studio(world, version) + "&stage=record"
    html = client.get(_editor(world)).content.decode()
    assert "Assessment 1" in html
    assert "Version 1" in html
    assert "Write the task and record what is marked" in html


@pytest.mark.django_db
def test_a_theory_lesson_has_no_assessments(db):
    world = recording("assess-theory")
    world["lesson"].kind = HybridLesson.Kind.GUIDED_MATERIAL_STUDY
    world["lesson"].save(update_fields=("kind",))

    response = _client(world).post(_editor(world), {"action": "add_assessment"})

    assert response.status_code == 400
    assert not LessonAssessment.objects.exists()


@pytest.mark.django_db
def test_unfinished_assessments_hold_the_lesson_back(db):
    world = recording("assess-ready")
    assessment = LessonAssessment.objects.create(lesson=world["lesson"])
    assert "Assessment 1: add a version." in lesson_issues(world["lesson"])

    version = AssessmentVersion.objects.create(assessment=assessment)
    assert "Assessment 1, version 1: write the task and record what is marked." in lesson_issues(world["lesson"])

    version.task = "Create the UCR."
    version.checks = [{"record_kind": "ucr", "required_status": "draft", "field": "regime", "label": "Regime", "value": "CO"}]
    version.save()
    assert not [issue for issue in lesson_issues(world["lesson"]) if issue.startswith("Assessment")]


# --- A version in the studio ----------------------------------------------------


@pytest.mark.django_db
def test_a_new_version_opens_on_record_and_saves_its_task(db):
    world = recording("assess-task")
    version = AssessmentVersion.objects.create(assessment=LessonAssessment.objects.create(lesson=world["lesson"]))
    client = _client(world)

    response = client.get(_studio(world, version))
    assert response.context["stage"] == "record"
    html = response.content.decode()
    assert "Assessment 1, version 1" in html
    assert "What learners must do" in html
    assert "Nothing is marked yet." in html

    client.post(_studio(world, version), {"action": "save_task", "task": "Using the invoice, create a UCR."})
    version.refresh_from_db()
    assert version.task == "Using the invoice, create a UCR."


@pytest.mark.django_db
def test_documents_are_added_and_removed(db, tmp_path, settings):
    settings.MEDIA_ROOT = tmp_path
    world = recording("assess-docs")
    version = AssessmentVersion.objects.create(assessment=LessonAssessment.objects.create(lesson=world["lesson"]))
    client = _client(world)

    client.post(_studio(world, version), {"action": "add_document", "file": SimpleUploadedFile("invoice.pdf", b"%PDF-1.4 x")})
    refused = client.post(_studio(world, version), {"action": "add_document", "file": SimpleUploadedFile("run.exe", b"MZ")})

    document = AssessmentDocument.objects.get()
    assert document.name() == "invoice.pdf"
    assert refused.status_code == 400
    served = Client().get(document.file.url)
    assert served.status_code == 200
    assert served["X-Frame-Options"] == "SAMEORIGIN"

    client.post(_studio(world, version), {"action": "delete_document", "document_id": document.pk})
    assert not AssessmentDocument.objects.exists()


@pytest.mark.django_db
def test_a_version_of_another_lesson_is_refused(db):
    world = recording("assess-own")
    other = recording("assess-other")
    version = AssessmentVersion.objects.create(assessment=LessonAssessment.objects.create(lesson=other["lesson"]))

    response = _client(world).get(_studio(world, version))

    assert response.status_code == 404


@pytest.mark.django_db
@enabled
def test_the_recording_offers_its_saved_values(db):
    world = recording("assess-captured")
    demo_ucr(world["session"], regime="CO", exporter_name="ACME Trading", goods_description="Cocoa beans")
    session = _stopped(world)

    response = _client(world).get(reverse("hybrid-demonstration-captured", args=[world["lesson"].pk, session.pk]))

    [record] = response.json()["records"]
    assert record["kind"] == "ucr"
    values = {item["field"]: item["value"] for item in record["fields"]}
    assert values["exporter_name"] == "ACME Trading"
    assert values["goods_description"] == "Cocoa beans"
    assert "temp_no" not in values


@pytest.mark.django_db
@enabled
def test_marked_values_are_read_from_the_record_not_the_browser(db):
    world = recording("assess-mark")
    demo_ucr(world["session"], regime="CO", exporter_name="ACME Trading", goods_description="Cocoa beans")
    session = _stopped(world)
    version = AssessmentVersion.objects.create(assessment=LessonAssessment.objects.create(lesson=world["lesson"]))
    client = _client(world)

    response = client.post(_studio(world, version), {
        "action": "save_checks", "session_id": session.pk,
        "check": ["ucr:exporter_name", "ucr:goods_description", "ucr:not_a_field"],
        "ucr:exporter_name": "Forged value",
    })

    assert response.url == _studio(world, version) + "&stage=review"
    version.refresh_from_db()
    assert {(check["field"], check["value"]) for check in version.checks} == {
        ("exporter_name", "ACME Trading"), ("goods_description", "Cocoa beans"),
    }
    assert all(check["record_kind"] == "ucr" and check["required_status"] == "draft" for check in version.checks)
    assert version.recorded_at is not None
    html = client.get(_studio(world, version)).content.decode()
    assert "ACME Trading" in html
    assert response.status_code == 302


@pytest.mark.django_db
@enabled
def test_an_empty_choice_marks_nothing(db):
    world = recording("assess-none")
    demo_ucr(world["session"])
    session = _stopped(world)
    version = AssessmentVersion.objects.create(assessment=LessonAssessment.objects.create(lesson=world["lesson"]))

    _client(world).post(_studio(world, version), {"action": "save_checks", "session_id": session.pk})

    version.refresh_from_db()
    assert version.checks == []


@pytest.mark.django_db
@enabled
def test_another_instructors_recording_cannot_be_used(db):
    world = recording("assess-mine")
    other = recording("assess-theirs")
    demo_ucr(other["session"], exporter_name="Theirs")
    foreign = _stopped(other)
    version = AssessmentVersion.objects.create(assessment=LessonAssessment.objects.create(lesson=world["lesson"]))

    response = _client(world).post(_studio(world, version), {
        "action": "save_checks", "session_id": foreign.pk, "check": ["ucr:exporter_name"],
    })

    assert response.url.endswith("&stage=record")
    version.refresh_from_db()
    assert version.checks == []


# --- Make changes copies assessments ------------------------------------------------


@pytest.mark.django_db
def test_make_changes_copies_assessments_versions_and_documents(db):
    world = recording("assess-clone")
    edition = world["version"]
    edition.status = ProgrammeVersion.Status.PUBLISHED
    edition.save(update_fields=("status",))
    assessment = LessonAssessment.objects.create(lesson=world["lesson"], time_limit_minutes=40)
    version = AssessmentVersion.objects.create(
        assessment=assessment, task="Create the UCR.",
        checks=[{"record_kind": "ucr", "required_status": "draft", "field": "regime", "label": "Regime", "value": "CO"}],
    )
    AssessmentDocument.objects.create(version=version, file="assessment_documents/invoice.pdf")

    draft = clone_to_draft(edition)

    copied = LessonAssessment.objects.get(lesson__module__course__programme_version=draft)
    copied_version = copied.versions.get()
    assert copied.time_limit_minutes == 40
    assert (copied_version.task, copied_version.checks) == (version.task, version.checks)
    assert copied_version.documents.get().file.name == "assessment_documents/invoice.pdf"
