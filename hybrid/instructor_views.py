"""Instructor-facing builder for the Theory & Practical curriculum.

Creates and edits the same ``HybridCourse`` / ``HybridModule`` /
``HybridLesson`` / ``PracticalStep`` rows the Stage 2 student workspace
reads. Editing is confined to draft editions: published ProgrammeVersions
are shown in the index but every authoring route 404s for them, so published
content a learner is enrolled on can never be silently modified.
Publication itself (the draft→published sweep and clone-to-draft) is Stage 4.
"""
from django.contrib import messages
from django.conf import settings
from django.http import Http404, HttpResponse
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import ProtectedError
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.text import slugify

from core.admin_dashboard import render_student_page
from instructor_portal.ordering import _move
from instructor_portal.views import _require_instructor, _unique_slug
from learning.rich_text import plain_text
from onboarding.models import Programme, ProgrammeVersion
from scenarios.bindings import VERIFY_RECORDS

from . import demonstrations, journey_services, updates
from .forms import (
    StudioStepForm,
    CourseCreateForm,
    CourseDetailsForm,
    FinalQuestionForm,
    FinalSettingsForm,
    KnowledgeCheckForm,
    LessonDetailsForm,
    MaterialUploadForm,
    ModuleForm,
    NewCourseForm,
    NewLessonForm,
    OutlineModuleForm,
    PanelAttachmentForm,
    ProgrammeCreateForm,
    StepForm,
    TheoryForm,
    VerificationConditionForm,
)
from .journey_forms import DependencyForm, JourneyCreateForm, JourneyEditForm, RecordRoleForm
from .models import (
    AssessmentDocument,
    AssessmentVersion,
    FinalAssessment,
    FinalAttempt,
    FinalQuestion,
    LessonAssessment,
    HybridCourse,
    HybridLesson,
    HybridModule,
    JourneyConditionBinding,
    JourneyDependency,
    JourneyRecordAssociation,
    JourneyRecordRole,
    JourneyStep,
    KnowledgeCheck,
    LessonMaterial,
    PracticalJourney,
    PracticalStep,
    VerificationCondition,
)
from .publishing import (
    clone_to_draft,
    course_blockers,
    edition_blockers,
    lesson_issues,
    publish_edition,
)

#: The lesson editor's four stages, in the order the instructor works through
#: them. The query/post parameter is still called ``tab`` because the shared
#: authoring tab script reads it.
STAGES = ("details", "theory", "activities", "review")

#: Index POSTs that target neither create form, so both stay unbound and an
#: error re-render never shows validation messages for the wrong form.
_CARD_ACTIONS = (
    "publish_edition", "new_draft", "create_programme", "delete_programme", "new_course", "delete_course",
)

#: Removing a lesson cascades to its demonstration session, its events and the
#: records scoped to it, so a lesson that is being recorded right now is not
#: removable — neither directly, nor through the module that contains it.
LESSON_RECORDING_IN_USE = (
    "This lesson cannot be deleted while a demonstration recording is active. "
    "Stop or discard the recording first."
)
MODULE_RECORDING_IN_USE = (
    "This module contains a lesson with an active demonstration recording. "
    "Stop or discard the recording before deleting the module."
)


def _draft_version(programme):
    """The programme's open draft edition, or a fresh empty one.

    A draft starts empty on purpose: cloning a published edition into a new
    draft is the publication workflow (Stage 4), not authoring.
    """
    version = programme.versions.filter(status=ProgrammeVersion.Status.DRAFT).first()
    if version is None:
        last = programme.versions.order_by("-version").first()
        version = ProgrammeVersion.objects.create(
            programme=programme,
            version=(last.version + 1) if last else 1,
            status=ProgrammeVersion.Status.DRAFT,
        )
    return version


def _lesson_stage(request):
    """Which stage the editor should show: the one a refused save came from,
    otherwise the one the page asked for."""
    name = (request.POST.get("active_tab") if request.method == "POST" else request.GET.get("tab")) or ""
    return name if name in STAGES else "details"


def _editor_url(lesson, stage):
    return f"{reverse('hybrid-lesson-edit', args=[lesson.pk])}?tab={stage}"


def _activity_card(step, post=None):
    """The one integrated card an activity gets in stage 3.

    Each form is prefixed with its own row id, so a card's POST saves that
    activity and its checks together and nothing else: no management form, no
    re-validation of the sibling cards, and an untouched row cannot be
    rewritten by a stale page. A row the posted page never carried — one added
    since the page was built — is rendered straight from the database and left
    alone, rather than refused for fields nobody was shown.

    The card also carries the journey side of the activity: the journey it
    runs inside, and for each saved-record check the record role it is bound
    to. That is read-only here — the controls below it post the organizer's own
    services, so the editor and the organizer can never disagree about a
    binding.
    """
    step_prefix = f"step-{step.pk}"
    assignment = JourneyStep.objects.filter(step=step).select_related("journey").first()
    checks = []
    for condition in step.conditions.order_by("order", "id"):
        prefix = f"cond-{condition.pk}"
        # A check is born before its record and status are chosen, and only a
        # registered record kind can be described or given a role.
        registered = condition.record_kind in VERIFY_RECORDS
        bindable = (
            assignment is not None
            and condition.kind == VerificationCondition.Kind.SAVED_RECORD
            and registered
        )
        checks.append({
            "condition": condition,
            "form": VerificationConditionForm(
                post if post is not None and f"{prefix}-kind" in post else None,
                instance=condition,
                prefix=prefix,
            ),
            "binding": JourneyConditionBinding.objects.filter(condition=condition).select_related("role").first(),
            "record_label": VERIFY_RECORDS[condition.record_kind][1] if registered else "",
            "summary": (
                condition.describe() if registered
                else "A saved record — choose the record and its status above."
            ),
            "roles": list(
                assignment.journey.record_roles.filter(record_kind=condition.record_kind).order_by("order", "id")
            ) if bindable else [],
        })
    return {
        "step": step,
        "form": StepForm(
            post if post is not None and f"{step_prefix}-title" in post else None,
            instance=step,
            prefix=step_prefix,
        ),
        "checks": checks,
        # The checks a record role can be bound to; navigation checks follow the
        # journey's step order on their own and never appear in that list.
        "record_checks": [
            entry for entry in checks if entry["condition"].kind == VerificationCondition.Kind.SAVED_RECORD
        ],
        "assignment": assignment,
        "journey": assignment.journey if assignment else None,
    }


def _check_card(check, post=None):
    """The one integrated card a knowledge check gets in a guided lesson's
    materials stage, built like an activity card: the check's own POST saves
    it, prefixed with its row id so no sibling is revalidated, and a row the
    posted page never carried renders straight from the database untouched.
    """
    prefix = f"check-{check.pk}"
    return {
        "check": check,
        "form": KnowledgeCheckForm(
            post if post is not None and f"{prefix}-prompt" in post else None,
            instance=check,
            prefix=prefix,
            label_suffix="",
        ),
    }


#: The card's journey controls. They change journey structure, so they run
#: through the organizer's services and never touch the models directly.
_JOURNEY_ACTIONS = ("assign_journey", "unassign_journey", "bind_role", "unbind_role", "create_role_and_bind")

#: Activity and verification-condition authoring — refused on guided lessons.
_STEP_ACTIONS = (
    "add_step", "save_activity", "move_step", "delete_step",
    "add_condition", "move_condition", "delete_condition",
)


def _step_of(lesson, post):
    return get_object_or_404(PracticalStep, pk=post.get("step_id"), lesson=lesson)


def _condition_of(lesson, post):
    return get_object_or_404(
        VerificationCondition, pk=post.get("condition_id"), step__lesson=lesson,
    )


def _journey_action(request, lesson, action):
    """Run one of the card's journey controls and say what happened.

    The services own every guard — draft edition, same course, matching record
    kind, a step assigned before its check can bind — so a control here is
    exactly the organizer's own action, reached from the card instead of a
    second page.
    """
    post = request.POST
    if action == "assign_journey":
        step = _step_of(lesson, post)
        journey = get_object_or_404(
            PracticalJourney, pk=post.get("journey_id"), course=lesson.module.course,
        )
        journey_services.assign_step(journey, step)
        return f"“{step.title}” now runs inside {journey.title}."
    if action == "unassign_journey":
        step = _step_of(lesson, post)
        assignment = JourneyStep.objects.filter(step=step).select_related("journey").first()
        if assignment is None:
            raise ValidationError("That activity is not in a practical journey.")
        journey_services.unassign_step(assignment.journey, step)
        return f"“{step.title}” left {assignment.journey.title}."
    if action == "bind_role":
        condition = _condition_of(lesson, post)
        role = get_object_or_404(
            JourneyRecordRole, pk=post.get("role_id"), journey__course=lesson.module.course,
        )
        current = JourneyConditionBinding.objects.filter(condition=condition).first()
        if current and current.role_id != role.pk:
            # One check can name one record, so re-binding replaces the old
            # pairing rather than leaving a check pointing at two roles.
            journey_services.unbind_condition(current)
        journey_services.bind_condition(condition, role)
        return f"Check bound to the record role “{role.label}”."
    if action == "unbind_role":
        binding = get_object_or_404(
            JourneyConditionBinding, pk=post.get("binding_id"), condition__step__lesson=lesson,
        )
        journey_services.unbind_condition(binding)
        return "Check unbound — nothing certifies it until it is bound again."
    # create_role_and_bind: the instructor names the role, so nothing here is
    # guessed. Its record kind is the check's own; a journey that needs shared
    # or reused roles is configured in the organizer.
    condition = _condition_of(lesson, post)
    assignment = JourneyStep.objects.filter(step=condition.step).select_related("journey").first()
    if assignment is None:
        raise ValidationError("Put this activity in a practical journey first.")
    label = (post.get("label") or "").strip()
    if not label:
        raise ValidationError("Name the record role you are creating.")
    role = journey_services.create_record_role(
        assignment.journey,
        # A role's key is the longest thing a label can become, and the column
        # holds 60 characters, so the derived key is cut well inside that.
        key=_unique_slug(JourneyRecordRole, "key", slugify(label)[:40] or "role", journey=assignment.journey),
        label=label,
        record_kind=condition.record_kind,
    )
    journey_services.bind_condition(condition, role)
    return f"Record role “{label}” created and bound to the check."


def _unbound_record_checks(lesson):
    """The lesson's saved-record checks that a journey will refuse to evaluate
    because no record role answers for them.

    Review & Publish names each one and links back to the card that can bind it,
    because the publication gate now refuses the edition over it. A check on an
    activity that is in no journey is not listed: the lesson workspace verifies
    that one against the learner's own records without a role, so nothing is
    missing until the activity joins a journey.
    """
    journeys = {
        assignment.step_id: assignment.journey
        for assignment in JourneyStep.objects.filter(step__lesson=lesson).select_related("journey")
    }
    bound = set(
        JourneyConditionBinding.objects.filter(condition__step__lesson=lesson).values_list("condition_id", flat=True)
    )
    rows = []
    for step in lesson.practical_steps.order_by("order", "id"):
        journey = journeys.get(step.pk)
        if journey is None:
            continue
        for condition in step.conditions.filter(kind=VerificationCondition.Kind.SAVED_RECORD):
            # An unregistered record kind is already refused as an unverifiable
            # condition, and a check that has no record chosen yet is half-saved.
            if condition.pk in bound or condition.record_kind not in VERIFY_RECORDS:
                continue
            rows.append({"step": step, "condition": condition, "journey": journey})
    return rows


