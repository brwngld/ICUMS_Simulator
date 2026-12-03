"""Publishing changes to a live Theory & Practical course (2026-12-03).

When an instructor publishes changes, every learner enrolled on an earlier
published version moves to the new one and keeps what they have done:
finished lessons stay finished, marks and final results stay, and the tries
an instructor gave stay. Each learner's rows are re-pointed at the matching
rows of the new version, matched by their stable codes (course code, module
code, lesson slug, step key, and order for assessments, task versions,
questions and conditions). Anything removed from the course keeps pointing at
the old rows, as history.

The learner is told what changed: one notification, and a notice on the
course overview listing the new and updated lessons and finals. A practical
that changed is marked so a learner who finished it knows they may redo it. The earlier version is then retired.
"""
from django.db import transaction
from django.urls import reverse

from onboarding.models import Enrolment, ProgrammeVersion

from .models import (
    AssessmentAttempt, CourseUpdate, CourseUpdateNotice, FinalAssessment, FinalAttempt, FinalGrant, HybridLesson,
    JourneyAttempt, JourneyRecordAssociation, JourneyStep, JourneyVerificationEvidence, LessonAttempt,
    PracticalJourney, StepEvent,
)


# --- Matching one version's rows to another's ---------------------------------------


def _lessons(version):
    return {
        (lesson.module.course.code, lesson.module.code, lesson.slug): lesson
        for lesson in HybridLesson.objects.filter(module__course__programme_version=version)
        .select_related("module__course")
    }


def _finals(version):
    finals = {}
    for final in FinalAssessment.objects.filter(module__course__programme_version=version).select_related("module__course"):
        finals[("module", final.module.course.code, final.module.code)] = final
    for final in FinalAssessment.objects.filter(course__programme_version=version).select_related("course"):
        finals[("course", final.course.code)] = final
    return finals


def _by_order(rows):
    return {row.order: row for row in rows}


def matches(old_version, new_version):
    """Old row → new row, for every kind of row a learner's work points at."""
    old_lessons, new_lessons = _lessons(old_version), _lessons(new_version)
    lesson = {old_lessons[key]: new_lessons[key] for key in old_lessons if key in new_lessons}
    step, condition, assessment, version = {}, {}, {}, {}
    for old, new in lesson.items():
        new_steps = {row.key: row for row in new.practical_steps.all()}
        for old_step in old.practical_steps.all():
            if old_step.key in new_steps:
                new_step = new_steps[old_step.key]
                step[old_step] = new_step
                new_conditions = _by_order(new_step.conditions.all())
                for old_condition in old_step.conditions.all():
                    if old_condition.order in new_conditions:
                        condition[old_condition] = new_conditions[old_condition.order]
        new_assessments = _by_order(new.assessments.all())
        for old_assessment in old.assessments.all():
            if old_assessment.order in new_assessments:
                new_assessment = new_assessments[old_assessment.order]
                assessment[old_assessment] = new_assessment
                new_versions = _by_order(new_assessment.versions.all())
                for old_row in old_assessment.versions.all():
                    if old_row.order in new_versions:
                        version[old_row] = new_versions[old_row.order]
    old_finals, new_finals = _finals(old_version), _finals(new_version)
    final, question = {}, {}
    for key, old in old_finals.items():
        if key not in new_finals:
            continue
        new = new_finals[key]
        final[old] = new
        new_versions = _by_order(new.versions.all())
        for old_row in old.versions.all():
            if old_row.order in new_versions:
                version[old_row] = new_versions[old_row.order]
        new_questions = _by_order(new.questions.all())
        for old_question in old.questions.all():
            if old_question.order in new_questions:
                question[old_question] = new_questions[old_question.order]
    new_journeys = {row.code: row for row in PracticalJourney.objects.filter(programme_version=new_version)}
    journey, role = {}, {}
    for old in PracticalJourney.objects.filter(programme_version=old_version):
        if old.code not in new_journeys:
            continue
        new = new_journeys[old.code]
        journey[old] = new
        new_roles = {row.key: row for row in new.record_roles.all()}
        for old_role in old.record_roles.all():
            if old_role.key in new_roles:
                role[old_role] = new_roles[old_role.key]
    journey_step = {}
    for old in JourneyStep.objects.filter(journey__in=list(journey)).select_related("step"):
        new_step = step.get(old.step)
        new = JourneyStep.objects.filter(step=new_step).first() if new_step else None
        if new is not None:
            journey_step[old] = new
    return {
        "lesson": lesson, "step": step, "condition": condition, "assessment": assessment, "version": version,
        "final": final, "question": question, "journey": journey, "role": role, "journey_step": journey_step,
    }


