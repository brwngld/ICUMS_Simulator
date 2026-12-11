"""The Theory & Practical builder home page (course-first, 2026-12-03).

The course is the top level instructors see: one row per course with its
counts, status, readiness and next step, a "Your next step" banner, the
New course dialog (which creates the programme and draft edition behind the
course) and deleting a course nobody has started."""
import re

import pytest
from django.contrib.auth.models import Group
from django.test import Client
from django.urls import reverse

from accounts.models import User
from hybrid.models import HybridCourse, HybridLesson, HybridModule
from onboarding.models import DisclaimerAcceptance, DisclaimerVersion, Enrolment, Programme, ProgrammeVersion


def _user(db, username, group_name):
    user = User.objects.create_user(username=username, email=f"{username}@example.test", password="test-password")
    user.groups.add(Group.objects.get_or_create(name=group_name)[0])
    DisclaimerAcceptance.objects.get_or_create(
        user=user,
        disclaimer=DisclaimerVersion.objects.get_or_create(
            version=1, defaults={"title": "Notice", "body": "Training only.", "is_current": True}
        )[0],
    )
    return user


def _instructor(db, username="landing-instructor"):
    return _user(db, username, "Instructor")


def _hybrid_programme(code, status=ProgrammeVersion.Status.DRAFT):
    programme = Programme.objects.create(name=f"Programme {code}", code=code, learning_track=Programme.Track.HYBRID)
    version = ProgrammeVersion.objects.create(programme=programme, version=1, status=status)
    return programme, version


def _course(version, code, title=None):
    return HybridCourse.objects.create(programme_version=version, code=code, title=title or f"{code} title", order=1)


def _module(course, code):
    return HybridModule.objects.create(course=course, code=code, title=f"{code} title", order=1)


def _lesson(module, slug, ready=False):
    lesson = HybridLesson.objects.create(
        module=module, slug=slug, title=f"{slug} title", order=1,
        kind=HybridLesson.Kind.GUIDED_MATERIAL_STUDY,
    )
    if ready:
        lesson.summary = "Summary"
        lesson.theory = "<p>Reading</p>"
        lesson.save(update_fields=("summary", "theory"))
        lesson.materials.create(file="lesson_materials/guide.pdf", order=1)
    return lesson


def _rows(client):
    return client.get(reverse("hybrid-builder")).context["course_rows"]


# --- The home page -------------------------------------------------------------------


@pytest.mark.django_db
def test_the_home_page_lists_courses_not_programmes(client, db):
    instructor = _instructor(db)
    _, version = _hybrid_programme("listed")
    course = _course(version, "import-basics", "Import Clearance Essentials")
    client.force_login(instructor)
    response = client.get(reverse("hybrid-builder"))
    assert response.status_code == 200
    html = response.content.decode()
    assert "Your courses" in html
    assert "+ New course" in html
    assert course.title in html
    assert f'href="{reverse("hybrid-course-edit", args=[course.pk])}"' in html
    # Programmes and editions are no longer part of the instructor's view.
    assert "New programme" not in html
    assert "Draft edition" not in html
    assert "Programme code" not in html


@pytest.mark.django_db
def test_the_empty_home_page_welcomes_with_the_three_steps(client, db):
    instructor = _instructor(db)
    client.force_login(instructor)
    html = client.get(reverse("hybrid-builder")).content.decode()
    assert "Create your first course" in html
    for step in ("Add modules", "Add lessons", "Publish"):
        assert step in html
    assert "Your next step" not in html


@pytest.mark.django_db
def test_each_row_counts_modules_lessons_and_active_learners(client, db):
    instructor = _instructor(db)
    _, version = _hybrid_programme("counted")
    course = _course(version, "counted-course")
    module = _module(course, "m1")
    _lesson(module, "l1")
    _lesson(module, "l2")
    learner = _user(db, "counted-learner", "Student")
    Enrolment.objects.create(student=learner, programme_version=version)
    gone = _user(db, "gone-learner", "Student")
    Enrolment.objects.create(student=gone, programme_version=version, status=Enrolment.Status.WITHDRAWN)
    client.force_login(instructor)
    [row] = _rows(client)
    assert (row["module_count"], row["lesson_count"], row["learner_count"]) == (1, 2, 1)


@pytest.mark.django_db
def test_readiness_counts_modules_with_lessons_and_finished_lessons(client, db):
    instructor = _instructor(db)
    _, version = _hybrid_programme("ready")
    course = _course(version, "ready-course")
    module = _module(course, "m1")
    _lesson(module, "done", ready=True)
    unfinished = _lesson(module, "todo")
    _module(course, "m2-empty")
    client.force_login(instructor)
    [row] = _rows(client)
    # Parts: 2 modules + 2 lessons. Ready: module 1 (has lessons) + the finished lesson.
    assert (row["parts"], row["done"], row["percent"]) == (4, 2, 50)
    assert row["next_step"] == f"Finish the lesson “{unfinished.title}”"