def _renumber(queryset):
    """Compact order values back to 1..N after a removal."""
    for position, item in enumerate(queryset, start=1):
        if item.order != position:
            item.order = position
            item.save(update_fields=("order",))


def _course_row(course):
    return {
        "course": course,
        "module_count": course.hybrid_modules.count(),
        "lesson_count": HybridLesson.objects.filter(module__course=course).count(),
    }


def _course_home(programmes):
    """The builder home page: one row per course, newest work first.

    The course is the top level instructors see. Each row reads the course in
    its programme's current edition (the open draft, else the latest
    published one), so a course is listed once however many editions sit
    behind it.
    """
    from hybrid.models import DemonstrationSession, LessonAttempt
    from onboarding.models import Enrolment

    rows = []
    for programme in programmes:
        edition = _current_edition(programme)
        if edition is None:
            continue
        versions = list(programme.versions.all())
        has_published = any(v.status == ProgrammeVersion.Status.PUBLISHED for v in versions)
        learners = (
            Enrolment.objects.filter(programme_version__in=versions, status=Enrolment.Status.ACTIVE)
            .values("student").distinct().count()
        )
        courses = list(edition.hybrid_courses.all())
        deletable_programme = (
            len(courses) == 1
            and not has_published
            and not any(v.status == ProgrammeVersion.Status.RETIRED for v in versions)
            and not Enrolment.objects.filter(programme_version__in=versions).exists()
            and not DemonstrationSession.objects.filter(lesson__module__course__programme_version__in=versions).exists()
            and not LessonAttempt.objects.filter(lesson__module__course__programme_version__in=versions).exists()
        )
        for course in courses:
            rows.append(_course_home_row(course, edition, has_published, learners, deletable_programme))
    next_row = next((row for row in rows if row["next_step"]), None)
    counts = {"all": len(rows)}
    for key in ("draft", "changes", "published"):
        counts[key] = sum(1 for row in rows if row["status"] == key)
    return {"course_rows": rows, "next_course": next_row, "course_counts": counts}


def _course_home_row(course, edition, has_published, learners, can_delete):
    """One course on the home page: counts, status, readiness and next step.

    Readiness counts the parts an instructor finishes one by one: each module
    (ready once it has a lesson) and each lesson (ready once nothing is
    missing). The next step is the first thing still missing, in course order.
    """
    modules = list(course.hybrid_modules.order_by("order", "title"))
    lessons = [lesson for module in modules for lesson in module.hybrid_lessons.all()]
    # Finals count as parts too: each module's and the course's, where added.
    final_rows = [
        row for row in [_outline_final_row(getattr(module, "final", None)) for module in modules]
        + [_outline_final_row(getattr(course, "final", None))] if row
    ]
    parts = len(modules) + len(lessons) + len(final_rows)
    done = sum(1 for module in modules if module.hybrid_lessons.all()) + sum(
        1 for lesson in lessons if not lesson_issues(lesson)
    ) + sum(1 for row in final_rows if row["ready"])
    if edition.status == ProgrammeVersion.Status.DRAFT and has_published:
        status = ("changes", "Unpublished changes")
    elif edition.status == ProgrammeVersion.Status.PUBLISHED:
        status = ("published", "Published")
    else:
        status = ("draft", "Draft")
    next_step = ""
    if edition.status == ProgrammeVersion.Status.DRAFT:
        if not modules:
            next_step = "Add the first module"
        else:
            empty = next((module for module in modules if not module.hybrid_lessons.all()), None)
            unfinished = next((lesson for lesson in lessons if lesson_issues(lesson)), None)
            if unfinished is not None:
                next_step = f"Finish the lesson “{unfinished.title}”"
            elif empty is not None:
                next_step = f"Add a lesson to “{empty.title}”"
            elif any(not row["ready"] for row in final_rows):
                unfinished_final = next(row for row in final_rows if not row["ready"])
                next_step = f"Finish the {unfinished_final['label'].lower()}"
            else:
                next_step = "Ready to publish"
    return {
        "course": course,
        "module_count": len(modules),
        "lesson_count": len(lessons),
        "learner_count": learners,
        "status": status[0],
        "status_label": status[1],
        "parts": parts,
        "done": done,
        "percent": round(done * 100 / parts) if parts else 0,
        "next_step": next_step,
        "waiting": waiting_count(course),
        "can_delete": can_delete,
    }


def _start_course(data):
    """Create a course with the programme and draft edition that carry it."""
    title = data["title"].strip()
    programme = Programme.objects.create(
        name=title,
        code=_unique_slug(Programme, "code", title[:44]),
        learning_track=Programme.Track.HYBRID,
        description=data["description"],
    )
    version = _draft_version(programme)
    return HybridCourse.objects.create(
        programme_version=version,
        code=_unique_slug(HybridCourse, "code", title, programme_version=version),
        title=title,
        description=data["description"],
        order=1,
    )


def _delete_course_action(request, course_id):
    """Delete a course that was never published and nobody has started.

    A course is carried by its own programme, so this removes that programme
    through the same guarded path; a legacy programme holding several courses
    is refused rather than taking its other courses with it.
    """
    course = HybridCourse.objects.filter(
        pk=course_id, programme_version__programme__learning_track=Programme.Track.HYBRID,
    ).select_related("programme_version__programme").first()
    if course is None:
        messages.error(request, "That course no longer exists.")
        return
    programme = course.programme_version.programme
    if HybridCourse.objects.filter(programme_version__programme=programme).exclude(code=course.code).exists():
        messages.error(request, "This course shares its programme with other courses and cannot be deleted here.")
        return
    _delete_programme_action(request, programme.pk, label=f'Course "{course.title}"')


@login_required
@transaction.atomic
def builder_index(request):
    """The Theory & Practical builder home page, or one programme's page.

    Without ``?programme=`` this is the course-first home page: the "Your next
    step" banner, one row per course with its readiness, and the New course
    dialog, which creates the course together with the programme and draft
    edition that carry it. ``?programme=<pk>`` renders the long-standing
    programme-scoped authoring page unchanged.
    """
    _require_instructor(request.user)
    programmes = (
        Programme.objects.filter(learning_track=Programme.Track.HYBRID, is_active=True)
        .prefetch_related("versions__hybrid_courses__hybrid_modules__hybrid_lessons")
        .order_by("name")
    )
    action = request.POST.get("action") if request.method == "POST" else None
    form = CourseCreateForm(request.POST if action not in _CARD_ACTIONS else None)
    programme_form = ProgrammeCreateForm(request.POST if action == "create_programme" else None)
    # A course created from an edition's row already knows its programme, so the
    # page carries that through the query string and the form stops asking again.
    # Scoping the field's queryset to the one programme is also the boundary: a
    # posted pk for any other programme fails validation instead of landing.
    context = {"programmes": programmes, "form": form, "programme_form": programme_form}
    selected = Programme.objects.filter(
        pk=request.GET.get("programme"), learning_track=Programme.Track.HYBRID,
    ).first()
    if selected is not None:
        # The hidden input must carry the contextual pk, so the unbound form is
        # initialised with it; the scoped queryset is what refuses a forged value.
        form.fields["programme"].queryset = Programme.objects.filter(pk=selected.pk)
        form.fields["programme"].initial = selected.pk
        context["selected_programme"] = selected
    template_name = "hybrid/builder_programme.html" if selected is not None else "hybrid/builder_index.html"
    new_course_form = NewCourseForm(request.POST if action == "new_course" else None)
    context.update(new_course_form=new_course_form, **_course_home(programmes))
    if request.method == "POST":
        if action == "new_course":
            if new_course_form.is_valid():
                course = _start_course(new_course_form.cleaned_data)
                messages.success(request, f"“{course.title}” is ready. Add its first module.")
                return redirect("hybrid-course-edit", course_id=course.pk)
            return render_student_page(request, template_name, context, status=400)
        if action == "delete_course":
            _delete_course_action(request, request.POST.get("course_id"))
            return redirect("hybrid-builder")
        if action == "create_programme":
            if programme_form.is_valid():
                programme = programme_form.save()
                programme.learning_track = Programme.Track.HYBRID
                programme.save(update_fields=("learning_track",))
                version = _draft_version(programme)
                messages.success(request, f"Programme created in a new draft edition v{version.version}.")
                return redirect("hybrid-builder")
            return render_student_page(request, template_name, context, status=400)
        if action == "publish_edition":
            _publish_edition_action(request, request.POST.get("version_id"))
            return redirect("hybrid-builder")
        if action == "new_draft":
            _new_draft_action(request, request.POST.get("version_id"))
            return redirect("hybrid-builder")
        if action == "delete_programme":
            _delete_programme_action(request, request.POST.get("programme_id"))
            return redirect("hybrid-builder")
        if form.is_valid():
            course, created = _create_course_in_open_draft(form.cleaned_data["programme"], form)
            messages.success(request, "Course created." if not created else "Course created in a new draft edition.")
            return redirect("hybrid-course-edit", course_id=course.pk)
        return render_student_page(request, template_name, context, status=400)
    return render_student_page(request, template_name, context)


def _publish_edition_action(request, version_id, programme=None, course=None):
    """The publish_edition POST action, shared by the landing and workspace.

    Refuses anything that is not an open draft of the programme's track (or of
    the given programme, when one is pinned), reports readiness blockers
    instead of publishing, and lets :func:`publishing.publish_edition` speak
    for the publication rules. Returns the version (draft even when refused).
    """
    guards = {"pk": version_id, "status": ProgrammeVersion.Status.DRAFT}
    if programme is not None:
        guards["programme"] = programme
    else:
        guards["programme__learning_track"] = Programme.Track.HYBRID
    version = get_object_or_404(ProgrammeVersion, **guards)
    blockers = edition_blockers(version)
    if blockers:
        messages.error(request, "This edition is not ready to publish: " + " ".join(blockers))
    else:
        had_live = updates.previous_version(version) is not None
        published, skipped = publish_edition(version)
        # Learners on the earlier version move across with their work kept
        # and are told what changed (2026-12-03).
        moved = updates.bring_learners_across(version)
        if course is not None:
            if moved:
                messages.success(request, f"Changes published. {moved} learner{'s' if moved != 1 else ''} moved to the new version and {'were' if moved != 1 else 'was'} told what changed.")
            elif had_live:
                messages.success(request, "Changes published.")
            else:
                messages.success(request, "Published. Learners can see the course now.")
            return version
        note = f" {len(skipped)} unfinished course(s) stayed unpublished." if skipped else ""
        moved_note = f" {moved} learner(s) moved to it." if moved else ""
        messages.success(request, f"Edition v{version.version} published with {len(published)} course(s).{note}{moved_note}")
    return version


def _new_draft_action(request, version_id, programme=None):
    """The new_draft POST action, shared by the landing and workspace.

    Clones a published edition into a fresh draft via
    :func:`publishing.clone_to_draft`; anything that is not a published
    edition of the track (or of the pinned programme) 404s. Returns the draft.
    """
    guards = {"pk": version_id, "status": ProgrammeVersion.Status.PUBLISHED}
    if programme is not None:
        guards["programme"] = programme
    else:
        guards["programme__learning_track"] = Programme.Track.HYBRID
    version = get_object_or_404(ProgrammeVersion, **guards)
    draft = clone_to_draft(version)
    messages.success(
        request,
        f"New draft edition v{draft.version} created — the published edition keeps serving enrolled learners.",
    )
    return draft


