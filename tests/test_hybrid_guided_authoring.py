"""Guided Material Study authoring — materials, knowledge checks, and the
surfaces that render them.

The prototype's guided-lesson flow merged into the production builder: the
lesson editor's materials stage replaces the old refusal, the studio URL
becomes a gate pointing back at the editor, and the student workspace lists
materials beside the theory with optional (never completion-gating) checks.
"""
import pytest
from django.contrib.auth.models import Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.urls import reverse

from accounts.models import User
from hybrid.models import (
    HybridCourse,
    HybridLesson,
    HybridModule,
    KnowledgeCheck,
    LessonAttempt,
    LessonMaterial,
)
from hybrid.publishing import clone_to_draft, lesson_issues
from onboarding.models import DisclaimerAcceptance, DisclaimerVersion, Enrolment, Programme, ProgrammeVersion


def _user(db, username):
    return User.objects.create_user(username=username, email=f"{username}@example.test", password="x")


def _instructor(db, username="guided-instructor"):
    user = _user(db, username)
    user.groups.add(Group.objects.get_or_create(name="Instructor")[0])
    return user


def _guided_world(db, username="guided-instructor", status=ProgrammeVersion.Status.DRAFT):
    """Instructor plus a programme edition holding one guided lesson."""
    instructor = _instructor(db, username)
    programme = Programme.objects.create(
        name=f"Guided {username}", code=username, learning_track=Programme.Track.HYBRID,
    )
    version = ProgrammeVersion.objects.create(programme=programme, version=1, status=status)
    published = status == ProgrammeVersion.Status.PUBLISHED
    course = HybridCourse.objects.create(
        programme_version=version, code=f"{username}-c", title=f"{username} course", order=1,
        is_published=published,
    )
    module = HybridModule.objects.create(
        course=course, code=f"{username}-m", title=f"{username} module", order=1, is_published=published,
    )
    lesson = HybridLesson.objects.create(
        module=module, slug=f"{username}-l", title="Reading the tariff", order=1,
        kind=HybridLesson.Kind.GUIDED_MATERIAL_STUDY, is_published=published,
        summary="Read the guide beside the theory.", theory="<p>The tariff explained.</p>",
    )
    return {"instructor": instructor, "version": version, "module": module, "lesson": lesson}


def _editor_url(lesson):
    return reverse("hybrid-lesson-edit", args=[lesson.pk])


def _activities_url(lesson):
    return f"{_editor_url(lesson)}?tab=activities"


def _check_fields(check, prompt="Which chapter covers live animals?", options=None, answer="0"):
    options = options if options is not None else ["Chapter 1", "Chapter 84", "", ""]
    fields = {
        "action": "save_check",
        "check_id": str(check.pk),
        f"check-{check.pk}-prompt": prompt,
        f"check-{check.pk}-answer": answer,
    }
    for slot, text in enumerate(options):
        fields[f"check-{check.pk}-option_{slot}"] = text
    return fields


def _pdf(name="guide.pdf"):
    return SimpleUploadedFile(name, b"%PDF-1.4 a tiny guide", content_type="application/pdf")


# --- Supporting materials ------------------------------------------------------


@pytest.mark.django_db
def test_material_upload_stores_the_file(client, db, tmp_path, settings):
    settings.MEDIA_ROOT = tmp_path
    world = _guided_world(db)
    client.force_login(world["instructor"])

    response = client.post(_editor_url(world["lesson"]), {"action": "add_material", "file": _pdf()})

    assert response.status_code == 302
    assert response["Location"] == _activities_url(world["lesson"])
    material = LessonMaterial.objects.get(lesson=world["lesson"])
    assert material.name() == "guide.pdf"
    assert material.file.name.startswith("lesson_materials/")
    assert (tmp_path / material.file.name).is_file()
    assert "KB" in material.size_display()


