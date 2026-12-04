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


def _studio_js():
    from pathlib import Path
    from django.conf import settings

    return (Path(settings.BASE_DIR) / "static" / "js" / "demonstration-studio.js").read_text(encoding="utf-8")


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_instructor_sees_the_studio_for_a_draft_lesson(db):
    world = _draft_lesson_world(db)
    client = Client()
    client.force_login(world["instructor"])

    response = client.get(_studio_url(world["lesson"]))

    assert response.status_code == 200
    html = response.content.decode()
    # Record → Review → Done on one page; a lesson with steps opens on Review.
    for stage in ("Record", "Review", "Done"):
        assert f'data-stage-link="{stage.lower()}"' in html
    assert response.context["stage"] == "review"
    assert 'src="/practical/portal/"' in html
    assert "Lesson steps" in html
    assert world["lesson"].title in html
    assert "studio-instructor step" in html
    # With recording switched off the page says so and offers no controls.
    assert "Recording isn't switched on for this site" in html
    assert 'id="start"' not in html


@pytest.mark.django_db
@override_settings(DEBUG=True, DEMONSTRATION_RECORDING_ENABLED=True)
def test_the_studio_shows_the_recording_controls_while_enabled(db):
    world = _draft_lesson_world(db)
    client = Client()
    client.force_login(world["instructor"])

    html = client.get(_studio_url(world["lesson"]) + "?stage=record").content.decode()

    assert "● Start recording" in html
    assert "Learners never see it in their lists." in html
    assert "From your recording" in html
    assert "Replace the 1 step already in this lesson" in html
    assert "window.demonstrationRecording" in html
    assert "Recording isn't switched on" not in html


@pytest.mark.django_db
def test_a_lesson_without_steps_opens_on_record(db):
    world = _draft_lesson_world(db)
    world["lesson"].practical_steps.all().delete()
    client = Client()
    client.force_login(world["instructor"])

    response = client.get(_studio_url(world["lesson"]))

    assert response.context["stage"] == "record"
    assert "No steps yet." in response.content.decode()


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
    assert "Guided practical" in html
    assert "Open the studio" in html


@pytest.mark.django_db
def test_opening_the_studio_writes_nothing(db):
    world = _draft_lesson_world(db)
    client = Client()
    client.force_login(world["instructor"])

    response = client.get(_studio_url(world["lesson"]))

    assert response.status_code == 200
    assert SimulatorRecordCreation.objects.count() == 0
    # A post without a known step is refused.
    assert client.post(_studio_url(world["lesson"])).status_code == 404


# --- Review: editing the lesson's steps ----------------------------------------


@pytest.mark.django_db
def test_a_step_is_edited_in_review(db):
    world = _draft_lesson_world(db)
    step = world["lesson"].practical_steps.get()
    client = Client()
    client.force_login(world["instructor"])

    response = client.post(_studio_url(world["lesson"]), {
        "action": "save_step", "step_id": step.pk,
        f"step-{step.pk}-title": "Open Create UCR",
        f"step-{step.pk}-instruction": "Click Single Window, then Create UCR.",
        f"step-{step.pk}-outcome": "The Create UCR form opens.",
        f"step-{step.pk}-hint": "It is in the top menu.",
    })

    assert response.url == _studio_url(world["lesson"]) + f"?stage=review#step-{step.pk}"
    step.refresh_from_db()
    assert (step.title, step.hint, step.screen) == ("Open Create UCR", "It is in the top menu.", "single-window-overview")


@pytest.mark.django_db
def test_a_step_without_an_instruction_is_not_saved(db):
    world = _draft_lesson_world(db)
    step = world["lesson"].practical_steps.get()
    client = Client()
    client.force_login(world["instructor"])

    response = client.post(_studio_url(world["lesson"]), {
        "action": "save_step", "step_id": step.pk,
        f"step-{step.pk}-title": "Renamed", f"step-{step.pk}-instruction": "",
        f"step-{step.pk}-outcome": "Done.", f"step-{step.pk}-hint": "",
    })

    assert response.status_code == 400
    assert response.context["stage"] == "review"
    step.refresh_from_db()
    assert step.title == "studio-instructor step"