def _create_course_in_open_draft(programme, form):
    """Create the validated form's course in the programme's open draft.

    Reuses the draft when one is open, exactly like every other authoring
    entry point. Returns ``(course, created)`` where ``created`` says whether
    a new draft edition had to be opened for it.
    """
    version, created = _ensure_draft_tracking(programme)
    course = HybridCourse.objects.create(
        programme_version=version,
        code=_unique_slug(HybridCourse, "code", form.cleaned_data["title"], programme_version=version),
        title=form.cleaned_data["title"],
        description=form.cleaned_data["description"],
        order=version.hybrid_courses.count() + 1,
    )
    return course, created


@login_required
@transaction.atomic
def programme_detail(request, programme_id):
    """The instructor workspace for one Theory & Practical programme (UI 2).

    Reached from the landing's Manage programme action. Shows the programme's
    editions and the selected edition's courses and statistics; edition
    selection is read-only navigation, course creation reuses the landing's
    form and guards, and publish / new-draft reuse the exact actions the
    builder has always used — pinned to this programme.
    """
    _require_instructor(request.user)
    programme = get_object_or_404(
        Programme.objects.filter(learning_track=Programme.Track.HYBRID, is_active=True),
        pk=programme_id,
    )
    # The hidden input carries the workspace's programme; the scoped queryset
    # is the boundary: a posted pk for any other programme fails validation.
    form = CourseCreateForm()
    form.fields["programme"].queryset = Programme.objects.filter(pk=programme.pk)
    form.fields["programme"].initial = programme.pk
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "create_course":
            form = CourseCreateForm(request.POST)
            form.fields["programme"].queryset = Programme.objects.filter(pk=programme.pk)
            if form.is_valid():
                course, created = _create_course_in_open_draft(programme, form)
                messages.success(request, "Course created." if not created else "Course created in a new draft edition.")
                return redirect("hybrid-course-edit", course_id=course.pk)
            return render_student_page(
                request, "hybrid/programme_detail.html", _workspace_context(request, programme, form), status=400,
            )
        if action == "publish_edition":
            _publish_edition_action(request, request.POST.get("version_id"), programme=programme)
            return redirect("hybrid-programme-detail", programme_id=programme.pk)
        if action == "new_draft":
            _new_draft_action(request, request.POST.get("version_id"), programme=programme)
            return redirect("hybrid-programme-detail", programme_id=programme.pk)
        return redirect("hybrid-programme-detail", programme_id=programme.pk)
    return render_student_page(request, "hybrid/programme_detail.html", _workspace_context(request, programme, form))


def _delete_programme_action(request, programme_id, label=None):
    """Delete a programme whose editions are all drafts with no learner activity.

    Refuses if any version is published or retired, if any enrolment exists,
    or if any lesson attempt or demonstration session was recorded. Deletes
    the hybrid content tree from leaves upward, then each version, then the
    programme.
    """
    from hybrid.models import DemonstrationSession, LessonAttempt, PracticalJourney
    from onboarding.models import Enrolment

    programme = Programme.objects.filter(
        pk=programme_id, learning_track=Programme.Track.HYBRID,
    ).first()
    if programme is None:
        messages.error(request, "No such hybrid programme.")
        return
    noun = "course" if label else "programme"
    versions = list(programme.versions.all())
    published = [v for v in versions if v.status != ProgrammeVersion.Status.DRAFT]
    if published:
        messages.error(request, "This course has been published and cannot be deleted." if label else "This programme has published or retired editions and cannot be deleted. Retire them first.")
        return
    enrolments = Enrolment.objects.filter(programme_version__in=versions)
    if enrolments.exists():
        messages.error(request, f"This {noun} has learner enrolments and cannot be deleted.")
        return
    version_ids = [v.pk for v in versions]
    if DemonstrationSession.objects.filter(lesson__module__course__programme_version_id__in=version_ids).exists():
        messages.error(request, f"This {noun} has demonstration recordings and cannot be deleted. Discard them first.")
        return
    if LessonAttempt.objects.filter(lesson__module__course__programme_version_id__in=version_ids).exists():
        messages.error(request, f"This {noun} has learner lesson attempts and cannot be deleted.")
        return

    name = programme.name
    for version in versions:
        # Delete the hybrid content tree from leaves upward (the theory-side
        # ``course_delete`` pattern), because PROTECT on upward FKs blocks
        # Django's automatic cascade.
        courses = list(version.hybrid_courses.all())
        for course in courses:
            journeys = PracticalJourney.objects.filter(course=course)
            for journey in journeys:
                journey.delete()
            for module in course.hybrid_modules.all():
                module.hybrid_lessons.all().delete()
                module.delete()
            course.delete()
        version.delete()
    programme.delete()
    messages.success(request, f"{label} deleted." if label else f'Programme "{name}" deleted.')


def _workspace_context(request, programme, form):
    """Everything the workspace template needs, edition-scoped.

    ``?edition=<version>`` selects which edition's courses and statistics are
    shown; without it the programme's current edition (its open draft, else
    its latest published edition, else the newest edition kept) is shown.
    """
    editions = []
    for version in reversed(list(programme.versions.all())):
        row = {
            "version": version, "version_number": version.version, "status": version.status,
            "published_at": version.published_at, **_edition_counts(version),
        }
        if version.status == ProgrammeVersion.Status.DRAFT:
            row["blockers"] = edition_blockers(version)
        editions.append(row)
    current = _current_edition(programme)
    if current is None and editions:
        current = editions[0]["version"]
    requested = request.GET.get("edition")
    selected = None
    if requested is not None:
        selected = next((row for row in editions if str(row["version_number"]) == requested), None)
    if selected is None:
        selected = next((row for row in editions if current is not None and row["version"] is current), editions[0] if editions else None)
    courses = []
    if selected is not None:
        for course in selected["version"].hybrid_courses.order_by("order", "title"):
            modules = list(course.hybrid_modules.order_by("order", "title"))
            courses.append({
                "course": course,
                "modules": len(modules),
                "lessons": sum(len(module.hybrid_lessons.all()) for module in modules),
                "blockers": course_blockers(course) if selected["status"] == ProgrammeVersion.Status.DRAFT else [],
            })
    return {
        "programme": programme,
        "form": form,
        "editions": editions,
        "has_open_draft": any(row["status"] == ProgrammeVersion.Status.DRAFT for row in editions),
        "selected": selected,
        "selected_is_draft": selected is not None and selected["status"] == ProgrammeVersion.Status.DRAFT,
        "courses": courses,
    }


def _edition_counts(version):
    """Course, module and lesson totals for one edition, from the prefetch."""
    courses = list(version.hybrid_courses.all())
    modules = sum(len(course.hybrid_modules.all()) for course in courses)
    lessons = sum(
        len(module.hybrid_lessons.all())
        for course in courses
        for module in course.hybrid_modules.all()
    )
    return {"courses": len(courses), "modules": modules, "lessons": lessons}


def _current_edition(programme):
    """The edition the tiles count: the open draft, else the latest published.

    Picks the same draft ``_ensure_draft_tracking`` reuses (the first under the
    model's version ordering), so what the tiles count is what course creation
    lands in."""
    drafts = [v for v in programme.versions.all() if v.status == ProgrammeVersion.Status.DRAFT]
    if drafts:
        return drafts[0]
    published = [v for v in programme.versions.all() if v.status == ProgrammeVersion.Status.PUBLISHED]
    return max(published, key=lambda v: v.version) if published else None


def _ensure_draft_tracking(programme):
    """Reuse or open the programme's draft edition, reporting which happened."""
    existing = programme.versions.filter(status=ProgrammeVersion.Status.DRAFT).first()
    if existing:
        return existing, False
    return _draft_version(programme), True


def _draft_course(course_id):
    return get_object_or_404(
        HybridCourse.objects.select_related("programme_version__programme"),
        pk=course_id,
        programme_version__status=ProgrammeVersion.Status.DRAFT,
    )


def _draft_module(module_id):
    return get_object_or_404(
        HybridModule.objects.select_related("course__programme_version__programme"),
        pk=module_id,
        course__programme_version__status=ProgrammeVersion.Status.DRAFT,
    )


def _draft_lesson(lesson_id):
    return get_object_or_404(
        HybridLesson.objects.select_related("module__course__programme_version__programme"),
        pk=lesson_id,
        module__course__programme_version__status=ProgrammeVersion.Status.DRAFT,
    )


def _outline_course(course_id):
    """The course the outline shows, or a redirect to its open draft.

    A published course with an open draft redirects to the draft's copy, so
    the instructor always lands on the version they are changing. Retired
    editions are not shown."""
    course = get_object_or_404(
        HybridCourse.objects.select_related("programme_version__programme"),
        pk=course_id,
        programme_version__programme__learning_track=Programme.Track.HYBRID,
        programme_version__status__in=(ProgrammeVersion.Status.DRAFT, ProgrammeVersion.Status.PUBLISHED),
    )
    version = course.programme_version
    if version.status == ProgrammeVersion.Status.PUBLISHED:
        draft = version.programme.versions.filter(status=ProgrammeVersion.Status.DRAFT).first()
        if draft is not None:
            copy = draft.hybrid_courses.filter(code=course.code).first()
            if copy is not None:
                return course, copy
    return course, None


def _outline_lesson_row(lesson):
    is_practical = lesson.kind == HybridLesson.Kind.INTERACTIVE_PRACTICAL
    issues = lesson_issues(lesson)
    if is_practical:
        steps = lesson.practical_steps.count()
        meta = f"Theory + guided practical · {steps} step{'s' if steps != 1 else ''}"
    else:
        parts = ["Theory"]
        materials = lesson.materials.count()
        if materials:
            parts.append(f"{materials} attachment{'s' if materials != 1 else ''}")
        checks = lesson.knowledge_checks.count()
        if checks:
            parts.append(f"{checks} knowledge check{'s' if checks != 1 else ''}")
        meta = " · ".join(parts)
    return {"lesson": lesson, "is_practical": is_practical, "meta": meta, "issues": issues, "ready": not issues}


def empty_module_exists(modules):
    return any(not row["lessons"] for row in modules)


def _outline_final_row(final):
    """A module or course final as the outline lists it."""
    if final is None:
        return None
    from .finals import final_label
    from .publishing import final_issues

    issues = final_issues(final)
    versions = final.versions.count()
    questions = final.questions.count()
    parts = []
    if versions:
        parts.append(f"{versions} task version{'s' if versions != 1 else ''}")
    if questions:
        parts.append(f"{questions} question{'s' if questions != 1 else ''}")
    parts.append(f"{final.time_limit_minutes} min · pass {final.pass_mark}%")
    return {
        "final": final, "label": final_label(final), "issues": issues, "ready": not issues,
        "meta": " · ".join(parts),
    }