@pytest.mark.django_db
def test_material_upload_refuses_unsafe_extensions(client, db, tmp_path, settings):
    settings.MEDIA_ROOT = tmp_path
    world = _guided_world(db)
    client.force_login(world["instructor"])

    response = client.post(_editor_url(world["lesson"]), {
        "action": "add_material",
        "file": SimpleUploadedFile("page.html", b"<script>alert(1)</script>", content_type="text/html"),
    }, follow=True)

    assert not LessonMaterial.objects.filter(lesson=world["lesson"]).exists()
    assert "Attach a PDF or an image" in response.content.decode()


@pytest.mark.django_db
def test_material_upload_refuses_oversized_files(client, db, tmp_path, settings):
    settings.MEDIA_ROOT = tmp_path
    world = _guided_world(db)
    client.force_login(world["instructor"])
    oversized = SimpleUploadedFile("big.pdf", b"x" * (25 * 1024 * 1024 + 1), content_type="application/pdf")

    response = client.post(_editor_url(world["lesson"]), {"action": "add_material", "file": oversized}, follow=True)

    assert not LessonMaterial.objects.filter(lesson=world["lesson"]).exists()
    assert "25 MB limit" in response.content.decode()


@pytest.mark.django_db
def test_materials_move_and_renumber_on_delete(client, db):
    world = _guided_world(db)
    first = LessonMaterial.objects.create(lesson=world["lesson"], file="lesson_materials/a.pdf", order=1)
    second = LessonMaterial.objects.create(lesson=world["lesson"], file="lesson_materials/b.pdf", order=2)
    client.force_login(world["instructor"])

    client.post(_editor_url(world["lesson"]), {
        "action": "move_material", "material_id": str(second.pk), "direction": "up",
    })
    first.refresh_from_db()
    second.refresh_from_db()
    assert (second.order, first.order) == (1, 2)

    client.post(_editor_url(world["lesson"]), {"action": "delete_material", "material_id": str(second.pk)})
    assert not LessonMaterial.objects.filter(pk=second.pk).exists()
    first.refresh_from_db()
    assert first.order == 1


@pytest.mark.django_db
def test_deleting_a_material_row_keeps_the_shared_file(client, db, tmp_path, settings):
    """A draft cloned from a published edition shares the blob: removing the
    row must never take the file with it."""
    settings.MEDIA_ROOT = tmp_path
    world = _guided_world(db)
    client.force_login(world["instructor"])
    client.post(_editor_url(world["lesson"]), {"action": "add_material", "file": _pdf()})
    material = LessonMaterial.objects.get(lesson=world["lesson"])
    stored = tmp_path / material.file.name

    client.post(_editor_url(world["lesson"]), {"action": "delete_material", "material_id": str(material.pk)})

    assert not LessonMaterial.objects.filter(pk=material.pk).exists()
    assert stored.is_file()


# --- Knowledge checks ----------------------------------------------------------


@pytest.mark.django_db
def test_add_check_creates_an_editable_card(client, db):
    world = _guided_world(db)
    client.force_login(world["instructor"])

    response = client.post(_editor_url(world["lesson"]), {"action": "add_check"}, follow=True)

    check = KnowledgeCheck.objects.get(lesson=world["lesson"])
    assert check.options == ["", "", "", ""]
    assert check.order == 1
    html = response.content.decode()
    assert f'id="check-{check.pk}"' in html
    assert "Save question" in html


@pytest.mark.django_db
def test_save_check_stores_question_options_and_answer(client, db):
    world = _guided_world(db)
    check = KnowledgeCheck.objects.create(lesson=world["lesson"], options=["", "", "", ""], order=1)
    client.force_login(world["instructor"])

    response = client.post(_editor_url(world["lesson"]), _check_fields(check, answer="1"))

    assert response.status_code == 302
    check.refresh_from_db()
    assert check.prompt == "Which chapter covers live animals?"
    assert check.options == ["Chapter 1", "Chapter 84", "", ""]
    assert check.answer_index == 1


