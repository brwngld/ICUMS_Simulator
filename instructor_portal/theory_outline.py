"""The Theory builder's course outline (redesign approved 2026-12-09).

One place works out what the list page and the course page show: levels,
courses, modules, lessons and assessments with a ready tick or what is still
missing, the "parts ready" count and the next step. Readiness uses the same
checks as the review page and publishing (``_lesson_issues``,
``_module_blockers``, ``_final_exam_issues``), so a tick here means the same
thing there.
"""
from django.urls import reverse

from assessments.models import Assessment
from onboarding.models import Programme

from .levels import course_top


def _views():
    from . import views

    return views


def _plural(count, word):
    return f"{count} {word}{'' if count == 1 else 's'}"


def _key_term_count(lesson):
    return sum(1 for line in (lesson.key_terms or "").splitlines() if line.strip())


def _lesson_row(lesson):
    views = _views()
    blocks = list(lesson.blocks.all())
    checks = list(lesson.knowledge_checks.all())
    resources = list(lesson.resources.all())
    meta = [_plural(len(blocks), "section") if blocks else "No sections yet"]
    terms = _key_term_count(lesson)
    if terms:
        meta.append(_plural(terms, "key term"))
    meta.append(_plural(len(checks), "practice question") if checks else "No practice question yet")
    if resources:
        meta.append(_plural(len(resources), "attachment"))
    issues = views._lesson_issues(lesson)
    return {
        "kind": "lesson",
        "lesson": lesson,
        "title": lesson.title,
        "href": reverse("lesson-edit", args=[lesson.pk]),
        "meta": " · ".join(meta),
        "ready": not issues,
        "issue": issues[0] if issues else "",
    }


def _assessment_issues(module, assessment):
    """The module-assessment part of ``_module_blockers`` for one module."""
    if assessment is None:
        return [f"Add a module assessment to “{module.title}”."]
    blockers = _views()._module_blockers(module)
    return [issue for issue in blockers if "module assessment" in issue]


def _module_row(module, number):
    lessons = [_lesson_row(lesson) for lesson in module.lessons.all()]
    assessment = next(
        (item for item in module.assessments.all() if item.assessment_type == Assessment.Type.MODULE), None
    )
    assessment_issues = _assessment_issues(module, assessment)
    assessment_row = None
    if assessment is not None:
        questions = assessment.items.count()
        assessment_row = {
            "kind": "assessment",
            "title": f"Module {number} assessment",
            "href": reverse("assessment-edit", args=[assessment.pk]),
            "meta": f"{_plural(questions, 'question')} · pass mark {assessment.pass_percentage.normalize():f}%",
            "questions": questions,
            "pass_mark": f"{assessment.pass_percentage.normalize():f}",
            "attempts": assessment.maximum_attempts,
            "ready": not assessment_issues,
            "issue": assessment_issues[0] if assessment_issues else "",
        }
    parts = lessons + [assessment_row or {"ready": False}]
    if not lessons:
        parts.append({"ready": False})
    ready = sum(1 for part in parts if part["ready"])
    lessons_to_finish = sum(1 for row in lessons if not row["ready"])
    if not lessons:
        status = "No lessons yet"
    elif lessons_to_finish:
        status = f"{_plural(lessons_to_finish, 'lesson')} to finish"
    else:
        status = "All lessons ready"
    if assessment is None:
        status += " · no assessment yet"
    elif assessment_issues:
        status += " · assessment to finish"
    return {
        "module": module,
        "number": number,
        "lessons": lessons,
        "assessment": assessment_row,
        "has_assessment": assessment is not None,
        "parts": len(parts),
        "ready": ready,
        "percent": round(100 * ready / len(parts)),
        "status": status,
        "complete": ready == len(parts),
        "to_finish": len(parts) - ready,
    }


