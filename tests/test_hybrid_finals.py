"""Module and course finals (2026-12-03).

A final has a simulator task part (a version pool) and a question bank (a
random set per learner). With both parts the score is their average. A module
final opens once the module's lessons are complete and holds the next module
back until passed; the course final opens once every module is done and
locks the learner after its tries run out.
"""
from datetime import timedelta

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from demonstration_world import ordinary_ucr, recording
from hybrid import finals
from hybrid.models import (
    AssessmentVersion, FinalAssessment, FinalAttempt, FinalQuestion, HybridLesson, HybridModule, LessonAttempt,
)
from hybrid.publishing import clone_to_draft, course_blockers
from onboarding.models import Enrolment, ProgrammeVersion
from test_hybrid_workspace import _edition, _hybrid_lesson, _learner

CHECKS = [
    {"record_kind": "ucr", "required_status": "draft", "field": "exporter_name", "label": "Exporter name", "value": "ACME Trading"},
]


def _question(final, prompt="Which office issues the UCR?", answer=1, order=1):
    return FinalQuestion.objects.create(final=final, prompt=prompt, options=["Port", "Single Window", "Bank", ""], answer_index=answer, order=order)


def _world(db, code, lessons_done=True):
    learner = _learner(db, code)
    edition = _edition(code)
    enrolment = Enrolment.objects.create(student=learner, programme_version=edition)
    lesson = _hybrid_lesson(edition, code=code, with_content=False)
    module = lesson.module
    second = HybridModule.objects.create(course=module.course, code=f"{code}-m2", title="Second module", order=2, is_published=True)
    later = HybridLesson.objects.create(module=second, slug=f"{code}-later", title="Later lesson", order=1, is_published=True)
    if lessons_done:
        LessonAttempt.objects.create(enrolment=enrolment, lesson=lesson, theory_acknowledged_at=timezone.now(), completed_at=timezone.now())
    final = FinalAssessment.objects.create(kind=FinalAssessment.Kind.MODULE, module=module, question_count=2)
    return {"learner": learner, "enrolment": enrolment, "lesson": lesson, "later": later, "final": final, "course": module.course}


def _client(world):
    client = Client()
    client.force_login(world["learner"])
    return client


# --- Gating ------------------------------------------------------------------------


@pytest.mark.django_db
def test_a_module_final_holds_the_next_module_back(db):
    world = _world(db, "fin-gate")
    _question(world["final"])
    from hybrid import services

    assert not services.lesson_is_unlocked(world["enrolment"], world["later"])
    FinalAttempt.objects.create(
        enrolment=world["enrolment"], final=world["final"], started_at=timezone.now(),
        deadline=timezone.now(), submitted_at=timezone.now(), score=100, passed=True,
    )
    assert services.lesson_is_unlocked(world["enrolment"], world["later"])


@pytest.mark.django_db
def test_a_final_without_content_holds_nothing_back(db):
    world = _world(db, "fin-empty")
    from hybrid import services

    assert services.lesson_is_unlocked(world["enrolment"], world["later"])


@pytest.mark.django_db
def test_a_module_final_waits_for_its_lessons(db):
    world = _world(db, "fin-wait", lessons_done=False)
    _question(world["final"])

    response = _client(world).post(reverse("hybrid-final-start", args=[world["final"].pk]))

    assert response.url == reverse("hybrid-final", args=[world["final"].pk])
    assert not FinalAttempt.objects.exists()


# --- Taking a final ----------------------------------------------------------------


@pytest.mark.django_db
def test_questions_are_drawn_answered_and_marked(db):
    world = _world(db, "fin-q")
    for order in range(1, 5):
        _question(world["final"], prompt=f"Question {order}", order=order)
    client = _client(world)

    response = client.post(reverse("hybrid-final-start", args=[world["final"].pk]))

    attempt = FinalAttempt.objects.get()
    assert response.url == reverse("hybrid-final-run", args=[attempt.pk])
    assert len(attempt.question_ids) == 2 and attempt.version is None
    html = client.get(response.url).content.decode()
    assert "Check my work" in html and "data-run-clock" in html
    first, second = attempt.question_ids
    client.post(reverse("hybrid-final-answers", args=[attempt.pk]), {f"q-{first}": "1"})
    client.post(reverse("hybrid-final-submit", args=[attempt.pk]), {f"q-{second}": "0"})

    attempt.refresh_from_db()
    assert (attempt.question_score, attempt.score, attempt.passed) == (50, 50, False)
    html = client.get(response.url).content.decode()
    assert "Questions you got wrong" in html
    assert "You chose: Port" in html


