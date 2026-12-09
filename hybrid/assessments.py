"""Lesson assessments for learners (2026-12-03).

A learner takes each of a lesson's assessments once the guided practical is
done. Starting one draws a version at random (a retake draws one they have
not had, while the pool has one) and starts its clock. Check my work marks
the learner's own saved records against the version's marked values; 70% or
more passes. Every assessment of a lesson must be passed before the lesson
is complete and the next one opens.
"""
import random
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.db import IntegrityError, transaction
from django.utils import timezone

from scenarios.bindings import VERIFY_RECORDS

from .models import AssessmentAttempt, LessonAttempt


def ready_versions(assessment):
    """The versions a learner can be given: a task and something to mark."""
    return [version for version in assessment.versions.all() if not version.issues()]


def lesson_assessments(lesson):
    """The lesson's assessments a learner takes, in order: those with at
    least one ready version (an unfinished one is never published)."""
    return [assessment for assessment in lesson.assessments.order_by("order", "id") if ready_versions(assessment)]


def practical_done(enrolment, lesson):
    """Whether the learner has finished the lesson's guided practical: the
    reading acknowledged and every step satisfied, or the lesson complete."""
    from . import verification

    attempts = LessonAttempt.objects.filter(enrolment=enrolment, lesson=lesson)
    if attempts.filter(completed_at__isnull=False).exists():
        return True
    attempt = attempts.filter(completed_at__isnull=True).first()
    if attempt is None or attempt.theory_acknowledged_at is None:
        return False
    return verification.satisfied_steps(attempt) == {step.pk for step in lesson.practical_steps.all()}


def all_passed(enrolment, lesson):
    passed = set(
        AssessmentAttempt.objects.filter(enrolment=enrolment, assessment__lesson=lesson, passed=True)
        .values_list("assessment_id", flat=True)
    )
    return all(assessment.pk in passed for assessment in lesson_assessments(lesson))


def _draw_version(enrolment, assessment):
    versions = ready_versions(assessment)
    had = list(
        AssessmentAttempt.objects.filter(enrolment=enrolment, assessment=assessment)
        .order_by("-started_at").values_list("version_id", flat=True)
    )
    fresh = [version for version in versions if version.pk not in had]
    if fresh:
        return random.choice(fresh)
    # Every version has been seen: avoid repeating the last one when possible.
    others = [version for version in versions if not had or version.pk != had[0]]
    return random.choice(others or versions)


def open_attempt(enrolment, assessment):
    return AssessmentAttempt.objects.filter(
        enrolment=enrolment, assessment=assessment, submitted_at__isnull=True,
    ).first()


def start(enrolment, assessment):
    """The learner's open run of this assessment, or a new one with a freshly
    drawn version and a running clock."""
    current = open_attempt(enrolment, assessment)
    if current is not None:
        return current
    now = timezone.now()
    try:
        with transaction.atomic():
            return AssessmentAttempt.objects.create(
                enrolment=enrolment, assessment=assessment, version=_draw_version(enrolment, assessment),
                started_at=now, deadline=now + timedelta(minutes=assessment.time_limit_minutes),
            )
    except IntegrityError:
        # A second tab started it at the same moment.
        return open_attempt(enrolment, assessment)


def _latest_activity(record):
    moments = [getattr(record, name, None) for name in ("updated_at", "submitted_at", "created_at")]
    moments = [moment for moment in moments if moment is not None]
    return max(moments) if moments else None


def _same(expected, actual):
    if isinstance(expected, bool):
        return bool(actual) == expected
    if actual is None:
        return False
    try:
        return Decimal(str(expected)) == Decimal(str(actual))
    except (InvalidOperation, ValueError):
        pass
    return str(expected).strip().casefold() == str(actual).strip().casefold()


DOCUMENT_FIELD = "document:"


def _document_row(record, code):
    """The UCR's first document row with this code, its index, and whether a
    file is attached to it."""
    for index, row in enumerate(getattr(record, "documents", None) or []):
        if isinstance(row, dict) and str(row.get("code", "")).strip() == code:
            attached = record.attachments.filter(row_index=index).exists()
            return row, attached
    return None, False


def document_value(row):
    return str(row.get("reference", "")).strip() or "Attached"


def _value(record, field):
    """A record's value for a marked field. A document check (2026-12-04)
    names a UCR document row by its code: it holds only when that row exists
    with a file attached, and its value is the row's reference number."""
    if field.startswith(DOCUMENT_FIELD):
        row, attached = _document_row(record, field[len(DOCUMENT_FIELD):])
        return document_value(row) if row is not None and attached else None
    return getattr(record, field, None)


