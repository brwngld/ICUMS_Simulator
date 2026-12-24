"""Student-facing Theory & Practical views."""
import json
import re

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import NoReverseMatch, reverse
from django.utils.html import strip_tags
from django.utils import timezone
from django.utils.html import escape
from django.views.decorators.http import require_POST

from core.admin_dashboard import render_student_page
from onboarding.services import needs_disclaimer_acceptance
from scenarios.bindings import VERIFY_RECORDS

from . import assessments as assessment_services
from . import finals as final_services
from . import attribution as attribution_services
from . import journey_services, journey_verification
from . import services
from . import updates as update_services
from . import verification
from .models import (
    AssessmentAttempt,
    CommonError,
    FinalAssessment,
    FinalAttempt,
    LessonAssessment,
    HybridCourse,
    HybridLesson,
    JourneyAttempt,
    JourneyRecordRole,
    JourneyStep,
    LessonAttempt,
    PracticalJourney,
    VerificationCondition,
)
from .publishing import learner_edition_progress


def _role_rows(attempt, roles, rows, review_mode):
    """One record role as a learner sees it: what it holds, what it is still
    waiting for, and which of the learner's records may be confirmed for it.

    ``roles`` is the caller's selection — every required role of the journey on
    the journey page, the roles bound to one step's checks in a workspace card —
    and ``rows`` is that journey's step reading, which the caller already has, so
    naming a role never re-evaluates the journey. Each role's freshness floor is
    the opening moment of the step its check lives on: the same floor the check
    reads, so a record the picker lists as current is a record the check measures
    the same way. Instructor review renders the same rows with no choices.
    """
    by_step = {row["step"].pk: row for row in rows}
    window_by_step = {}
    out = []
    for role in roles:
        binding = role.condition_bindings.select_related("condition__step").first()
        step_row = by_step.get(binding.condition.step_id) if binding else None
        if step_row is None or step_row["lesson_attempt"] is None:
            window_start = attempt.started_at
        else:
            window_start = window_by_step.setdefault(
                step_row["step"].pk,
                max(attempt.started_at, verification.opened_at(step_row["lesson_attempt"], step_row["step"])),
            )
        satisfied, message = journey_services.role_satisfied(attempt, role)
        association = journey_services.active_record(attempt, role)
        step_verified = bool(step_row and step_row["verified"])
        if step_verified and satisfied:
            row_state = "verified"
            state_label = "Practical step verified"
        elif association and satisfied:
            row_state = "attributed"
            state_label = "Record attributed but not yet verified"
        elif association:
            row_state = "ineligible"
            state_label = "Record no longer eligible"
        else:
            row_state = "empty"
            state_label = "No record attributed"
        out.append({
            "role": role,
            "record_type_label": VERIFY_RECORDS[role.record_kind][1],
            "satisfied": satisfied,
            "message": message,
            "association": association,
            "step_verified": step_verified,
            "state": row_state,
            "state_label": state_label,
            "eligible": (
                [] if review_mode
                else attribution_services.attributable_rows(attempt, role, window_start=window_start)
            ),
            "can_attribute": (
                attempt.status == JourneyAttempt.Status.IN_PROGRESS and not review_mode
            ),
        })
    return out


def _lesson_journeys(lesson):
    """The journey each of this lesson's practical steps runs inside, keyed by
    step id.

    A step no journey has claimed stays an ordinary lesson step: the workspace
    gives it no record confirmation and the lesson engine keeps checking it
    against the learner's own records, exactly as it always has.
    """
    return {
        assignment.step_id: assignment.journey
        for assignment in JourneyStep.objects.filter(step__lesson=lesson).select_related("journey")
    }