@pytest.mark.django_db
def test_task_and_questions_are_averaged(db):
    world = _world(db, "fin-avg")
    _question(world["final"])
    AssessmentVersion.objects.create(final=world["final"], task="Create the UCR.", checks=CHECKS)
    client = _client(world)
    client.post(reverse("hybrid-final-start", args=[world["final"].pk]))
    attempt = FinalAttempt.objects.get()
    ordinary_ucr(world["learner"])

    client.post(reverse("hybrid-final-submit", args=[attempt.pk]), {f"q-{attempt.question_ids[0]}": "0"})

    attempt.refresh_from_db()
    assert (attempt.task_score, attempt.question_score, attempt.score) == (100, 0, 50)
    html = client.get(reverse("hybrid-final-run", args=[attempt.pk])).content.decode()
    assert "Task 100% and questions 0%, averaged." in html


@pytest.mark.django_db
def test_a_late_final_is_marked_as_it_stands(db):
    world = _world(db, "fin-late")
    _question(world["final"])
    client = _client(world)
    client.post(reverse("hybrid-final-start", args=[world["final"].pk]))
    attempt = FinalAttempt.objects.get()
    FinalAttempt.objects.filter(pk=attempt.pk).update(deadline=timezone.now() - timedelta(seconds=1))

    client.get(reverse("hybrid-final-run", args=[attempt.pk]))

    attempt.refresh_from_db()
    assert attempt.timed_out and attempt.submitted_at is not None


@pytest.mark.django_db
def test_the_course_final_locks_after_its_tries(db):
    world = _world(db, "fin-lock")
    course_final = FinalAssessment.objects.create(
        kind=FinalAssessment.Kind.COURSE, course=world["course"], max_attempts=2, question_count=1,
    )
    _question(course_final)
    LessonAttempt.objects.create(enrolment=world["enrolment"], lesson=world["later"], theory_acknowledged_at=timezone.now(), completed_at=timezone.now())
    client = _client(world)
    assert finals.final_open(world["enrolment"], course_final)

    for _try in range(2):
        client.post(reverse("hybrid-final-start", args=[course_final.pk]))
        attempt = FinalAttempt.objects.get(submitted_at__isnull=True)
        client.post(reverse("hybrid-final-submit", args=[attempt.pk]), {f"q-{attempt.question_ids[0]}": "0"})

    assert finals.locked(world["enrolment"], course_final)
    client.post(reverse("hybrid-final-start", args=[course_final.pk]))
    assert FinalAttempt.objects.filter(final=course_final).count() == 2
    html = client.get(reverse("hybrid-final", args=[course_final.pk])).content.decode()
    assert "Waiting for your instructor" in html


@pytest.mark.django_db
def test_the_overview_lists_the_final(db):
    world = _world(db, "fin-road")
    _question(world["final"])

    html = _client(world).get(reverse("hybrid-roadmap")).content.decode()

    assert "Module 1 final" in html
    assert "Take the module 1 final" in html


@pytest.mark.django_db
def test_another_learners_final_run_is_refused(db):
    world = _world(db, "fin-mine")
    other = _world(db, "fin-theirs")
    _question(other["final"])
    _client(other).post(reverse("hybrid-final-start", args=[other["final"].pk]))
    theirs = FinalAttempt.objects.get()

    response = _client(world).get(reverse("hybrid-final-run", args=[theirs.pk]))

    assert response.status_code in (403, 404)


# --- Building a final --------------------------------------------------------------


def _instructor(world):
    client = Client()
    client.force_login(world["instructor"])
    return client


