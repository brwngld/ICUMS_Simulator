"""The Theory & Practical course outline (2026-12-03).

Modules and their lessons on one page: adding, renaming, moving and removing
modules and lessons, the two lesson types, the "Your next step" banner,
publishing, and a published course shown read-only until Make changes opens
a draft copy."""
import pytest
from django.contrib.auth.models import Group
from django.urls import reverse

from accounts.models import User
from hybrid.models import HybridCourse, HybridLesson, HybridModule, PracticalStep
from onboarding.models import DisclaimerAcceptance, DisclaimerVersion, Programme, ProgrammeVersion


@pytest.fixture
def instructor(db):
    user = User.objects.create_user(username="outline-instructor", email="outline@example.test", password="test-password")
    user.groups.add(Group.objects.get_or_create(name="Instructor")[0])
    DisclaimerAcceptance.objects.get_or_create(
        user=user,
        disclaimer=DisclaimerVersion.objects.get_or_create(
            version=1, defaults={"title": "Notice", "body": "Training only.", "is_current": True}
        )[0],
    )
    return user


@pytest.fixture
def course(db):
    programme = Programme.objects.create(name="Outline course", code="outline-course", learning_track=Programme.Track.HYBRID)
    version = ProgrammeVersion.objects.create(programme=programme, version=1)
    return HybridCourse.objects.create(programme_version=version, code="outline-course", title="Outline course", order=1)


def _url(course, **params):
    url = reverse("hybrid-course-edit", args=[course.pk])
    return url + ("?" + "&".join(f"{k}={v}" for k, v in params.items()) if params else "")


def _module(course, code, order=1):
    return HybridModule.objects.create(course=course, code=code, title=f"{code} title", order=order)


def _lesson(module, slug, order=1, ready=False):
    lesson = HybridLesson.objects.create(module=module, slug=slug, title=f"{slug} title", order=order)
    if ready:
        lesson.summary = "Summary"
        lesson.theory = "<p>Reading</p>"
        lesson.save(update_fields=("summary", "theory"))
        PracticalStep.objects.create(
            lesson=lesson, title="Open", instruction="Do it.", outcome="Done.",
            screen="single-window-create-ucr", order=1,
        )
    return lesson


# --- Reading the outline -------------------------------------------------------------


@pytest.mark.django_db
def test_an_empty_course_asks_for_the_first_module(client, instructor, course):
    client.force_login(instructor)
    response = client.get(_url(course))
    html = response.content.decode()
    assert response.context["next_action"]["label"] == "Add a module"
    assert "Add the first module" in html
    assert "← Your courses" in html


@pytest.mark.django_db
def test_modules_show_their_lessons_types_and_readiness(client, instructor, course):
    module = _module(course, "m1")
    _lesson(module, "practical", ready=True)
    theory = HybridLesson.objects.create(
        module=module, slug="reading", title="Reading lesson", order=2, kind=HybridLesson.Kind.GUIDED_MATERIAL_STUDY,
    )
    client.force_login(instructor)
    response = client.get(_url(course))
    [row] = response.context["modules"]
    assert (row["ready"], row["to_finish"], row["percent"]) == (1, 1, 50)
    metas = [item["meta"] for item in row["lessons"]]
    assert metas == ["Theory + guided practical · 1 step", "Theory"]
    html = response.content.decode()
    assert "1 lesson to finish" in html
    assert reverse("hybrid-lesson-edit", args=[theory.pk]) in html
    # The next step points at the unfinished lesson.
    assert response.context["next_action"]["href"] == reverse("hybrid-lesson-edit", args=[theory.pk])


@pytest.mark.django_db
def test_an_empty_module_is_the_next_step_once_lessons_are_ready(client, instructor, course):
    _lesson(_module(course, "m1"), "l1", ready=True)
    empty = _module(course, "m2", order=2)
    client.force_login(instructor)
    action = client.get(_url(course)).context["next_action"]
    assert (action["kind"], action["module"]) == ("dialog", empty.pk)


# --- Modules ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_adding_renaming_and_removing_a_module(client, instructor, course):
    client.force_login(instructor)
    client.post(_url(course), {"action": "create_module", "title": "Getting started", "description": ""})
    module = course.hybrid_modules.get()
    assert module.title == "Getting started"
    client.post(_url(course), {"action": "rename_module", "module_id": module.pk, "title": "Getting going", "description": "Intro"})
    module.refresh_from_db()
    assert (module.title, module.description) == ("Getting going", "Intro")
    client.post(_url(course), {"action": "delete_module", "module_id": module.pk})
    assert not course.hybrid_modules.exists()


@pytest.mark.django_db
def test_a_module_without_a_name_reopens_the_dialog(client, instructor, course):
    client.force_login(instructor)
    response = client.post(_url(course), {"action": "create_module", "title": "", "description": "Kept"})
    assert response.status_code == 400
    assert "data-has-errors" in response.content.decode()
    assert not course.hybrid_modules.exists()


@pytest.mark.django_db
def test_a_rename_without_a_name_keeps_the_old_name(client, instructor, course):
    module = _module(course, "m1")
    client.force_login(instructor)
    response = client.post(_url(course), {"action": "rename_module", "module_id": module.pk, "title": ""})
    assert response.status_code == 400
    module.refresh_from_db()
    assert module.title == "m1 title"