def lesson_workspace_context(lesson, attempt=None, review_mode=False):
    """Everything the workspace template needs to render one lesson.

    Shared by the student workspace (published content, enrolment-scoped)
    and the instructor preview (draft content) so the two can never drift.
    The attempt snapshot is what lets the browser resume exactly where the
    server says the learner stands; the preview passes no attempt, which puts
    the workspace's step controls into their inert preview mode.

    A step the curriculum assigns to a journey is worked *inside* that journey,
    so opening the lesson opens the journey attempt too: ``started_at`` is the
    floor of the record-creation window, and a record the learner makes after
    reading the task only counts if the attempt already exists. Review mode
    renders the same page without writing anything.
    """
    journey_by_step = _lesson_journeys(lesson) if attempt is not None else {}
    journeys = {journey.pk: journey for journey in journey_by_step.values()}
    journey_attempts = {}
    if journeys and not review_mode:
        journey_attempts = {
            pk: journey_services.get_or_create_attempt(attempt.enrolment, journey)
            for pk, journey in journeys.items()
        }
    rows_by_journey = {
        pk: journey_services.journey_step_rows(journey_attempt)
        for pk, journey_attempt in journey_attempts.items()
    }
    steps = list(lesson.practical_steps.order_by("order", "id").prefetch_related("conditions"))
    step_views = []
    guide_steps = []
    for index, step in enumerate(steps):
        journey = journey_by_step.get(step.pk)
        journey_attempt = journey_attempts.get(journey.pk) if journey else None
        screen_label = step.screen_label()
        group = f"{screen_label} › {step.section}" if step.section else screen_label
        kinds = {condition.kind for condition in step.conditions.all()}
        step_views.append({
            "index": index,
            "number": index + 1,
            "step": step,
            "screen_label": screen_label,
            "group": group,
            "new_group": not step_views or step_views[-1]["group"] != group,
            "journey": journey,
            "role_rows": [] if journey_attempt is None else _role_rows(
                journey_attempt,
                JourneyRecordRole.objects.filter(
                    journey=journey, condition_bindings__condition__step=step,
                ).distinct().order_by("order", "id"),
                rows_by_journey[journey.pk],
                review_mode,
            ),
        })
        # What the page's guide needs to highlight and check the step inside
        # the simulator. Field steps are checked there, in the learner's own
        # browser; a saved record is checked on the server.
        guide_steps.append({
            "index": index,
            "group": group,
            "screen": step.screen,
            "screen_label": screen_label,
            "screen_url": _screen_url(step.screen),
            "screen_path": _screen_path(step.screen),
            "action": step.action,
            "target": step.target,
            "value": step.value,
            "server_check": bool(kinds - {VerificationCondition.Kind.SCREEN_OPENED}),
            "opens_screen": VerificationCondition.Kind.SCREEN_OPENED in kinds,
        })
    # The pane frames the real simulator, the whole page. The learner drives
    # it; the guide highlights the field each step is about.
    is_guided = lesson.kind == HybridLesson.Kind.GUIDED_MATERIAL_STUDY
    frame_url = reverse("simulator-portal")
    modules = list(lesson.module.course.hybrid_modules.order_by("order", "title").values_list("pk", flat=True))
    context = {
        "title": lesson.title,
        "lesson": lesson,
        "theory": lesson.theory if (strip_tags(lesson.theory or "").strip() or "<img" in (lesson.theory or "")) else "",
        "module_number": modules.index(lesson.module_id) + 1 if lesson.module_id in modules else None,
        "step_views": step_views,
        "guide_steps": guide_steps,
        "guide_errors": CommonError.for_guide(),
        "frame_url": frame_url,
        "is_guided": is_guided,
        "materials": list(lesson.materials.order_by("order", "id")) if is_guided else [],
        "knowledge_checks": list(lesson.knowledge_checks.order_by("order", "id")) if is_guided else [],
        "attempt": None,
        "complete": False,
        "next_url": None,
        "review_mode": review_mode,
        "roadmap_url": reverse("hybrid-roadmap"),
        "assessments": assessment_services.summaries(attempt.enrolment if attempt is not None else None, lesson),
        "practical_done": False,
        "pass_mark": AssessmentAttempt.PASS_MARK,
    }
    if attempt is not None:
        context["practical_done"] = assessment_services.practical_done(attempt.enrolment, lesson)
        snapshot = verification.attempt_snapshot(attempt)
        # Practice mode: a repeat of an already-completed lesson. Check my work
        # behaves exactly as on the first pass — same engine, same messages,
        # same evidence — but the steps never lock, so the learner can walk
        # the guide freely and practise what they want.
        snapshot["practice"] = services.is_practice_attempt(attempt)
        context["attempt"] = snapshot
        context["complete"] = attempt.completed_at is not None
        states = services.module_lesson_states_multi(attempt.enrolment, lesson.module.course)
        position = next((i for i, state in enumerate(states) if state["lesson"].pk == lesson.pk), None)
        if position is not None and position + 1 < len(states):
            context["next_url"] = states[position + 1]["url"]
        # Practical lessons are training: a completed attempt can be repeated
        # with a fresh one. Journey-bound steps are worked inside their
        # journey's own lifecycle, so the repeat action is offered only where
        # the legacy engine owns every step.
        context["can_practise_again"] = (
            attempt.completed_at is not None and not journey_by_step and not review_mode
        )
    return context


def _screen_url(route):
    """The address of a step's screen, when it is one the learner can open
    directly (a record's own screen needs the record, so it has none)."""
    if not route:
        return ""
    try:
        return reverse(route)
    except NoReverseMatch:
        return ""


def _screen_path(route):
    """For a record's own screen (its address holds the record's id), a
    pattern the guide matches the frame's address against, so a step on that
    screen is recognised for any record (2026-12-04)."""
    if not route or _screen_url(route):
        return ""
    # A Simple Amendment's address holds two ids, the BOE's and its own.
    for args in ([907153], [907153, 907153]):
        try:
            sample = reverse(route, args=args)
        except NoReverseMatch:
            continue
        return "^" + r"\d+".join(re.escape(part) for part in sample.split("907153")) + "$"
    return ""


def _edition_lesson(enrolment, lesson_id):
    """The published lesson of the learner's own edition, sequencing applied.

    A lesson of another programme version — or an unpublished one — is a
    plain 404; a lesson whose module predecessor is incomplete is refused
    outright, so direct URLs cannot bypass the required order (D7).
    """
    lesson = get_object_or_404(
        HybridLesson.objects.filter(
            is_published=True,
            module__is_published=True,
            module__course__is_published=True,
            module__course__programme_version=enrolment.programme_version,
        ).select_related("module__course__programme_version"),
        pk=lesson_id,
    )
    if not services.lesson_is_unlocked(enrolment, lesson):
        raise PermissionDenied("Finish the previous lesson before opening this one.")
    return lesson