@pytest.mark.django_db
def test_save_check_refuses_a_single_option(client, db):
    world = _guided_world(db)
    check = KnowledgeCheck.objects.create(lesson=world["lesson"], options=["", "", "", ""], order=1)
    client.force_login(world["instructor"])

    response = client.post(_editor_url(world["lesson"]), _check_fields(check, options=["Only one", "", "", ""]))

    assert response.status_code == 400
    assert "at least two options" in response.content.decode()
    check.refresh_from_db()
    assert check.prompt == ""


@pytest.mark.django_db
def test_save_check_refuses_a_blank_correct_answer(client, db):
    world = _guided_world(db)
    check = KnowledgeCheck.objects.create(lesson=world["lesson"], options=["", "", "", ""], order=1)
    client.force_login(world["instructor"])

    response = client.post(_editor_url(world["lesson"]), _check_fields(check, answer="2"))

    assert response.status_code == 400
    assert "Mark a filled-in option" in response.content.decode()
    check.refresh_from_db()
    assert check.prompt == ""


@pytest.mark.django_db
def test_checks_move_and_renumber_on_delete(client, db):
    world = _guided_world(db)
    first = KnowledgeCheck.objects.create(lesson=world["lesson"], prompt="One", options=["a", "b"], order=1)
    second = KnowledgeCheck.objects.create(lesson=world["lesson"], prompt="Two", options=["a", "b"], order=2)
    client.force_login(world["instructor"])

    client.post(_editor_url(world["lesson"]), {"action": "move_check", "check_id": str(first.pk), "direction": "down"})
    first.refresh_from_db()
    second.refresh_from_db()
    assert (first.order, second.order) == (2, 1)

    client.post(_editor_url(world["lesson"]), {"action": "delete_check", "check_id": str(first.pk)})
    assert not KnowledgeCheck.objects.filter(pk=first.pk).exists()
    second.refresh_from_db()
    assert second.order == 1


@pytest.mark.django_db
def test_guided_actions_stay_instructor_only(client, db):
    world = _guided_world(db)
    student = _user(db, "guided-student")
    student_client = Client()
    student_client.force_login(student)

    response = student_client.post(_editor_url(world["lesson"]), {"action": "add_check"})

    assert response.status_code == 302
    assert not KnowledgeCheck.objects.filter(lesson=world["lesson"]).exists()


@pytest.mark.django_db
def test_step_actions_are_refused_on_a_guided_lesson(client, db):
    """A step on a guided lesson would be invisible in its workspace yet still
    demanded by completion — the editor refuses the action outright."""
    from hybrid.models import PracticalStep

    world = _guided_world(db)
    client.force_login(world["instructor"])

    response = client.post(_editor_url(world["lesson"]), {"action": "add_step"}, follow=True)

    assert not PracticalStep.objects.filter(lesson=world["lesson"]).exists()
    assert "no practical activities" in response.content.decode()
    # The inert add-step form does not reach the guided page either.
    assert 'id="add-step-form"' not in response.content.decode()


# --- Readiness and cloning -----------------------------------------------------


@pytest.mark.django_db
def test_guided_readiness_needs_one_material_and_no_steps(db):
    world = _guided_world(db)
    lesson = world["lesson"]

    issues = lesson_issues(lesson)
    assert issues == ["Add an attachment, or show the simulator beside the reading instead."]

    LessonMaterial.objects.create(lesson=lesson, file="lesson_materials/guide.pdf", order=1)
    KnowledgeCheck.objects.create(lesson=lesson, options=["", "", "", ""], order=1)

    # Checks stay optional: even a blank one never blocks publication.
    assert lesson_issues(lesson) == []


@pytest.mark.django_db
def test_clone_to_draft_copies_materials_and_checks(db, tmp_path, settings):
    settings.MEDIA_ROOT = tmp_path
    world = _guided_world(db)
    material = LessonMaterial.objects.create(lesson=world["lesson"], file="lesson_materials/guide.pdf", order=1)
    check = KnowledgeCheck.objects.create(
        lesson=world["lesson"], prompt="Which chapter?", options=["Chapter 1", "Chapter 84"],
        answer_index=0, order=1,
    )

    draft = clone_to_draft(world["version"])

    cloned = draft.hybrid_courses.get().hybrid_modules.get().hybrid_lessons.get()
    assert cloned.kind == HybridLesson.Kind.GUIDED_MATERIAL_STUDY
    cloned_material = cloned.materials.get()
    assert cloned_material.file.name == material.file.name
    assert cloned_material.pk != material.pk
    cloned_check = cloned.knowledge_checks.get()
    assert cloned_check.pk != check.pk
    assert (cloned_check.prompt, cloned_check.options, cloned_check.answer_index) == (
        check.prompt, check.options, check.answer_index,
    )