# --- What changed -------------------------------------------------------------------


def _files(rows):
    return [row.file.name for row in rows.order_by("order", "id")]


def _reading(lesson):
    return [
        lesson.title, lesson.summary, lesson.theory, lesson.kind, lesson.side_panel, _files(lesson.materials),
        [[check.prompt, check.options, check.answer_index] for check in lesson.knowledge_checks.order_by("order", "id")],
    ]


def _versions(rows):
    return [[row.task, row.checks, _files(row.documents)] for row in rows.order_by("order", "id")]


def _practical(lesson):
    steps = [
        [
            row.key, row.title, row.instruction, row.outcome, row.hint, row.screen, row.section, row.action,
            row.target, row.value,
            [[c.kind, c.record_kind, c.required_status, c.expected_fields] for c in row.conditions.order_by("order", "id")],
        ]
        for row in lesson.practical_steps.order_by("order", "id")
    ]
    tests = [[row.time_limit_minutes, _versions(row.versions)] for row in lesson.assessments.order_by("order", "id")]
    return [steps, tests]


def _final_content(final):
    from . import finals

    return [
        final.time_limit_minutes, final.pass_mark, final.max_attempts, final.question_count,
        _versions(final.versions), [[q.prompt, q.options, q.answer_index] for q in finals.answerable_questions(final)],
    ]


def changes_for(course, old_course):
    """The new and updated lessons and finals of ``course`` against the same
    course in an earlier version (``old_course``, None when it is new)."""
    from . import finals

    old_lessons = _lessons(old_course.programme_version) if old_course else {}
    old_finals = _finals(old_course.programme_version) if old_course else {}
    changes = []

    def _final_change(final, key, where):
        if final is None or not finals.has_content(final):
            return
        old = old_finals.get(key)
        label = finals.final_label(final)
        entry = {"kind": "final", "id": str(final.pk), "title": label, "where": where}
        if old is None or not finals.has_content(old):
            changes.append({**entry, "change": "new", "practical": False})
        elif _final_content(old) != _final_content(final):
            changes.append({**entry, "change": "updated", "practical": False})

    modules = list(course.hybrid_modules.order_by("order", "title"))
    for number, module in enumerate(modules, start=1):
        for lesson in module.hybrid_lessons.order_by("order", "title"):
            old = old_lessons.get((course.code, module.code, lesson.slug))
            entry = {"kind": "lesson", "id": str(lesson.pk), "title": lesson.title, "where": f"Module {number} · {module.title}"}
            if old is None:
                changes.append({**entry, "change": "new", "practical": False})
                continue
            practical = _practical(old) != _practical(lesson)
            if practical or _reading(old) != _reading(lesson):
                changes.append({
                    **entry, "change": "updated",
                    "practical": practical and lesson.kind == HybridLesson.Kind.INTERACTIVE_PRACTICAL,
                })
        _final_change(getattr(module, "final", None), ("module", course.code, module.code), f"Module {number} · {module.title}")
    _final_change(getattr(course, "final", None), ("course", course.code), course.title)
    return changes


def previous_version(version):
    """The published version learners are on before ``version`` goes live."""
    return (
        version.programme.versions.filter(status=ProgrammeVersion.Status.PUBLISHED)
        .exclude(pk=version.pk).order_by("-version").first()
    )


def pending_changes(course):
    """What learners will see changed when this draft course is published."""
    previous = previous_version(course.programme_version)
    old_course = previous.hybrid_courses.filter(code=course.code).first() if previous else None
    return changes_for(course, old_course)


def learners_to_move(version):
    """Enrolments on earlier published versions, which move when ``version``
    is published."""
    return Enrolment.objects.filter(
        programme_version__programme=version.programme,
        programme_version__status=ProgrammeVersion.Status.PUBLISHED,
    ).exclude(programme_version=version)


# --- Moving learners ----------------------------------------------------------------


def _repoint(model, field, mapping, **scope):
    for old, new in mapping.items():
        model.objects.filter(**{field: old}, **scope).update(**{field: new})


