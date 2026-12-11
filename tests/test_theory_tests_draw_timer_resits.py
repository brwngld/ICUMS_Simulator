"""Module tests and final exams (course builder plan, 2026-12-11): a random,
spread-out draw per sitting, a server-side time limit, rounds of attempts with
a 24-hour wait for module tests, and instructor-allowed resits for the final."""

import random
from collections import Counter
from datetime import timedelta

import pytest
from django.contrib.auth.models import Group
from django.urls import reverse
from django.utils import timezone

from accounts.models import Notification, User
from assessments.models import AnswerOption, Assessment, AssessmentItem, Question, QuestionVersion, ResitRequest, TheoryAttempt
from assessments.services import draw_questions, get_or_start_attempt, submit_attempt
from learning.models import ContentBlock, Lesson, Module
from onboarding.models import DisclaimerAcceptance, DisclaimerVersion, Enrolment, Programme, ProgrammeVersion
from progress.models import LessonProgress, ModuleProgress

_codes = iter(range(10_000))


def _question(prompt="Question?"):
    version = QuestionVersion.objects.create(
        question=Question.objects.create(code=f"q-{next(_codes)}"), version=1, prompt=prompt, points=1, is_published=True,
    )
    right = AnswerOption.objects.create(question_version=version, label="Right", is_correct=True, order=1)
    AnswerOption.objects.create(question_version=version, label="Wrong", is_correct=False, order=2)
    return version, right


@pytest.fixture
def course(db):
    instructor = User.objects.create_user(username="enrolling-instructor", password="test-password", first_name="Ama")
    instructor.groups.add(Group.objects.get(name="Instructor"))
    student = User.objects.create_user(username="learner", password="test-password", first_name="Kofi", last_name="Mensah")
    student.groups.add(Group.objects.get(name="Student"))
    programme = Programme.objects.create(name="Export Basics", code="export-basics")
    version = ProgrammeVersion.objects.create(programme=programme, version=1, status=ProgrammeVersion.Status.PUBLISHED)
    enrolment = Enrolment.objects.create(student=student, programme_version=version, enrolled_by=instructor)
    disclaimer = DisclaimerVersion.objects.create(version=1, title="Notice", body="Training only.", is_current=True)
    DisclaimerAcceptance.objects.create(user=student, disclaimer=disclaimer)
    module = Module.objects.create(programme_version=version, code="m1", title="Module One", order=1, is_published=True)
    lessons = []
    for number in range(1, 5):
        lesson = Lesson.objects.create(module=module, slug=f"l{number}", title=f"Lesson {number}", order=number, is_published=True)
        ContentBlock.objects.create(lesson=lesson, heading="Body", body="Fictional content.")
        LessonProgress.objects.create(enrolment=enrolment, lesson=lesson, completed_at=timezone.now())
        lessons.append(lesson)
    test = Assessment.objects.create(
        programme_version=version, module=module, title="Module One assessment", pass_percentage=70,
        maximum_attempts=3, time_limit_minutes=30, is_published=True,
    )
    return {"instructor": instructor, "student": student, "enrolment": enrolment, "version": version, "module": module, "lessons": lessons, "test": test}


def _fill(assessment, per_source, sources, field):
    answers = {}
    for source in sources:
        for _ in range(per_source):
            version, right = _question()
            AssessmentItem.objects.create(assessment=assessment, question_version=version, **{field: source})
            answers[str(version.pk)] = str(right.pk)
    return answers


@pytest.mark.django_db
def test_a_module_test_draws_twelve_spread_across_any_number_of_lessons(course):
    test = course["test"]
    _fill(test, 6, course["lessons"], "source_lesson")  # 24 questions over 4 lessons
    drawn = draw_questions(test, random.Random(1))
    assert len(drawn) == 12 and len(set(drawn)) == 12
    lesson_of = {item.question_version_id: item.source_lesson_id for item in test.items.all()}
    assert sorted(Counter(lesson_of[q.pk] for q in drawn).values()) == [3, 3, 3, 3]

    # Five lessons, one of them short: the others fill the gap.
    extra = Lesson.objects.create(module=course["module"], slug="l5", title="Lesson 5", order=5, is_published=True)
    _fill(test, 1, [extra], "source_lesson")
    drawn = draw_questions(test, random.Random(2))
    lesson_of = {item.question_version_id: item.source_lesson_id for item in test.items.all()}
    counts = Counter(lesson_of[q.pk] for q in drawn)
    assert len(drawn) == 12 and counts[extra.pk] == 1 and max(counts.values()) - min(c for k, c in counts.items() if k != extra.pk) <= 1


@pytest.mark.django_db
def test_a_small_bank_is_asked_in_full_and_each_retake_draws_afresh(course):
    test = course["test"]
    _fill(test, 2, course["lessons"][:2], "source_lesson")
    assert len(draw_questions(test)) == 4
    _fill(test, 5, course["lessons"], "source_lesson")
    first = get_or_start_attempt(course["enrolment"], test)
    submit_attempt(first, {})
    second = get_or_start_attempt(course["enrolment"], test)
    assert first.items.count() == second.items.count() == 12
    assert set(first.items.values_list("question_version", flat=True)) != set(second.items.values_list("question_version", flat=True))