# --- The studio gate -----------------------------------------------------------


@pytest.mark.django_db
def test_the_studio_url_gates_a_guided_lesson_back_to_the_editor(client, db):
    world = _guided_world(db)
    client.force_login(world["instructor"])

    response = client.get(reverse("hybrid-lesson-demonstration-studio", args=[world["lesson"].pk]))

    # A Theory lesson has nothing to record: the studio sends it to its editor.
    assert response.status_code == 302
    assert response.url == _editor_url(world["lesson"])


# --- Preview and the student workspace -----------------------------------------


def _published_guided(db, username, tmp_path, settings):
    settings.MEDIA_ROOT = tmp_path
    world = _guided_world(db, username, status=ProgrammeVersion.Status.PUBLISHED)
    material = LessonMaterial.objects.create(lesson=world["lesson"], file="lesson_materials/guide.pdf", order=1)
    # size_display stats the blob, so the row needs a real file behind it.
    stored = tmp_path / material.file.name
    stored.parent.mkdir(parents=True, exist_ok=True)
    stored.write_bytes(b"%PDF-1.4 a tiny guide")
    KnowledgeCheck.objects.create(
        lesson=world["lesson"], prompt="Which chapter covers live animals?",
        options=["Chapter 1", "Chapter 84"], answer_index=0, order=1,
    )
    return world


def _learner(db, world, username):
    learner = _user(db, username)
    learner.groups.add(Group.objects.get_or_create(name="Student")[0])
    disclaimer, _ = DisclaimerVersion.objects.get_or_create(
        version=1, defaults={"title": "Notice", "body": "Training only.", "is_current": True},
    )
    DisclaimerAcceptance.objects.get_or_create(user=learner, disclaimer=disclaimer)
    return Enrolment.objects.create(student=learner, programme_version=world["version"])


def _second_lesson(world):
    return HybridLesson.objects.create(
        module=world["module"], slug="second", title="Second lesson", order=2,
        kind=HybridLesson.Kind.GUIDED_MATERIAL_STUDY, is_published=True,
        theory="<p>More reading.</p>",
    )


def _finish(client, lesson, **answers):
    return client.post(reverse("hybrid-theory-submit", args=[lesson.pk]), answers)


@pytest.mark.django_db
def test_preview_shows_the_reading_the_pdf_and_the_answers(client, db, tmp_path, settings):
    world = _published_guided(db, "guided-preview", tmp_path, settings)
    client.force_login(world["instructor"])

    html = client.get(reverse("hybrid-lesson-preview", args=[world["lesson"].pk])).content.decode()

    assert "The tariff explained." in html
    assert "guide.pdf" in html
    assert 'class="tp-viewer__frame"' in html
    assert "Which chapter covers live animals?" in html
    assert "Correct answer" in html
    assert "Check my answers" not in html


@pytest.mark.django_db
def test_the_learner_page_shows_the_reading_and_the_attachment_beside_it(client, db, tmp_path, settings):
    world = _published_guided(db, "guided-student-view", tmp_path, settings)
    world["lesson"].theory = '<p>The tariff explained. <a href="https://example.test/hs">HS codes</a></p>'
    world["lesson"].save(update_fields=("theory",))
    client.force_login(_learner(db, world, "guided-learner").student)

    html = client.get(reverse("hybrid-workspace", args=[world["lesson"].pk])).content.decode()

    assert "The tariff explained." in html
    assert "data-reading" in html
    assert "guide.pdf" in html
    assert 'class="tp-viewer__frame"' in html
    assert "Open in a new tab" in html
    assert "Your phone may not show PDFs here." in html
    assert "Which chapter covers live animals?" in html
    assert "Correct answer" not in html
    assert "Check my answers" in html


