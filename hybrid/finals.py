"""Module and course finals for learners (2026-12-03).

A final has a simulator task part (one version drawn per learner from the
pool, marked like a lesson assessment) and a question part (a random set of
the bank's multiple-choice questions, in random order). With both parts the
score is the average of the two.

Gating: a module final opens once every lesson of its module is complete; a
later module opens only once each earlier module's final is passed. The
course final opens once every module is complete and every module final
passed. The course final allows ``max_attempts`` tries; after that many
fails the learner is locked until their instructor gives another attempt.
"""
import random
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone

from . import assessments
from .models import FinalAssessment, FinalAttempt, FinalGrant


def final_label(final):
    if final.kind == FinalAssessment.Kind.COURSE:
        return "Course final"
    modules = list(final.module.course.hybrid_modules.order_by("order", "title").values_list("pk", flat=True))
    number = modules.index(final.module_id) + 1 if final.module_id in modules else final.module.order
    return f"Module {number} final"


def ready_versions(final):
    return [version for version in final.versions.all() if not version.issues()]


def answerable_questions(final):
    return [question for question in final.questions.order_by("order", "id") if question.answerable()]


def has_content(final):
    return bool(final) and bool(ready_versions(final) or answerable_questions(final))


def final_of(owner):
    """The module's or course's final when it has something to take."""
    final = getattr(owner, "final", None)
    return final if has_content(final) else None


def has_passed(enrolment, final):
    return FinalAttempt.objects.filter(enrolment=enrolment, final=final, passed=True).exists()


def _published_modules(course):
    return list(course.hybrid_modules.filter(is_published=True).order_by("order", "title"))


def module_unlocked(enrolment, module):
    """Whether the module's lessons are open: every earlier module's final,
    where it has one, is passed."""
    for earlier in _published_modules(module.course):
        if earlier.pk == module.pk:
            return True
        final = final_of(earlier)
        if final is not None and not has_passed(enrolment, final):
            return False
    return True


def final_open(enrolment, final):
    """Whether the learner may take the final now."""
    from . import services

    if final.kind == FinalAssessment.Kind.MODULE:
        return module_unlocked(enrolment, final.module) and services.module_complete(enrolment, final.module)
    for module in _published_modules(final.course):
        if not services.module_complete(enrolment, module):
            return False
        module_final = final_of(module)
        if module_final is not None and not has_passed(enrolment, module_final):
            return False
    return True


def failed_tries(enrolment, final):
    return FinalAttempt.objects.filter(
        enrolment=enrolment, final=final, submitted_at__isnull=False, passed=False,
    ).count()


def granted_tries(enrolment, final):
    return FinalGrant.objects.filter(enrolment=enrolment, final=final).count()


def tries_left(enrolment, final):
    """How many tries the learner has left; None when unlimited. Each try an
    instructor grants after a review adds one."""
    if final.max_attempts is None:
        return None
    allowed = final.max_attempts + granted_tries(enrolment, final)
    return max(0, allowed - failed_tries(enrolment, final))


def latest_grant(enrolment, final):
    return FinalGrant.objects.filter(enrolment=enrolment, final=final).order_by("-granted_at").first()


def grant(enrolment, final, instructor, note=""):
    """Give a locked learner one more try and tell them."""
    from accounts.models import Notification
    from django.urls import reverse

    given = FinalGrant.objects.create(enrolment=enrolment, final=final, granted_by=instructor, note=note.strip())
    course = final.owner_course()
    Notification.objects.create(
        recipient=enrolment.student,
        title=f"You have another try at the {final_label(final).lower()}",
        body=(f"Your instructor reviewed your work in {course.title}." + (f" Their note: {given.note}" if given.note else "")),
        url=reverse("hybrid-final", args=[final.pk]),
    )
    return given


def locked(enrolment, final):
    """Out of tries without a pass: the instructor must review first."""
    left = tries_left(enrolment, final)
    return left == 0 and not has_passed(enrolment, final)


def open_attempt(enrolment, final):
    return FinalAttempt.objects.filter(enrolment=enrolment, final=final, submitted_at__isnull=True).first()


