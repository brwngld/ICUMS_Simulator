from datetime import timedelta
from decimal import Decimal
import random

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from onboarding.models import Enrolment
from progress.models import ModuleProgress, ProgrammeProgress

from .models import Assessment, ResitRequest, TheoryAttempt, TheoryAttemptItem, TheoryResponse

# A few seconds' grace for the last answers already on their way when time runs out.
DEADLINE_GRACE = timedelta(seconds=30)


def draw_questions(assessment, rng=random):
    """The questions one sitting asks (course builder plan, 2026-12-11).

    A module test or final exam asks at most ``assessment.draw_size``
    questions. They are spread across where the questions come from (lessons
    for a module test, modules for a final exam) by taking turns: each source
    gives one question in turn, in random order, until the sitting is full; a
    source that runs out is skipped. Untagged questions form one more source.
    A bank no bigger than the draw is asked in full.
    """
    items = list(assessment.items.select_related("question_version").order_by("order", "id"))
    size = assessment.draw_size
    if size is None or len(items) <= size:
        chosen = [item.question_version for item in items]
        if assessment.randomize_questions or size is not None:
            rng.shuffle(chosen)
        return chosen
    key = (lambda item: item.source_lesson_id) if assessment.assessment_type == Assessment.Type.MODULE else (lambda item: item.source_module_id)
    sources = {}
    for item in items:
        sources.setdefault(key(item), []).append(item.question_version)
    pools = list(sources.values())
    for pool in pools:
        rng.shuffle(pool)
    rng.shuffle(pools)
    chosen = []
    while len(chosen) < size:
        for pool in pools:
            if pool and len(chosen) < size:
                chosen.append(pool.pop())
    rng.shuffle(chosen)
    return chosen


def attempt_window(enrolment, assessment, now=None):
    """Whether the learner may start a new sitting, and if not, why.

    Returns ``(allowed, reason, retry_at)``. Module tests: attempts come in
    rounds of ``maximum_attempts``; after a round with no pass the learner waits
    ``MODULE_RETRY_WAIT_HOURS`` for the next round. Final exams: after
    ``maximum_attempts`` failures, one more attempt per resit the instructor
    allowed.
    """
    now = now or timezone.now()
    limit = assessment.maximum_attempts
    if limit is None:
        return True, "", None
    submitted = list(
        assessment.attempts.filter(enrolment=enrolment, status=TheoryAttempt.Status.SUBMITTED).order_by("submitted_at")
    )
    used = len(submitted)
    if any(attempt.outcome == TheoryAttempt.Outcome.PASS for attempt in submitted):
        # Passed: no waits or resits apply, only the plain limit.
        return used < limit, "", None
    if assessment.assessment_type == Assessment.Type.MODULE:
        if used and used % limit == 0:
            retry_at = submitted[-1].submitted_at + timedelta(hours=Assessment.MODULE_RETRY_WAIT_HOURS)
            if now < retry_at:
                return False, "wait", retry_at
        return True, "", None
    granted = ResitRequest.objects.filter(enrolment=enrolment, assessment=assessment, status=ResitRequest.Status.GRANTED).count()
    if used >= limit + granted:
        return False, "resit", None
    return True, "", None


def attempts_left(enrolment, assessment):
    """Attempts left before the next wait (module test) or resit request
    (final exam), not counting a sitting still in progress; None if unlimited."""
    limit = assessment.maximum_attempts
    if limit is None:
        return None
    used = assessment.attempts.filter(enrolment=enrolment, status=TheoryAttempt.Status.SUBMITTED).count()
    if assessment.assessment_type == Assessment.Type.MODULE:
        allowed, _reason, _retry_at = attempt_window(enrolment, assessment)
        if not allowed:
            return 0
        return limit - (used % limit)
    granted = ResitRequest.objects.filter(enrolment=enrolment, assessment=assessment, status=ResitRequest.Status.GRANTED).count()
    return max(0, limit + granted - used)


def time_is_up(attempt, now=None):
    return attempt.deadline_at is not None and (now or timezone.now()) > attempt.deadline_at + DEADLINE_GRACE


def _locked_attempt(pk):
    """Re-read the attempt under a row lock.

    A save racing a submit — or two of either — must not act on the same
    stale instance: the lock serialises them and the status check each caller
    makes afterwards is answered by the row's current state, not the caller's
    copy (audit SEC-05).
    """
    return TheoryAttempt.objects.select_for_update().get(pk=pk)