@pytest.mark.django_db
def test_an_image_attachment_shows_as_a_picture(client, db, tmp_path, settings):
    world = _published_guided(db, "guided-image", tmp_path, settings)
    LessonMaterial.objects.filter(lesson=world["lesson"]).update(file="lesson_materials/chart.png")
    (tmp_path / "lesson_materials" / "chart.png").write_bytes(b"png")
    client.force_login(_learner(db, world, "guided-image-learner").student)

    html = client.get(reverse("hybrid-workspace", args=[world["lesson"].pk])).content.decode()

    assert '<img src="' in html and "chart.png" in html
    assert "Your phone may not show PDFs here." not in html
    assert "tp-viewer__frame" not in html


@pytest.mark.django_db
def test_the_simulator_can_sit_beside_the_reading(client, db, tmp_path, settings):
    world = _published_guided(db, "guided-sim", tmp_path, settings)
    world["lesson"].side_panel = HybridLesson.SidePanel.SIMULATOR
    world["lesson"].save(update_fields=("side_panel",))
    client.force_login(_learner(db, world, "guided-sim-learner").student)

    html = client.get(reverse("hybrid-workspace", args=[world["lesson"].pk])).content.decode()

    assert reverse("simulator-portal") in html
    assert "data-hyb-frame" in html
    assert "tp-viewer" not in html


@pytest.mark.django_db
def test_a_lesson_without_questions_completes_on_mark_as_read(client, db, tmp_path, settings):
    world = _published_guided(db, "guided-read", tmp_path, settings)
    world["lesson"].knowledge_checks.all().delete()
    second = _second_lesson(world)
    enrolment = _learner(db, world, "guided-reader")
    client.force_login(enrolment.student)

    html = client.get(reverse("hybrid-workspace", args=[world["lesson"].pk])).content.decode()
    assert "Mark as read" in html

    response = _finish(client, world["lesson"])
    assert response.url.endswith("#finish")
    attempt = LessonAttempt.objects.get(enrolment=enrolment, lesson=world["lesson"])
    assert attempt.completed_at is not None
    html = client.get(reverse("hybrid-workspace", args=[world["lesson"].pk])).content.decode()
    assert "Lesson complete" in html
    assert reverse("hybrid-workspace", args=[second.pk]) in html


@pytest.mark.django_db
def test_a_failed_knowledge_check_marks_the_wrong_question_and_keeps_the_lesson_open(client, db, tmp_path, settings):
    world = _published_guided(db, "guided-fail", tmp_path, settings)
    check = world["lesson"].knowledge_checks.get()
    second = _second_lesson(world)
    enrolment = _learner(db, world, "guided-failer")
    client.force_login(enrolment.student)

    _finish(client, world["lesson"], **{f"q-{check.pk}": "1"})

    attempt = LessonAttempt.objects.get(enrolment=enrolment, lesson=world["lesson"])
    assert attempt.completed_at is None
    assert attempt.checks_passed_at is None
    assert attempt.check_result["score"] == 0
    assert attempt.check_result["wrong"] == [str(check.pk)]
    html = client.get(reverse("hybrid-workspace", args=[world["lesson"].pk])).content.decode()
    assert "You scored 0%. You need 70%." in html
    assert "tp-q--wrong" in html
    assert "Try again" in html
    # The next lesson stays locked.
    assert client.get(reverse("hybrid-workspace", args=[second.pk])).status_code in (302, 403)


