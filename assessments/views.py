from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from urllib.parse import urlencode
from django.views.decorators.http import require_http_methods

from core.admin_dashboard import render_student_page

from learning.services import (
    locked_module_message,
    module_is_locked,
    module_is_unlocked,
    module_lessons_completed,
    programme_theory_completed,
)
from onboarding.services import enrolment_for_request, needs_disclaimer_acceptance, programme_href, requested_enrolment

from django.contrib import messages
from django.db import transaction
from django.views.decorators.http import require_POST

from .models import Assessment, ResitRequest, TheoryAttempt
from progress.models import LessonProgress
from .services import attempt_window, attempts_left, get_or_start_attempt, save_attempt_answers, submit_attempt, time_is_up


def _safe_return_to(request, enrolment=None):
    value = request.POST.get("return_to") or request.GET.get("return_to")
    if value and url_has_allowed_host_and_scheme(value, {request.get_host()}, require_https=request.is_secure()):
        return value
    if enrolment is None:
        enrolment = requested_enrolment(request)
    return programme_href(reverse("roadmap"), enrolment)


@login_required
@require_http_methods(["GET", "POST"])
def assessment_take(request, assessment_id):
    if needs_disclaimer_acceptance(request.user):
        return redirect("disclaimer")
    enrolment = enrolment_for_request(request)
    assessment = get_object_or_404(Assessment.objects.prefetch_related("items__question_version__options"), pk=assessment_id, is_published=True)
    if assessment.programme_version_id != enrolment.programme_version_id:
        raise PermissionDenied("This assessment is not available.")
    if assessment.module and module_is_locked(enrolment, assessment.module):
        raise PermissionDenied(locked_module_message(assessment.module))
    if assessment.module and (
        not module_is_unlocked(enrolment, assessment.module)
        or not module_lessons_completed(enrolment, assessment.module)
    ):
        raise PermissionDenied("This assessment is not available.")
    if assessment.assessment_type == Assessment.Type.FINAL_THEORY and not programme_theory_completed(enrolment):
        raise PermissionDenied("Complete all theory modules before starting the final theory examination.")
    return_to = _safe_return_to(request, enrolment)
    in_progress = assessment.attempts.filter(enrolment=enrolment, status=TheoryAttempt.Status.IN_PROGRESS).exists()
    if not in_progress and not attempt_window(enrolment, assessment)[0]:
        # Out of attempts for now: the latest result says when (or how) to try again.
        latest = assessment.attempts.filter(enrolment=enrolment).order_by("-attempt_number").first()
        if latest is None:
            raise PermissionDenied("No further attempts are available for this assessment.")
        return redirect(f"{reverse('assessment-result', args=(latest.pk,))}?{urlencode({'return_to': return_to})}")
    attempt = get_or_start_attempt(enrolment, assessment)
    if time_is_up(attempt):
        # Time ran out while away: the answers saved so far are submitted.
        attempt = submit_attempt(attempt, {})
        return redirect(f"{reverse('assessment-result', args=(attempt.pk,))}?{urlencode({'return_to': return_to})}")
    left = attempts_left(enrolment, assessment)
    remaining_attempts = max(left - 1, 0) if left is not None else None
    if assessment.module_id is None:
        # The final exam covers the whole course, so it shows the course's own
        # description, never the module wording.
        assessment_description = assessment.programme_version.programme.description
    elif assessment.module.description:
        assessment_description = assessment.module.description
    else:
        assessment_description = "Use this assessment to demonstrate your understanding of the module content."
    if request.method == "POST":
        if request.POST.get("action") == "save_progress":
            save_attempt_answers(attempt, request.POST)
            return HttpResponse(status=204)
        attempt = submit_attempt(attempt, request.POST)
        result_url = reverse("assessment-result", args=(attempt.pk,))
        return redirect(f"{result_url}?{urlencode({'return_to': return_to})}")
    saved_answers = {
        response.question_version_id: response.selected_option_id
        for response in attempt.responses.filter(selected_option__isnull=False)
    }
    for item in attempt.items.all():
        item.saved_option_id = saved_answers.get(item.question_version_id)
    return render_student_page(
        request,
        "assessments/take.html",
        {
            "assessment": assessment,
            "attempt": attempt,
            "return_to": return_to,
            "saved_answers": saved_answers,
            "remaining_attempts": remaining_attempts,
            "attempts_limited": assessment.maximum_attempts is not None,
            "assessment_description": assessment_description,
            "question_count": attempt.items.count(),
        },
    )