@login_required
def roadmap(request):
    """The Theory & Practical Course Overview: the student learning portal.

    Reuses the approved theory Course Overview design (Clear Desk)
    over the hybrid curriculum — Programme → Course → Module → Lesson, with
    per-course progress, completion and the lesson the learner should open
    next. Completion and lock states come from the learner's own attempts.
    """
    if needs_disclaimer_acceptance(request.user):
        return redirect("disclaimer")
    enrolment = services.enrolment_for_request(request)
    programme = enrolment.programme_version.programme
    course_rows = []
    module_total = 0
    lesson_total = 0
    for course in HybridCourse.objects.filter(
        programme_version=enrolment.programme_version, is_published=True,
    ).order_by("order", "title"):
        module_rows = []
        course_completed = 0
        course_lessons = 0
        for module in course.hybrid_modules.filter(is_published=True).order_by("order", "title"):
            states = services.module_lesson_states(enrolment, module)
            completed_count = sum(1 for state in states if state["complete"])
            module_final = final_services.final_of(module)
            module_rows.append({
                "module": module,
                "final": final_services.summary(enrolment, module_final) if module_final else None,
                "lessons": states,
                "complete": services.module_complete(enrolment, module),
                "completed_count": completed_count,
                "lesson_count": len(states),
            })
            module_total += 1
            course_completed += completed_count
            course_lessons += len(states)
        course_final = final_services.final_of(course)
        course_rows.append({
            "course": course,
            "final": final_services.summary(enrolment, course_final) if course_final else None,
            "modules": module_rows,
            "completed_count": course_completed,
            "lesson_count": course_lessons,
        })
        lesson_total += course_lessons
    counts = services.edition_lesson_counts(enrolment, enrolment.programme_version)
    next_state = services.next_lesson_for(enrolment, enrolment.programme_version)
    percentage = round(counts["completed"] / counts["total"] * 100) if counts["total"] else 0
    journeys = []
    for journey in PracticalJourney.objects.filter(
        programme_version=enrolment.programme_version,
        course__is_published=True,
    ).order_by("course__order", "order", "title"):
        attempt = JourneyAttempt.objects.filter(enrolment=enrolment, journey=journey).first()
        rows = journey_services.journey_step_rows(attempt) if attempt else None
        journeys.append({
            "journey": journey,
            "attempt_exists": attempt is not None,
            "complete": attempt is not None and attempt.completed_at is not None,
            # Before an attempt exists there are no rows to count, and the card
            # still has to name the journey's size: the assigned steps are the
            # total, and the learner is standing at the first one. Once every
            # step is satisfied the learner is still read as standing on the
            # last one — the journey card says "Journey complete" only when the
            # whole journey has actually closed, and the two must not disagree.
            "current_position": (
                min(sum(1 for row in rows if row["satisfied"]) + 1, len(rows)) if rows else 1
            ),
            "position_total": (len(rows) if rows else journey.step_assignments.count()),
        })
    # A final that is due comes before any later lesson.
    next_final = None
    for row in course_rows:
        for item in [module_row["final"] for module_row in row["modules"]] + [row["final"]]:
            if item and item["available"] and not item["passed"] and not item["locked"]:
                next_final = item
                break
        if next_final:
            break
    if next_final and next_state and next_final["final"].owner_course().order > next_state["course"].order:
        next_final = None
    all_finals = [item for row in course_rows for item in [m["final"] for m in row["modules"]] + [row["final"]] if item]
    finals_pending = any(not item["passed"] for item in all_finals)
    locked_final = next((item for item in all_finals if item["locked"]), None)
    return render_student_page(request, "hybrid/roadmap.html", {
        "title": "Course Overview",
        "course_updates": update_services.notices_for(enrolment),
        "next_final": next_final,
        "finals_pending": finals_pending,
        "locked_final": locked_final,
        "programme": programme,
        "courses": course_rows,
        "module_total": module_total,
        "lesson_total": lesson_total,
        "completed": counts["completed"],
        "total": counts["total"],
        "lesson_counts": counts,
        "course_percentage": percentage,
        "next_state": next_state,
        "journeys": journeys,
    })


@login_required
def lesson_theory(request, lesson_id):
    """The standalone theory page for one lesson.

    The student reads the theory, acknowledges it, then starts the practical.
    A 'Start the practical' button appears once the theory is acknowledged
    (or immediately if it was already acknowledged on a prior visit)."""
    if needs_disclaimer_acceptance(request.user):
        return redirect("disclaimer")
    enrolment = services.enrolment_for_request(request)
    lesson = _edition_lesson(enrolment, lesson_id)
    attempt = services.get_or_create_attempt(enrolment, lesson)
    review_mode = bool(request.session.get("simulator_review_user_id"))
    return render_student_page(request, "hybrid/theory.html", {
        "title": f"{lesson.title} · Theory",
        "lesson": lesson,
        "theory": lesson.theory,
        "attempt": {"id": str(attempt.pk), "theory_acknowledged": attempt.theory_acknowledged_at is not None} if attempt and not review_mode else None,
        "review_mode": review_mode,
    })


@login_required
def workspace(request, lesson_id):
    """The two-panel Theory & Practical workspace for one lesson.

    The left panel is the lesson's own reading and practical journey; the
    right panel frames the real simulator (same-origin, the whole page,
    chrome and navigation included). Opening the lesson resumes the learner's
    open attempt; a completed lesson reopens as review, with an explicit
    Practise Again action — the workspace never restarts anything implicitly.
    """
    if needs_disclaimer_acceptance(request.user):
        return redirect("disclaimer")
    enrolment = services.enrolment_for_request(request)
    lesson = _edition_lesson(enrolment, lesson_id)
    attempt = services.get_or_create_attempt(enrolment, lesson)
    review_mode = bool(request.session.get("simulator_review_user_id"))

    # Bind the browser to an open practice run so the simulator's own save and
    # submit routes land in the attempt's scratch scope; clear it the moment
    # this page is anything else, so ordinary simulator work stays ordinary.
    from scenarios.practice_ucr import PRACTICE_ACTIVE_KEY

    if not review_mode and attempt.completed_at is None and services.is_practice_attempt(attempt):
        request.session[PRACTICE_ACTIVE_KEY] = str(attempt.pk)
    else:
        request.session.pop(PRACTICE_ACTIVE_KEY, None)
    if lesson.kind == HybridLesson.Kind.GUIDED_MATERIAL_STUDY:
        return render_student_page(
            request,
            "hybrid/theory_workspace.html",
            theory_lesson_context(lesson, attempt, enrolment=enrolment, review_mode=review_mode),
        )
    return render_student_page(
        request,
        "hybrid/workspace.html",
        lesson_workspace_context(lesson, attempt, review_mode=review_mode),
    )


