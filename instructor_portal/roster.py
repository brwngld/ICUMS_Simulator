"""What the Student progress roster says about each student
(design/prototype/instructor-dashboard.html, approved 2026-12-10).

Two things per student: where they last worked and when ("Module 2 · Lesson
2.3", "Today, 09:14"), and the state of their simulator access, which picks
the one action the row offers.
"""
from datetime import timedelta

from django.utils import timezone

from assessments.models import TheoryAttempt
from hybrid.models import AssessmentAttempt, FinalAttempt, LessonAttempt
from onboarding.models import Programme
from progress.models import LessonProgress
from scenarios.models import ScenarioAttempt


def _lesson_place(module, lesson):
    return f"Module {module.order} · Lesson {module.order}.{lesson.order}"


def latest_activity(enrolment_ids):
    """{enrolment id: (when, where)} for the newest piece of work on each
    enrolment, across theory lessons, theory assessments, Theory & Practical
    lessons, assessments and finals, and simulator practicals."""
    latest = {}

    def keep(enrolment_id, when, where):
        if when and (enrolment_id not in latest or when > latest[enrolment_id][0]):
            latest[enrolment_id] = (when, where)

    for record in LessonProgress.objects.filter(enrolment__in=enrolment_ids).select_related("lesson__module"):
        keep(record.enrolment_id, record.updated_at, _lesson_place(record.lesson.module, record.lesson))
    for attempt in TheoryAttempt.objects.filter(enrolment__in=enrolment_ids).select_related("assessment__module"):
        module = attempt.assessment.module
        keep(attempt.enrolment_id, attempt.submitted_at or attempt.started_at, f"Assessment · Module {module.order}" if module else "Final exam")
    for attempt in LessonAttempt.objects.filter(enrolment__in=enrolment_ids).select_related("lesson__module"):
        lesson = attempt.lesson
        when = max(filter(None, (attempt.started_at, attempt.theory_acknowledged_at, attempt.checks_passed_at, attempt.completed_at)))
        where = f"Practical · {lesson.title}" if lesson.kind == lesson.Kind.INTERACTIVE_PRACTICAL else _lesson_place(lesson.module, lesson)
        keep(attempt.enrolment_id, when, where)
    for attempt in AssessmentAttempt.objects.filter(enrolment__in=enrolment_ids).select_related("assessment__lesson__module"):
        keep(attempt.enrolment_id, attempt.submitted_at or attempt.started_at, f"Assessment · Module {attempt.assessment.lesson.module.order}")
    for attempt in FinalAttempt.objects.filter(enrolment__in=enrolment_ids):
        keep(attempt.enrolment_id, attempt.submitted_at or attempt.started_at, "Final exam")
    for attempt in ScenarioAttempt.objects.filter(enrolment__in=enrolment_ids).select_related("scenario_version__scenario"):
        keep(attempt.enrolment_id, attempt.last_saved_at, f"Practical · {attempt.scenario_version.scenario.title}")
    return latest


def when_labels(moment, now=None):
    """("Today, 09:14", "today 09:14") — the table's and the phone card's
    wording for one moment; older days show the date ("28 Nov, 11:02" and
    "28 Nov")."""
    now = timezone.localtime(now or timezone.now())
    moment = timezone.localtime(moment)
    time = moment.strftime("%H:%M")
    if moment.date() == now.date():
        return f"Today, {time}", f"today {time}"
    if moment.date() == now.date() - timedelta(days=1):
        return f"Yesterday, {time}", f"yesterday {time}"
    day = f"{moment.day} {moment.strftime('%b')}"
    return f"{day}, {time}", day


def access_state(student, enrolments):
    """The simulator access badge and the row's one action.

    Theory-only students never use the simulator, so theirs is "Not needed".
    Otherwise: no login yet → Issue access; a current login → View work, or
    Reset when the student asked for a new password; a lapsed login → Renew.
    ``post`` marks actions that issue a password rather than open a page."""
    if all(enrolment.programme_version.programme.learning_track == Programme.Track.THEORY for enrolment in enrolments):
        return {"key": "not_needed", "pill": "pill--neutral", "label": "Not needed", "card_label": "Not needed", "action": "View", "card_action": "View", "post": False}
    credential = getattr(student, "simulator_credential", None)
    if not credential or not credential.issued_at:
        return {"key": "not_issued", "pill": "pill--warn", "label": "Not issued", "card_label": "Access not issued", "action": "Issue access", "card_action": "Issue simulator access", "post": True}
    if not credential.is_current:
        return {"key": "expired", "pill": "pill--error", "label": "Expired", "card_label": "Access expired", "action": "Renew", "card_action": "Renew access", "post": True}
    if credential.reset_requested_at:
        return {"key": "reset", "pill": "pill--warn", "label": "Reset requested", "card_label": "Reset requested", "action": "Reset", "card_action": "Reset password", "post": True}
    return {"key": "active", "pill": "pill--success", "label": "Active", "card_label": "Access active", "action": "View work", "card_action": "View work", "post": False}