@login_required
def assessment_result(request, attempt_id):
    attempt = get_object_or_404(
        TheoryAttempt.objects.select_related("assessment", "enrolment__programme_version__programme", "enrolment").prefetch_related("responses__question_version__remediation_resource", "items__question_version__options"),
        pk=attempt_id,
        enrolment__student=request.user,
    )
    assessment = attempt.assessment
    passed = attempt.outcome == TheoryAttempt.Outcome.PASS
    retake_allowed, blocked_reason, retry_at = attempt_window(attempt.enrolment, assessment)
    remaining_attempts = attempts_left(attempt.enrolment, assessment)
    resit = None
    if blocked_reason == "resit":
        resit = ResitRequest.objects.filter(
            enrolment=attempt.enrolment, assessment=assessment, status=ResitRequest.Status.PENDING
        ).first()
    return_to = _safe_return_to(request, attempt.enrolment)
    # Built here rather than with a {% url %} tag: a plain link drops the programme
    # and the request then resolves the learner's oldest enrolment, 403ing the retake.
    retake_url = programme_href(
        f"{reverse('assessment-take', args=(assessment.pk,))}?{urlencode({'return_to': return_to})}",
        attempt.enrolment,
    )

    # Where "continue" goes after a pass: the next unfinished lesson, the
    # module's later content, orientation after the final exam, or the roadmap.
    continue_url = programme_href(reverse("roadmap"), attempt.enrolment)
    continue_label = "Return to roadmap"
    if passed:
        enrolment = attempt.enrolment
        if assessment.assessment_type == Assessment.Type.FINAL_THEORY:
            continue_url = programme_href(reverse("orientation"), enrolment)
            continue_label = "Continue to simulator orientation"
        elif assessment.module:
            module = assessment.module
            lessons = list(module.lessons.filter(is_published=True).order_by("order", "title"))
            next_lesson = next((lesson for lesson in lessons if not LessonProgress.objects.filter(enrolment=enrolment, lesson=lesson, completed_at__isnull=False).exists()), None)
            if next_lesson:
                continue_url = programme_href(reverse("lesson-detail", args=(module.code, next_lesson.slug)), enrolment)
                continue_label = "Continue to the next lesson"

    # Per-question review aligned with the attempt's frozen question order.
    responses_by_question = {response.question_version_id: response for response in attempt.responses.all()}
    review = []
    for item in attempt.items.select_related("question_version").order_by("order", "id"):
        response = responses_by_question.get(item.question_version_id)
        review.append({
            "question": item.question_version,
            "response": response,
            "chosen": response.selected_option if response else None,
            "correct": item.question_version.options.filter(is_correct=True).first(),
        })
    return render_student_page(
        request,
        "assessments/result.html",
        {
            "attempt": attempt,
            "passed": passed,
            "pass_mark": assessment.pass_percentage,
            "retake_allowed": retake_allowed,
            "continue_url": continue_url,
            "continue_label": continue_label,
            "return_to": return_to,
            "retake_url": retake_url,
            "blocked_reason": blocked_reason,
            "retry_at": retry_at,
            "resit": resit,
            "remaining_attempts": remaining_attempts,
            "attempts_limited": assessment.maximum_attempts is not None,
            "review": review,
        },
    )


@login_required
@require_POST
@transaction.atomic
def resit_request(request, assessment_id):
    """A learner out of final-exam attempts asks for a resit; the instructor
    who enrolled them is notified (course builder plan, 2026-12-11)."""
    from accounts.models import Notification

    enrolment = enrolment_for_request(request)
    assessment = get_object_or_404(Assessment, pk=assessment_id, is_published=True, assessment_type=Assessment.Type.FINAL_THEORY)
    if assessment.programme_version_id != enrolment.programme_version_id:
        raise PermissionDenied("This assessment is not available.")
    latest = assessment.attempts.filter(enrolment=enrolment).order_by("-attempt_number").first()
    back = reverse("assessment-result", args=(latest.pk,)) if latest else reverse("roadmap")
    if attempt_window(enrolment, assessment)[1] != "resit":
        return redirect(back)
    request_row, created = ResitRequest.objects.get_or_create(
        enrolment=enrolment, assessment=assessment, status=ResitRequest.Status.PENDING,
    )
    if created and enrolment.enrolled_by_id:
        student = enrolment.student
        Notification.objects.create(
            recipient=enrolment.enrolled_by,
            title=f"{student.get_full_name() or student.username} asks for a resit",
            body=f"They have used every attempt at “{assessment.title}” in {enrolment.programme_version.programme.name}.",
            url=reverse("resit-requests"),
        )
    messages.success(request, "Your instructor has been asked to allow a resit.")
    return redirect(back)