#: A Theory lesson's knowledge check is passed at this score (per cent).
CHECK_PASS_MARK = 70

_IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".webp")


def _attachment_view(material):
    name = material.name()
    lower = name.lower()
    kind = "pdf" if lower.endswith(".pdf") else "image" if lower.endswith(_IMAGE_SUFFIXES) else "file"
    return {"material": material, "name": name, "kind": kind, "url": material.file.url}


def theory_lesson_context(lesson, attempt=None, enrolment=None, review_mode=False):
    """Everything the Theory lesson page renders: the reading, what sits
    beside it, the knowledge check with the learner's latest try, and where
    to go next. Shared with the instructor preview (no attempt, writes
    nothing)."""
    checks = verification.answerable_checks(lesson)
    result = (attempt.check_result if attempt is not None else {}) or {}
    answers = result.get("answers", {})
    wrong = set(result.get("wrong", []))
    questions = []
    for number, check in enumerate(checks, start=1):
        chosen = answers.get(str(check.pk))
        questions.append({
            "check": check,
            "number": number,
            "options": [(index, text) for index, text in enumerate(check.options or []) if str(text).strip()],
            "chosen": chosen,
            "state": "" if chosen is None else ("wrong" if str(check.pk) in wrong else "right"),
        })
    next_url = None
    module_number = None
    if enrolment is not None:
        states = services.module_lesson_states_multi(enrolment, lesson.module.course)
        index = next((i for i, state in enumerate(states) if state["lesson"].pk == lesson.pk), None)
        if index is not None and index + 1 < len(states):
            next_url = states[index + 1]["url"]
    modules = list(lesson.module.course.hybrid_modules.order_by("order", "title").values_list("pk", flat=True))
    if lesson.module_id in modules:
        module_number = modules.index(lesson.module_id) + 1
    complete = attempt is not None and attempt.completed_at is not None
    return {
        "title": lesson.title,
        "lesson": lesson,
        # An editor left empty saves "<p></p>": show the not-written note instead.
        "theory": lesson.theory if (strip_tags(lesson.theory or "").strip() or "<img" in (lesson.theory or "")) else "",
        "module_number": module_number,
        "show_simulator": lesson.side_panel == HybridLesson.SidePanel.SIMULATOR,
        "attachments": [_attachment_view(material) for material in lesson.materials.order_by("order", "id")],
        "frame_url": reverse("simulator-portal"),
        "questions": questions,
        "pass_mark": CHECK_PASS_MARK,
        "result": result,
        # The banner speaks about the latest try; the lesson stays complete
        # once any try has passed.
        "passed": bool(result) and result.get("score", 0) >= CHECK_PASS_MARK,
        "complete": complete,
        "next_url": next_url,
        "attempt": attempt,
        "review_mode": review_mode,
        "roadmap_url": reverse("hybrid-roadmap"),
    }


@login_required
@require_POST
@transaction.atomic
def theory_submit(request, lesson_id):
    """Finish a Theory lesson: Mark as read, or submit the knowledge check.

    With no questions the lesson completes once read. With questions, the
    answers are marked on the server; the lesson completes when the score
    reaches the pass mark, and any number of tries is allowed. The latest try
    is kept so the page can show which questions were wrong.
    """
    if needs_disclaimer_acceptance(request.user):
        return redirect("disclaimer")
    enrolment = services.enrolment_for_request(request)
    lesson = _edition_lesson(enrolment, lesson_id)
    if lesson.kind != HybridLesson.Kind.GUIDED_MATERIAL_STUDY or request.session.get("simulator_review_user_id"):
        raise PermissionDenied("This lesson is not finished this way.")
    attempt = services.get_or_create_attempt(enrolment, lesson)
    now = timezone.now()
    if attempt.theory_acknowledged_at is None:
        attempt.theory_acknowledged_at = now
    checks = verification.answerable_checks(lesson)
    if checks:
        answers, wrong = {}, []
        for check in checks:
            raw = request.POST.get(f"q-{check.pk}", "")
            chosen = int(raw) if raw.isdigit() else None
            if chosen is not None:
                answers[str(check.pk)] = chosen
            if chosen != check.answer_index:
                wrong.append(str(check.pk))
        score = round((len(checks) - len(wrong)) * 100 / len(checks))
        tries = int((attempt.check_result or {}).get("tries", 0)) + 1
        attempt.check_result = {"score": score, "answers": answers, "wrong": wrong, "tries": tries}
        if score >= CHECK_PASS_MARK and attempt.checks_passed_at is None:
            attempt.checks_passed_at = now
    attempt.save()
    verification.refresh_completion(attempt)
    return redirect(f"{reverse('hybrid-workspace', args=[lesson.pk])}#finish")


@login_required
@require_POST
def practise_again(request, lesson_id):
    """Start a fresh practice attempt on a completed lesson.

    Training lessons may be repeated: the previous attempt and its evidence
    are untouched, course progression still reads them, and the new attempt
    begins at the first step with its own verification state. Refused while
    an open attempt exists (the database constraint agrees), for journey-bound
    lessons (their steps live in the journey's own lifecycle), and for lessons
    the learner's sequencing has not unlocked.
    """
    if needs_disclaimer_acceptance(request.user):
        return redirect("disclaimer")
    enrolment = services.enrolment_for_request(request)
    lesson = _edition_lesson(enrolment, lesson_id)
    if _lesson_journeys(lesson):
        raise PermissionDenied("This lesson's steps are worked inside a Practical Workflow.")
    services.start_practice_attempt(enrolment, lesson)
    return redirect("hybrid-workspace", lesson_id=lesson.pk)