@pytest.mark.django_db
def test_a_retake_that_passes_completes_the_lesson_and_opens_the_next(client, db, tmp_path, settings):
    world = _published_guided(db, "guided-retake", tmp_path, settings)
    check = world["lesson"].knowledge_checks.get()
    second = _second_lesson(world)
    enrolment = _learner(db, world, "guided-retaker")
    client.force_login(enrolment.student)

    _finish(client, world["lesson"], **{f"q-{check.pk}": "1"})
    _finish(client, world["lesson"], **{f"q-{check.pk}": "0"})

    attempt = LessonAttempt.objects.get(enrolment=enrolment, lesson=world["lesson"])
    assert attempt.check_result["tries"] == 2
    assert attempt.checks_passed_at is not None
    assert attempt.completed_at is not None
    html = client.get(reverse("hybrid-workspace", args=[world["lesson"].pk])).content.decode()
    assert "You scored 100%. Passed" in html
    assert reverse("hybrid-workspace", args=[second.pk]) in html
    assert client.get(reverse("hybrid-workspace", args=[second.pk])).status_code == 200


@pytest.mark.django_db
def test_the_pass_mark_is_seventy_percent(client, db, tmp_path, settings):
    world = _published_guided(db, "guided-mark", tmp_path, settings)
    for order in (2, 3):
        KnowledgeCheck.objects.create(
            lesson=world["lesson"], prompt=f"Question {order}", options=["Yes", "No"], answer_index=0, order=order,
        )
    checks = list(world["lesson"].knowledge_checks.order_by("order"))
    enrolment = _learner(db, world, "guided-marker")
    client.force_login(enrolment.student)

    # Two of three right is 67%: not enough.
    _finish(client, world["lesson"], **{f"q-{checks[0].pk}": "0", f"q-{checks[1].pk}": "0", f"q-{checks[2].pk}": "1"})
    attempt = LessonAttempt.objects.get(enrolment=enrolment, lesson=world["lesson"])
    assert (attempt.check_result["score"], attempt.completed_at) == (67, None)


@pytest.mark.django_db
def test_theory_acknowledgement_alone_does_not_pass_a_lesson_with_questions(client, db, tmp_path, settings):
    world = _published_guided(db, "guided-complete", tmp_path, settings)
    enrolment = _learner(db, world, "guided-completer")
    client.force_login(enrolment.student)
    client.get(reverse("hybrid-workspace", args=[world["lesson"].pk]))
    attempt = LessonAttempt.objects.get(enrolment=enrolment, lesson=world["lesson"])

    response = client.post(reverse("hybrid-acknowledge-theory", args=[attempt.pk]))

    assert response.json()["lesson_complete"] is False
    attempt.refresh_from_db()
    assert attempt.completed_at is None


# --- Media serving -------------------------------------------------------------


@pytest.mark.django_db
def test_material_files_are_served_as_published_reading(client, db, tmp_path, settings):
    """Materials sit beside lesson rich-text images: curriculum content served
    from the controlled media view, with nosniff and traversal protection."""
    settings.MEDIA_ROOT = tmp_path
    world = _guided_world(db)
    client.force_login(world["instructor"])
    client.post(_editor_url(world["lesson"]), {"action": "add_material", "file": _pdf()})
    material = LessonMaterial.objects.get(lesson=world["lesson"])

    response = Client().get(f"/media/{material.file.name}")

    assert response.status_code == 200
    assert response["X-Content-Type-Options"] == "nosniff"
    # Shown inside the lesson page beside the reading, so this site may frame it.
    assert response["X-Frame-Options"] == "SAMEORIGIN"
    assert b"".join(response.streaming_content) == b"%PDF-1.4 a tiny guide"

# --- The Theory lesson editor (2026-12-03) -----------------------------------------------


@pytest.mark.django_db
def test_a_theory_lesson_showing_the_simulator_needs_no_attachment(db):
    world = _guided_world(db)
    lesson = world["lesson"]
    lesson.side_panel = HybridLesson.SidePanel.SIMULATOR
    lesson.save(update_fields=("side_panel",))
    assert lesson_issues(lesson) == []
    lesson.theory = ""
    lesson.save(update_fields=("theory",))
    assert lesson_issues(lesson) == ["Write the reading."]


