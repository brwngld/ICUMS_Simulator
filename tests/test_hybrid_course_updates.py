"""Publishing changes to a live Theory & Practical course (2026-12-03).

Learners on the live version move to the new one with their work kept, are
told what changed (a notification and a notice on the course overview), and
are never locked out of work they had already reached.
"""
import pytest
from django.urls import reverse
from django.utils import timezone

from accounts.models import Notification
from hybrid import publishing, updates
from hybrid.models import (
    AssessmentAttempt, AssessmentVersion, CourseUpdateNotice, FinalAssessment, FinalAttempt, FinalGrant,
    FinalQuestion, HybridLesson, LessonAssessment, LessonAttempt, StepEvent,
)
from onboarding.models import Enrolment, ProgrammeVersion
from test_hybrid_progress import _learner_enrolled, _published_edition, _user

CHECKS = [{"record_kind": "ucr", "required_status": "draft", "field": "exporter_name", "label": "Exporter name", "value": "ACME Trading"}]


def _live(code):
    """A live course with one finished practical lesson, a lesson in
    progress, a passed assessment and a passed module final."""
    programme, version, course, module, lessons = _published_edition(code, lesson_count=2)
    HybridLesson.objects.filter(pk=lessons[0].pk).update(kind=HybridLesson.Kind.INTERACTIVE_PRACTICAL)
    learner = _learner_enrolled(None, f"{code}-learner", version)
    enrolment = Enrolment.objects.get(student=learner)
    now = timezone.now()
    finished = LessonAttempt.objects.create(enrolment=enrolment, lesson=lessons[0], theory_acknowledged_at=now, completed_at=now)
    step = lessons[0].practical_steps.get()
    StepEvent.objects.create(attempt=finished, step=step, kind=StepEvent.Kind.VERIFIED)
    LessonAttempt.objects.create(enrolment=enrolment, lesson=lessons[1], theory_acknowledged_at=now)
    assessment = LessonAssessment.objects.create(lesson=lessons[0], order=1)
    task = AssessmentVersion.objects.create(assessment=assessment, order=1, task="Create the UCR.", checks=CHECKS)
    AssessmentAttempt.objects.create(
        enrolment=enrolment, assessment=assessment, version=task, started_at=now, deadline=now,
        submitted_at=now, score=100, passed=True,
    )
    final = FinalAssessment.objects.create(kind=FinalAssessment.Kind.MODULE, module=module, question_count=1)
    question = FinalQuestion.objects.create(final=final, prompt="What is a UCR?", options=["A form", "A ship", "", ""], answer_index=0, order=1)
    FinalAttempt.objects.create(
        enrolment=enrolment, final=final, started_at=now, deadline=now, submitted_at=now, score=100, passed=True,
        question_ids=[str(question.pk)], answers={str(question.pk): 0},
        question_result=[{"id": str(question.pk), "chosen": 0, "ok": True}],
    )
    FinalGrant.objects.create(enrolment=enrolment, final=final, note="Well done.")
    return {"version": version, "course": course, "module": module, "lessons": lessons, "learner": learner, "enrolment": enrolment}


def _draft_with_changes(world):
    """A draft of the live course with lesson 1's practical changed and a
    new lesson added before lesson 2."""
    draft = publishing.clone_to_draft(world["version"])
    lessons = {lesson.slug: lesson for lesson in HybridLesson.objects.filter(module__course__programme_version=draft)}
    first = lessons[world["lessons"][0].slug]
    step = first.practical_steps.get()
    step.instruction = "Open the UCR screen, then do it."
    step.save(update_fields=("instruction",))
    HybridLesson.objects.filter(module=first.module, order__gte=2).update(order=3)
    HybridLesson.objects.create(
        module=first.module, slug="brand-new", title="A brand-new lesson", order=2, summary="Something new.",
        theory="<p>New.</p>", kind=HybridLesson.Kind.GUIDED_MATERIAL_STUDY, side_panel=HybridLesson.SidePanel.SIMULATOR,
    )
    return draft


def _publish(client, draft):
    course = draft.hybrid_courses.get()
    instructor = _user(None, f"teacher-{draft.programme.code}", "Instructor")
    client.force_login(instructor)
    return client.post(reverse("hybrid-course-publish", args=[course.pk]), follow=True), course