def _attempt_and_step(request, attempt_id, step_index):
    """Owner-scoped attempt + the step at the requested position."""
    attempt = LessonAttempt.objects.filter(pk=attempt_id, enrolment__student=request.user).first()
    if attempt is None:
        return None, None, JsonResponse({"ok": False, "error": "No such attempt."}, status=404)
    steps = list(attempt.lesson.practical_steps.order_by("order", "id"))
    if not 0 <= step_index < len(steps):
        return attempt, None, JsonResponse({"ok": False, "error": "No such step."}, status=404)
    return attempt, steps[step_index], None


def _dispose_if_practice_run_complete(request, attempt):
    """A practice run's scratch records live only as long as the run.

    The moment the attempt completes, its records are thrown away (the
    verified-step history stays), and the browser's practice binding is
    cleared so ordinary simulator work resumes being ordinary."""
    attempt.refresh_from_db(fields=("completed_at",))
    if attempt.completed_at is None or not services.is_practice_attempt(attempt):
        return
    from scenarios.practice_ucr import clear_practice_binding

    services.dispose_practice_records(attempt)
    clear_practice_binding(request)


@login_required
@require_POST
def step_open(request, attempt_id, step_index):
    """Record the learner entering a step: the freshness bound for every
    saved-record condition is taken from this moment."""
    attempt, step, error = _attempt_and_step(request, attempt_id, step_index)
    if error:
        return error
    try:
        verification.record_open(attempt, step)
    except verification.JourneyOpeningError as exc:
        return JsonResponse({"ok": False, "error": exc.message, "code": exc.code}, status=403)
    # A condition-free step is satisfied by being opened, so entering it can be
    # the last thing a lesson was waiting for.
    verification.refresh_completion(attempt)
    return JsonResponse({"ok": True})


@login_required
@require_POST
def step_check(request, attempt_id, step_index):
    """Run the step's conditions entirely server-side; a pass writes the
    durable verified stamp and may complete the lesson.

    A step assigned to a journey is checked by the exact-record journey
    engine, which re-resolves the step's evidence under its locks, records the
    immutable evidence rows and refreshes both completion signals in the same
    transaction. Anything else keeps the legacy owner-wide engine unchanged.
    """
    attempt, step, error = _attempt_and_step(request, attempt_id, step_index)
    if error:
        return error
    try:
        result = journey_verification.verify_journey_step(request.user, attempt, step)
    except journey_verification.JourneyVerificationPending as exc:
        return JsonResponse({"ok": False, "error": exc.message, "code": exc.code}, status=409)
    except journey_verification.JourneyVerificationResolutionError as exc:
        return JsonResponse({"ok": False, "error": exc.message, "code": exc.code}, status=403)
    if result is None:
        result = verification.verify_step(attempt, step)
        if result["passed"]:
            attempt.current_step = step
            attempt.save(update_fields=("current_step",))
        result["lesson_complete"] = verification.refresh_completion(attempt)
    _dispose_if_practice_run_complete(request, attempt)
    return JsonResponse(result)


def _advance_journey(lesson_attempt, step):
    """Return (allowed, moved, message), or None for an unassigned step."""
    assignment = JourneyStep.objects.filter(step=step).select_related("journey").first()
    if assignment is None:
        return None
    journey_attempt = JourneyAttempt.objects.select_for_update().filter(
        enrolment=lesson_attempt.enrolment, journey=assignment.journey,
    ).first()
    if journey_attempt is None:
        return False, False, "No journey attempt is available for this learner."
    current = journey_attempt.current_journey_step
    if current is None or current.journey_id != assignment.journey_id:
        return False, False, "This journey step is not currently available."
    if current.journey_order > assignment.journey_order:
        return True, False, ""
    if current.pk != assignment.pk:
        return False, False, "This journey step is not currently available."
    _locked, moved, message = journey_services.journey_advance(journey_attempt)
    has_successor = JourneyStep.objects.filter(
        journey=assignment.journey, journey_order__gt=assignment.journey_order,
    ).exists()
    # Final journey completion can still require later, unassigned lesson steps.
    return moved or not has_successor, moved, message


@login_required
@require_POST
@transaction.atomic
def step_advance(request, attempt_id, step_index):
    """Commit required journey advancement and the lesson position together.

    The satisfaction gate is the guided sequence itself and applies on every
    attempt — first pass or practice repeat alike. Practice mode only marks
    the repeat (the workspace shows it, previous attempts stay preserved);
    it never unlocks anything."""
    attempt, step, error = _attempt_and_step(request, attempt_id, step_index)
    if error:
        return error
    if verification.step_requires_verification(step) and not verification.step_satisfied(attempt, step):
        return JsonResponse(
            {"allowed": False, "message": "This step must pass “Check my work” before the next one opens."},
            status=403,
        )
    journey_result = _advance_journey(attempt, step)
    allowed, moved, message = journey_result if journey_result is not None else (True, False, "")
    if not allowed:
        # The existing workspace renders failure messages as HTML.
        return JsonResponse(
            {"allowed": False, "message": escape(message), "journey_moved": moved, "journey_message": message},
            status=403,
        )
    attempt = LessonAttempt.objects.select_for_update().get(pk=attempt.pk)
    steps = list(attempt.lesson.practical_steps.order_by("order", "id"))
    current_index = next(
        (index for index, item in enumerate(steps) if item.pk == attempt.current_step_id), -1,
    )
    if step_index + 1 < len(steps) and (journey_result is None or current_index <= step_index):
        attempt.current_step = steps[step_index + 1]
        attempt.save(update_fields=("current_step",))
    return JsonResponse({"allowed": True, "journey_moved": moved, "journey_message": message})