@pytest.mark.django_db
def test_a_theory_lesson_needs_no_summary(db):
    world = _guided_world(db)
    lesson = world["lesson"]
    lesson.summary = ""
    lesson.side_panel = HybridLesson.SidePanel.SIMULATOR
    lesson.save(update_fields=("summary", "side_panel"))
    assert lesson_issues(lesson) == []


@pytest.mark.django_db
def test_saving_the_lesson_stores_what_sits_beside_the_reading(client, db):
    world = _guided_world(db)
    lesson = world["lesson"]
    client.force_login(world["instructor"])
    client.post(_editor_url(lesson), {
        "action": "save_lesson", "title": "Renamed", "summary": "",
        "form-body": "<p>New reading</p>", "side_panel": "simulator",
    })
    lesson.refresh_from_db()
    assert (lesson.title, lesson.side_panel) == ("Renamed", HybridLesson.SidePanel.SIMULATOR)
    refused = client.post(_editor_url(lesson), {
        "action": "save_lesson", "title": "Again", "summary": "", "form-body": "<p>x</p>", "side_panel": "video",
    })
    assert refused.status_code == 400
    lesson.refresh_from_db()
    assert lesson.title == "Renamed"


@pytest.mark.django_db
def test_theory_attachments_accept_only_pdfs_and_images(client, db, tmp_path, settings):
    settings.MEDIA_ROOT = tmp_path
    world = _guided_world(db)
    client.force_login(world["instructor"])
    client.post(_editor_url(world["lesson"]), {
        "action": "add_material",
        "file": SimpleUploadedFile("notes.docx", b"PK", content_type="application/octet-stream"),
    })
    assert not LessonMaterial.objects.filter(lesson=world["lesson"]).exists()
    client.post(_editor_url(world["lesson"]), {
        "action": "add_material",
        "file": SimpleUploadedFile("invoice.pdf", b"%PDF-1.4", content_type="application/pdf"),
    })
    assert LessonMaterial.objects.filter(lesson=world["lesson"]).count() == 1


@pytest.mark.django_db
def test_the_editor_offers_links_to_live_courses(client, db):
    from onboarding.models import Programme

    Programme.objects.create(name="Customs basics", code="customs-basics", learning_track=Programme.Track.THEORY)
    world = _guided_world(db)
    client.force_login(world["instructor"])
    html = client.get(_editor_url(world["lesson"])).content.decode()
    assert "Link to another course" in html
    assert f'value="{reverse("roadmap")}?programme=customs-basics"' in html


@pytest.mark.django_db
def test_the_side_panel_choice_is_copied_into_a_new_draft(db):
    from hybrid.publishing import clone_to_draft
    from onboarding.models import ProgrammeVersion

    world = _guided_world(db)
    lesson = world["lesson"]
    lesson.side_panel = HybridLesson.SidePanel.SIMULATOR
    lesson.save(update_fields=("side_panel",))
    version = lesson.module.course.programme_version
    version.status = ProgrammeVersion.Status.PUBLISHED
    version.save(update_fields=("status",))
    draft = clone_to_draft(version)
    copy = HybridLesson.objects.get(module__course__programme_version=draft, slug=lesson.slug)
    assert copy.side_panel == HybridLesson.SidePanel.SIMULATOR


@pytest.mark.django_db
def test_an_unfinished_question_is_left_out_and_never_blocks_the_lesson(client, db, tmp_path, settings):
    world = _published_guided(db, "guided-blank", tmp_path, settings)
    world["lesson"].knowledge_checks.all().delete()
    KnowledgeCheck.objects.create(lesson=world["lesson"], prompt="", options=["", "", "", ""], answer_index=0, order=1)
    enrolment = _learner(db, world, "guided-blank-learner")
    client.force_login(enrolment.student)

    html = client.get(reverse("hybrid-workspace", args=[world["lesson"].pk])).content.decode()
    assert "Mark as read" in html
    assert "Knowledge check" not in html

    _finish(client, world["lesson"])
    attempt = LessonAttempt.objects.get(enrolment=enrolment, lesson=world["lesson"])
    assert attempt.completed_at is not None