def _draw_version(enrolment, final):
    versions = ready_versions(final)
    if not versions:
        return None
    had = list(
        FinalAttempt.objects.filter(enrolment=enrolment, final=final)
        .order_by("-started_at").values_list("version_id", flat=True)
    )
    fresh = [version for version in versions if version.pk not in had]
    if fresh:
        return random.choice(fresh)
    others = [version for version in versions if not had or version.pk != had[0]]
    return random.choice(others or versions)


def _draw_questions(final):
    bank = answerable_questions(final)
    count = min(final.question_count or len(bank), len(bank))
    return [str(question.pk) for question in random.sample(bank, count)]


def start(enrolment, final):
    """The learner's open run of the final, or a new one with its task
    version and questions drawn and its clock started."""
    current = open_attempt(enrolment, final)
    if current is not None:
        return current
    now = timezone.now()
    try:
        with transaction.atomic():
            return FinalAttempt.objects.create(
                enrolment=enrolment, final=final, version=_draw_version(enrolment, final),
                question_ids=_draw_questions(final),
                started_at=now, deadline=now + timedelta(minutes=final.time_limit_minutes),
            )
    except IntegrityError:
        return open_attempt(enrolment, final)


def questions_for(attempt):
    """The run's questions in the order the learner sees them."""
    by_id = {str(question.pk): question for question in attempt.final.questions.all()}
    return [by_id[question_id] for question_id in attempt.question_ids if question_id in by_id]


def save_answers(attempt, posted):
    """Keep the learner's chosen answers while the run is open. The row is
    locked and read afresh, so two saves at once never lose an answer."""
    with transaction.atomic():
        current = FinalAttempt.objects.select_for_update().get(pk=attempt.pk)
        if current.submitted_at is not None:
            return
        answers = dict(current.answers)
        for question in questions_for(current):
            value = posted.get(f"q-{question.pk}")
            if value is not None and str(value).isdigit():
                answers[str(question.pk)] = int(value)
        current.answers = answers
        current.save(update_fields=("answers",))
    attempt.answers = answers


def mark(attempt, timed_out=False):
    """Mark both parts and close the run. With both parts the score is their
    average, so neither outweighs the other because of its size."""
    if attempt.submitted_at is not None:
        return attempt
    parts = []
    if attempt.version is not None:
        lines = assessments.mark_checks(attempt.enrolment.student, attempt.version.checks, attempt.started_at)
        attempt.result = lines
        attempt.task_score = assessments.score_of(lines)
        parts.append(attempt.task_score)
    questions = questions_for(attempt)
    if questions:
        marked = []
        for question in questions:
            chosen = attempt.answers.get(str(question.pk))
            marked.append({"id": str(question.pk), "chosen": chosen, "ok": chosen == question.answer_index})
        attempt.question_result = marked
        attempt.question_score = round(100 * sum(1 for item in marked if item["ok"]) / len(marked))
        parts.append(attempt.question_score)
    attempt.score = round(sum(parts) / len(parts)) if parts else 0
    attempt.passed = attempt.score >= attempt.final.pass_mark
    attempt.timed_out = timed_out
    attempt.submitted_at = timezone.now()
    attempt.save(update_fields=(
        "result", "task_score", "question_result", "question_score", "score", "passed", "timed_out", "submitted_at",
    ))
    return attempt


def close_if_overdue(attempt):
    if attempt.submitted_at is None and timezone.now() >= attempt.deadline:
        mark(attempt, timed_out=True)
    return attempt


def summary(enrolment, final):
    """The learner's standing in one final, for the course overview."""
    attempts = list(FinalAttempt.objects.filter(enrolment=enrolment, final=final).order_by("started_at"))
    for attempt in attempts:
        close_if_overdue(attempt)
    done = [attempt for attempt in attempts if attempt.submitted_at is not None]
    return {
        "final": final,
        "label": final_label(final),
        "open": next((attempt for attempt in attempts if attempt.submitted_at is None), None),
        "latest": done[-1] if done else None,
        "passed": any(attempt.passed for attempt in done),
        "best": max((attempt.score or 0 for attempt in done), default=None),
        "tries": len(done),
        "tries_left": tries_left(enrolment, final),
        "locked": locked(enrolment, final),
        "grant": latest_grant(enrolment, final),
        "available": final_open(enrolment, final),
        "has_task": bool(ready_versions(final)),
        "question_count": len(_draw_questions(final)) if answerable_questions(final) else 0,
    }