@login_required
@require_POST
def acknowledge_theory(request, attempt_id):
    """D5: an explicit theory acknowledgement, required for completion but
    never a gate on reaching the practical journey."""
    attempt = LessonAttempt.objects.filter(pk=attempt_id, enrolment__student=request.user).first()
    if attempt is None:
        return JsonResponse({"ok": False, "error": "No such attempt."}, status=404)
    if attempt.theory_acknowledged_at is None:
        attempt.theory_acknowledged_at = timezone.now()
        attempt.save(update_fields=("theory_acknowledged_at",))
    lesson_complete = verification.refresh_completion(attempt)
    _dispose_if_practice_run_complete(request, attempt)
    return JsonResponse({
        "ok": True,
        "lesson_complete": lesson_complete,
        "practical_done": assessment_services.practical_done(attempt.enrolment, attempt.lesson),
    })


@login_required
@require_POST
def stage_evidence(request, attempt_id):
    """Record a form-progress signal from the simulator iframe.

    The workspace JS watches the iframe for regime selection and section
    completion, and posts here so the attempt carries evidence for those
    stages. This is not learner-creation evidence (the creation ledger is
    untouched) — it is the attempt's own form-progress trail that
    stage-evidence conditions verify against."""
    attempt = LessonAttempt.objects.filter(pk=attempt_id, enrolment__student=request.user).first()
    if attempt is None:
        return JsonResponse({"ok": False, "error": "No such attempt."}, status=404)
    import json as _json
    body = _json.loads(request.body) if request.body else {}
    stage = body.get("stage", "")
    if stage not in ("regime_selected", "sections_completed"):
        return JsonResponse({"ok": False, "error": "Unknown stage."}, status=400)
    evidence = dict(attempt.stage_evidence or {})
    if stage == "regime_selected":
        evidence["regime_selected"] = body.get("value", "")
    elif stage == "sections_completed":
        evidence["sections_completed"] = True
    attempt.stage_evidence = evidence
    attempt.save(update_fields=("stage_evidence",))
    verification.refresh_completion(attempt)
    return JsonResponse({"ok": True})


@login_required
@require_POST
def step_hint(request, attempt_id, step_index):
    """A live hint: check the learner's current state against this step's
    conditions and return what's missing or wrong — not a generic message.

    The workspace JS may include the iframe's current form state so the hint
    can name the specific fields that are still empty."""
    attempt, step, error = _attempt_and_step(request, attempt_id, step_index)
    if error:
        return error
    import json as _json
    form_state = {}
    if request.body:
        try:
            form_state = _json.loads(request.body)
        except (ValueError, TypeError):
            form_state = {}

    hint = verification.build_step_hint(attempt, step, form_state)
    return JsonResponse({"ok": True, "hint": hint})


# --- Student journey page and runtime -------------------------------------------


@login_required
def journey_student(request, journey_id):
    """The learner's view of one published practical journey: canonical step
    order with per-step status, required record roles with live satisfaction,
    resume control, and completion state. Entry creates (or resumes) the
    learner's single journey attempt."""
    journey = get_object_or_404(
        PracticalJourney.objects.select_related("course__programme_version__programme"),
        pk=journey_id,
    )
    if needs_disclaimer_acceptance(request.user):
        return redirect("disclaimer")
    enrolment = services.enrolment_for_request(request)
    if enrolment.programme_version_id != journey.programme_version_id:
        raise PermissionDenied("This journey belongs to a different programme version.")
    attempt = journey_services.get_or_create_attempt(enrolment, journey)
    rows = journey_services.journey_step_rows(attempt)
    review_mode = bool(request.session.get("simulator_review_user_id"))
    role_rows = _role_rows(
        attempt,
        JourneyRecordRole.objects.filter(journey=journey, required=True).order_by("order", "id"),
        rows,
        review_mode,
    )
    attempt.refresh_from_db()
    complete = attempt.completed_at is not None
    current_step = attempt.current_journey_step.step if attempt.current_journey_step_id else None
    for row in rows:
        row["is_current"] = (
            attempt.current_journey_step_id is not None
            and row["assignment"].pk == attempt.current_journey_step_id
        )
    return render_student_page(request, "hybrid/journey_student.html", {
        "title": "Journey · " + journey.title,
        "journey": journey,
        "attempt": attempt,
        "rows": rows,
        "role_rows": role_rows,
        "complete": complete,
        "current_step": current_step,
        "review_mode": review_mode,
    })


@login_required
@require_POST
def journey_advance(request, journey_id):
    """POST-only journey progression: the learner's demonstrated position can
    only move forward, and only when the current step's evidence is complete.
    The service owns the progression ceiling, dependency checks and completion
    evaluation."""
    journey = get_object_or_404(
        PracticalJourney.objects.select_related("course__programme_version__programme"),
        pk=journey_id,
    )
    enrolment = services.enrolment_for_request(request)
    if enrolment.programme_version_id != journey.programme_version_id:
        raise PermissionDenied("This journey belongs to a different programme version.")
    attempt = get_object_or_404(JourneyAttempt, enrolment=enrolment, journey=journey)
    _attempt, moved, message = journey_services.journey_advance(attempt)
    if moved:
        messages.success(request, message)
    else:
        messages.warning(request, message)
    return redirect("hybrid-journey-student", journey_id=journey.pk)


@login_required
def journey_role_eligible(request, journey_id, role_id):
    """The records this learner may confirm for one required record role —
    server-generated only; the request supplies nothing."""
    if request.session.get("simulator_review_user_id"):
        return JsonResponse({"error": "Instructor review is view-only."}, status=403)
    journey = get_object_or_404(
        PracticalJourney.objects.select_related("course__programme_version__programme"),
        pk=journey_id,
    )
    enrolment = services.enrolment_for_request(request)
    if enrolment.programme_version_id != journey.programme_version_id:
        raise PermissionDenied("This journey belongs to a different programme version.")
    attempt = get_object_or_404(JourneyAttempt, enrolment=enrolment, journey=journey)
    role = get_object_or_404(JourneyRecordRole, pk=role_id, journey=journey)
    rows = attribution_services.attributable_rows(attempt, role)
    return JsonResponse({"role_id": str(role.pk), "eligible": rows})


