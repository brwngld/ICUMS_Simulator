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
            "ready": not assessment_issues,
            "issue": assessment_issues[0] if assessment_issues else "",
        }
    practicals = []
    for practical in module.guided_practicals.all():
        complete = practical.states.count() >= 2 and practical.action_definitions.exists()
        practicals.append({
            "kind": "practical",
            "title": practical.scenario.title,
            "href": reverse("practical-edit", args=[practical.pk]),
            "preview": reverse("practical-preview", args=[practical.pk]),
            "meta": "Guided practical",
            "ready": complete,
            "issue": "" if complete else f"Complete the simulated flow for “{practical.scenario.title}”.",
        })
    parts = lessons + practicals + [assessment_row or {"ready": False}]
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
        "practicals": practicals,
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
            "guided_practicals__scenario",
            "guided_practicals__states",
            "guided_practicals__action_definitions",
        ).order_by("order", "title")
    )
    courses = list(version.courses.order_by("order", "title"))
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

    loose = [rows[module.pk] for module in modules if module.course_id is None]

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

    parts = sum(row["parts"] for row in rows.values()) + sum(1 for row in course_rows if not row["modules"]) + 1
    done = sum(row["ready"] for row in rows.values()) + (1 if final_row["ready"] else 0)
    publishable = views._publishable_modules(version)
    blockers = views._publish_blockers(version, publishable)

    return {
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
        "next": _next_step(version, course_rows, loose, rows, modules, final_row),
        "can_publish": not blockers,
        "blockers": blockers,
    }


def _next_step(version, course_rows, loose, rows, modules, final_row):
    """The first thing still to do, walking the page top to bottom."""
    if not course_rows and not modules:
        return {"text": "Add the first course", "label": "Add a course", "dialog": "course-dialog"}
    ordered = [row for course in course_rows for row in ([None] if not course["modules"] else course["modules"])]
    for course in course_rows:
        if not course["modules"]:
            return {
                "text": f"Add a module to “{course['course'].title}”",
                "label": "Add a module",
                "dialog": "module-dialog",
                "course": course["course"].pk,
            }
    for row in [item for item in ordered if item] + loose:
        module = row["module"]
        if not row["lessons"]:
            return {
                "text": f"Add a lesson to “{module.title}”",
                "label": "Add a lesson",
                "href": f"{reverse('module-edit', args=[module.pk])}?tab=lessons&add=lesson",
            }
        for item in row["lessons"] + row["practicals"]:
            if not item["ready"]:
                noun = "lesson" if item["kind"] == "lesson" else "practical"
                return {"text": f"Finish the {noun} “{item['title']}”", "label": f"Open the {noun}", "href": item["href"]}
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
