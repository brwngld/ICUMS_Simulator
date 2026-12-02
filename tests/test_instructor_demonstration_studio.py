"""Stage 1 — Instructor Demonstration Studio integration.

Covers instructor gating, draft-lesson scoping, page content (prototype
landmarks, honest non-operational recording markers), the lesson-editor
entry link, and that nothing persists: the studio is a GET-only, client-side
demonstration surface.
"""
import pytest
from django.test import override_settings
from django.test import Client
from django.urls import reverse

from accounts.models import User
from django.contrib.auth.models import Group
from hybrid.models import (
    HybridCourse,
    HybridLesson,
    HybridModule,
    PracticalStep,
    SimulatorRecordCreation,
)


def _instructor(db, username="studio-instructor"):
    user = User.objects.create_user(username=username, email=f"{username}@example.test", password="x")
    user.groups.add(Group.objects.get_or_create(name="Instructor")[0])
    return user


def _student(db, username="studio-student"):
    return User.objects.create_user(username=username, email=f"{username}@example.test", password="x")


def _draft_lesson_world(db, username="studio-instructor"):
    """Instructor + draft course/module/lesson/step, mirroring the builder."""
    instructor = _instructor(db, username)
    programme_version = _programme_version(db)
    course = HybridCourse.objects.create(
        programme_version=programme_version, code=f"{username}-c", title=f"{username} course", order=1,
    )
    module = HybridModule.objects.create(course=course, code=f"{username}-m", title=f"{username} module", order=1)
    lesson = HybridLesson.objects.create(
        module=module, slug=f"{username}-lesson", title=f"{username} lesson", order=1,
        summary="Summary.", theory="<p>Theory.</p>",
    )
    PracticalStep.objects.create(
        lesson=lesson, key=f"{username}-step", title=f"{username} step",
        instruction="Create the record.", outcome="The record is saved.",
        screen="single-window-overview", order=1,
    )
    return {"instructor": instructor, "version": programme_version,
            "course": course, "module": module, "lesson": lesson}


def _programme_version(db):
    from onboarding.models import Programme, ProgrammeVersion

    programme = Programme.objects.create(
        name="Studio programme", code="studio", learning_track=Programme.Track.HYBRID,
    )
    return ProgrammeVersion.objects.create(programme=programme, version=1, status=ProgrammeVersion.Status.DRAFT)


def _studio_url(lesson):
    return reverse("hybrid-lesson-demonstration-studio", args=[lesson.pk])


def _editor_url(lesson):
    return reverse("hybrid-lesson-edit", args=[lesson.pk])


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_instructor_sees_the_studio_for_a_draft_lesson(db):
    world = _draft_lesson_world(db)
    client = Client()
    client.force_login(world["instructor"])

    response = client.get(_studio_url(world["lesson"]))

    assert response.status_code == 200
    html = response.content.decode()
    assert "Instructor Demonstration Studio" in html
    # Three tabs, the real simulator frame, capture controls and preview.
    assert "1 · Demonstrate" in html
    assert "2 · Review steps" in html
    assert "3 · Student preview" in html
    assert 'src="/practical/portal/"' in html
    assert "Actual Cargo Tracking Dashboard" in html
    assert "Capture timeline" in html
    assert "Review captured journey" in html
    assert "Student workspace preview" in html
    # Honest non-operational and read-only markers.
    assert "RECORDING NOT IMPLEMENTED" in html
    assert "read-only" in html.lower()
    assert "no captured actions or demonstration records are saved" in html.lower()
    # Lesson identity in the breadcrumb.
    assert world["lesson"].title in html