def _outline_context(request, course, editable, forms_in_play):
    """Everything the course outline renders: header facts, the next step,
    readiness, and each module with its lessons."""
    from onboarding.models import Enrolment

    version = course.programme_version
    versions = list(version.programme.versions.all())
    has_published = any(v.status == ProgrammeVersion.Status.PUBLISHED for v in versions)
    learners = (
        Enrolment.objects.filter(programme_version__in=versions, status=Enrolment.Status.ACTIVE)
        .values("student").distinct().count()
    )
    summary = _course_home_row(course, version, has_published, learners, can_delete=False)
    modules = []
    for number, module in enumerate(course.hybrid_modules.order_by("order", "title"), start=1):
        lessons = [_outline_lesson_row(lesson) for lesson in module.hybrid_lessons.order_by("order", "title")]
        ready = sum(1 for row in lessons if row["ready"])
        modules.append({
            "module": module,
            "number": number,
            "final": _outline_final_row(getattr(module, "final", None)),
            "lessons": lessons,
            "ready": ready,
            "to_finish": len(lessons) - ready,
            "percent": round(ready * 100 / len(lessons)) if lessons else 0,
        })
    next_action = None
    if editable:
        if not modules:
            next_action = {"kind": "dialog", "label": "Add a module", "href": "?new=module", "dialog": "module-dialog"}
        else:
            unfinished = next((row for m in modules for row in m["lessons"] if not row["ready"]), None)
            empty = next((m for m in modules if not m["lessons"]), None)
            unfinished_final = next(
                (row for row in [m["final"] for m in modules] + [_outline_final_row(getattr(course, "final", None))]
                 if row and not row["ready"]), None,
            )
            if unfinished is None and unfinished_final is not None and not empty_module_exists(modules):
                next_action = {
                    "kind": "link", "label": "Open the final",
                    "href": reverse("hybrid-final-edit", args=[unfinished_final["final"].pk]),
                }
            elif unfinished is not None:
                next_action = {
                    "kind": "link", "label": "Open the lesson",
                    "href": reverse("hybrid-lesson-edit", args=[unfinished["lesson"].pk]),
                }
            elif empty is not None:
                next_action = {
                    "kind": "dialog", "label": "Add a lesson", "dialog": "lesson-dialog",
                    "href": f"?new=lesson&module={empty['module'].pk}", "module": empty["module"].pk,
                }
            else:
                next_action = {"kind": "publish", "label": "Publish changes" if has_published else "Publish"}
    lesson_module = request.GET.get("module") if request.GET.get("new") == "lesson" else None
    return {
        "course": course,
        "version": version,
        "editable": editable,
        "summary": summary,
        "has_published": has_published,
        "modules": modules,
        "course_final": _outline_final_row(getattr(course, "final", None)),
        "next_action": next_action,
        "blockers": course_blockers(course) if editable else [],
        "lesson_module": forms_in_play.get("lesson_module") or lesson_module,
        "rename_module": next(
            (m["module"] for m in modules if request.GET.get("rename") == f"module-{m['module'].pk}"), None,
        ),
        "confirm_module": next(
            (m["module"] for m in modules if request.GET.get("confirm") == f"module-{m['module'].pk}"), None,
        ),
        **forms_in_play,
    }


@login_required
def course_publish(request, course_id):
    """Publish changes to a live course (2026-12-03): what learners will see
    changed, who moves to the new version and is told, and the button that
    publishes. A course's first publish happens on the outline itself."""
    _require_instructor(request.user)
    course, draft_copy = _outline_course(course_id)
    if draft_copy is not None:
        return redirect("hybrid-course-publish", course_id=draft_copy.pk)
    version = course.programme_version
    if version.status != ProgrammeVersion.Status.DRAFT or updates.previous_version(version) is None:
        return redirect("hybrid-course-edit", course_id=course.pk)
    blockers = course_blockers(course)
    if request.method == "POST":
        if blockers:
            messages.error(request, "This course is not ready to publish yet: " + " ".join(blockers))
            return redirect("hybrid-course-edit", course_id=course.pk)
        _publish_edition_action(request, version.pk, programme=version.programme, course=course)
        return redirect("hybrid-course-edit", course_id=course.pk)
    changes = updates.pending_changes(course)
    new = sum(1 for item in changes if item["change"] == "new")
    return render_student_page(request, "hybrid/course_publish.html", {
        "course": course,
        "changes": changes,
        "new_count": new,
        "updated_count": len(changes) - new,
        "redo_count": sum(1 for item in changes if item["practical"]),
        "learners": updates.learners_to_move(version).values("student").distinct().count(),
        "blockers": blockers,
    })


def _course_links(lesson):
    """Courses a Theory lesson's reading can link to, with the learner URL
    each opens: live theory programmes and published Theory & Practical
    courses other than this lesson's own."""
    links = []
    for programme in Programme.objects.filter(learning_track=Programme.Track.THEORY, is_active=True).order_by("name"):
        links.append({"title": programme.name, "group": "Theory courses", "url": f"{reverse('roadmap')}?programme={programme.code}"})
    own = lesson.module.course.programme_version.programme_id
    published = (
        HybridCourse.objects.filter(
            is_published=True,
            programme_version__status=ProgrammeVersion.Status.PUBLISHED,
            programme_version__programme__is_active=True,
        )
        .exclude(programme_version__programme_id=own)
        .select_related("programme_version__programme")
        .order_by("title")
    )
    seen = set()
    for course in published:
        programme = course.programme_version.programme
        if programme.pk in seen:
            continue
        seen.add(programme.pk)
        links.append({
            "title": course.title, "group": "Theory & Practical courses",
            "url": f"{reverse('hybrid-roadmap')}?programme={programme.code}",
        })
    return links


@login_required
@transaction.atomic
def course_edit(request, course_id):
    """The course outline: modules and their lessons on one page.

    Modules fold open like a checklist; each lesson shows its type and
    whether anything is still missing. The "Your next step" banner names the
    one thing to do next. Lessons are added, moved and removed here, modules
    are added, renamed, moved and removed here, and the course is published
    from here.

    A published course is shown read-only with a "Make changes" button,
    which opens a draft copy behind the scenes (the learner-facing version is
    untouched until the changes are published).
    """
    _require_instructor(request.user)
    course, draft_copy = _outline_course(course_id)
    if draft_copy is not None:
        return redirect("hybrid-course-edit", course_id=draft_copy.pk)
    version = course.programme_version
    editable = version.status == ProgrammeVersion.Status.DRAFT
    forms_in_play = {
        "module_form": OutlineModuleForm(auto_id="module_%s"),
        "lesson_form": NewLessonForm(auto_id="lesson_%s"),
        "details_form": CourseDetailsForm(
            initial={"title": course.title, "description": course.description}, auto_id="details_%s",
        ),
        "rename_form": None,
    }

    def _render(status=200):
        context = _outline_context(request, course, editable, forms_in_play)
        return render_student_page(request, "hybrid/course_detail.html", context, status=status)

    def _back():
        return redirect("hybrid-course-edit", course_id=course.pk)

    if request.method != "POST":
        return _render()
    action = request.POST.get("action")

    if not editable:
        if action == "start_changes":
            draft = clone_to_draft(version)
            copy = draft.hybrid_courses.get(code=course.code)
            messages.success(request, "You can change the course now. Learners keep the published version until you publish your changes.")
            return redirect("hybrid-course-edit", course_id=copy.pk)
        raise Http404("This course is published. Choose Make changes first.")

    if action == "publish":
        blockers = course_blockers(course)
        if blockers:
            messages.error(request, "This course is not ready to publish yet: " + " ".join(blockers))
            return _back()
        _publish_edition_action(request, version.pk, programme=version.programme, course=course)
        return _back()
    if action == "update_course":
        form = CourseDetailsForm(request.POST, auto_id="details_%s")
        forms_in_play["details_form"] = form
        if form.is_valid():
            course.title = form.cleaned_data["title"]
            course.description = form.cleaned_data["description"]
            course.save(update_fields=("title", "description"))
            messages.success(request, "Course details saved.")
            return _back()
        return _render(status=400)
    if action == "create_module":
        form = OutlineModuleForm(request.POST, auto_id="module_%s")
        forms_in_play["module_form"] = form
        if form.is_valid():
            HybridModule.objects.create(
                course=course,
                code=_unique_slug(HybridModule, "code", form.cleaned_data["title"], course=course),
                title=form.cleaned_data["title"],
                description=form.cleaned_data["description"],
                order=course.hybrid_modules.count() + 1,
            )
            messages.success(request, "Module added.")
            return _back()
        return _render(status=400)
    if action == "rename_module":
        module = get_object_or_404(HybridModule, pk=request.POST.get("module_id"), course=course)
        form = OutlineModuleForm(request.POST, auto_id="rename_%s")
        if form.is_valid():
            module.title = form.cleaned_data["title"]
            module.description = form.cleaned_data["description"]
            module.save(update_fields=("title", "description"))
            messages.success(request, "Module renamed.")
            return _back()
        forms_in_play["rename_form"] = form
        forms_in_play["rename_target"] = module
        return _render(status=400)
    if action == "move_module":
        module = get_object_or_404(HybridModule, pk=request.POST.get("module_id"), course=course)
        _move(
            HybridModule.objects.filter(course=course).order_by("order", "title"),
            module,
            request.POST.get("direction"),
        )
        return _back()
    if action == "delete_module":
        module = get_object_or_404(HybridModule, pk=request.POST.get("module_id"), course=course)
        if demonstrations.lesson_is_recording(module.hybrid_lessons.values_list("id", flat=True)):
            messages.error(request, MODULE_RECORDING_IN_USE)
            return _back()
        try:
            module.delete()
            messages.success(request, "Module removed.")
        except ProtectedError:
            messages.error(request, "This module still has lessons. Remove its lessons first.")
        return _back()
    if action == "add_module_final":
        module = get_object_or_404(HybridModule, pk=request.POST.get("module_id"), course=course)
        final, _created = FinalAssessment.objects.get_or_create(
            module=module, defaults={"kind": FinalAssessment.Kind.MODULE},
        )
        return redirect("hybrid-final-edit", final_id=final.pk)
    if action == "add_course_final":
        final, _created = FinalAssessment.objects.get_or_create(
            course=course, defaults={
                "kind": FinalAssessment.Kind.COURSE, "time_limit_minutes": 180, "pass_mark": 80, "max_attempts": 3,
            },
        )
        return redirect("hybrid-final-edit", final_id=final.pk)
    if action == "create_lesson":
        module = get_object_or_404(HybridModule, pk=request.POST.get("module_id"), course=course)
        form = NewLessonForm(request.POST, auto_id="lesson_%s")
        if form.is_valid():
            lesson = HybridLesson.objects.create(
                module=module,
                slug=_unique_slug(HybridLesson, "slug", form.cleaned_data["title"], module=module),
                title=form.cleaned_data["title"],
                kind=form.cleaned_data["kind"],
                order=module.hybrid_lessons.count() + 1,
            )
            messages.success(request, "Lesson added. Write its reading next.")
            return redirect("hybrid-lesson-edit", lesson_id=lesson.pk)
        forms_in_play["lesson_form"] = form
        forms_in_play["lesson_module"] = str(module.pk)
        return _render(status=400)
    if action in ("move_lesson", "delete_lesson"):
        lesson = get_object_or_404(HybridLesson, pk=request.POST.get("lesson_id"), module__course=course)
        if action == "move_lesson":
            _move(
                HybridLesson.objects.filter(module=lesson.module).order_by("order", "title"),
                lesson,
                request.POST.get("direction"),
            )
            return _back()
        if demonstrations.lesson_is_recording([lesson.pk]):
            messages.error(request, LESSON_RECORDING_IN_USE)
            return _back()
        lesson.delete()
        _renumber(HybridLesson.objects.filter(module=lesson.module).order_by("order", "title"))
        messages.success(request, "Lesson removed.")
        return _back()
    return _back()


