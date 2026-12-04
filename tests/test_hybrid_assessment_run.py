"""Learners take a lesson's assessments (2026-12-03).

They open once the guided practical is done. Starting one draws a version at
random and starts its clock; Check my work marks the learner's own records
saved since the run began; 70% passes; a retake draws another version; the
lesson completes once every assessment is passed.
"""
from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from demonstration_world import ordinary_ucr
from hybrid import assessments
from hybrid.models import AssessmentAttempt, AssessmentVersion, LessonAssessment, LessonAttempt
from onboarding.models import Enrolment
from test_hybrid_workspace import _edition, _hybrid_lesson, _learner

CHECKS = [
    {"record_kind": "ucr", "required_status": "draft", "field": "exporter_name", "label": "Exporter name", "value": "ACME Trading"},
    {"record_kind": "ucr", "required_status": "draft", "field": "regime", "label": "Regime", "value": "CO"},
    {"record_kind": "ucr", "required_status": "draft", "field": "goods_description", "label": "Goods description", "value": "Cocoa beans"},
]


def _world(db, code, versions=1, practical_done=True):
    learner = _learner(db, code)
    edition = _edition(code)
    enrolment = Enrolment.objects.create(student=learner, programme_version=edition)
    lesson = _hybrid_lesson(edition, code=code, with_content=False)
    assessment = LessonAssessment.objects.create(lesson=lesson, time_limit_minutes=30)
    for order in range(1, versions + 1):
        AssessmentVersion.objects.create(assessment=assessment, order=order, task=f"Task {order}", checks=CHECKS)
    LessonAttempt.objects.create(
        enrolment=enrolment, lesson=lesson,
        theory_acknowledged_at=timezone.now() if practical_done else None,
    )
    return {"learner": learner, "enrolment": enrolment, "lesson": lesson, "assessment": assessment}


def _start(client, world):
    client.force_login(world["learner"])
    return client.post(reverse("hybrid-assessment-start", args=[world["assessment"].pk]))


@pytest.mark.django_db
def test_an_assessment_waits_for_the_guided_practical(client, db):
    world = _world(db, "run-locked", practical_done=False)

    response = _start(client, world)

    assert response.url.endswith("#assessments")
    assert not AssessmentAttempt.objects.exists()
    html = client.get(reverse("hybrid-workspace", args=[world["lesson"].pk])).content.decode()
    assert "Finish the guided practical first." in html


@pytest.mark.django_db
def test_starting_draws_a_version_and_starts_the_clock(client, db):
    world = _world(db, "run-start")

    response = _start(client, world)

    attempt = AssessmentAttempt.objects.get()
    assert response.url == reverse("hybrid-assessment-run", args=[attempt.pk])
    assert attempt.deadline - attempt.started_at == timedelta(minutes=30)
    html = client.get(response.url).content.decode()
    assert "Task 1" in html
    assert "Check my work" in html
    assert "data-run-clock" in html
    # Starting again goes back to the same run.
    assert _start(client, world).url == response.url


@pytest.mark.django_db
def test_check_my_work_marks_the_saved_record(client, db):
    world = _world(db, "run-pass")
    _start(client, world)
    attempt = AssessmentAttempt.objects.get()
    ordinary_ucr(world["learner"], goods_description="Cocoa beans")

    client.post(reverse("hybrid-assessment-submit", args=[attempt.pk]))

    attempt.refresh_from_db()
    assert (attempt.score, attempt.passed) == (100, True)
    assert LessonAttempt.objects.get(lesson=world["lesson"]).completed_at is not None
    html = client.get(reverse("hybrid-assessment-run", args=[attempt.pk])).content.decode()
    assert "Passed ✓ · 100%" in html


@pytest.mark.django_db
def test_a_failed_run_shows_where_the_learner_went_wrong(client, db):
    world = _world(db, "run-fail")
    _start(client, world)
    attempt = AssessmentAttempt.objects.get()
    ordinary_ucr(world["learner"], exporter_name="Wrong Ltd", goods_description="")

    client.post(reverse("hybrid-assessment-submit", args=[attempt.pk]))

    attempt.refresh_from_db()
    assert (attempt.score, attempt.passed) == (50, False)  # status + regime of 4
    assert LessonAttempt.objects.get(lesson=world["lesson"]).completed_at is None
    html = client.get(reverse("hybrid-assessment-run", args=[attempt.pk])).content.decode()
    assert "Where you went wrong" in html
    assert "You entered: Wrong Ltd" in html
    assert "Left empty" in html
    assert "ACME Trading" not in html  # the expected value is never shown


@pytest.mark.django_db
def test_a_record_saved_before_the_run_is_not_marked(client, db):
    world = _world(db, "run-stale")
    old = ordinary_ucr(world["learner"], goods_description="Cocoa beans")
    type(old).objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(hours=1), updated_at=timezone.now() - timedelta(hours=1))
    _start(client, world)
    attempt = AssessmentAttempt.objects.get()

    client.post(reverse("hybrid-assessment-submit", args=[attempt.pk]))

    attempt.refresh_from_db()
    assert attempt.score == 0
    assert attempt.result[0]["entered"] == "Not saved since you started"


@pytest.mark.django_db
def test_a_retake_draws_another_version(client, db):
    world = _world(db, "run-retake", versions=2)
    _start(client, world)
    first = AssessmentAttempt.objects.get()
    client.post(reverse("hybrid-assessment-submit", args=[first.pk]))

    _start(client, world)

    second = AssessmentAttempt.objects.exclude(pk=first.pk).get()
    assert second.version_id != first.version_id


@pytest.mark.django_db
def test_a_run_past_its_deadline_is_marked_as_it_stands(client, db):
    world = _world(db, "run-late")
    _start(client, world)
    attempt = AssessmentAttempt.objects.get()
    AssessmentAttempt.objects.filter(pk=attempt.pk).update(deadline=timezone.now() - timedelta(seconds=1))

    html = client.get(reverse("hybrid-assessment-run", args=[attempt.pk])).content.decode()

    attempt.refresh_from_db()
    assert attempt.submitted_at is not None and attempt.timed_out
    assert "Time ran out" in html


@pytest.mark.django_db
def test_another_learners_run_is_refused(client, db):
    world = _world(db, "run-mine")
    other = _world(db, "run-theirs")
    _start(client, other)
    theirs = AssessmentAttempt.objects.get()

    client.force_login(world["learner"])
    response = client.get(reverse("hybrid-assessment-run", args=[theirs.pk]))

    assert response.status_code in (403, 404)


@pytest.mark.django_db
def test_the_lesson_page_lists_the_assessments(client, db):
    world = _world(db, "run-list")
    client.force_login(world["learner"])

    response = client.get(reverse("hybrid-workspace", args=[world["lesson"].pk]))

    html = response.content.decode()
    assert 'data-guide-tab="assessments"' in html
    assert "Assessment 1" in html
    assert "30 minutes" in html
    assert response.context["practical_done"] is True


@pytest.mark.django_db
def test_a_version_without_marking_is_never_given(db):
    world = _world(db, "run-ready")
    AssessmentVersion.objects.create(assessment=world["assessment"], order=2, task="", checks=[])

    assert [version.task for version in assessments.ready_versions(world["assessment"])] == ["Task 1"]