@pytest.mark.django_db
def test_the_final_exam_draws_twenty_spread_across_modules(course):
    final = Assessment.objects.create(
        programme_version=course["version"], title="Final", assessment_type=Assessment.Type.FINAL_THEORY,
        pass_percentage=70, maximum_attempts=3, time_limit_minutes=60, is_published=True,
    )
    modules = [course["module"]] + [
        Module.objects.create(programme_version=course["version"], code=f"m{n}", title=f"Module {n}", order=n, is_published=True)
        for n in (2, 3)
    ]
    _fill(final, 10, modules, "source_module")
    drawn = draw_questions(final, random.Random(3))
    module_of = {item.question_version_id: item.source_module_id for item in final.items.all()}
    assert len(drawn) == 20
    assert sorted(Counter(module_of[q.pk] for q in drawn).values()) == [6, 7, 7]


@pytest.mark.django_db
def test_the_timer_is_kept_by_the_server(client, course):
    test = course["test"]
    answers = _fill(test, 1, course["lessons"], "source_lesson")
    client.force_login(course["student"])
    url = reverse("assessment-take", args=[test.pk])
    html = client.get(url).content.decode()
    attempt = TheoryAttempt.objects.get()
    assert attempt.deadline_at == attempt.started_at + timedelta(minutes=30)
    assert "data-deadline=" in html and "Time left" in html and "assessment-timer.js" in html

    # One answer saved in time; then time runs out and a late submit is ignored.
    first_q, first_a = next(iter(answers.items()))
    client.post(url, {"action": "save_progress", first_q: first_a})
    TheoryAttempt.objects.filter(pk=attempt.pk).update(deadline_at=timezone.now() - timedelta(minutes=5))
    client.post(url, answers)
    attempt.refresh_from_db()
    assert attempt.status == TheoryAttempt.Status.SUBMITTED
    assert attempt.score == 1, "only the answer saved before the deadline counts"


@pytest.mark.django_db
def test_returning_after_time_ran_out_submits_what_was_saved(client, course):
    test = course["test"]
    _fill(test, 1, course["lessons"], "source_lesson")
    client.force_login(course["student"])
    url = reverse("assessment-take", args=[test.pk])
    client.get(url)
    TheoryAttempt.objects.update(deadline_at=timezone.now() - timedelta(minutes=5))
    response = client.get(url)
    attempt = TheoryAttempt.objects.get()
    assert attempt.status == TheoryAttempt.Status.SUBMITTED
    assert reverse("assessment-result", args=[attempt.pk]) in response.url


@pytest.mark.django_db
def test_module_test_attempts_come_in_rounds_of_three_with_a_24_hour_wait(client, course):
    test = course["test"]
    _fill(test, 1, course["lessons"], "source_lesson")
    client.force_login(course["student"])
    url = reverse("assessment-take", args=[test.pk])
    for _ in range(3):
        client.get(url)
        client.post(url, {})
    assert TheoryAttempt.objects.filter(status=TheoryAttempt.Status.SUBMITTED).count() == 3

    blocked = client.get(url)
    latest = TheoryAttempt.objects.order_by("-attempt_number").first()
    assert reverse("assessment-result", args=[latest.pk]) in blocked.url
    result = client.get(blocked.url).content.decode()
    assert "You have used this round of attempts. You can try again from" in result
    assert "Retake assessment" not in result

    TheoryAttempt.objects.update(submitted_at=timezone.now() - timedelta(hours=25))
    assert client.get(url).status_code == 200
    assert TheoryAttempt.objects.filter(status=TheoryAttempt.Status.IN_PROGRESS).count() == 1


@pytest.mark.django_db
def test_final_exam_resit_request_notifies_the_enrolling_instructor_who_allows_it(client, course):
    final = Assessment.objects.create(
        programme_version=course["version"], title="Export Basics final exam", assessment_type=Assessment.Type.FINAL_THEORY,
        pass_percentage=70, maximum_attempts=3, time_limit_minutes=60, is_published=True,
    )
    _fill(final, 2, [course["module"]], "source_module")
    ModuleProgress.objects.create(enrolment=course["enrolment"], module=course["module"], status=ModuleProgress.Status.COMPLETED)
    client.force_login(course["student"])
    url = reverse("assessment-take", args=[final.pk])
    for _ in range(3):
        client.get(url)
        client.post(url, {})
    result_url = client.get(url).url
    html = client.get(result_url).content.decode()
    assert "You have used every attempt. Ask your instructor to allow a resit." in html
    assert "Request a resit" in html

    client.post(reverse("assessment-resit-request", args=[final.pk]))
    client.post(reverse("assessment-resit-request", args=[final.pk]))  # asking twice makes one request
    request_row = ResitRequest.objects.get()
    note = Notification.objects.get(recipient=course["instructor"])
    assert note.title == "Kofi Mensah asks for a resit" and note.url == reverse("resit-requests")
    assert "Resit requested" in client.get(result_url).content.decode()

    instructor = Client_for(course["instructor"])
    page = instructor.get(reverse("resit-requests")).content.decode()
    assert "Kofi Mensah" in page and "Allow a resit" in page
    # The instructor sidebar links the page and marks it current.
    assert f'href="{reverse("resit-requests")}" aria-current="page"' in page
    instructor.post(reverse("resit-grant", args=[request_row.pk]))
    request_row.refresh_from_db()
    assert request_row.status == ResitRequest.Status.GRANTED and request_row.granted_by == course["instructor"]
    assert Notification.objects.filter(recipient=course["student"], title="You can resit “Export Basics final exam”").exists()

    assert client.get(url).status_code == 200, "one more attempt"
    client.post(url, {})
    assert reverse("assessment-result", args=[TheoryAttempt.objects.order_by("-attempt_number").first().pk]) in client.get(url).url