@login_required
@transaction.atomic
def module_edit(request, module_id):
    _require_instructor(request.user)
    module = _draft_module(module_id)
    lessons = list(module.hybrid_lessons.order_by("order", "title"))
    # The lesson list describes what each lesson holds: its type, whether the
    # theory has been written, the step or material count, and what publication
    # still wants from it — the editor serves both lesson types, so readiness
    # is computed for each in its own shape.
    lesson_rows = [
        {
            "lesson": lesson,
            "is_interactive": lesson.kind == HybridLesson.Kind.INTERACTIVE_PRACTICAL,
            "kind_label": lesson.get_kind_display(),
            "step_count": lesson.practical_steps.count(),
            "material_count": lesson.materials.count(),
            "has_theory": bool(plain_text(lesson.theory).strip()),
            "issues": lesson_issues(lesson),
        }
        for lesson in lessons
    ]
    form = ModuleForm(initial={"title": module.title, "description": module.description})
    lesson_form = LessonDetailsForm()

    def _render(status=200):
        return render_student_page(request, "hybrid/module_detail.html", {
            "module": module,
            "form": form,
            "lessons": lessons,
            "lesson_rows": lesson_rows,
            "lesson_form": lesson_form,
            "interactive_count": sum(1 for row in lesson_rows if row["is_interactive"]),
            "theory_count": sum(1 for row in lesson_rows if row["has_theory"]),
            "not_ready_count": sum(1 for row in lesson_rows if row["issues"]),
            # ?confirm=lesson-<pk> opens that lesson's removal confirmation
            # without JavaScript; with JavaScript the Remove control opens the
            # same dialog directly.
            "confirm_lesson": next(
                (row["lesson"] for row in lesson_rows if request.GET.get("confirm") == f"lesson-{row['lesson'].pk}"),
                None,
            ),
        }, status=status)

    if request.method == "POST":
        action = request.POST.get("action")
        if action == "create_lesson":
            lesson_form = LessonDetailsForm(request.POST)
            if lesson_form.is_valid():
                # A POST from before the type existed (or with the select
                # blank) means Interactive Practical — the only type the
                # builder has ever created.
                kind = lesson_form.cleaned_data["kind"] or HybridLesson.Kind.INTERACTIVE_PRACTICAL
                lesson = HybridLesson.objects.create(
                    module=module,
                    slug=_unique_slug(HybridLesson, "slug", lesson_form.cleaned_data["title"], module=module),
                    title=lesson_form.cleaned_data["title"],
                    summary=lesson_form.cleaned_data["summary"],
                    kind=kind,
                    order=module.hybrid_lessons.count() + 1,
                )
                if kind == HybridLesson.Kind.GUIDED_MATERIAL_STUDY:
                    messages.success(request, "Guided Material Study lesson created — write the theory, then attach the supporting materials.")
                else:
                    messages.success(request, "Interactive Practical lesson created — add the theory, then record the demonstration in the Studio.")
                # The approved authoring order: details and theory first (stages
                # 1–2 of the editor), the Demonstration Studio from there.
                return redirect("hybrid-lesson-edit", lesson_id=lesson.pk)
            # The Add-lesson dialog reopens with the errors and entered values.
            return _render(status=400)
        if action == "move_lesson":
            lesson = get_object_or_404(HybridLesson, pk=request.POST.get("lesson_id"), module=module)
            _move(
                HybridLesson.objects.filter(module=module).order_by("order", "title"),
                lesson,
                request.POST.get("direction"),
            )
            return redirect("hybrid-module-edit", module_id=module.pk)
        if action == "delete_lesson":
            lesson = get_object_or_404(HybridLesson, pk=request.POST.get("lesson_id"), module=module)
            if demonstrations.lesson_is_recording([lesson.pk]):
                messages.error(request, LESSON_RECORDING_IN_USE)
                return redirect("hybrid-module-edit", module_id=module.pk)
            lesson.delete()
            messages.success(request, "Lesson removed.")
            return redirect("hybrid-module-edit", module_id=module.pk)

        form = ModuleForm(request.POST)
        if form.is_valid():
            module.title = form.cleaned_data["title"]
            module.description = form.cleaned_data["description"]
            module.save(update_fields=("title", "description"))
            messages.success(request, "Module updated.")
            return redirect("hybrid-module-edit", module_id=module.pk)
    else:
        form = ModuleForm(initial={"title": module.title, "description": module.description})

    return _render()


@login_required
@transaction.atomic
def lesson_demonstration_studio(request, lesson_id):
    """The Demonstration Studio for one Theory + guided practical lesson
    (approved style 2026-12-03): Record → Review → Done on one page.

    Record: the instructor works in the simulator while the studio records.
    Review: a stopped recording's proposed steps are added to the lesson, and
    every saved step's wording is edited here (name, what the learner does,
    what they see when it is done, hint); steps move and are removed here too.
    Done: what the lesson still needs, and the way back to the course.
    """
    _require_instructor(request.user)
    lesson = _draft_lesson(lesson_id)
    if lesson.kind == HybridLesson.Kind.GUIDED_MATERIAL_STUDY:
        # A Theory lesson has nothing to record: its page is the lesson editor.
        return redirect("hybrid-lesson-edit", lesson.pk)
    version_id = request.POST.get("version") or request.GET.get("version")
    if version_id:
        version = get_object_or_404(AssessmentVersion, pk=version_id, assessment__lesson=lesson)
        return _version_studio(request, lesson, version)
    studio_url = reverse("hybrid-lesson-demonstration-studio", args=[lesson.pk])
    steps = list(lesson.practical_steps.order_by("order", "id"))
    forms_by_step = {step.pk: StudioStepForm(instance=step, prefix=f"step-{step.pk}") for step in steps}
    status = 200
    if request.method == "POST":
        action = request.POST.get("action")
        step = get_object_or_404(PracticalStep, pk=request.POST.get("step_id"), lesson=lesson)
        if action == "save_step":
            form = StudioStepForm(request.POST, instance=step, prefix=f"step-{step.pk}")
            if form.is_valid():
                form.save()
                messages.success(request, f"Step {steps.index(step) + 1} saved.")
                return redirect(f"{studio_url}?stage=review#step-{step.pk}")
            forms_by_step[step.pk] = form
            messages.error(request, f"Step {steps.index(step) + 1} was not saved. Check the highlighted fields.")
            status = 400
        elif action == "move_step":
            _move(PracticalStep.objects.filter(lesson=lesson).order_by("order", "id"), step, request.POST.get("direction"))
            return redirect(f"{studio_url}?stage=review#step-{step.pk}")
        elif action == "delete_step":
            try:
                step.delete()
            except ProtectedError:
                messages.error(request, f"“{step.title}” is used by a practical workflow, so it can't be removed here.")
            else:
                _renumber(PracticalStep.objects.filter(lesson=lesson).order_by("order", "id"))
                messages.success(request, "Step removed.")
            return redirect(f"{studio_url}?stage=review")
        else:
            return HttpResponse(status=400)
    elif request.method != "GET":
        return HttpResponse(status=405)

    stage = request.GET.get("stage")
    if status == 400:
        stage = "review"
    if stage not in ("record", "review", "done"):
        stage = "review" if steps else "record"
    modules = list(lesson.module.course.hybrid_modules.order_by("order", "title").values_list("pk", flat=True))
    step_cards = []
    for number, step in enumerate(steps, start=1):
        form = forms_by_step[step.pk]
        step_cards.append({
            "step": step,
            "number": number,
            "first": number == 1,
            "last": number == len(steps),
            "form": form,
            "open": form.is_bound,
            "screen": _screen_label(step.screen),
            "checks": [condition.describe() for condition in step.conditions.order_by("order", "id")
                       if condition.kind != VerificationCondition.Kind.SAVED_RECORD or condition.record_kind in VERIFY_RECORDS],
        })
    # Steps follow the simulator page by page: consecutive steps on one
    # screen and form section are one foldable group ("Create UCR › Exporter").
    step_groups = []
    for card in step_cards:
        step = card["step"]
        key = (step.screen, step.section)
        if not step_groups or step_groups[-1]["key"] != key:
            label = card["screen"] or "Simulator"
            step_groups.append({"key": key, "label": f"{label} › {step.section}" if step.section else label, "cards": []})
        step_groups[-1]["cards"].append(card)
    for group in step_groups:
        group["open"] = any(card["open"] for card in group["cards"])
    return render_student_page(request, "hybrid/demonstration_studio.html", {
        "title": f"Studio · {lesson.title}",
        "lesson": lesson,
        "module_number": modules.index(lesson.module_id) + 1,
        "stage": stage,
        "step_cards": step_cards,
        "step_groups": step_groups,
        "issues": lesson_issues(lesson),
        "step_issues": [issue for issue in lesson_issues(lesson) if issue.startswith("Step ")],
        "has_summary": bool(lesson.summary.strip()),
        "has_theory": bool(plain_text(lesson.theory).strip()),
        # The simulator is framed in development only: the frame safety
        # middleware keeps instructor frame traffic read-only there.
        "simulator_frame_url": reverse("simulator-portal") if settings.DEBUG else "",
        "demonstration_recording": demonstrations.recording_enabled(),
    }, status=status)


#: Assessment set-up on a Theory + guided practical lesson (2026-12-03).
_ASSESSMENT_ACTIONS = ("add_assessment", "delete_assessment", "set_time_limit", "add_version", "delete_version")


def _assessment_rows(lesson):
    rows = []
    for assessment in lesson.assessments.order_by("order", "id").prefetch_related("versions__documents"):
        versions = []
        for number, version in enumerate(assessment.versions.all(), start=1):
            versions.append({
                "version": version,
                "number": number,
                "issues": version.issues(),
                "checks": len(version.checks or []),
                "documents": len(version.documents.all()),
            })
        rows.append({"assessment": assessment, "versions": versions})
    return rows


def _assessment_action(request, lesson, action):
    """Add or remove an assessment or a version, or change a time limit.
    A new version opens straight in the studio, ready to record."""
    editor = reverse("hybrid-lesson-edit", args=[lesson.pk]) + "#assessments"
    if action == "add_assessment":
        LessonAssessment.objects.create(lesson=lesson, order=lesson.assessments.count() + 1)
        return redirect(editor)
    assessment = get_object_or_404(LessonAssessment, pk=request.POST.get("assessment_id"), lesson=lesson)
    if action == "delete_assessment":
        assessment.delete()
        _renumber(LessonAssessment.objects.filter(lesson=lesson).order_by("order", "id"))
        messages.success(request, "Assessment removed.")
        return redirect(editor)
    if action == "set_time_limit":
        raw = request.POST.get("time_limit_minutes", "")
        if not raw.isdigit() or not 5 <= int(raw) <= 300:
            messages.error(request, "Choose a time limit between 5 and 300 minutes.")
            return redirect(editor)
        assessment.time_limit_minutes = int(raw)
        assessment.save(update_fields=("time_limit_minutes",))
        messages.success(request, f"Assessment {assessment.order} time limit saved.")
        return redirect(editor)
    if action == "add_version":
        version = AssessmentVersion.objects.create(assessment=assessment, order=assessment.versions.count() + 1)
        return redirect(reverse("hybrid-lesson-demonstration-studio", args=[lesson.pk]) + f"?version={version.pk}&stage=record")
    version = get_object_or_404(AssessmentVersion, pk=request.POST.get("version_id"), assessment=assessment)
    version.delete()
    _renumber(AssessmentVersion.objects.filter(assessment=assessment).order_by("order", "id"))
    messages.success(request, "Version removed.")
    return redirect(editor)


