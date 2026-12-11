"""Uniform view-mode UI contract for the admin/instructor portal.

The instructor portal must follow the simulator's form-design convention:
submitted (read-only) pages render the SAME form layout and control appearance
as their editable counterparts, with only editability differing (readonly/
disabled attributes), plus a "View mode" badge. The pages share the Clear Desk
page wrapper (.cd.cd-page.cd-instructor, main.cd-page-body).
"""
import pytest
from django.contrib.auth.models import Group
from django.templatetags.static import static
from django.urls import reverse

from accounts.models import User
from assessments.models import Assessment, AssessmentItem, AnswerOption, LessonCheck, Question, QuestionVersion
from learning.models import ContentBlock, Lesson, Module
from onboarding.models import Enrolment, Programme, ProgrammeVersion

SHARED_CSS = 'class="cd cd-page cd-instructor"'


def make_instructor(username):
    instructor = User.objects.create_user(
        username=username, email=f"{username}@example.test", password="instructor-pass"
    )
    instructor.groups.add(Group.objects.get(name="Instructor"))
    return instructor


def make_draft_course(module_count=0):
    programme = Programme.objects.create(name="Uniform UI Programme", code="uniform-ui")
    version = ProgrammeVersion.objects.create(programme=programme, version=1, status=ProgrammeVersion.Status.DRAFT)
    for order in range(1, module_count + 1):
        Module.objects.create(
            programme_version=version,
            code=f"uniform-module-{order}",
            title=f"Uniform module {order}",
            description="Module description",
            order=order,
        )
    return version


@pytest.mark.django_db
def test_course_review_links_to_the_student_view_of_each_lesson(client):
    instructor = make_instructor("review-instructor")
    version = make_draft_course(module_count=1)
    module = version.modules.first()
    lesson = Lesson.objects.create(module=module, slug="uniform-lesson", title="Uniform Lesson Title", summary="Uniform summary copy", order=1)
    block = ContentBlock.objects.create(lesson=lesson, kind="text", heading="Key concept", body="Teaching body copy", order=1)
    question = Question.objects.create(code="uniform-question")
    question_version = QuestionVersion.objects.create(question=question, version=1, prompt="What is being trained?", explanation="Because the flow requires it.", points=1)
    AnswerOption.objects.create(question_version=question_version, label="The correct step", is_correct=True, order=1)
    AnswerOption.objects.create(question_version=question_version, label="A distractor step", is_correct=False, order=2)
    LessonCheck.objects.create(lesson=lesson, after_block=block, question_version=question_version, order=1)
    # A complete course includes the module assessment its students need to
    # finish the module; without it the review page legitimately disables
    # publishing.
    module_assessment = Assessment.objects.create(
        programme_version=version, module=module, title="Uniform Module Assessment",
        assessment_type=Assessment.Type.MODULE, pass_percentage=70, is_published=True,
    )
    AssessmentItem.objects.create(assessment=module_assessment, question_version=question_version, order=1)
    final_exam = Assessment.objects.create(
        programme_version=version, title="Uniform Final Examination",
        assessment_type=Assessment.Type.FINAL_THEORY, pass_percentage=70, is_published=True,
    )
    AssessmentItem.objects.create(assessment=final_exam, question_version=question_version, order=1)

    from instructor_portal.levels import ensure_levels

    ensure_levels(version)
    version.modules.update(course=version.courses.order_by("order").first())
    client.force_login(instructor)
    # The Review page is retired (2026-12-11): old links land on the course
    # page, which links the student views and publishes in a dialog.
    assert client.get(reverse("course-review", args=(version.pk,))).url == reverse("course-builder-detail", args=(version.pk,))
    response = client.get(reverse("course-builder-detail", args=(version.pk,)))
    assert response.status_code == 200
    content = response.content.decode()
    assert SHARED_CSS in content
    assert "cd-page-body" in content
    assert reverse("course-preview", args=(version.pk,)) in content
    assert reverse("module-preview", args=(module.pk,)) in content
    assert reverse("assessment-preview", args=(final_exam.pk,)) in content
    assert reverse("lesson-preview", args=(lesson.pk,)) in client.get(reverse("module-preview", args=(module.pk,))).content.decode()
    # With no outstanding issues the publish dialog is offered.
    assert 'data-open-dialog="publish-dialog"' in content and "Finish the parts below first" not in content


@pytest.mark.django_db
def test_course_review_blocks_publish_while_issues_outstanding(client):
    instructor = make_instructor("blocking-review-instructor")
    version = make_draft_course(module_count=0)
    client.force_login(instructor)
    response = client.get(reverse("course-builder-detail", args=(version.pk,)))
    assert response.status_code == 200
    content = response.content.decode()
    assert SHARED_CSS in content
    # The publish button is disabled and there is no publish dialog.
    assert "Finish the parts below first" in content
    assert 'id="publish-dialog"' not in content


@pytest.mark.django_db
def test_student_detail_is_marked_as_read_only_view_mode(client):
    instructor = make_instructor("student-detail-instructor")
    student = User.objects.create_user(username="uniform-student", email="uniform-student@example.test", password="student-pass")
    version = make_draft_course(module_count=0)
    enrolment = Enrolment.objects.create(student=student, programme_version=version, enrolled_by=instructor)

    client.force_login(instructor)
    response = client.get(reverse("instructor-student-detail", args=(enrolment.pk,)))
    assert response.status_code == 200
    content = response.content.decode()
    assert SHARED_CSS in content
    assert "cd-page-body" in content
    assert ">View mode<" in content
    assert "shown read-only" in content


@pytest.mark.django_db
def test_credential_reveal_readonly_input_follows_shared_contract(client):
    # Issuance is roster-scoped, so the student must be an enrolled account.
    instructor = make_instructor("credential-uniform-instructor")
    student = User.objects.create_user(username="credential-student", email="credential-student@example.test", password="student-pass")
    student.groups.add(Group.objects.get(name="Student"))
    programme = Programme.objects.create(name="Reveal Contract Programme", code="reveal-contract-programme")
    version = ProgrammeVersion.objects.create(programme=programme, version=1)
    Enrolment.objects.create(student=student, programme_version=version, enrolled_by=instructor)

    client.force_login(instructor)
    response = client.post(reverse("simulator-credential-issue", args=(student.pk,)))
    assert response.status_code == 200
    content = response.content.decode()
    assert SHARED_CSS in content
    assert "cd-page-body" in content
    assert 'id="one-time-password"' in content
    assert "readonly" in content


@pytest.mark.django_db
def test_uniform_view_mode_pages_require_instructor_role(client):
    outsider = User.objects.create_user(username="uniform-outsider", email="outsider@example.test", password="outsider-pass")
    version = make_draft_course(module_count=0)
    client.force_login(outsider)
    assert client.get(reverse("course-review", args=(version.pk,))).status_code == 302  # students are redirected with a message
    assert client.get(reverse("instructor-student-detail", args=(version.pk,))).status_code == 302  # students are redirected with a message