@transaction.atomic
def save_attempt_answers(attempt, answers):
    """Persist the learner's current selections without scoring the attempt."""
    # Re-read under lock so a save racing a submit is answered by the row's
    # current state, not the caller's possibly stale copy (audit SEC-05).
    if _locked_attempt(attempt.pk).status != TheoryAttempt.Status.IN_PROGRESS:
        raise ValueError("Only an in-progress attempt can save answers.")
    if time_is_up(attempt):
        return
    items = attempt.items.select_related("question_version").prefetch_related("question_version__options")
    for item in items:
        question = item.question_version
        selected = question.options.filter(pk=answers.get(str(question.pk))).first()
        if selected is None:
            continue
        TheoryResponse.objects.update_or_create(
            attempt=attempt,
            question_version=question,
            defaults={"selected_option": selected, "is_correct": False, "awarded_score": 0},
        )


@transaction.atomic
def get_or_start_attempt(enrolment, assessment):
    # Serialise a student's concurrent starts on their enrolment row: two
    # simultaneous requests would otherwise both pass the in-progress check
    # and collide on the attempt-number unique constraint (a 500 instead of
    # a resumed attempt). Limits, resume behaviour and scoring are unchanged.
    Enrolment.objects.select_for_update().get(pk=enrolment.pk)
    existing = assessment.attempts.filter(enrolment=enrolment, status=TheoryAttempt.Status.IN_PROGRESS).first()
    if existing:
        return existing
    previous_number = assessment.attempts.filter(enrolment=enrolment).aggregate(value=Max("attempt_number"))["value"] or 0
    allowed, _reason, _retry_at = attempt_window(enrolment, assessment)
    if not allowed:
        raise PermissionDenied("No further attempts are available for this assessment.")
    attempt = TheoryAttempt.objects.create(enrolment=enrolment, assessment=assessment, attempt_number=previous_number + 1)
    if assessment.time_limit_minutes:
        attempt.deadline_at = attempt.started_at + timedelta(minutes=assessment.time_limit_minutes)
        attempt.save(update_fields=("deadline_at",))
    question_versions = draw_questions(assessment)
    TheoryAttemptItem.objects.bulk_create(
        TheoryAttemptItem(attempt=attempt, question_version=question, order=index)
        for index, question in enumerate(question_versions, start=1)
    )
    return attempt


@transaction.atomic
def submit_attempt(attempt, answers):
    # Same locked re-read as save: the status verdict comes from the row
    # itself, while scoring keeps updating the instance the caller handed in.
    if _locked_attempt(attempt.pk).status != TheoryAttempt.Status.IN_PROGRESS:
        raise ValueError("Only an in-progress attempt can be submitted.")
    if time_is_up(attempt):
        # Too late: only the answers saved before time ran out count.
        answers = {
            str(response.question_version_id): str(response.selected_option_id)
            for response in attempt.responses.filter(selected_option__isnull=False)
        }
    assessment = attempt.assessment
    score = 0
    maximum = 0
    for item in attempt.items.select_related("question_version").prefetch_related("question_version__options"):
        question = item.question_version
        maximum += question.points
        selected = question.options.filter(pk=answers.get(str(question.pk))).first()
        correct = bool(selected and selected.is_correct)
        awarded = question.points if correct else 0
        score += awarded
        TheoryResponse.objects.update_or_create(
            attempt=attempt,
            question_version=question,
            defaults={
                "selected_option": selected,
                "is_correct": correct,
                "awarded_score": awarded,
            },
        )
    percentage = (Decimal(score) / Decimal(maximum) * 100).quantize(Decimal("0.01")) if maximum else Decimal("0.00")
    attempt.status = TheoryAttempt.Status.SUBMITTED
    attempt.submitted_at = timezone.now()
    attempt.duration_seconds = max(0, int((attempt.submitted_at - attempt.started_at).total_seconds()))
    attempt.score = score
    attempt.maximum_score = maximum
    attempt.percentage = percentage
    attempt.outcome = TheoryAttempt.Outcome.PASS if percentage >= assessment.pass_percentage else TheoryAttempt.Outcome.FAIL
    attempt.save()
    if attempt.outcome == TheoryAttempt.Outcome.PASS and assessment.module_id:
        ModuleProgress.objects.update_or_create(
            enrolment=attempt.enrolment,
            module=assessment.module,
            defaults={"status": ModuleProgress.Status.COMPLETED, "completed_at": attempt.submitted_at},
        )
    if attempt.outcome == TheoryAttempt.Outcome.PASS and assessment.assessment_type == assessment.Type.FINAL_THEORY:
        ProgrammeProgress.objects.update_or_create(
            enrolment=attempt.enrolment,
            defaults={"theory_completed_at": attempt.submitted_at, "orientation_unlocked_at": attempt.submitted_at},
        )
    return attempt