def _version_studio(request, lesson, version, final=None):
    """The studio for one assessment version (2026-12-03): Record the task
    once with the values learners must enter; Review the task wording, the
    learner documents and which saved values are marked; Done.

    A module or course final's task version uses the same page; its
    recording is held by a lesson of the module or course (``lesson``)."""
    from . import conversion

    if final is not None:
        url = reverse("hybrid-final-studio", args=[final.pk]) + f"?version={version.pk}"
    else:
        url = reverse("hybrid-lesson-demonstration-studio", args=[lesson.pk]) + f"?version={version.pk}"
    status = 200
    upload_form = PanelAttachmentForm(label_suffix="")
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "save_task":
            version.task = request.POST.get("task", "").strip()
            version.save(update_fields=("task",))
            messages.success(request, "Task saved.")
            return redirect(url + "&stage=review")
        if action == "add_document":
            upload_form = PanelAttachmentForm(request.POST, request.FILES, label_suffix="")
            if upload_form.is_valid():
                AssessmentDocument.objects.create(
                    version=version, file=upload_form.cleaned_data["file"], order=version.documents.count() + 1,
                )
                messages.success(request, "Document added.")
                return redirect(url + "&stage=review")
            status = 400
        elif action == "delete_document":
            get_object_or_404(AssessmentDocument, pk=request.POST.get("document_id"), version=version).delete()
            _renumber(AssessmentDocument.objects.filter(version=version).order_by("order", "id"))
            messages.success(request, "Document removed.")
            return redirect(url + "&stage=review")
        elif action == "save_checks":
            try:
                session = conversion.conversion_session(request.user, lesson, request.POST.get("session_id"))
            except (demonstrations.DemonstrationError, ValidationError):
                messages.error(request, "That recording can't be used any more. Record the task again.")
                return redirect(url + "&stage=record")
            checks = conversion.version_checks(session, set(request.POST.getlist("check")))
            if not checks:
                messages.error(request, "Tick at least one value to mark.")
                return redirect(url + "&stage=review")
            version.checks = checks
            version.recorded_at = timezone.now()
            version.save(update_fields=("checks", "recorded_at"))
            messages.success(request, f"{len(checks)} value{'s' if len(checks) != 1 else ''} will be marked.")
            return redirect(url + "&stage=review")
        elif status == 200:
            return HttpResponse(status=400)
    elif request.method != "GET":
        return HttpResponse(status=405)

    stage = request.GET.get("stage")
    if status == 400:
        stage = "review"
    if stage not in ("record", "review", "done"):
        stage = "review" if version.checks else "record"
    modules = list(lesson.module.course.hybrid_modules.order_by("order", "title").values_list("pk", flat=True))
    owner = final if final is not None else version.assessment
    number = list(owner.versions.order_by("order", "id").values_list("pk", flat=True)).index(version.pk) + 1
    if final is not None:
        from .finals import final_label

        name = final_label(final)
        place = {
            "version_eyebrow": f"Studio · {name} · Task version {number}",
            "version_heading": f"{name}: task version {number}",
            "version_back_url": reverse("hybrid-final-edit", args=[final.pk]) + "#task",
            "version_back_label": name,
        }
    else:
        place = {
            "version_eyebrow": f"Studio · Assessment {version.assessment.order} · Version {number}",
            "version_heading": f"{lesson.title}: Assessment {version.assessment.order}, version {number}",
            "version_back_url": reverse("hybrid-lesson-edit", args=[lesson.pk]) + "#assessments",
            "version_back_label": lesson.title,
        }
    return render_student_page(request, "hybrid/demonstration_studio.html", {
        **place,
        "title": place["version_eyebrow"],
        "lesson": lesson,
        "module_number": modules.index(lesson.module_id) + 1,
        "stage": stage,
        "version": version,
        "version_number": number,
        "version_issues": version.issues(),
        "marked": [
            {"label": check["label"], "value": "Yes" if check["value"] is True else check["value"]}
            for check in version.checks
        ],
        "documents": list(version.documents.order_by("order", "id")),
        "upload_form": upload_form,
        "simulator_frame_url": reverse("simulator-portal") if settings.DEBUG else "",
        "demonstration_recording": demonstrations.recording_enabled(),
    }, status=status)


def _screen_label(route):
    from .conversion import _screen_label as label

    return label(route) if route else ""

def lesson_edit(request, lesson_id):
    """The four-stage lesson editor: Lesson Details, Theory & Guidance,
    Practical Activities, Review & Publish.

    Stages 1 and 2 are the lesson's own record and save together. Stage 3 is
    one integrated card per ``PracticalStep``: the activity's instructions,
    screen and every check hanging off it are saved by that card's own POST, so
    editing one activity never validates or rewrites its siblings. Structural
    actions (add, move, remove, and the check bookkeeping around a card) post
    their own small forms and come straight back to the stage they belong to.
    A Guided Material Study lesson renders stage 3 as its materials stage
    instead: supporting documents to attach and optional knowledge checks to
    write, each card behaving exactly like an activity card.
    """
    _require_instructor(request.user)
    lesson = _draft_lesson(lesson_id)
    is_guided = lesson.kind == HybridLesson.Kind.GUIDED_MATERIAL_STUDY
    steps = list(lesson.practical_steps.order_by("order", "id"))
    checks = list(lesson.knowledge_checks.order_by("order", "id"))
    action = request.POST.get("action") if request.method == "POST" else None
    # Only a lesson POST carries the lesson's own fields; binding the details
    # and theory forms to any other action would light up errors nobody typed.
    lesson_data = request.POST if action == "save_lesson" else None
    lesson_form = LessonDetailsForm(lesson_data, initial={"title": lesson.title, "summary": lesson.summary}, label_suffix="")
    theory_form = TheoryForm(lesson_data, body=lesson.theory, label_suffix="")
    cards = {step.pk: _activity_card(step) for step in steps}
    check_cards = {check.pk: _check_card(check) for check in checks}
    status = 200

    if request.method == "POST":
        # A guided lesson has no simulator walkthrough: steps attached to one
        # would be invisible in its workspace yet still demanded by completion.
        if is_guided and action in _STEP_ACTIONS:
            messages.error(request, "Guided Material Study lessons have no practical activities — write the theory and attach materials instead.")
            return redirect(_editor_url(lesson, "activities"))
        if action == "add_condition":
            step = get_object_or_404(PracticalStep, pk=request.POST.get("step_id"), lesson=lesson)
            # The instructor says which check they mean, so a record check is
            # born as one instead of arriving as a navigation placeholder that
            # has to be re-typed before it can be saved.
            kind = request.POST.get("kind", "")
            if kind not in VerificationCondition.Kind.values:
                messages.error(request, "Choose the type of check to add.")
                return redirect(_editor_url(lesson, "activities"))
            VerificationCondition.objects.create(
                step=step,
                kind=kind,
                order=step.conditions.count() + 1,
            )
            return redirect(_editor_url(lesson, "activities"))
        if action == "delete_condition":
            condition = get_object_or_404(
                VerificationCondition, pk=request.POST.get("condition_id"), step__lesson=lesson,
            )
            step = condition.step
            condition.delete()
            _renumber(VerificationCondition.objects.filter(step=step).order_by("order", "id"))
            return redirect(_editor_url(lesson, "activities"))
        if action == "move_condition":
            condition = get_object_or_404(
                VerificationCondition, pk=request.POST.get("condition_id"), step__lesson=lesson,
            )
            _move(
                VerificationCondition.objects.filter(step=condition.step).order_by("order", "id"),
                condition,
                request.POST.get("direction"),
            )
            return redirect(_editor_url(lesson, "activities"))
        if action == "add_material":
            upload = (PanelAttachmentForm if is_guided else MaterialUploadForm)(request.POST, request.FILES)
            if upload.is_valid():
                LessonMaterial.objects.create(
                    lesson=lesson,
                    file=upload.cleaned_data["file"],
                    order=lesson.materials.count() + 1,
                )
            else:
                messages.error(request, " ".join(error for errors in upload.errors.values() for error in errors))
            return redirect(_editor_url(lesson, "activities"))
        if action == "delete_material":
            material = get_object_or_404(LessonMaterial, pk=request.POST.get("material_id"), lesson=lesson)
            # The stored file is never deleted with the row: a draft cloned
            # from a published edition shares the same blob, and removing the
            # row must not take the published edition's document with it.
            material.delete()
            _renumber(LessonMaterial.objects.filter(lesson=lesson).order_by("order", "id"))
            return redirect(_editor_url(lesson, "activities"))
        if action == "move_material":
            _move(
                LessonMaterial.objects.filter(lesson=lesson).order_by("order", "id"),
                get_object_or_404(LessonMaterial, pk=request.POST.get("material_id"), lesson=lesson),
                request.POST.get("direction"),
            )
            return redirect(_editor_url(lesson, "activities"))
        if action == "add_check":
            # A check is born as an editable card, like an activity; it stays
            # blank until its own form accepts a question a learner could answer.
            KnowledgeCheck.objects.create(
                lesson=lesson,
                options=["", "", "", ""],
                order=lesson.knowledge_checks.count() + 1,
            )
            return redirect(_editor_url(lesson, "activities"))
        if action == "save_check":
            check = get_object_or_404(KnowledgeCheck, pk=request.POST.get("check_id"), lesson=lesson)
            card = _check_card(check, request.POST)
            if card["form"].is_valid():
                card["form"].save()
                messages.success(request, "Knowledge check saved.")
                return redirect(_editor_url(lesson, "activities"))
            # The refused card is re-rendered carrying its own errors; every
            # other card keeps whatever the page was built with.
            check_cards[check.pk] = card
            messages.error(request, "The knowledge check was not saved — check the highlighted fields.")
            status = 400
        if action == "delete_check":
            check = get_object_or_404(KnowledgeCheck, pk=request.POST.get("check_id"), lesson=lesson)
            check.delete()
            _renumber(KnowledgeCheck.objects.filter(lesson=lesson).order_by("order", "id"))
            return redirect(_editor_url(lesson, "activities"))
        if action == "move_check":
            _move(
                KnowledgeCheck.objects.filter(lesson=lesson).order_by("order", "id"),
                get_object_or_404(KnowledgeCheck, pk=request.POST.get("check_id"), lesson=lesson),
                request.POST.get("direction"),
            )
            return redirect(_editor_url(lesson, "activities"))
        if action == "add_step":
            # An activity is born as an editable card, like the theory
            # builder's sections; the instructor fills it in on the row.
            PracticalStep.objects.create(
                lesson=lesson,
                key=_unique_slug(PracticalStep, "key", "New activity", lesson=lesson),
                title="New activity",
                order=lesson.practical_steps.count() + 1,
            )
            return redirect(_editor_url(lesson, "activities"))
        if action == "delete_step":
            step = get_object_or_404(PracticalStep, pk=request.POST.get("step_id"), lesson=lesson)
            try:
                step.delete()
            except ProtectedError:
                messages.error(
                    request,
                    f'“{step.title}” belongs to a Practical Workflow — remove it from the workflow first.',
                )
            else:
                _renumber(PracticalStep.objects.filter(lesson=lesson).order_by("order", "id"))
            return redirect(_editor_url(lesson, "activities"))
        if action == "move_step":
            _move(
                PracticalStep.objects.filter(lesson=lesson).order_by("order", "id"),
                get_object_or_404(PracticalStep, pk=request.POST.get("step_id"), lesson=lesson),
                request.POST.get("direction"),
            )
            return redirect(_editor_url(lesson, "activities"))
        if action in _JOURNEY_ACTIONS:
            try:
                outcome = _journey_action(request, lesson, action)
            except (PermissionDenied, ValidationError) as error:
                messages.error(request, _error_text(error))
            else:
                messages.success(request, outcome)
            return redirect(_editor_url(lesson, "activities"))
        if action == "save_activity":
            step = get_object_or_404(PracticalStep, pk=request.POST.get("step_id"), lesson=lesson)
            card = _activity_card(step, request.POST)
            # Only the forms this page actually carried are validated and saved:
            # a check added since the page was built is neither rewritten by its
            # absence nor refused for fields nobody was shown.
            shown = [entry["form"] for entry in card["checks"] if entry["form"].is_bound]
            if card["form"].is_valid() and all(form.is_valid() for form in shown):
                card["form"].save()
                for form in shown:
                    form.save()
                messages.success(request, "Activity updated.")
                return redirect(_editor_url(lesson, "activities"))
            # The refused card is re-rendered carrying its own errors; every
            # other card keeps whatever the page was built with.
            cards[step.pk] = card
            messages.error(request, f'“{step.title}” was not saved — check the highlighted fields.')
            status = 400
        if action in _ASSESSMENT_ACTIONS:
            if is_guided:
                return HttpResponse(status=400)
            return _assessment_action(request, lesson, action)
        if action == "save_lesson":
            side_panel = request.POST.get("side_panel", lesson.side_panel)
            if lesson_form.is_valid() and theory_form.is_valid() and side_panel in HybridLesson.SidePanel.values:
                lesson.title = lesson_form.cleaned_data["title"]
                lesson.summary = lesson_form.cleaned_data["summary"]
                lesson.theory = theory_form.cleaned_data["body"]
                lesson.side_panel = side_panel
                lesson.save(update_fields=("title", "summary", "theory", "side_panel"))
                messages.success(request, "Lesson updated.")
                return redirect(_editor_url(lesson, _lesson_stage(request)))
            messages.error(request, "Check the highlighted fields — nothing was saved.")
            status = 400

    # Both lesson types share one editor page (approved 2026-12-03): the
    # practical lesson swaps the attachment and question cards for its
    # recorded steps and the way into the Demonstration Studio.
    return render_student_page(request, "hybrid/lesson_editor.html", {
        "is_practical": not is_guided,
        "steps": steps,
        "assessments": _assessment_rows(lesson),
        "step_issues": [issue for issue in lesson_issues(lesson) if issue.startswith("Step ")],
        "assessment_issues": [issue for issue in lesson_issues(lesson) if issue.startswith("Assessment ")],
        "lesson": lesson,
        "lesson_form": lesson_form,
        "theory_form": theory_form,
        "materials": list(lesson.materials.order_by("order", "id")),
        "check_cards": [check_cards[check.pk] for check in checks],
        "has_theory": bool(plain_text(lesson.theory).strip()),
        "issues": lesson_issues(lesson),
        "module_number": list(
            lesson.module.course.hybrid_modules.order_by("order", "title").values_list("pk", flat=True)
        ).index(lesson.module_id) + 1,
        "course_links": _course_links(lesson),
        "side_panels": HybridLesson.SidePanel,
    }, status=status)