@pytest.mark.django_db
def test_finals_are_added_from_the_outline_and_edited(db):
    world = recording("fin-build")
    course = world["lesson"].module.course
    client = _instructor(world)
    outline = reverse("hybrid-course-edit", args=[course.pk])

    response = client.post(outline, {"action": "add_module_final", "module_id": world["lesson"].module.pk})
    final = FinalAssessment.objects.get(module=world["lesson"].module)
    assert response.url == reverse("hybrid-final-edit", args=[final.pk])
    client.post(outline, {"action": "add_course_final"})
    course_final = FinalAssessment.objects.get(course=course)
    assert (course_final.time_limit_minutes, course_final.pass_mark, course_final.max_attempts) == (180, 80, 3)

    editor = reverse("hybrid-final-edit", args=[final.pk])
    client.post(editor, {"action": "save_settings", "time_limit_minutes": "45", "pass_mark": "75", "question_count": "5"})
    client.post(editor, {"action": "add_question"})
    question = final.questions.get()
    client.post(editor, {
        "action": "save_question", "question_id": question.pk, f"question-{question.pk}-prompt": "What is a UCR?",
        f"question-{question.pk}-option_0": "A form", f"question-{question.pk}-option_1": "A ship",
        f"question-{question.pk}-option_2": "", f"question-{question.pk}-option_3": "", f"question-{question.pk}-answer": "0",
    })
    final.refresh_from_db()
    question.refresh_from_db()
    assert (final.time_limit_minutes, final.pass_mark, final.question_count) == (45, 75, 5)
    assert (question.prompt, question.answer_index) == ("What is a UCR?", 0)

    response = client.post(editor, {"action": "add_version"})
    version = final.versions.get()
    assert response.url == reverse("hybrid-final-studio", args=[final.pk]) + f"?version={version.pk}&stage=record"
    html = client.get(response.url).content.decode()
    assert "Module 1 final: task version 1" in html

    html = client.get(outline).content.decode()
    assert "Module 1 final" in html and "Course final" in html


@pytest.mark.django_db
def test_an_unfinished_final_blocks_publishing_and_is_copied(db):
    world = recording("fin-pub")
    module = world["lesson"].module
    final = FinalAssessment.objects.create(kind=FinalAssessment.Kind.MODULE, module=module)
    assert "Module 1 final: add a simulator task or questions." in course_blockers(module.course)

    _question(final)
    AssessmentVersion.objects.create(final=final, task="Create the UCR.", checks=CHECKS)
    assert not [b for b in course_blockers(module.course) if "final" in b]

    edition = world["version"]
    edition.status = ProgrammeVersion.Status.PUBLISHED
    edition.save(update_fields=("status",))
    draft = clone_to_draft(edition)
    copied = FinalAssessment.objects.get(module__course__programme_version=draft)
    assert (copied.questions.count(), copied.versions.get().task) == (1, "Create the UCR.")


@pytest.mark.django_db
def test_the_programme_is_not_complete_while_a_final_is_pending(db):
    world = _world(db, "fin-done")
    _question(world["final"])
    LessonAttempt.objects.create(enrolment=world["enrolment"], lesson=world["later"], completed_at=timezone.now())

    html = _client(world).get(reverse("hybrid-roadmap")).content.decode()

    assert "Every required lesson is complete" not in html


@pytest.mark.django_db
def test_answers_sent_together_are_all_kept(db):
    world = _world(db, "fin-keep")
    for order in range(1, 3):
        _question(world["final"], prompt=f"Question {order}", order=order)
    client = _client(world)
    client.post(reverse("hybrid-final-start", args=[world["final"].pk]))
    attempt = FinalAttempt.objects.get()
    first, second = attempt.question_ids

    client.post(reverse("hybrid-final-answers", args=[attempt.pk]), {f"q-{first}": "1"})
    client.post(reverse("hybrid-final-answers", args=[attempt.pk]), {f"q-{first}": "1", f"q-{second}": "2"})

    attempt.refresh_from_db()
    assert attempt.answers == {first: 1, second: 2}
