"""Theory course builder, Udemy/Coursera style (agreed 2026-12-11): a course
has its own level, the top of the course; modules choose a level from the
course's levels; "Use in-between levels" adds the two in-between levels;
nothing is compulsory to fill; modules and the course come with their tests."""
import pytest
from django.urls import reverse

from assessments.models import Assessment
from onboarding.models import ProgrammeVersion
from tests.test_course_hierarchy import _course, _instructor, _module, _programme
from tests.test_stage5_authoring_workflow import csrf_from


def _create(client, name, level):
    builder = client.get(reverse("course-builder") + "?path=theory")
    client.post(reverse("course-create"), {"csrfmiddlewaretoken": csrf_from(builder), "name": name, "level": level})
    return ProgrammeVersion.objects.get(programme__name=name)


@pytest.mark.parametrize("level, expected", [
    ("beginner", ["beginner"]),
    ("intermediate", ["beginner", "intermediate"]),
    ("advanced", ["beginner", "intermediate", "advanced"]),
])
def test_a_course_offers_the_levels_up_to_its_own(client, db, level, expected):
    client.force_login(_instructor(db, f"lvl-{level}"))
    version = _create(client, f"Export {level}", level)
    assert version.programme.difficulty == level
    page = client.get(reverse("course-builder-detail", args=[version.pk]))
    assert [rung["key"] for rung in page.context["outline"]["ladder"]] == expected
    final = version.assessments.get(assessment_type=Assessment.Type.FINAL_THEORY)
    assert final.pass_percentage == 70


def test_in_between_levels_are_an_opt_in_setting(client, db):
    client.force_login(_instructor(db, "lvl-between"))
    version = _create(client, "Freight Basics", "intermediate")
    programme = version.programme
    programme.use_in_between_levels = True
    programme.save(update_fields=("use_in_between_levels",))
    page = client.get(reverse("course-builder-detail", args=[version.pk]))
    assert [rung["key"] for rung in page.context["outline"]["ladder"]] == [
        "beginner", "beginner-intermediate", "intermediate",
    ]


def test_course_settings_save_the_level_and_the_in_between_setting(client, db):
    client.force_login(_instructor(db, "lvl-settings"))
    version = _create(client, "Tariffs", "beginner")
    client.post(reverse("course-edit", args=[version.pk]), {
        "tab": "settings", "name": "Tariffs", "difficulty": "advanced", "use_in_between_levels": "on",
    })
    version.programme.refresh_from_db()
    assert version.programme.difficulty == "advanced"
    assert version.programme.use_in_between_levels is True


def test_a_module_chooses_its_level_and_comes_with_its_test(client, db):
    client.force_login(_instructor(db, "lvl-module"))
    version = _create(client, "Port Work", "intermediate")
    page = client.get(reverse("course-builder-detail", args=[version.pk]))
    intermediate = version.courses.get(difficulty="intermediate")
    form = page.context["module_form"]
    assert [label for _value, label in form.fields["course"].choices] == ["Beginner", "Intermediate"]
    client.post(reverse("course-builder-module-create", args=[version.pk]), {
        "csrfmiddlewaretoken": csrf_from(page), "title": "Port Operations", "description": "Ports.",
        "course": str(intermediate.pk),
    })
    module = version.modules.get(title="Port Operations")
    assert module.course == intermediate
    assert module.difficulty == "intermediate"
    test = module.assessments.get()
    assert test.assessment_type == Assessment.Type.MODULE
    assert (test.pass_percentage, test.maximum_attempts) == (70, 3)


def test_empty_levels_are_not_compulsory(client, db):
    """Only Beginner has a module; the course can still be published."""
    from tests.test_course_hierarchy import _assessment, _final_exam

    client.force_login(_instructor(db, "lvl-empty"))
    _programme_, version = _programme(db, "lvlempty", status=ProgrammeVersion.Status.DRAFT)
    beginner = _course(version, 1, "beginner", published=False)
    module = _module(version, 1, beginner, published=False)
    _assessment(version, module, 1)
    _final_exam(version)
    page = client.get(reverse("course-builder-detail", args=[version.pk]))
    assert page.context["outline"]["can_publish"] is True
    client.post(reverse("course-publish", args=[version.pk]))
    version.refresh_from_db()
    assert version.status == ProgrammeVersion.Status.PUBLISHED


def test_publishing_a_course_leaves_other_courses_final_exams_alone(client, db):
    """Publishing one course must not mark another draft course's final exam
    as published (fixed 2026-12-11)."""
    from tests.test_course_hierarchy import _assessment, _final_exam

    client.force_login(_instructor(db, "lvl-scope"))
    _programme_, version = _programme(db, "scopeone", status=ProgrammeVersion.Status.DRAFT)
    module = _module(version, 1, _course(version, 1, "beginner", published=False), published=False)
    _assessment(version, module, 1)
    _final_exam(version)
    _other_programme, other = _programme(db, "scopetwo", status=ProgrammeVersion.Status.DRAFT)
    other_final = _final_exam(other)
    # Both start unpublished, as a draft's final exam does.
    Assessment.objects.filter(pk=other_final.pk).update(is_published=False)
    Assessment.objects.filter(programme_version=version).update(is_published=False)

    client.post(reverse("course-publish", args=[version.pk]))
    version.refresh_from_db()
    assert version.status == ProgrammeVersion.Status.PUBLISHED
    assert version.assessments.get(assessment_type=Assessment.Type.FINAL_THEORY).is_published is True
    assert other.assessments.get(assessment_type=Assessment.Type.FINAL_THEORY).is_published is False