@login_required
def lesson_preview(request, lesson_id):
    """A draft lesson in the real student workspace, writing nothing.

    Reuses the Stage 2 workspace rendering — which creates no progress of
    any kind — against the draft content. Students can never reach it.
    """
    _require_instructor(request.user)
    from .views import lesson_workspace_context

    lesson = get_object_or_404(
        HybridLesson.objects.select_related("module__course__programme_version__programme"),
        pk=lesson_id,
    )
    if lesson.kind == HybridLesson.Kind.GUIDED_MATERIAL_STUDY:
        from .views import theory_lesson_context

        context = theory_lesson_context(lesson)
        context["preview_mode"] = True
        return render_student_page(request, "hybrid/theory_workspace.html", context)
    context = lesson_workspace_context(lesson)
    context["preview_mode"] = True
    return render_student_page(request, "hybrid/workspace.html", context)


# --- Journey organizer (course-level, draft editions only) ----------------------


def _draft_journey(journey_id):
    return get_object_or_404(
        PracticalJourney.objects.select_related("course__programme_version__programme"),
        pk=journey_id,
        course__programme_version__status=ProgrammeVersion.Status.DRAFT,
    )


def _error_text(error):
    if hasattr(error, "message_dict"):
        return " ".join(" ".join(items) for items in error.message_dict.values())
    if hasattr(error, "messages"):
        return " ".join(error.messages)
    return str(error)


def _journey_organizer_context(journey):
    assignments = journey_services.ordered_assignments(journey)
    bindings = {
        binding.condition_id: binding
        for binding in JourneyConditionBinding.objects.filter(
            condition__step__journey_assignment__journey=journey
        )
    }
    condition_rows = []
    for assignment in assignments:
        condition_rows.append({
            "assignment": assignment,
            "conditions": [
                {"condition": condition, "binding": bindings.get(condition.pk)}
                for condition in assignment.step.conditions.order_by("order", "id")
            ],
        })
    unassigned = PracticalStep.objects.filter(
        lesson__module__course=journey.course, journey_assignment__isnull=True,
    ).select_related("lesson")
    return {
        "journey": journey,
        "assignments": assignments,
        "entry_point": journey_services.entry_point(journey),
        "condition_rows": condition_rows,
        "unassigned_steps": list(unassigned),
        "issues": journey_services.structural_issues(journey),
        "unbound_issues": journey_services.unbound_condition_issues(journey),
        "dependency_form": DependencyForm(journey),
        "role_form": RecordRoleForm(),
        "journey_form": JourneyEditForm(
            initial={
                "title": journey.title,
                "description": journey.description,
                "start_mode": journey.start_mode,
            }
        ),
        "course": journey.course,
    }


@login_required
def course_journeys(request, course_id):
    """Organizer index: the draft course's journeys, their structural readiness
    and unbound conditions, and the create-journey form."""
    _require_instructor(request.user)
    course = _draft_course(course_id)
    journeys = [
        {
            "journey": journey,
            "issues": journey_services.structural_issues(journey)
            + journey_services.unbound_condition_issues(journey),
        }
        for journey in course.practical_journeys.order_by("order", "title")
    ]
    form = JourneyCreateForm(request.POST or None)
    if request.method == "POST":
        if form.is_valid():
            try:
                journey = journey_services.create_journey(
                    course.programme_version,
                    course,
                    title=form.cleaned_data["title"],
                    description=form.cleaned_data["description"],
                    start_mode=form.cleaned_data["start_mode"],
                )
            except (PermissionDenied, ValidationError) as error:
                messages.error(request, _error_text(error))
            else:
                messages.success(request, "Journey created.")
                return redirect("hybrid-journey-detail", journey_id=journey.pk)
            return redirect("hybrid-course-journeys", course_id=course.pk)
        messages.error(request, "The journey needs a title.")
        return redirect("hybrid-course-journeys", course_id=course.pk)
    return render_student_page(request, "hybrid/journey_organizer.html", {
        "title": f"Practical journeys · {course.title}",
        "course": course,
        "journeys": journeys,
        "form": form,
    })


@login_required
def journey_detail(request, journey_id):
    """The journey organizer: canonical step order, roles, dependencies,
    condition bindings, and structural readiness — draft editions only."""
    _require_instructor(request.user)
    journey = _draft_journey(journey_id)
    context = _journey_organizer_context(journey)

    if request.method == "POST":
        action = request.POST.get("action")
        try:
            if action == "save_journey":
                form = JourneyEditForm(request.POST)
                if form.is_valid():
                    journey_services.update_journey(
                        journey,
                        form.cleaned_data["title"],
                        form.cleaned_data["description"],
                        form.cleaned_data["start_mode"],
                    )
                    messages.success(request, "Journey updated.")
                else:
                    messages.error(request, "The journey needs a title.")
            elif action == "delete_journey":
                journey_services.delete_journey(journey)
                messages.success(request, "Journey deleted.")
                return redirect("hybrid-course-journeys", course_id=journey.course_id)
            elif action == "assign_step":
                # Look the step up by id alone: a step from another course is
                # refused by the service with a visible message, not a 404.
                step = get_object_or_404(PracticalStep, pk=request.POST.get("step_id"))
                journey_services.assign_step(journey, step)
                messages.success(request, "Step assigned to the journey.")
            elif action == "remove_step":
                assignment = get_object_or_404(JourneyStep, journey=journey, pk=request.POST.get("step_id"))
                journey_services.unassign_step(journey, assignment.step)
                messages.success(request, "Step removed from the journey.")
            elif action == "add_dependency":
                form = DependencyForm(journey, request.POST)
                if form.is_valid():
                    journey_services.add_dependency(
                        journey,
                        form.cleaned_data["predecessor"],
                        form.cleaned_data["dependent"],
                        form.cleaned_data["dependency_type"],
                        required_record_role=form.cleaned_data["required_record_role"],
                    )
                    messages.success(request, "Dependency added.")
                else:
                    messages.error(request, "The dependency was not added — check the selected steps.")
            elif action == "remove_dependency":
                dependency = get_object_or_404(
                    JourneyDependency, journey=journey, pk=request.POST.get("dependency_id"),
                )
                journey_services.remove_dependency(journey, dependency)
                messages.success(request, "Dependency removed.")
            elif action == "add_role":
                data = request.POST.copy()
                if not data.get("key") and data.get("label"):
                    data["key"] = _unique_slug(JourneyRecordRole, "key", data["label"], journey=journey)
                role_form = RecordRoleForm(data)
                if role_form.is_valid():
                    journey_services.create_record_role(
                        journey,
                        key=role_form.cleaned_data["key"],
                        label=role_form.cleaned_data["label"],
                        record_kind=role_form.cleaned_data["record_kind"],
                        required=role_form.cleaned_data["required"],
                        creation_mode=role_form.cleaned_data["creation_mode"],
                    )
                    messages.success(request, "Record role added.")
                else:
                    messages.error(request, "The record role needs a key and a shown name.")
            elif action == "save_role":
                role = get_object_or_404(JourneyRecordRole, journey=journey, pk=request.POST.get("role_id"))
                journey_services.update_record_role(role, {
                    "key": request.POST.get("key", ""),
                    "label": request.POST.get("label", ""),
                    "record_kind": request.POST.get("record_kind", ""),
                    "required": request.POST.get("required") == "on",
                    "creation_mode": request.POST.get("creation_mode", ""),
                })
                messages.success(request, "Record role updated.")
            elif action == "delete_role":
                role = get_object_or_404(JourneyRecordRole, journey=journey, pk=request.POST.get("role_id"))
                journey_services.delete_record_role(role)
                messages.success(request, "Record role removed.")
            elif action == "move_role":
                role = get_object_or_404(JourneyRecordRole, journey=journey, pk=request.POST.get("role_id"))
                journey_services.move_record_role(role, request.POST.get("direction"))
            elif action == "bind_condition":
                condition = get_object_or_404(
                    VerificationCondition,
                    pk=request.POST.get("condition_id"),
                    step__journey_assignment__journey=journey,
                )
                role = get_object_or_404(JourneyRecordRole, journey=journey, pk=request.POST.get("role_id"))
                journey_services.bind_condition(condition, role)
                messages.success(request, "Condition bound to the record role.")
            elif action == "unbind_condition":
                binding = get_object_or_404(
                    JourneyConditionBinding, pk=request.POST.get("binding_id"), role__journey=journey,
                )
                journey_services.unbind_condition(binding)
                messages.success(request, "Condition unbound.")
        except (PermissionDenied, ValidationError) as error:
            messages.error(request, _error_text(error))
        return redirect("hybrid-journey-detail", journey_id=journey.pk)

    return render_student_page(request, "hybrid/journey_detail.html", context)


