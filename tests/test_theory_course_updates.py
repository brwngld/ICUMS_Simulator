"""Publishing changes to a live theory course moves learners onto the new
version with their progress (course builder plan, 2026-12-11), as Theory &
Practical courses do."""

import pytest
from django.contrib.auth.models import Group
from django.utils import timezone

from accounts.models import Notification, User
from assessments.models import (
    AnswerOption, Assessment, AssessmentItem, LessonCheck, LessonCheckResponse, Question, QuestionVersion, ResitRequest,
    TheoryAttempt,
)
from assessments.services import attempts_left
from instructor_portal.theory_updates import bring_learners_across
from instructor_portal.views import _clone_course_content
from learning.models import ContentBlock, Lesson, Module
from onboarding.models import Enrolment, Programme, ProgrammeVersion
from progress.models import LessonProgress, ModuleProgress


@pytest.mark.django_db
def test_publishing_changes_moves_learners_and_keeps_their_work():
    student = User.objects.create_user(username="mover", password="test-password")
    student.groups.add(Group.objects.get(name="Student"))
    programme = Programme.objects.create(name="Transit Basics", code="transit-basics")
    v1 = ProgrammeVersion.objects.create(programme=programme, version=1, status=ProgrammeVersion.Status.PUBLISHED)
    module = Module.objects.create(programme_version=v1, code="m1", title="Module One", order=1, is_published=True)
    lesson = Lesson.objects.create(module=module, slug="l1", title="Lesson One", order=1, is_published=True)
    block = ContentBlock.objects.create(lesson=lesson, heading="Body", body="Fictional content.")
    qv = QuestionVersion.objects.create(question=Question.objects.create(code="tq"), version=1, prompt="Q?", points=1, is_published=True)
    right = AnswerOption.objects.create(question_version=qv, label="Right", is_correct=True, order=1)
    check = LessonCheck.objects.create(lesson=lesson, after_block=block, question_version=qv, order=1)
    test = Assessment.objects.create(programme_version=v1, module=module, title="Module One assessment", pass_percentage=70, maximum_attempts=3, is_published=True)
    AssessmentItem.objects.create(assessment=test, question_version=qv, source_lesson=lesson)
    final = Assessment.objects.create(programme_version=v1, title="Final", assessment_type=Assessment.Type.FINAL_THEORY, pass_percentage=70, maximum_attempts=3, is_published=True)
    AssessmentItem.objects.create(assessment=final, question_version=qv, source_module=module)

    enrolment = Enrolment.objects.create(student=student, programme_version=v1)
    LessonProgress.objects.create(enrolment=enrolment, lesson=lesson, completed_at=timezone.now())
    ModuleProgress.objects.create(enrolment=enrolment, module=module, status=ModuleProgress.Status.COMPLETED)
    LessonCheckResponse.objects.create(enrolment=enrolment, lesson_check=check, selected_option=right, is_correct=True, attempt_number=1)
    TheoryAttempt.objects.create(enrolment=enrolment, assessment=test, attempt_number=1, status=TheoryAttempt.Status.SUBMITTED, submitted_at=timezone.now(), outcome=TheoryAttempt.Outcome.FAIL)
    ResitRequest.objects.create(enrolment=enrolment, assessment=final)

    # The instructor makes a new draft, adds a lesson, and publishes it.
    v2 = ProgrammeVersion.objects.create(programme=programme, version=2, status=ProgrammeVersion.Status.DRAFT)
    _clone_course_content(v1, v2)
    assert not ResitRequest.objects.filter(assessment__programme_version=v2).exists(), "learner rows are not copied"
    new_module = v2.modules.get(code="m1")
    new_test = v2.assessments.get(module=new_module)
    assert new_test.items.get().source_lesson.module == new_module, "question tags follow the copy"
    assert v2.assessments.get(assessment_type=Assessment.Type.FINAL_THEORY).items.get().source_module == new_module
    Lesson.objects.create(module=new_module, slug="l2", title="Lesson Two", order=2, is_published=True)
    Module.objects.filter(programme_version=v2).update(is_published=True)
    Lesson.objects.filter(module__programme_version=v2).update(is_published=True)
    v2.status = ProgrammeVersion.Status.PUBLISHED
    v2.save(update_fields=("status",))

    assert bring_learners_across(v2) == 1
    enrolment.refresh_from_db()
    v1.refresh_from_db()
    assert enrolment.programme_version == v2 and v1.status == ProgrammeVersion.Status.RETIRED
    new_lesson = v2.modules.get(code="m1").lessons.get(slug="l1")
    assert LessonProgress.objects.get(enrolment=enrolment).lesson == new_lesson
    assert ModuleProgress.objects.get(enrolment=enrolment).module == new_module
    assert LessonCheckResponse.objects.get(enrolment=enrolment).lesson_check.lesson == new_lesson
    assert TheoryAttempt.objects.get(enrolment=enrolment).assessment == new_test
    assert attempts_left(enrolment, new_test) == 2, "attempts used before the update still count"
    assert ResitRequest.objects.get(enrolment=enrolment).assessment.programme_version == v2
    note = Notification.objects.exclude(title__startswith="You are enrolled in").get(recipient=student)
    assert note.title == "Transit Basics was updated"
    assert "Your progress and results are kept. 1 new lesson." in note.body