@pytest.mark.django_db
@override_settings(DEBUG=True, DEMONSTRATION_RECORDING_ENABLED=True)
def test_the_studio_swaps_its_placeholders_for_recording_wording_while_enabled(db):
    """Stage 1B.1: with the flag on the page speaks about the recording that
    actually exists; the flag-off markers are gone, not doubled up."""
    world = _draft_lesson_world(db)
    client = Client()
    client.force_login(world["instructor"])

    html = client.get(_studio_url(world["lesson"])).content.decode()

    assert "RECORDING ENABLED · UCR SAVE + SUBMIT CAPTURED" in html
    assert "Recording is enabled in this development environment" in html
    assert "saving and submitting a UCR in it while recording creates demonstration records and events" in html
    assert "Server-side recording · events appear as they are recorded" in html
    assert "No events recorded yet." in html
    assert "Scope boundary" in html
    assert "It never appears in learner listings, dashboards or assessments." in html
    assert "Discard this recording? Its events and demonstration records will be deleted now." in html
    # The frame still identifies itself as browse-only.
    assert "The embedded simulator browses read-only" in html
    # No flag-off placeholder survives the swap.
    assert "RECORDING NOT IMPLEMENTED" not in html
    assert "Recording is simulated" not in html
    assert "no captured actions or demonstration records are saved" not in html
    assert "Nothing has been saved." not in html
    assert "No publication or database writes." not in html


@pytest.mark.django_db
def test_anonymous_users_are_redirected_to_login(db):
    world = _draft_lesson_world(db)
    client = Client()

    response = client.get(_studio_url(world["lesson"]))

    assert response.status_code == 302
    assert "/accounts/login/" in response["Location"] or response["Location"] == "/"


@pytest.mark.django_db
def test_students_cannot_open_the_studio(db):
    world = _draft_lesson_world(db)
    student = _student(db, "studio-no")
    client = Client()
    client.force_login(student)

    response = client.get(_studio_url(world["lesson"]))

    # The project's 403 handler redirects authenticated portal users with a
    # warning instead of rendering a bare 403 page.
    assert response.status_code == 302


@pytest.mark.django_db
def test_only_draft_lessons_open_the_studio(db):
    """Draft-scoped like the rest of the builder: a published lesson's studio
    is a 404, mirroring _draft_lesson."""
    world = _draft_lesson_world(db)
    from onboarding.models import ProgrammeVersion

    world["lesson"].module.course.programme_version.status = ProgrammeVersion.Status.PUBLISHED
    world["lesson"].module.course.programme_version.save(update_fields=("status",))
    client = Client()
    client.force_login(world["instructor"])

    response = client.get(_studio_url(world["lesson"]))

    assert response.status_code == 404


@pytest.mark.django_db
def test_the_lesson_editor_links_to_the_studio(db):
    world = _draft_lesson_world(db)
    client = Client()
    client.force_login(world["instructor"])

    html = client.get(_editor_url(world["lesson"])).content.decode()

    assert _studio_url(world["lesson"]) in html
    assert "Open Demonstration Studio" in html


@pytest.mark.django_db
def test_the_studio_persists_nothing(db):
    """The studio is a GET-only, client-side surface: no GET mutation, no
    evidence rows, no demonstration records."""
    world = _draft_lesson_world(db)
    client = Client()
    client.force_login(world["instructor"])

    response = client.get(_studio_url(world["lesson"]))
    client.post(_studio_url(world["lesson"]))

    assert response.status_code == 200
    assert SimulatorRecordCreation.objects.count() == 0
    # POST is not allowed on a GET-only page.
    assert client.post(_studio_url(world["lesson"])).status_code in (403, 405)


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_instructor_simulator_iframe_loads_real_dashboard_read_only(db):
    world = _draft_lesson_world(db)
    client = Client()
    client.force_login(world["instructor"])
    frame_headers = {"HTTP_SEC_FETCH_DEST": "iframe", "HTTP_SEC_FETCH_SITE": "same-origin"}

    response = client.get(reverse("simulator-portal"), **frame_headers)

    assert response.status_code == 200
    html = response.content.decode()
    assert "Cargo tracking dashboard" in html
    assert "Track fictional cargo" in html
    assert "Cargo services" in html
    assert "Training exchange rates" in html
    assert response["X-Frame-Options"] == "SAMEORIGIN"
    assert response["Content-Security-Policy"] == "frame-ancestors 'self'"
    assert response["Cache-Control"] == "no-store"

    # The server boundary rejects writes before the simulator view can run.
    assert client.post(reverse("simulator-portal"), **frame_headers).status_code == 405


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_development_frame_allowlist_and_normal_student_behaviour(db):
    world = _draft_lesson_world(db)
    instructor_client = Client()
    instructor_client.force_login(world["instructor"])
    frame_headers = {"HTTP_SEC_FETCH_DEST": "iframe", "HTTP_SEC_FETCH_SITE": "same-origin"}

    # This public explanatory route is intentionally outside the studio list.
    denied = instructor_client.get(reverse("simulator-more-information"), **frame_headers)
    assert denied.status_code == 403

    # A student iframe request is not changed by the instructor-only proof.
    student = _student(db, "studio-frame-student")
    student_client = Client()
    student_client.force_login(student)
    student_response = student_client.get(reverse("simulator-more-information"), **frame_headers)
    assert student_response.status_code == 200