def _move_work(enrolment_ids, found):
    mine = {"enrolment_id__in": enrolment_ids}
    _repoint(LessonAttempt, "lesson", found["lesson"], **mine)
    _repoint(LessonAttempt, "current_step", found["step"], **mine)
    _repoint(StepEvent, "step", found["step"], attempt__enrolment_id__in=enrolment_ids)
    _repoint(AssessmentAttempt, "assessment", found["assessment"], **mine)
    _repoint(AssessmentAttempt, "version", found["version"], **mine)
    _repoint(FinalGrant, "final", found["final"], **mine)
    questions = {str(old.pk): str(new.pk) for old, new in found["question"].items()}
    for attempt in FinalAttempt.objects.filter(final__in=list(found["final"]), **mine):
        attempt.final = found["final"][attempt.final]
        attempt.version = found["version"].get(attempt.version, attempt.version)
        attempt.question_ids = [questions.get(item, item) for item in attempt.question_ids]
        attempt.answers = {questions.get(key, key): value for key, value in attempt.answers.items()}
        attempt.question_result = [
            {**item, "id": questions.get(item.get("id"), item.get("id"))} for item in (attempt.question_result or [])
        ]
        attempt.save(update_fields=("final", "version", "question_ids", "answers", "question_result"))
    _repoint(JourneyAttempt, "journey", found["journey"], **mine)
    _repoint(JourneyAttempt, "current_journey_step", found["journey_step"], **mine)
    journeys = {"journey_attempt__enrolment_id__in": enrolment_ids}
    _repoint(JourneyRecordAssociation, "role", found["role"], **journeys)
    _repoint(JourneyVerificationEvidence, "journey_step", found["journey_step"], **journeys)
    _repoint(JourneyVerificationEvidence, "condition", found["condition"], **journeys)
    _repoint(JourneyVerificationEvidence, "role", found["role"], **journeys)


def _tell(enrolment, updates):
    from accounts.models import Notification
    from onboarding.services import programme_href

    changes = [item for update in updates for item in update.changes]
    for update in updates:
        CourseUpdateNotice.objects.get_or_create(update=update, enrolment=enrolment)
    new = sum(1 for item in changes if item["change"] == "new")
    updated = len(changes) - new
    parts = []
    if new:
        parts.append(f"{new} new")
    if updated:
        parts.append(f"{updated} updated")
    title = updates[0].course.title if len(updates) == 1 else enrolment.programme_version.programme.name
    Notification.objects.create(
        recipient=enrolment.student,
        title=f"{title} was updated",
        body=f"Your instructor changed the course: {' and '.join(parts)}. Your progress and marks are kept. See what changed on your course overview.",
        url=programme_href(reverse("hybrid-roadmap"), enrolment),
    )


@transaction.atomic
def bring_learners_across(version):
    """Move every learner on an earlier published version onto ``version``
    (just published), keep their work, tell them what changed, and retire the
    earlier versions. Returns how many learners moved."""
    moved = 0
    earlier_versions = list(
        version.programme.versions.filter(status=ProgrammeVersion.Status.PUBLISHED).exclude(pk=version.pk)
    )
    for earlier in earlier_versions:
        enrolments = list(Enrolment.objects.filter(programme_version=earlier))
        if enrolments:
            found = matches(earlier, version)
            already = set(
                Enrolment.objects.filter(programme_version=version).values_list("student_id", flat=True)
            )
            enrolments = [item for item in enrolments if item.student_id not in already]
            ids = [item.pk for item in enrolments]
            Enrolment.objects.filter(pk__in=ids).update(programme_version=version)
            _move_work(ids, found)
            updates = []
            for course in version.hybrid_courses.filter(is_published=True).order_by("order", "title"):
                old_course = earlier.hybrid_courses.filter(code=course.code).first()
                changes = changes_for(course, old_course)
                if changes:
                    updates.append(CourseUpdate.objects.create(course=course, changes=changes))
            for enrolment in Enrolment.objects.filter(pk__in=ids).select_related("programme_version__programme", "student"):
                if updates:
                    _tell(enrolment, updates)
            moved += len(ids)
        earlier.status = ProgrammeVersion.Status.RETIRED
        earlier.save(update_fields=("status",))
    return moved


# --- What the learner sees ----------------------------------------------------------


def notices_for(enrolment):
    """The learner's unread course-update notices, each change marked with
    whether they can redo it (they finished a practical that changed)."""
    notices = list(
        CourseUpdateNotice.objects.filter(enrolment=enrolment, seen_at__isnull=True)
        .select_related("update__course").order_by("update__published_at")
    )
    finished = set(
        str(pk) for pk in LessonAttempt.objects.filter(enrolment=enrolment, completed_at__isnull=False)
        .values_list("lesson_id", flat=True)
    )
    rows = []
    for notice in notices:
        items = []
        for change in notice.update.changes:
            items.append({**change, "redo": change["practical"] and change["id"] in finished})
        rows.append({"notice": notice, "course": notice.update.course, "published_at": notice.update.published_at, "changes": items})
    return rows