@pytest.mark.django_db
def test_steps_move_and_are_removed_in_review(db):
    world = _draft_lesson_world(db)
    first = world["lesson"].practical_steps.get()
    second = PracticalStep.objects.create(
        lesson=world["lesson"], key="second", title="Second", instruction="Do.", outcome="Done.",
        screen="single-window-overview", order=2,
    )
    client = Client()
    client.force_login(world["instructor"])
    url = _studio_url(world["lesson"])

    client.post(url, {"action": "move_step", "step_id": second.pk, "direction": "up"})
    assert list(world["lesson"].practical_steps.order_by("order").values_list("pk", flat=True)) == [second.pk, first.pk]
    client.post(url, {"action": "delete_step", "step_id": second.pk})
    first.refresh_from_db()
    assert list(world["lesson"].practical_steps.values_list("pk", flat=True)) == [first.pk]
    assert first.order == 1


@pytest.mark.django_db
def test_done_lists_what_the_lesson_still_needs(db):
    world = _draft_lesson_world(db)
    world["lesson"].summary = ""
    world["lesson"].save(update_fields=("summary",))
    client = Client()
    client.force_login(world["instructor"])

    html = client.get(_studio_url(world["lesson"]) + "?stage=done").content.decode()

    assert "Almost there" in html
    assert "Write a short summary." in html
    assert reverse("hybrid-course-edit", args=[world["course"].pk]) in html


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
    assert "Cargo Tracking" in html
    assert "For your safe and easy import" in html
    assert "Vessel Arrival" in html
    assert "Exchange Rates" in html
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
def test_studio_guards_its_frame_and_names_the_return_trip(db):
    js = _studio_js()

    assert "That page can't open inside the studio, so the simulator went back to your last screen." in js
    # The guard keeps the frame within the same service areas the server allows.
    from scenarios.middleware import DemonstrationFrameSafetyMiddleware

    for area in DemonstrationFrameSafetyMiddleware.APPROVED_PATH_PREFIXES:
        assert f'"{area}"' in js


def test_studio_reloads_the_frame_when_recording_starts_or_resumes():
    """The screen already in the frame rendered without a live recording, so
    it carries no recorder until it is reloaded."""
    assert '(url === live.urls.start || url === live.urls.resume) && state === "recording") reloadFrame();' in _studio_js()


@pytest.mark.django_db
def test_review_groups_steps_by_screen_and_section(db):
    """Fine-grained steps (2026-12-03): consecutive steps on one screen and form
    section are one foldable group; numbering runs on across groups."""
    world = _draft_lesson_world(db)
    lesson = world["lesson"]
    for order, (key, section, title) in enumerate([
        ("regime", "UCR Details", "Choose Regime Type"),
        ("exporter-name", "Exporter", "Type Exporter name"),
        ("exporter-tin", "Exporter", "Type TIN"),
    ], start=2):
        PracticalStep.objects.create(
            lesson=lesson, key=key, title=title, instruction="Do it.", outcome="Done.",
            screen="single-window-create-ucr", section=section, action="type", order=order,
        )
    client = Client()
    client.force_login(world["instructor"])

    response = client.get(_studio_url(lesson) + "?stage=review")

    groups = response.context["step_groups"]
    assert [(group["label"], len(group["cards"])) for group in groups] == [
        ("Single Window overview", 1),
        ("Create a UCR declaration › UCR Details", 1),
        ("Create a UCR declaration › Exporter", 2),
    ]
    assert [card["number"] for group in groups for card in group["cards"]] == [1, 2, 3, 4]
    html = response.content.decode()
    assert html.count('class="tp-step-group"') == 3
    assert "Create a UCR declaration › Exporter" in html