def build_outline(version):
    """Everything the course page draws, in page order."""
    views = _views()
    modules = list(
        version.modules.prefetch_related(
            "lessons__blocks",
            "lessons__resources",
            "lessons__knowledge_checks__question_version__options",
            "assessments__items__question_version__options",
        ).order_by("order", "title")
    )
    courses = list(version.courses.order_by("order", "title"))
    # Modules are numbered in learning order: level by level, then their order.
    ladder_keys = [code for code, _label in Programme.Difficulty.ladder_choices()]
    level_of = {course.pk: course.difficulty for course in courses}
    rank = {key: index for index, key in enumerate(ladder_keys)}
    modules.sort(key=lambda m: (m.course_id is None, rank.get(level_of.get(m.course_id), len(rank)), m.order, m.title))
    module_number = {module.pk: index for index, module in enumerate(modules, start=1)}
    rows = {module.pk: _module_row(module, module_number[module.pk]) for module in modules}

    course_rows = []
    for index, course in enumerate(courses, start=1):
        course_modules = [rows[module.pk] for module in modules if module.course_id == course.pk]
        to_finish = sum(row["to_finish"] for row in course_modules)
        course_rows.append({
            "course": course,
            "number": index,
            "modules": course_modules,
            "lesson_count": sum(len(row["lessons"]) for row in course_modules),
            "to_finish": to_finish + (0 if course_modules else 1),
            "complete": bool(course_modules) and not to_finish,
            "first": index == 1,
            "last": index == len(courses),
        })

    ladder = [code for code, _label in Programme.Difficulty.ladder_choices()]
    labels = dict(Programme.Difficulty.choices)
    levels = []
    for code in ladder + [""]:
        members = [row for row in course_rows if (row["course"].difficulty or "") == code]
        if members:
            levels.append({"code": code, "label": labels.get(code, "No level set"), "courses": members})
    # The first course box with work left starts open; the rest stay folded.
    opened = next((row for row in course_rows if not row["complete"]), course_rows[0] if course_rows else None)
    for row in course_rows:
        row["open"] = row is opened

    # Modules outside every level: no course, or a course with no ladder level.
    leveled = {course.pk for course in courses if course.difficulty in ladder_keys}
    loose = [rows[module.pk] for module in modules if module.course_id not in leveled]

    final = next(
        (item for item in version.assessments.all() if item.assessment_type == Assessment.Type.FINAL_THEORY), None
    )
    final_issues = views._final_exam_issues(version)
    final_row = {
        "exam": final,
        "ready": not final_issues,
        "issue": final_issues[0] if final_issues else "",
        "questions": final.items.count() if final else 0,
        "href": reverse("assessment-edit", args=[final.pk]) if final else reverse("final-exam-create", args=[version.pk]),
    }

    # An empty level is not a part to finish: it stays hidden from learners.
    parts = sum(row["parts"] for row in rows.values()) + 1
    done = sum(row["ready"] for row in rows.values()) + (1 if final_row["ready"] else 0)
    publishable = views._publishable_modules(version)
    blockers = views._publish_blockers(version, publishable)

    ladder_rows = _ladder(version, course_rows)
    next_step = _next_step(version, course_rows, loose, rows, modules, final_row)

    return {
        "ladder": ladder_rows,
        "course_level": dict(Programme.Difficulty.choices)[course_top(version.programme)],
        "levels": levels,
        "courses": course_rows,
        "loose_modules": loose,
        "final": final_row,
        "counts": {
            "courses": len(courses),
            "modules": len(modules),
            "lessons": sum(len(row["lessons"]) for row in rows.values()),
        },
        "parts": parts,
        "done": done,
        "percent": round(100 * done / parts) if parts else 0,
        "next": next_step,
        "can_publish": not blockers,
        "blockers": blockers,
    }


def _ladder(version, course_rows):
    """The course's levels, lowest first, each with its modules (course
    builder plan, 2026-12-11).

    The levels are the course's own (see ``levels.level_rows``), plus any
    other level that already holds modules. A level's title is optional: a
    row still titled with the level's own name has none. An empty level is
    simply not shown to learners and blocks nothing.
    """
    from .levels import level_rows

    labels = dict(Programme.Difficulty.choices)
    rungs = []
    for number, course in enumerate(level_rows(version), start=1):
        key = course.difficulty
        members = [row for row in course_rows if row["course"].difficulty == key]
        modules = [module for row in members for module in row["modules"]]
        to_finish = sum(module["to_finish"] for module in modules)
        if not modules:
            state = "empty"
        elif not to_finish:
            state = "ready"
        else:
            state = "work"
        rungs.append({
            "number": number,
            "key": key,
            "label": labels[key],
            "course": course,
            "title": "" if course.title.strip() == labels[key] else course.title,
            "modules": modules,
            "lesson_count": sum(len(module["lessons"]) for module in modules),
            "to_finish": to_finish,
            "state": state,
        })
    opened = next((rung for rung in rungs if rung["state"] == "work"), None) or next(
        (rung for rung in rungs if rung["modules"]), None
    )
    for rung in rungs:
        rung["open"] = rung is opened
    return rungs


def _next_step(version, course_rows, loose, rows, modules, final_row):
    """The first thing still to do, walking the page top to bottom."""
    if not modules:
        first = next((row for row in course_rows if row["course"].difficulty), None)
        if first is None:
            return {"text": "Add the first course", "label": "Add a course", "dialog": "course-dialog"}
        return {
            "text": f"Add the first module to {first['course'].get_difficulty_display()}",
            "label": "+ Add a module",
            "dialog": "module-dialog",
            "course": first["course"].pk,
            "level": first["course"].get_difficulty_display(),
        }
    ordered = [row for course in course_rows for row in course["modules"]]
    for row in ordered + loose:
        module = row["module"]
        if not row["lessons"]:
            return {
                "text": f"Add a lesson to “{module.title}”",
                "label": "Add a lesson",
                "post": reverse("lesson-create", args=[module.pk]),
            }
        for item in row["lessons"]:
            if not item["ready"]:
                return {"text": f"Finish the lesson “{item['title']}”", "label": "Open the lesson", "href": item["href"]}
        if not row["has_assessment"]:
            return {
                "text": f"Add the assessment for “{module.title}”",
                "label": "Add the assessment",
                "href": reverse("module-assessment-create", args=[module.pk]),
            }
        if not row["assessment"]["ready"]:
            return {"text": f"Finish the assessment for “{module.title}”", "label": "Open the assessment", "href": row["assessment"]["href"]}
    if final_row["exam"] is None:
        return {"text": "Add the final exam", "label": "Add the final exam", "href": final_row["href"]}
    if not final_row["ready"]:
        return {"text": "Finish the final exam", "label": "Open the final exam", "href": final_row["href"]}
    return {
        "text": "Everything is ready. Review the course, then publish it",
        "label": "Review and publish",
        "href": reverse("course-review", args=[version.pk]),
        "publish": True,
    }


def level_range(version):
    """"Beginner → Advanced" from the levels of the version's courses."""
    ladder = [code for code, _label in Programme.Difficulty.ladder_choices()]
    labels = dict(Programme.Difficulty.choices)
    used = sorted({course.difficulty for course in version.courses.all() if course.difficulty in ladder}, key=ladder.index)
    if not used:
        return ""
    if len(used) == 1:
        return labels[used[0]]
    return f"{labels[used[0]]} → {labels[used[-1]]}"
