"""Instructor review of finals and "Give another try" (2026-12-03).

A learner who uses every try of the course final waits for review. The
instructor sees each try in detail on the course's Learner results, gives
another try with an optional note, and the learner is told.
"""
import pytest
from django.contrib.auth.models import Group
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from accounts.models import Notification, User
from hybrid import finals
from hybrid.models import FinalAssessment, FinalAttempt, FinalGrant, LessonAttempt
from test_hybrid_finals import _question, _world


def _locked_world(db, code):
    world = _world(db, code)
    course_final = FinalAssessment.objects.create(
        kind=FinalAssessment.Kind.COURSE, course=world["course"], max_attempts=1, question_count=1,
    )
    question = _question(course_final)
    LessonAttempt.objects.create(enrolment=world["enrolment"], lesson=world["later"], completed_at=timezone.now())
    learner = Client()
    learner.force_login(world["learner"])
    learner.post(reverse("hybrid-final-start", args=[course_final.pk]))
    attempt = FinalAttempt.objects.get(final=course_final)
    learner.post(reverse("hybrid-final-submit", args=[attempt.pk]), {f"q-{question.pk}": "0"})
    instructor = User.objects.create_user(username=f"{code}-teacher", email=f"{code}-t@example.test", password="x")
    instructor.groups.add(Group.objects.get_or_create(name="Instructor")[0])
    teacher = Client()
    teacher.force_login(instructor)
    return {**world, "course_final": course_final, "learner_client": learner, "teacher": teacher, "instructor": instructor}


@pytest.mark.django_db
def test_a_locked_learner_waits_on_learner_results(db):
    world = _locked_world(db, "rev-list")
    assert finals.locked(world["enrolment"], world["course_final"])

    html = world["teacher"].get(reverse("hybrid-course-results", args=[world["course"].pk])).content.decode()

    assert "Waiting for your review" in html
    assert world["learner"].username in html or world["learner"].get_full_name() in html
    assert reverse("hybrid-final-review", args=[world["course_final"].pk, world["enrolment"].pk]) in html


@pytest.mark.django_db
def test_the_review_shows_each_answer_with_the_right_one(db):
    world = _locked_world(db, "rev-detail")

    html = world["teacher"].get(
        reverse("hybrid-final-review", args=[world["course_final"].pk, world["enrolment"].pk]),
    ).content.decode()

    assert "Which office issues the UCR?" in html
    assert "Port" in html and "Single Window" in html  # chosen and right answer
    assert "Give another try" in html


@pytest.mark.django_db
def test_giving_another_try_unlocks_and_tells_the_learner(db):
    world = _locked_world(db, "rev-grant")
    url = reverse("hybrid-final-review", args=[world["course_final"].pk, world["enrolment"].pk])

    world["teacher"].post(url, {"action": "grant", "note": "Read module 1 again."})

    assert not finals.locked(world["enrolment"], world["course_final"])
    assert finals.tries_left(world["enrolment"], world["course_final"]) == 1
    grant = FinalGrant.objects.get()
    assert (grant.granted_by, grant.note) == (world["instructor"], "Read module 1 again.")
    notice = Notification.objects.exclude(title__startswith="You are enrolled in").get(recipient=world["learner"])
    assert notice.title == "You have another try at the course final"
    assert "Read module 1 again." in notice.body
    html = world["learner_client"].get(reverse("hybrid-final", args=[world["course_final"].pk])).content.decode()
    assert "Your instructor gave you another try" in html
    assert "Start the final" not in html and "Try again" in html


@pytest.mark.django_db
def test_a_learner_with_tries_left_gets_nothing_more(db):
    world = _locked_world(db, "rev-spare")
    url = reverse("hybrid-final-review", args=[world["course_final"].pk, world["enrolment"].pk])
    world["teacher"].post(url, {"action": "grant"})

    world["teacher"].post(url, {"action": "grant"})

    assert FinalGrant.objects.count() == 1


@pytest.mark.django_db
def test_learners_cannot_review(db):
    world = _locked_world(db, "rev-refuse")

    response = world["learner_client"].get(reverse("hybrid-course-results", args=[world["course"].pk]))

    assert response.status_code in (302, 403, 404)
