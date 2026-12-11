"""Theory builder redesign (approved 2026-12-09): the course list and the
course page show levels, courses, modules and lessons with ticks, the parts
count and the next step."""
import pytest
from django.urls import reverse

from assessments.models import Assessment
from learning.models import Lesson
from onboarding.models import ProgrammeVersion
from tests.test_course_hierarchy import _assessment, _course, _instructor, _module, _programme


@pytest.fixture
def draft(db):
    _programme_, version = _programme(db, "tbredesign", status=ProgrammeVersion.Status.DRAFT)
    course = _course(version, 1, "beginner", published=False)
    module = _module(version, 1, course, published=False)
    return version, course, module


def test_list_shows_one_card_per_course_with_its_next_step(client, draft):
    version, _course_obj, _module_obj = draft
    client.force_login(_instructor(None, "tb-list"))
    response = client.get(reverse("course-builder"))
    html = response.content.decode()
    assert response.status_code == 200
    assert "Your theory courses" in html
    assert version.programme.name in html
    assert "1 course · 1 module · 1 lesson · 0 learners" in html
    assert "Beginner" in html
    row = response.context["current_rows"][0]
    # The lesson has content but no practice question, so it is the next step.
    assert row["next"]["text"] == "Finish the lesson “Lesson 1”"
    assert f"Next: Finish the lesson “Lesson 1”" in html
    assert f"{row['done']} of {row['parts']} parts ready" in html


def test_list_folds_retired_courses_away(client, db):
    _programme_, version = _programme(db, "tbretired", status=ProgrammeVersion.Status.RETIRED)
    client.force_login(_instructor(db, "tb-retired"))
    response = client.get(reverse("course-builder"))
    html = response.content.decode()
    assert response.context["retired_rows"][0]["version"] == version
    assert "Retired courses (1)" in html
    assert reverse("course-new-draft", args=[version.pk]) in html


def test_course_page_groups_by_level_and_ticks_finished_work(client, draft):
    version, course, module = draft
    _assessment(version, module, 1)
    client.force_login(_instructor(None, "tb-page"))
    response = client.get(reverse("course-builder-detail", args=[version.pk]))
    html = response.content.decode()
    outline = response.context["outline"]
    # A course with no level of its own reaches Advanced: three levels.
    assert [rung["label"] for rung in outline["ladder"]] == ["Beginner", "Intermediate", "Advanced"]
    row = outline["courses"][0]["modules"][0]
    assert row["lessons"][0]["ready"] is True
    assert row["assessment"]["ready"] is True
    assert row["complete"] is True
    # Everything in the module is ready; only the final exam is left.
    assert outline["done"] == outline["parts"] - 1
    # A course made before the plan gets its final exam on first open
    # (2026-12-11); it needs its questions.
    assert outline["next"]["text"] == "Finish the final exam"
    final = version.assessments.get(assessment_type="final_theory")
    assert (final.pass_percentage, final.maximum_attempts, final.time_limit_minutes) == (70, 3, 60)
    assert "No questions yet" in html
    assert reverse("assessment-edit", args=[final.pk]) in html
    assert "Finish the parts below first" in html


def test_a_new_course_points_to_the_first_module_in_beginner(client, db):
    _programme_, version = _programme(db, "tbempty", status=ProgrammeVersion.Status.DRAFT)
    client.force_login(_instructor(db, "tb-empty"))
    response = client.get(reverse("course-builder-detail", args=[version.pk]))
    outline = response.context["outline"]
    beginner = outline["ladder"][0]["course"]
    assert outline["next"] == {
        "text": "Add the first module to Beginner",
        "label": "+ Add a module",
        "dialog": "module-dialog",
        "course": beginner.pk,
        "level": "Beginner",
    }
    html = response.content.decode()
    assert "Start here. Learners begin with this level." in html
    assert html.count("No modules yet.") == 2


def test_finished_course_offers_review_and_publish(client, draft):
    version, _course_obj, module = draft
    _assessment(version, module, 1)
    final = Assessment.objects.create(
        programme_version=version, title="Final", assessment_type=Assessment.Type.FINAL_THEORY, pass_percentage=70,
    )
    question = module.assessments.first().items.first().question_version
    final.items.create(question_version=question, order=1)
    client.force_login(_instructor(None, "tb-publish"))
    response = client.get(reverse("course-builder-detail", args=[version.pk]))
    outline = response.context["outline"]
    assert outline["done"] == outline["parts"]
    assert outline["next"]["publish"] is True
    assert outline["can_publish"] is True
    html = response.content.decode()
    assert outline["next"]["dialog"] == "publish-dialog"
    assert 'id="publish-dialog"' in html and "Publish course" in html