@pytest.mark.django_db
def test_the_next_step_walks_from_first_module_to_ready_to_publish(client, db):
    instructor = _instructor(db)
    _, version = _hybrid_programme("walk")
    course = _course(version, "walk-course")
    client.force_login(instructor)
    assert _rows(client)[0]["next_step"] == "Add the first module"
    module = _module(course, "m1")
    assert _rows(client)[0]["next_step"] == f"Add a lesson to “{module.title}”"
    _lesson(module, "l1", ready=True)
    assert _rows(client)[0]["next_step"] == "Ready to publish"


@pytest.mark.django_db
def test_the_banner_points_at_the_first_course_with_a_next_step(client, db):
    instructor = _instructor(db)
    _, published = _hybrid_programme("a-live", status=ProgrammeVersion.Status.PUBLISHED)
    _course(published, "live-course")
    _, draft = _hybrid_programme("b-draft")
    course = _course(draft, "draft-course", "Declare a BOE course")
    client.force_login(instructor)
    response = client.get(reverse("hybrid-builder"))
    assert response.context["next_course"]["course"] == course
    html = response.content.decode()
    assert "Your next step" in html
    assert "Declare a BOE course: Add the first module" in html


@pytest.mark.django_db
def test_status_reads_draft_published_or_unpublished_changes(client, db):
    instructor = _instructor(db)
    _, draft = _hybrid_programme("s1-draft")
    _course(draft, "c-draft")
    _, live = _hybrid_programme("s2-live", status=ProgrammeVersion.Status.PUBLISHED)
    _course(live, "c-live")
    changed, first = _hybrid_programme("s3-changed", status=ProgrammeVersion.Status.PUBLISHED)
    _course(first, "c-changed-v1")
    _course(ProgrammeVersion.objects.create(programme=changed, version=2), "c-changed-v2")
    client.force_login(instructor)
    statuses = {row["course"].code: row["status_label"] for row in _rows(client)}
    # A programme with a draft open lists only the draft's course, once.
    assert statuses == {"c-draft": "Draft", "c-live": "Published", "c-changed-v2": "Unpublished changes"}


@pytest.mark.django_db
def test_the_course_list_has_the_search_and_status_filter(client, db):
    """Same search and filter as the Theory builder list (2026-12-11)."""
    instructor = _instructor(db)
    _, draft = _hybrid_programme("f1-draft")
    _course(draft, "f-draft")
    _, live = _hybrid_programme("f2-live", status=ProgrammeVersion.Status.PUBLISHED)
    _course(live, "f-live")
    client.force_login(instructor)
    page = client.get(reverse("hybrid-builder")).content.decode()
    assert 'data-course-search' in page and "instructor-course-search.js" in page
    assert re.search(r'data-course-filter="all"[^>]*>All<span class="n">2</span>', page)
    assert re.search(r'data-course-filter="draft"[^>]*>Draft<span class="n">1</span>', page)
    assert re.search(r'data-course-filter="published"[^>]*>Published<span class="n">1</span>', page)
    assert 'data-course-filter="changes"' not in page  # shown only when a course has unpublished changes
    assert page.count('data-course-row data-status="draft"') == 1
    assert page.count('data-course-row data-status="published"') == 1


@pytest.mark.django_db
def test_inactive_and_theory_programmes_are_not_listed(client, db):
    instructor = _instructor(db)
    hidden, version = _hybrid_programme("inactive")
    hidden.is_active = False
    hidden.save(update_fields=("is_active",))
    _course(version, "hidden-course")
    theory = Programme.objects.create(name="Theory one", code="theory-one", learning_track=Programme.Track.THEORY)
    ProgrammeVersion.objects.create(programme=theory, version=1)
    client.force_login(instructor)
    assert _rows(client) == []


# --- The New course dialog -----------------------------------------------------------


@pytest.mark.django_db
def test_the_dialog_opens_without_javascript(client, db):
    instructor = _instructor(db)
    client.force_login(instructor)
    html = client.get(reverse("hybrid-builder"), {"new": "course"}).content.decode()
    assert re.search(r'<dialog[^>]*\bopen\b[^>]*>', html)
    assert 'value="new_course"' in html
    assert 'name="csrfmiddlewaretoken"' in html
    assert "data-has-errors" not in html


