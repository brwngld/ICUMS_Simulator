"""Publishing changes to a live theory course (course builder plan, 2026-12-11).

Works like the Theory & Practical courses (``hybrid/updates.py``): when an
instructor publishes a new version, every learner on an earlier published
version moves onto it and keeps what they have done. Their rows are re-pointed
at the matching rows of the new version, matched by stable keys: module code,
lesson slug, practice-question order, and the module test or final exam.
Anything removed from the course keeps pointing at the old rows, as history;
past sittings keep the questions they asked. The earlier version is retired.
"""
from django.db import transaction
from django.urls import reverse

from assessments.models import Assessment, LessonCheck, LessonCheckResponse, ResitRequest, TheoryAttempt
from learning.models import Lesson, Module
from onboarding.models import Enrolment, ProgrammeVersion
from progress.models import LessonProgress, ModuleProgress


def _modules(version):
    return {module.code: module for module in Module.objects.filter(programme_version=version)}


def _lessons(version):
    return {
        (lesson.module.code, lesson.slug): lesson
        for lesson in Lesson.objects.filter(module__programme_version=version).select_related("module")
    }


def _assessments(version):
    found = {}
    for assessment in Assessment.objects.filter(programme_version=version).select_related("module"):
        key = ("module", assessment.module.code) if assessment.module_id else (assessment.assessment_type,)
        found.setdefault(key, assessment)
    return found


def _checks(version):
    return {
        (check.lesson.module.code, check.lesson.slug, check.order): check
        for check in LessonCheck.objects.filter(lesson__module__programme_version=version).select_related("lesson__module")
    }


def _pair(old, new):
    return {old[key]: new[key] for key in old if key in new}


def matches(old_version, new_version):
    """Old row → new row for every kind of row a learner's work points at."""
    return {
        "module": _pair(_modules(old_version), _modules(new_version)),
        "lesson": _pair(_lessons(old_version), _lessons(new_version)),
        "assessment": _pair(_assessments(old_version), _assessments(new_version)),
        "check": _pair(_checks(old_version), _checks(new_version)),
    }


def _repoint(model, field, mapping, **scope):
    for old, new in mapping.items():
        model.objects.filter(**{field: old}, **scope).update(**{field: new})


def _move_work(enrolment_ids, found):
    mine = {"enrolment_id__in": enrolment_ids}
    _repoint(LessonProgress, "lesson", found["lesson"], **mine)
    _repoint(ModuleProgress, "module", found["module"], **mine)
    _repoint(LessonCheckResponse, "lesson_check", found["check"], **mine)
    _repoint(TheoryAttempt, "assessment", found["assessment"], **mine)
    _repoint(ResitRequest, "assessment", found["assessment"], **mine)


def _tell(enrolment, new_lessons):
    from accounts.models import Notification
    from onboarding.services import programme_href

    name = enrolment.programme_version.programme.name
    body = "Your instructor published changes to the course. Your progress and results are kept."
    if new_lessons:
        body += f" {new_lessons} new lesson{'s' if new_lessons != 1 else ''}."
    Notification.objects.create(
        recipient=enrolment.student,
        title=f"{name} was updated",
        body=body,
        url=programme_href(reverse("roadmap"), enrolment),
    )


@transaction.atomic
def bring_learners_across(version):
    """Move every learner on an earlier published version of this theory
    course onto ``version`` (just published), keep their work, tell them, and
    retire the earlier versions. Returns how many learners moved."""
    moved = 0
    earlier_versions = list(
        version.programme.versions.filter(status=ProgrammeVersion.Status.PUBLISHED).exclude(pk=version.pk)
    )
    already = set(Enrolment.objects.filter(programme_version=version).values_list("student_id", flat=True))
    for earlier in earlier_versions:
        enrolments = [item for item in Enrolment.objects.filter(programme_version=earlier) if item.student_id not in already]
        if enrolments:
            found = matches(earlier, version)
            ids = [item.pk for item in enrolments]
            Enrolment.objects.filter(pk__in=ids).update(programme_version=version)
            _move_work(ids, found)
            new_lessons = Lesson.objects.filter(module__programme_version=version, is_published=True).exclude(
                pk__in=[lesson.pk for lesson in found["lesson"].values()]
            ).count()
            for enrolment in Enrolment.objects.filter(pk__in=ids).select_related("programme_version__programme", "student"):
                _tell(enrolment, new_lessons)
            moved += len(ids)
            already.update(item.student_id for item in enrolments)
        earlier.status = ProgrammeVersion.Status.RETIRED
        earlier.save(update_fields=("status",))
    return moved