def test_removing_a_lesson_from_the_course_page_returns_there(client, draft):
    version, _course_obj, module = draft
    lesson = module.lessons.first()
    client.force_login(_instructor(None, "tb-remove"))
    response = client.post(reverse("lesson-delete", args=[lesson.pk]), {"next": "course"})
    assert response.status_code == 302
    assert response["Location"] == reverse("course-builder-detail", args=[version.pk])
    assert not Lesson.objects.filter(pk=lesson.pk).exists()


def test_delete_retired_courses_command_needs_delete_and_a_retired_course(db, draft):
    from io import StringIO

    from django.core.management import call_command
    from django.core.management.base import CommandError

    from accounts.models import User
    from onboarding.models import Enrolment

    version, _course_obj, _module_obj = draft
    with pytest.raises(CommandError):
        call_command("delete_retired_courses", str(version.pk), stdout=StringIO())  # still a draft
    version.status = ProgrammeVersion.Status.RETIRED
    version.save(update_fields=("status",))
    learner = User.objects.create_user(username="tb-learner", password="test-password")
    Enrolment.objects.create(student=learner, programme_version=version)

    out = StringIO()
    call_command("delete_retired_courses", str(version.pk), stdout=out)
    assert "Nothing deleted" in out.getvalue()
    assert ProgrammeVersion.objects.filter(pk=version.pk).exists()

    call_command("delete_retired_courses", str(version.pk), "--delete", stdout=StringIO())
    assert not ProgrammeVersion.objects.filter(pk=version.pk).exists()
    assert not Enrolment.objects.filter(student=learner).exists()
    assert User.objects.filter(pk=learner.pk).exists()


def test_lesson_editor_checklist_names_the_next_thing_to_do(client, draft):
    version, _course_obj, module = draft
    lesson = module.lessons.first()
    client.force_login(_instructor(None, "tl-check"))
    html = client.get(reverse("lesson-edit", args=[lesson.pk])).content.decode()
    assert "Lesson 1 · Module 1: Module 1" in html
    assert "Key concept · 3 words" in html
    assert "Add a practice question." in html  # the section is written, no question yet
    _assessment(version, module, 1)  # adds a practice question to the lesson
    lesson.blocks.create(heading="Worked case", body="", kind="example", order=2)
    html = client.get(reverse("lesson-edit", args=[lesson.pk])).content.decode()
    assert "Write section 2, “Worked case”." in html
    assert "Section 2 has no text yet" in html
    lesson.blocks.filter(heading="Worked case").update(body="<p>Now written.</p>")
    html = client.get(reverse("lesson-edit", args=[lesson.pk])).content.decode()
    assert "Write the short summary." in html
    Lesson.objects.filter(pk=lesson.pk).update(summary="A short summary.")
    html = client.get(reverse("lesson-edit", args=[lesson.pk])).content.decode()
    assert "This lesson is ready." in html


def test_lesson_editor_links_the_lessons_of_its_module(client, draft):
    _version, _course_obj, module = draft
    first = module.lessons.first()
    second = Lesson.objects.create(module=module, slug="lesson-1b", title="Second lesson", order=2)
    client.force_login(_instructor(None, "tl-nav"))
    html = client.get(reverse("lesson-edit", args=[first.pk])).content.decode()
    assert "Lesson 1 of 2 in this module" in html
    assert reverse("lesson-edit", args=[second.pk]) in html
    html = client.get(reverse("lesson-edit", args=[second.pk])).content.decode()
    assert "Lesson 2 of 2 in this module" in html
    assert reverse("lesson-edit", args=[first.pk]) in html


def test_new_section_opens_and_questions_move(client, draft):
    version, _course_obj, module = draft
    lesson = module.lessons.first()
    _assessment(version, module, 1)
    _assessment(version, module, 2)  # a second practice question on the same lesson
    client.force_login(_instructor(None, "tl-move"))
    response = client.post(reverse("lesson-section-add", args=[lesson.pk]), {"kind": "notice"})
    block = lesson.blocks.order_by("-order").first()
    assert response["Location"].endswith(f"?tab=sections&open={block.pk}")
    first, second = lesson.knowledge_checks.order_by("order", "id")
    client.post(reverse("lesson-practice-move", args=[lesson.pk, second.pk]), {"direction": "up"})
    assert list(lesson.knowledge_checks.order_by("order").values_list("pk", flat=True)) == [second.pk, first.pk]