# --- Studio frame guard ------------------------------------------------------


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_frame_refusals_stay_same_origin_so_the_studio_can_recover(db):
    """A refused route or form post inside the studio frame is answered with
    same-origin framing. Under the site-wide DENY it became a browser error
    page the studio could neither read nor navigate back from."""
    world = _draft_lesson_world(db)
    client = Client()
    client.force_login(world["instructor"])
    frame_headers = {"HTTP_SEC_FETCH_DEST": "iframe", "HTTP_SEC_FETCH_SITE": "same-origin"}

    off_area = client.get(reverse("simulator-more-information"), **frame_headers)
    form_post = client.post(reverse("application-delete"), {"application_id": "1"}, **frame_headers)

    assert off_area.status_code == 403
    assert form_post.status_code == 405
    for refusal in (off_area, form_post):
        assert refusal["X-Frame-Options"] == "SAMEORIGIN"
        assert refusal["Content-Security-Policy"] == "frame-ancestors 'self'"
        assert refusal["Cache-Control"] == "no-store"


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_frame_refusal_does_not_write(db):
    """Framing the refusal changes nothing about the read-only boundary: the
    post never reaches the view."""
    from scenarios.models import UcrDeclaration

    world = _draft_lesson_world(db)
    client = Client()
    client.force_login(world["instructor"])
    before = UcrDeclaration.objects.count()

    response = client.post(
        reverse("ucr-save"), {}, HTTP_SEC_FETCH_DEST="iframe", HTTP_SEC_FETCH_SITE="same-origin",
    )

    assert response.status_code == 405
    assert UcrDeclaration.objects.count() == before


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_studio_guards_its_frame_and_names_the_return_trip(db):
    world = _draft_lesson_world(db)
    client = Client()
    client.force_login(world["instructor"])

    html = client.get(_studio_url(world["lesson"])).content.decode()

    assert "That page can't open inside the studio, so the simulator went back to your last screen." in html
    # The guard keeps the frame within the same service areas the server allows.
    from scenarios.middleware import DemonstrationFrameSafetyMiddleware

    for area in DemonstrationFrameSafetyMiddleware.APPROVED_PATH_PREFIXES:
        assert f'"{area}"' in html


@pytest.mark.django_db
@override_settings(DEBUG=True, DEMONSTRATION_RECORDING_ENABLED=True)
def test_studio_reloads_the_frame_when_recording_starts_or_resumes(db):
    """The screen already in the frame rendered without a live recording, so
    it carries no recorder until it is reloaded."""
    world = _draft_lesson_world(db)
    client = Client()
    client.force_login(world["instructor"])

    html = client.get(_studio_url(world["lesson"])).content.decode()

    assert '(url === live.urls.start || url === live.urls.resume) && state === "recording") reloadFrame();' in html