# --- Lessons ---------------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize("kind", [HybridLesson.Kind.GUIDED_MATERIAL_STUDY, HybridLesson.Kind.INTERACTIVE_PRACTICAL])
def test_adding_a_lesson_of_either_type_opens_its_editor(client, instructor, course, kind):
    module = _module(course, "m1")
    client.force_login(instructor)
    response = client.post(_url(course), {"action": "create_lesson", "module_id": module.pk, "title": "Create a UCR", "kind": kind})
    lesson = module.hybrid_lessons.get()
    assert (lesson.title, lesson.kind) == ("Create a UCR", kind)
    assert response.url == reverse("hybrid-lesson-edit", args=[lesson.pk])


@pytest.mark.django_db
def test_a_lesson_needs_a_name_and_a_type(client, instructor, course):
    module = _module(course, "m1")
    client.force_login(instructor)
    response = client.post(_url(course), {"action": "create_lesson", "module_id": module.pk, "title": "No type"})
    assert response.status_code == 400
    html = response.content.decode()
    assert "Choose a lesson type." in html
    assert f'value="{module.pk}"' in html
    assert not module.hybrid_lessons.exists()


@pytest.mark.django_db
def test_the_lesson_dialog_opens_for_a_module_without_javascript(client, instructor, course):
    module = _module(course, "m1")
    client.force_login(instructor)
    html = client.get(_url(course, new="lesson", module=module.pk)).content.decode()
    assert f'name="module_id" value="{module.pk}"' in html
    assert "Theory + guided practical" in html


@pytest.mark.django_db
def test_lessons_move_and_are_removed(client, instructor, course):
    module = _module(course, "m1")
    first = _lesson(module, "first", order=1)
    second = _lesson(module, "second", order=2)
    client.force_login(instructor)
    client.post(_url(course), {"action": "move_lesson", "lesson_id": second.pk, "direction": "up"})
    assert list(module.hybrid_lessons.order_by("order").values_list("slug", flat=True)) == ["second", "first"]
    client.post(_url(course), {"action": "delete_lesson", "lesson_id": second.pk})
    assert list(module.hybrid_lessons.values_list("slug", flat=True)) == ["first"]
    first.refresh_from_db()
    assert first.order == 1


@pytest.mark.django_db
def test_a_lesson_of_another_course_is_refused(client, instructor, course):
    other = HybridCourse.objects.create(programme_version=course.programme_version, code="other", title="Other", order=2)
    foreign = _lesson(_module(other, "om"), "foreign")
    client.force_login(instructor)
    response = client.post(_url(course), {"action": "delete_lesson", "lesson_id": foreign.pk})
    assert response.status_code == 404
    assert HybridLesson.objects.filter(pk=foreign.pk).exists()


# --- Course details and publishing ------------------------------------------------------


@pytest.mark.django_db
def test_the_course_details_are_saved(client, instructor, course):
    client.force_login(instructor)
    client.post(_url(course), {"action": "update_course", "title": "Renamed", "description": "New words"})
    course.refresh_from_db()
    assert (course.title, course.description) == ("Renamed", "New words")


@pytest.mark.django_db
def test_an_unready_course_is_not_published(client, instructor, course):
    _lesson(_module(course, "m1"), "bare")
    client.force_login(instructor)
    client.post(_url(course), {"action": "publish"})
    course.programme_version.refresh_from_db()
    assert course.programme_version.status == ProgrammeVersion.Status.DRAFT


@pytest.mark.django_db
def test_a_ready_course_publishes_and_then_reads_live(client, instructor, course):
    _lesson(_module(course, "m1"), "ready", ready=True)
    client.force_login(instructor)
    client.post(_url(course), {"action": "publish"})
    course.programme_version.refresh_from_db()
    assert course.programme_version.status == ProgrammeVersion.Status.PUBLISHED
    html = client.get(_url(course)).content.decode()
    assert "This course is live" in html
    assert "Make changes" in html
    assert "+ Add a lesson" not in html


@pytest.mark.django_db
def test_make_changes_opens_a_draft_copy_and_the_live_course_redirects_to_it(client, instructor, course):
    _lesson(_module(course, "m1"), "ready", ready=True)
    client.force_login(instructor)
    client.post(_url(course), {"action": "publish"})
    response = client.post(_url(course), {"action": "start_changes"})
    draft_course = HybridCourse.objects.get(
        programme_version__programme=course.programme_version.programme,
        programme_version__status=ProgrammeVersion.Status.DRAFT,
    )
    assert response.url == _url(draft_course)
    assert client.get(_url(course)).url == _url(draft_course)
    html = client.get(_url(draft_course)).content.decode()
    assert "Unpublished changes" in html
    assert "Publish changes" in html


@pytest.mark.django_db
def test_the_outline_dialogs_never_share_field_ids(client, instructor, course):
    import re
    from collections import Counter

    _module(course, "m1")
    client.force_login(instructor)
    html = client.get(_url(course)).content.decode()
    ids = Counter(re.findall(r'\sid="([^"]+)"', html))
    assert [name for name, count in ids.items() if count > 1] == []