def _shown(record, field):
    """What the learner saved in a field, as the simulator shows it."""
    if field.startswith(DOCUMENT_FIELD):
        row, attached = _document_row(record, field[len(DOCUMENT_FIELD):])
        if row is None:
            return ""
        reference = str(row.get("reference", "")).strip()
        return (reference or "Document listed") + ("" if attached else " · no file attached")
    value = getattr(record, field, None)
    if value in (None, ""):
        return ""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    display = getattr(record, f"get_{field}_display", None)
    return str(display()) if display else str(value)


def mark_checks(owner, checks, since):
    """One marked line per item: for each record kind the checks mark, the
    owner's record saved since ``since`` that matches best is the one marked.
    Its status is one item, and every marked value another."""
    groups = {}
    for check in checks:
        groups.setdefault((check["record_kind"], check["required_status"]), []).append(check)
    lines = []
    for (kind, status), group in groups.items():
        if kind not in VERIFY_RECORDS:
            continue
        model, record_label = VERIFY_RECORDS[kind]
        statuses = dict(model._meta.get_field("status").choices)
        candidates = [
            record for record in model.objects.filter(owner=owner)
            if (_latest_activity(record) or since) >= since
        ]

        def matches(record, group=group, status=status):
            return (
                record.status == status,
                sum(1 for check in group if _same(check["value"], _value(record, check["field"]))),
                _latest_activity(record),
            )

        record = max(candidates, key=matches) if candidates else None
        noun = record_label[:1].upper() + record_label[1:]
        lines.append({
            "label": f"{noun} saved as {statuses.get(status, status)}",
            "ok": record is not None and record.status == status,
            "entered": (
                "Not saved since you started" if record is None
                else f"Saved as {statuses.get(record.status, record.status)}"
            ),
        })
        for check in group:
            lines.append({
                "label": check["label"],
                "ok": record is not None and _same(check["value"], _value(record, check["field"])),
                "entered": _shown(record, check["field"]) if record is not None else "",
            })
    return lines


def score_of(lines):
    return round(100 * sum(1 for line in lines if line["ok"]) / len(lines)) if lines else 0


def mark(attempt, timed_out=False):
    """Mark the run against the learner's saved records and close it."""
    if attempt.submitted_at is not None:
        return attempt
    lines = mark_checks(attempt.enrolment.student, attempt.version.checks, attempt.started_at)
    attempt.result = lines
    attempt.score = score_of(lines)
    attempt.passed = attempt.score >= AssessmentAttempt.PASS_MARK
    attempt.timed_out = timed_out
    attempt.submitted_at = timezone.now()
    attempt.save(update_fields=("result", "score", "passed", "timed_out", "submitted_at"))
    if attempt.passed:
        _refresh_lesson(attempt)
    return attempt


def _refresh_lesson(attempt):
    from . import verification

    lesson_attempt = LessonAttempt.objects.filter(
        enrolment=attempt.enrolment, lesson=attempt.assessment.lesson, completed_at__isnull=True,
    ).first()
    if lesson_attempt is not None:
        verification.refresh_completion(lesson_attempt)


def close_if_overdue(attempt):
    """A run whose clock ran out is marked as it stands."""
    if attempt.submitted_at is None and timezone.now() >= attempt.deadline:
        mark(attempt, timed_out=True)
    return attempt


def summaries(enrolment, lesson):
    """Each assessment of the lesson with the learner's standing in it, for
    the lesson page's Assessments tab."""
    rows = []
    for number, assessment in enumerate(lesson_assessments(lesson), start=1):
        attempts = list(AssessmentAttempt.objects.filter(enrolment=enrolment, assessment=assessment).order_by("started_at")) if enrolment else []
        for attempt in attempts:
            close_if_overdue(attempt)
        done = [attempt for attempt in attempts if attempt.submitted_at is not None]
        rows.append({
            "assessment": assessment,
            "number": number,
            "open": next((attempt for attempt in attempts if attempt.submitted_at is None), None),
            "latest": done[-1] if done else None,
            "passed": any(attempt.passed for attempt in done),
            "best": max((attempt.score or 0 for attempt in done), default=None),
            "tries": len(done),
        })
    return rows


def assessment_number(assessment):
    ordered = [item.pk for item in lesson_assessments(assessment.lesson)]
    return ordered.index(assessment.pk) + 1 if assessment.pk in ordered else assessment.order