@pytest.mark.django_db
def test_the_publish_page_lists_what_changed_and_who_is_told(client, db):
    world = _live("upd-page")
    draft = _draft_with_changes(world)
    course = draft.hybrid_courses.get()
    client.force_login(_user(db, "upd-page-teacher", "Instructor"))

    html = client.get(reverse("hybrid-course-publish", args=[course.pk])).content.decode()

    assert "A brand-new lesson" in html and "New" in html
    assert world["lessons"][0].title in html and "can redo it" in html
    assert world["lessons"][1].title not in html
    assert "1 learner is on the live version" in html
    outline = client.get(reverse("hybrid-course-edit", args=[course.pk])).content.decode()
    assert reverse("hybrid-course-publish", args=[course.pk]) in outline


@pytest.mark.django_db
def test_publishing_moves_learners_and_keeps_their_work(client, db):
    world = _live("upd-move")
    draft = _draft_with_changes(world)

    response, course = _publish(client, draft)

    assert "1 learner moved to the new version and was told what changed." in response.content.decode()
    enrolment = Enrolment.objects.get(pk=world["enrolment"].pk)
    assert enrolment.programme_version == draft
    assert ProgrammeVersion.objects.get(pk=world["version"].pk).status == ProgrammeVersion.Status.RETIRED
    new_first = HybridLesson.objects.get(module__course=course, slug=world["lessons"][0].slug)
    finished = LessonAttempt.objects.get(enrolment=enrolment, lesson=new_first)
    assert finished.completed_at is not None
    assert finished.step_events.get().step.lesson == new_first
    assert AssessmentAttempt.objects.get(enrolment=enrolment).assessment.lesson == new_first
    attempt = FinalAttempt.objects.get(enrolment=enrolment)
    new_question = attempt.final.questions.get()
    assert attempt.final.module.course == course
    assert attempt.question_ids == [str(new_question.pk)] and attempt.answers == {str(new_question.pk): 0}
    assert FinalGrant.objects.get(enrolment=enrolment).final == attempt.final
    note = Notification.objects.exclude(title__startswith="You are enrolled in").get(recipient=world["learner"])
    assert note.title == f"{course.title} was updated"
    assert "1 new and 1 updated" in note.body


@pytest.mark.django_db
def test_the_learner_sees_what_changed_and_can_dismiss_it(client, db):
    world = _live("upd-see")
    _publish(client, _draft_with_changes(world))
    client.force_login(world["learner"])

    html = client.get(reverse("hybrid-roadmap")).content.decode()

    assert "was updated" in html and "Your progress and marks are kept." in html
    assert "A brand-new lesson" in html
    assert "Updated · you can redo it" in html
    notice = CourseUpdateNotice.objects.get()
    client.post(reverse("hybrid-update-seen", args=[notice.pk]))
    assert "was updated" not in client.get(reverse("hybrid-roadmap")).content.decode()


@pytest.mark.django_db
def test_a_new_lesson_never_locks_a_lesson_already_reached(client, db):
    world = _live("upd-lock")
    _publish(client, _draft_with_changes(world))
    from hybrid import services

    enrolment = Enrolment.objects.get(pk=world["enrolment"].pk)
    lessons = {lesson.slug: lesson for lesson in HybridLesson.objects.filter(module__course__programme_version=enrolment.programme_version)}

    assert services.lesson_is_unlocked(enrolment, lessons["brand-new"])
    assert services.lesson_is_unlocked(enrolment, lessons[world["lessons"][1].slug])


@pytest.mark.django_db
def test_no_change_means_no_notice(client, db):
    world = _live("upd-none")
    draft = publishing.clone_to_draft(world["version"])

    response, _course = _publish(client, draft)

    assert Enrolment.objects.get(pk=world["enrolment"].pk).programme_version == draft
    assert not Notification.objects.exclude(title__startswith="You are enrolled in").filter(recipient=world["learner"]).exists()
    assert "1 learner moved" in response.content.decode()


@pytest.mark.django_db
def test_a_notice_is_only_dismissed_by_its_learner(client, db):
    world = _live("upd-mine")
    _publish(client, _draft_with_changes(world))
    notice = CourseUpdateNotice.objects.get()
    client.force_login(_user(db, "upd-someone-else"))

    response = client.post(reverse("hybrid-update-seen", args=[notice.pk]))

    assert response.status_code == 404
    assert CourseUpdateNotice.objects.get().seen_at is None


@pytest.mark.django_db
def test_changes_for_spots_new_and_updated_lessons(db):
    world = _live("upd-diff")
    draft = _draft_with_changes(world)

    changes = updates.pending_changes(draft.hybrid_courses.get())

    assert [(item["title"], item["change"], item["practical"]) for item in changes] == [
        (world["lessons"][0].title, "updated", True),
        ("A brand-new lesson", "new", False),
    ]