@pytest.mark.django_db
def test_another_instructor_cannot_see_or_allow_the_resit(client, course):
    final = Assessment.objects.create(
        programme_version=course["version"], title="Final", assessment_type=Assessment.Type.FINAL_THEORY,
        pass_percentage=70, maximum_attempts=3, is_published=True,
    )
    row = ResitRequest.objects.create(enrolment=course["enrolment"], assessment=final)
    other = User.objects.create_user(username="other-instructor", password="test-password")
    other.groups.add(Group.objects.get(name="Instructor"))
    other_client = Client_for(other)
    assert "No requests waiting." in other_client.get(reverse("resit-requests")).content.decode()
    assert other_client.post(reverse("resit-grant", args=[row.pk])).status_code == 404
    row.refresh_from_db()
    assert row.status == ResitRequest.Status.PENDING


def Client_for(user):
    from django.test import Client

    client = Client()
    client.force_login(user)
    return client


@pytest.mark.django_db
def test_the_builder_tags_questions_and_warns_about_a_small_bank(course):
    course["version"].status = ProgrammeVersion.Status.DRAFT
    course["version"].save(update_fields=("status",))
    test = course["test"]
    course["instructor"].is_staff = True
    course["instructor"].save(update_fields=("is_staff",))
    client = Client_for(course["instructor"])
    add_url = reverse("assessment-question-add", args=[test.pk])
    form_html = client.get(add_url).content.decode()
    assert "From lesson" in form_html and "Lesson 3" in form_html
    client.post(add_url, {
        "prompt": "Which form is used?", "points": 1, "option_1": "A", "option_2": "B",
        "correct_position": "1", "source_lesson": str(course["lessons"][2].pk),
    })
    item = test.items.get()
    assert item.source_lesson == course["lessons"][2]
    page = client.get(reverse("assessment-edit", args=[test.pk])).content.decode()
    assert "Each student gets 1 question" in page
    assert "Add at least 18 questions so students get different sets." in page
    assert f'data-bank-group="{course["lessons"][2].pk}"' in page  # grouped under its lesson
    assert "Time limit (minutes)" in page


@pytest.mark.django_db
def test_learner_pages_describe_timed_tests_and_the_final_exam_truthfully(client, course):
    """Found while checking the learner side in the browser (2026-12-11)."""
    test = course["test"]
    _fill(test, 4, course["lessons"], "source_lesson")  # a bank of 16; each sitting asks 12
    course["version"].programme.description = "Moving goods out of the country."
    course["version"].programme.save()
    final = Assessment.objects.create(
        programme_version=course["version"], title="Export Basics final exam", assessment_type=Assessment.Type.FINAL_THEORY,
        pass_percentage=70, maximum_attempts=3, time_limit_minutes=60, is_published=True,
    )
    _fill(final, 3, [course["module"]], "source_module")
    ModuleProgress.objects.create(enrolment=course["enrolment"], module=course["module"], status=ModuleProgress.Status.COMPLETED)
    client.force_login(course["student"])

    overview = client.get(reverse("module-overview", args=[course["module"].code])).content.decode()
    assert "<dt>Time policy</dt><dd>30 minutes</dd>" in overview
    dashboard = client.get(reverse("dashboard")).content.decode()
    assert "12 questions" in dashboard and "16 questions" not in dashboard

    module_page = client.get(reverse("assessment-take", args=[test.pk])).content.decode()
    assert "There is no time limit." not in module_page and "Module Assessment" in module_page

    url = reverse("assessment-take", args=[final.pk])
    final_page = client.get(url).content.decode()
    assert "Final theory examination</p>" in final_page and "Module Assessment" not in final_page
    assert "Moving goods out of the country." in final_page
    assert "the module content" not in final_page

    for _ in range(3):
        client.get(url)
        client.post(url, {})
    result = client.get(client.get(url).url).content.decode()
    assert "Ask your instructor to allow a resit." in result
    assert "retake the assessment when you are ready" not in result