@pytest.mark.django_db
def test_a_new_course_brings_its_programme_and_draft_edition(client, db):
    instructor = _instructor(db)
    client.force_login(instructor)
    response = client.post(
        reverse("hybrid-builder"),
        {"action": "new_course", "title": "Import Clearance Essentials", "description": "Clear an import."},
    )
    course = HybridCourse.objects.get(title="Import Clearance Essentials")
    assert response.status_code == 302
    assert response.url == reverse("hybrid-course-edit", args=[course.pk])
    version = course.programme_version
    assert (version.version, version.status) == (1, ProgrammeVersion.Status.DRAFT)
    programme = version.programme
    assert programme.learning_track == Programme.Track.HYBRID
    assert (programme.name, programme.code) == ("Import Clearance Essentials", "import-clearance-essentials")
    assert course.description == "Clear an import."


@pytest.mark.django_db
def test_two_courses_with_the_same_name_get_distinct_codes(client, db):
    instructor = _instructor(db)
    client.force_login(instructor)
    for _ in range(2):
        client.post(reverse("hybrid-builder"), {"action": "new_course", "title": "Same name", "description": ""})
    codes = sorted(Programme.objects.filter(name="Same name").values_list("code", flat=True))
    assert codes == ["same-name", "same-name-2"]


@pytest.mark.django_db
def test_a_course_without_a_name_reopens_the_dialog(client, db):
    instructor = _instructor(db)
    client.force_login(instructor)
    response = client.post(reverse("hybrid-builder"), {"action": "new_course", "title": "", "description": "Kept"})
    assert response.status_code == 400
    html = response.content.decode()
    assert "data-has-errors" in html
    assert "Kept</textarea>" in html
    assert html.count("This field is required.") == 1
    assert not HybridCourse.objects.exists()


@pytest.mark.django_db
def test_creating_a_course_requires_a_csrf_token(db):
    instructor = _instructor(db)
    client = Client(enforce_csrf_checks=True)
    client.force_login(instructor)
    response = client.post(reverse("hybrid-builder"), {"action": "new_course", "title": "No token"})
    assert response.status_code == 403
    assert not HybridCourse.objects.exists()


# --- Deleting a course ---------------------------------------------------------------


@pytest.mark.django_db
def test_an_unstarted_draft_course_can_be_deleted_with_its_programme(client, db):
    instructor = _instructor(db)
    programme, version = _hybrid_programme("doomed")
    course = _course(version, "doomed-course")
    _lesson(_module(course, "m1"), "l1")
    client.force_login(instructor)
    assert _rows(client)[0]["can_delete"] is True
    response = client.post(reverse("hybrid-builder"), {"action": "delete_course", "course_id": course.pk})
    assert response.status_code == 302
    assert not HybridCourse.objects.filter(pk=course.pk).exists()
    assert not Programme.objects.filter(pk=programme.pk).exists()


@pytest.mark.django_db
def test_published_or_enrolled_courses_cannot_be_deleted(client, db):
    instructor = _instructor(db)
    _, live = _hybrid_programme("live", status=ProgrammeVersion.Status.PUBLISHED)
    live_course = _course(live, "live-course")
    _, taken = _hybrid_programme("taken")
    taken_course = _course(taken, "taken-course")
    Enrolment.objects.create(student=_user(db, "enrolled", "Student"), programme_version=taken)
    client.force_login(instructor)
    assert [row["can_delete"] for row in _rows(client)] == [False, False]
    for course in (live_course, taken_course):
        client.post(reverse("hybrid-builder"), {"action": "delete_course", "course_id": course.pk})
        assert HybridCourse.objects.filter(pk=course.pk).exists()


@pytest.mark.django_db
def test_a_course_sharing_its_programme_is_not_deleted(client, db):
    instructor = _instructor(db)
    _, version = _hybrid_programme("shared")
    first = _course(version, "first")
    second = _course(version, "second")
    client.force_login(instructor)
    assert [row["can_delete"] for row in _rows(client)] == [False, False]
    client.post(reverse("hybrid-builder"), {"action": "delete_course", "course_id": first.pk})
    assert HybridCourse.objects.filter(pk__in=[first.pk, second.pk]).count() == 2


# --- The programme-scoped page stays reachable --------------------------------------


@pytest.mark.django_db
def test_the_scoped_route_keeps_the_programme_authoring_page(client, db):
    instructor = _instructor(db)
    programme, _ = _hybrid_programme("scoped-page")
    client.force_login(instructor)
    html = client.get(reverse("hybrid-builder"), {"programme": programme.pk}).content.decode()
    assert programme.name in html
    assert "Create course" in html
    assert 'name="programme"' in html


@pytest.mark.django_db
def test_a_course_with_a_demonstration_recording_offers_no_delete(client, db):
    from hybrid.models import DemonstrationSession

    instructor = _instructor(db)
    _, version = _hybrid_programme("recorded")
    lesson = _lesson(_module(_course(version, "recorded-course"), "m1"), "l1")
    DemonstrationSession.objects.create(lesson=lesson, instructor=instructor)
    client.force_login(instructor)
    assert _rows(client)[0]["can_delete"] is False