@login_required
@require_POST
def journey_role_attribute(request, journey_id, role_id):
    """Confirm one record for this role — a creation the learner made inside the
    journey, or an existing record the role asks them to reuse. Server-validated
    end to end; a refusal is a controlled JSON error, never a silent one."""
    if request.session.get("simulator_review_user_id"):
        return JsonResponse({"error": "Instructor review is view-only."}, status=403)
    journey = get_object_or_404(
        PracticalJourney.objects.select_related("course__programme_version__programme"),
        pk=journey_id,
    )
    enrolment = services.enrolment_for_request(request)
    if enrolment.programme_version_id != journey.programme_version_id:
        raise PermissionDenied("This journey belongs to a different programme version.")
    attempt = get_object_or_404(JourneyAttempt, enrolment=enrolment, journey=journey)
    role = get_object_or_404(JourneyRecordRole, pk=role_id, journey=journey)
    try:
        payload = json.loads(request.body.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({"error": "The request body is not valid JSON."}, status=400)
    try:
        attribution_services.attribute_record(
            attempt,
            role,
            creation_id=payload.get("creation_id"),
            record_id=payload.get("record_id"),
            student=request.user,
        )
    except attribution_services.AttributionError as exc:
        return JsonResponse({"error": exc.message, "code": exc.code}, status=exc.status)
    except PermissionDenied as exc:
        return JsonResponse({"error": str(exc)}, status=403)
    return JsonResponse({
        "role_id": str(role.pk),
        "attributed": True,
        "message": "Record attributed to this journey role.",
    })


# --- Lesson assessments (2026-12-03) ---------------------------------------------


def _learner_assessment(request, assessment_id):
    """An assessment of a lesson in the learner's own edition, once its
    lesson is open to them."""
    enrolment = services.enrolment_for_request(request)
    assessment = get_object_or_404(LessonAssessment.objects.select_related("lesson"), pk=assessment_id)
    _edition_lesson(enrolment, assessment.lesson_id)
    if assessment not in assessment_services.lesson_assessments(assessment.lesson):
        raise Http404("No such assessment.")
    return enrolment, assessment


@login_required
@require_POST
def assessment_start(request, assessment_id):
    """Start (or go back to) a run of one lesson assessment. It opens once
    the lesson's guided practical is done."""
    enrolment, assessment = _learner_assessment(request, assessment_id)
    if not assessment_services.practical_done(enrolment, assessment.lesson):
        messages.error(request, "Finish the guided practical before the assessments.")
        return redirect(reverse("hybrid-workspace", args=[assessment.lesson_id]) + "#assessments")
    attempt = assessment_services.start(enrolment, assessment)
    return redirect("hybrid-assessment-run", attempt.pk)


def _own_run(request, run_id):
    enrolment = services.enrolment_for_request(request)
    attempt = get_object_or_404(
        AssessmentAttempt.objects.select_related("assessment__lesson__module__course", "version"),
        pk=run_id, enrolment=enrolment,
    )
    return enrolment, attempt


@login_required
def assessment_run(request, run_id):
    """One run of a lesson assessment: the task, its documents and the clock
    beside the simulator while it is open; the result once it is marked."""
    if needs_disclaimer_acceptance(request.user):
        return redirect("disclaimer")
    enrolment, attempt = _own_run(request, run_id)
    assessment_services.close_if_overdue(attempt)
    # Assessment work is ordinary simulator work, never a practice run's scratch.
    from scenarios.practice_ucr import PRACTICE_ACTIVE_KEY

    request.session.pop(PRACTICE_ACTIVE_KEY, None)
    lesson = attempt.assessment.lesson
    number = assessment_services.assessment_number(attempt.assessment)
    rows = assessment_services.summaries(enrolment, lesson)
    following = next((row for row in rows if row["number"] > number and not row["passed"]), None)
    next_url = None
    if attempt.passed and following is None and assessment_services.all_passed(enrolment, lesson):
        states = services.module_lesson_states_multi(enrolment, lesson.module.course)
        position = next((i for i, state in enumerate(states) if state["lesson"].pk == lesson.pk), None)
        if position is not None and position + 1 < len(states):
            next_url = states[position + 1]["url"]
    remaining = max(0, int((attempt.deadline - timezone.now()).total_seconds()))
    return render_student_page(request, "hybrid/assessment_run.html", {
        "title": f"Assessment {number} · {lesson.title}",
        "attempt": attempt,
        "assessment": attempt.assessment,
        "number": number,
        "lesson": lesson,
        "documents": [_attachment_view(document) for document in attempt.version.documents.order_by("order", "id")],
        "frame_url": reverse("simulator-portal"),
        "remaining": remaining,
        "remaining_text": f"{remaining // 3600}:{remaining % 3600 // 60:02d}:{remaining % 60:02d} left" if remaining >= 3600 else f"{remaining // 60}:{remaining % 60:02d} left",
        "pass_mark": AssessmentAttempt.PASS_MARK,
        "wrong": [line for line in attempt.result if not line["ok"]],
        "right": [line for line in attempt.result if line["ok"]],
        "following": following,
        "lesson_complete": LessonAttempt.objects.filter(enrolment=enrolment, lesson=lesson, completed_at__isnull=False).exists(),
        "next_url": next_url,
        "lesson_url": reverse("hybrid-workspace", args=[lesson.pk]),
    })


@login_required
@require_POST
def assessment_submit(request, run_id):
    """Check my work: mark the run against the learner's saved records."""
    _enrolment, attempt = _own_run(request, run_id)
    if attempt.submitted_at is None:
        timed_out = timezone.now() >= attempt.deadline
        assessment_services.mark(attempt, timed_out=timed_out)
    return redirect("hybrid-assessment-run", attempt.pk)


# --- Module and course finals (2026-12-03) -----------------------------------------


def _learner_final(request, final_id):
    """A final of a published module or course in the learner's own edition."""
    enrolment = services.enrolment_for_request(request)
    final = get_object_or_404(
        FinalAssessment.objects.select_related("module__course", "course"), pk=final_id,
    )
    course = final.owner_course()
    if (
        course.programme_version_id != enrolment.programme_version_id or not course.is_published
        or (final.module is not None and not final.module.is_published)
        or not final_services.has_content(final)
    ):
        raise Http404("No such final.")
    return enrolment, final


def _clock(seconds):
    if seconds >= 3600:
        return f"{seconds // 3600}:{seconds % 3600 // 60:02d}:{seconds % 60:02d} left"
    return f"{seconds // 60}:{seconds % 60:02d} left"


@login_required
@require_POST
def update_seen(request, notice_id):
    """Dismiss a course-updated notice on the course overview."""
    from onboarding.services import programme_href

    from .models import CourseUpdateNotice

    notice = get_object_or_404(CourseUpdateNotice, pk=notice_id, enrolment__student=request.user)
    if notice.seen_at is None:
        notice.seen_at = timezone.now()
        notice.save(update_fields=("seen_at",))
    return redirect(programme_href(reverse("hybrid-roadmap"), notice.enrolment))


@login_required
def final_overview(request, final_id):
    """What a final holds, the learner's standing in it, and the way in."""
    if needs_disclaimer_acceptance(request.user):
        return redirect("disclaimer")
    enrolment, final = _learner_final(request, final_id)
    row = final_services.summary(enrolment, final)
    return render_student_page(request, "hybrid/final_overview.html", {
        "title": f"{row['label']} · {final.owner_course().title}",
        "row": row,
        "final": final,
        "course": final.owner_course(),
        "attempts": list(FinalAttempt.objects.filter(enrolment=enrolment, final=final, submitted_at__isnull=False).order_by("-started_at")),
        "roadmap_url": reverse("hybrid-roadmap"),
    })


@login_required
@require_POST
def final_start(request, final_id):
    enrolment, final = _learner_final(request, final_id)
    overview = reverse("hybrid-final", args=[final.pk])
    if final_services.has_passed(enrolment, final) or final_services.locked(enrolment, final):
        return redirect(overview)
    if not final_services.final_open(enrolment, final):
        messages.error(request, "This final opens once everything before it is done.")
        return redirect(overview)
    attempt = final_services.start(enrolment, final)
    return redirect("hybrid-final-run", attempt.pk)


def _own_final_run(request, run_id):
    enrolment = services.enrolment_for_request(request)
    attempt = get_object_or_404(
        FinalAttempt.objects.select_related("final__module__course", "final__course", "version"),
        pk=run_id, enrolment=enrolment,
    )
    return enrolment, attempt


@login_required
def final_run(request, run_id):
    """One run of a final: the task, documents and questions beside the
    simulator while open; the marked result once done."""
    if needs_disclaimer_acceptance(request.user):
        return redirect("disclaimer")
    enrolment, attempt = _own_final_run(request, run_id)
    final_services.close_if_overdue(attempt)
    from scenarios.practice_ucr import PRACTICE_ACTIVE_KEY

    request.session.pop(PRACTICE_ACTIVE_KEY, None)
    final = attempt.final
    questions = final_services.questions_for(attempt)
    marked = {item["id"]: item for item in attempt.question_result}
    question_rows = []
    for number, question in enumerate(questions, start=1):
        chosen = attempt.answers.get(str(question.pk))
        question_rows.append({
            "question": question,
            "number": number,
            "options": [(index, text) for index, text in enumerate(question.options or []) if str(text).strip()],
            "chosen": chosen,
            "ok": marked.get(str(question.pk), {}).get("ok"),
        })
    remaining = max(0, int((attempt.deadline - timezone.now()).total_seconds()))
    label = final_services.final_label(final)
    return render_student_page(request, "hybrid/final_run.html", {
        "title": f"{label} · {final.owner_course().title}",
        "attempt": attempt,
        "final": final,
        "label": label,
        "course": final.owner_course(),
        "documents": [_attachment_view(document) for document in attempt.version.documents.order_by("order", "id")] if attempt.version else [],
        "questions": question_rows,
        "wrong": [line for line in attempt.result if not line["ok"]],
        "right": [line for line in attempt.result if line["ok"]],
        "wrong_questions": [row for row in question_rows if row["ok"] is False],
        "both_parts": attempt.version is not None and bool(questions),
        "frame_url": reverse("simulator-portal"),
        "remaining": remaining,
        "remaining_text": _clock(remaining),
        "row": final_services.summary(enrolment, final),
        "overview_url": reverse("hybrid-final", args=[final.pk]),
        "roadmap_url": reverse("hybrid-roadmap"),
    })


@login_required
@require_POST
def final_answers(request, run_id):
    """Keep the learner's answers as they choose them."""
    _enrolment, attempt = _own_final_run(request, run_id)
    final_services.save_answers(attempt, request.POST)
    return JsonResponse({"ok": attempt.submitted_at is None})


@login_required
@require_POST
def final_submit(request, run_id):
    """Check my work: keep the posted answers, then mark both parts."""
    _enrolment, attempt = _own_final_run(request, run_id)
    if attempt.submitted_at is None:
        final_services.save_answers(attempt, request.POST)
        final_services.mark(attempt, timed_out=timezone.now() >= attempt.deadline)
    return redirect("hybrid-final-run", attempt.pk)