# --- Module and course finals (2026-12-03) -----------------------------------------


def _draft_final(final_id):
    final = get_object_or_404(
        FinalAssessment.objects.select_related("module__course__programme_version", "course__programme_version"),
        pk=final_id,
    )
    if final.owner_course().programme_version.status != ProgrammeVersion.Status.DRAFT:
        raise Http404("This course is published. Choose Make changes first.")
    return final


def _host_lesson(final):
    """The lesson that holds a final's task recordings: the first lesson of
    its module, or of the course."""
    if final.kind == FinalAssessment.Kind.MODULE:
        lessons = final.module.hybrid_lessons.all()
    else:
        lessons = HybridLesson.objects.filter(module__course=final.course)
    return lessons.order_by("module__order", "order", "title").first()


def _question_card(question, post=None):
    prefix = f"question-{question.pk}"
    return {
        "question": question,
        "form": FinalQuestionForm(
            post if post is not None and f"{prefix}-prompt" in post else None,
            instance=question, prefix=prefix, label_suffix="",
        ),
    }


@login_required
@transaction.atomic
def final_edit(request, final_id):
    """One page for a module or course final: its settings, the simulator
    task's versions (recorded in the studio) and the question bank."""
    from .finals import final_label
    from .publishing import final_issues

    _require_instructor(request.user)
    final = _draft_final(final_id)
    course = final.owner_course()
    url = reverse("hybrid-final-edit", args=[final.pk])
    status = 200
    question_cards = {}
    settings_form = FinalSettingsForm(initial={
        "time_limit_minutes": final.time_limit_minutes, "pass_mark": final.pass_mark,
        "question_count": final.question_count, "max_attempts": final.max_attempts,
    }, label_suffix="")
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "save_settings":
            settings_form = FinalSettingsForm(request.POST, label_suffix="")
            if settings_form.is_valid():
                data = settings_form.cleaned_data
                final.time_limit_minutes = data["time_limit_minutes"]
                final.pass_mark = data["pass_mark"]
                final.question_count = data["question_count"]
                if final.kind == FinalAssessment.Kind.COURSE:
                    final.max_attempts = data["max_attempts"] or 3
                final.save()
                messages.success(request, "Settings saved.")
                return redirect(url)
            status = 400
        elif action == "add_version":
            if _host_lesson(final) is None:
                messages.error(request, "Add a lesson to the module first. The task is recorded through one of its lessons.")
                return redirect(url + "#task")
            version = AssessmentVersion.objects.create(final=final, order=final.versions.count() + 1)
            return redirect(reverse("hybrid-final-studio", args=[final.pk]) + f"?version={version.pk}&stage=record")
        elif action == "delete_version":
            get_object_or_404(AssessmentVersion, pk=request.POST.get("version_id"), final=final).delete()
            _renumber(AssessmentVersion.objects.filter(final=final).order_by("order", "id"))
            messages.success(request, "Version removed.")
            return redirect(url + "#task")
        elif action == "add_question":
            FinalQuestion.objects.create(final=final, options=["", "", "", ""], order=final.questions.count() + 1)
            return redirect(url + "#questions")
        elif action == "save_question":
            question = get_object_or_404(FinalQuestion, pk=request.POST.get("question_id"), final=final)
            card = _question_card(question, request.POST)
            if card["form"].is_valid():
                card["form"].save()
                messages.success(request, "Question saved.")
                return redirect(url + f"#question-{question.pk}")
            question_cards[question.pk] = card
            messages.error(request, "The question was not saved — check the highlighted fields.")
            status = 400
        elif action == "delete_question":
            get_object_or_404(FinalQuestion, pk=request.POST.get("question_id"), final=final).delete()
            _renumber(FinalQuestion.objects.filter(final=final).order_by("order", "id"))
            return redirect(url + "#questions")
        elif action == "move_question":
            _move(
                FinalQuestion.objects.filter(final=final).order_by("order", "id"),
                get_object_or_404(FinalQuestion, pk=request.POST.get("question_id"), final=final),
                request.POST.get("direction"),
            )
            return redirect(url + "#questions")
        elif action == "delete_final":
            final.delete()
            messages.success(request, "Final removed.")
            return redirect("hybrid-course-edit", course_id=course.pk)
        else:
            return HttpResponse(status=400)
    questions = list(final.questions.order_by("order", "id"))
    versions = []
    for number, version in enumerate(final.versions.order_by("order", "id"), start=1):
        versions.append({
            "version": version, "number": number, "checks": len(version.checks),
            "documents": version.documents.count(), "issues": version.issues(),
        })
    answerable = sum(1 for question in questions if question.answerable())
    return render_student_page(request, "hybrid/final_editor.html", {
        "title": f"{final_label(final)} · {course.title}",
        "final": final,
        "label": final_label(final),
        "course": course,
        "settings_form": settings_form,
        "versions": versions,
        "question_cards": [question_cards.get(question.pk) or _question_card(question) for question in questions],
        "answerable": answerable,
        "per_learner": min(final.question_count, answerable),
        "issues": final_issues(final),
        "host_lesson": _host_lesson(final),
    }, status=status)


@login_required
def final_studio(request, final_id):
    """The studio for one task version of a module or course final."""
    _require_instructor(request.user)
    final = _draft_final(final_id)
    version_id = request.POST.get("version") or request.GET.get("version")
    version = get_object_or_404(AssessmentVersion, pk=version_id, final=final)
    host = _host_lesson(final)
    if host is None:
        messages.error(request, "Add a lesson to the module first. The task is recorded through one of its lessons.")
        return redirect("hybrid-final-edit", final_id=final.pk)
    return _version_studio(request, host, version, final=final)


# --- Learner results and review (2026-12-03) -----------------------------------------


def _course_family(course):
    """The course in every edition: learners stay on the edition they joined,
    so their results sit on that edition's copy."""
    return HybridCourse.objects.filter(
        programme_version__programme=course.programme_version.programme, code=course.code,
    )


def final_result_rows(course):
    """One row per learner and final they have tried, waiting-for-review
    first, then the most recent."""
    from django.db.models import Q

    from . import finals

    family = _course_family(course)
    attempts = (
        FinalAttempt.objects.filter(
            Q(final__course__in=family) | Q(final__module__course__in=family), submitted_at__isnull=False,
        )
        .select_related("enrolment__student", "final__module__course", "final__course")
        .order_by("submitted_at")
    )
    grouped = {}
    for attempt in attempts:
        grouped.setdefault((attempt.enrolment_id, attempt.final_id), []).append(attempt)
    rows = []
    for tries in grouped.values():
        first = tries[0]
        enrolment, final = first.enrolment, first.final
        student = enrolment.student
        rows.append({
            "enrolment": enrolment,
            "final": final,
            "learner": student.get_full_name() or student.username,
            "username": student.username,
            "label": finals.final_label(final),
            "tries": len(tries),
            "best": max(attempt.score or 0 for attempt in tries),
            "passed": any(attempt.passed for attempt in tries),
            "locked": finals.locked(enrolment, final),
            "latest": tries[-1].submitted_at,
        })
    rows.sort(key=lambda row: (not row["locked"], -row["latest"].timestamp()))
    return rows


def waiting_count(course):
    return sum(1 for row in final_result_rows(course) if row["locked"])


@login_required
def course_results(request, course_id):
    """Learner results for a course's finals, with who is waiting for review."""
    _require_instructor(request.user)
    course = get_object_or_404(
        HybridCourse.objects.select_related("programme_version__programme"), pk=course_id,
        programme_version__programme__learning_track=Programme.Track.HYBRID,
    )
    rows = final_result_rows(course)
    return render_student_page(request, "hybrid/course_results.html", {
        "title": f"Learner results · {course.title}",
        "course": course,
        "waiting": [row for row in rows if row["locked"]],
        "others": [row for row in rows if not row["locked"]],
    })


def _try_view(attempt):
    """One submitted try as the instructor reviews it: every marked value with
    what the learner entered and what was expected, and every question with
    the learner's choice and the right answer."""
    from . import finals

    expected = {check["label"]: check["value"] for check in (attempt.version.checks if attempt.version else [])}
    lines = [
        {**line, "expected": ("Yes" if expected.get(line["label"]) is True else expected.get(line["label"], ""))}
        for line in attempt.result
    ]
    marked = {item["id"]: item for item in attempt.question_result}
    questions = []
    for number, question in enumerate(finals.questions_for(attempt), start=1):
        options = [text for text in (question.options or [])]
        chosen = marked.get(str(question.pk), {}).get("chosen")
        questions.append({
            "number": number,
            "prompt": question.prompt,
            "chosen": options[chosen] if isinstance(chosen, int) and 0 <= chosen < len(options) else "",
            "answer": options[question.answer_index] if question.answer_index < len(options) else "",
            "ok": marked.get(str(question.pk), {}).get("ok", False),
        })
    return {"attempt": attempt, "lines": lines, "questions": questions}


@login_required
@transaction.atomic
def final_review(request, final_id, enrolment_id):
    """Review one learner's tries at a final, and give another try when they
    have used them all."""
    from onboarding.models import Enrolment

    from . import finals

    _require_instructor(request.user)
    final = get_object_or_404(
        FinalAssessment.objects.select_related("module__course", "course"), pk=final_id,
    )
    enrolment = get_object_or_404(Enrolment.objects.select_related("student"), pk=enrolment_id)
    tries = list(
        FinalAttempt.objects.filter(enrolment=enrolment, final=final, submitted_at__isnull=False)
        .select_related("version").order_by("-submitted_at")
    )
    if not tries:
        raise Http404("This learner has not taken this final.")
    url = reverse("hybrid-final-review", args=[final.pk, enrolment.pk])
    if request.method == "POST":
        if request.POST.get("action") != "grant":
            return HttpResponse(status=400)
        if not finals.locked(enrolment, final):
            messages.error(request, "This learner still has a try left, so there is nothing to give.")
            return redirect(url)
        finals.grant(enrolment, final, request.user, request.POST.get("note", "")[:1000])
        messages.success(request, "Another try given. The learner has been told.")
        return redirect(url)
    student = enrolment.student
    course = final.owner_course()
    return render_student_page(request, "hybrid/final_review.html", {
        "title": f"Review · {student.get_full_name() or student.username}",
        "final": final,
        "label": finals.final_label(final),
        "course": course,
        "learner": student.get_full_name() or student.username,
        "username": student.username,
        "tries": [_try_view(attempt) for attempt in tries],
        "locked": finals.locked(enrolment, final),
        "passed": finals.has_passed(enrolment, final),
        "tries_left": finals.tries_left(enrolment, final),
        "grants": list(final.grants.filter(enrolment=enrolment).select_related("granted_by").order_by("-granted_at")),
        "results_url": reverse("hybrid-course-results", args=[course.pk]),
    })

