"""Stage 5 — end-to-end authoring, publishing, and progression verification.

Everything below exercises the real instructor and student views through
Django's test client (no direct model/service shortcuts for the actions
under test). Model/ORM access is used only to arrange preconditions and to
assert resulting state.
"""
import pytest
from django.contrib.auth.models import Group
from django.urls import reverse

from accounts.models import SimulatorCredential, User
from assessments.models import (
    AnswerOption,
    Assessment,
    AssessmentItem,
    LessonCheck,
    LessonCheckResponse,
    Question,
    QuestionVersion,
    TheoryAttempt,
    TheoryResponse,
)
from evaluations.models import PracticalEvaluation, Rubric, RubricCriterion, RubricVersion
from learning.models import Lesson, Module
from onboarding.models import DisclaimerAcceptance, DisclaimerVersion, Enrolment, Programme, ProgrammeVersion
from progress.models import LessonProgress, ModuleProgress, ProgrammeProgress
from reports.models import Certificate, CompletionRecord
from scenarios.models import Scenario, ScenarioAction, ScenarioActionDefinition, ScenarioAttempt, ScenarioState, ScenarioVersion


# --------------------------------------------------------------------------
# helpers


def csrf_from(response):
    import re

    content = response.content.decode() if hasattr(response, "content") else str(response)
    match = re.search(r'name="csrfmiddlewaretoken" value="([^"]*)"', content)
    assert match, "expected a CSRF token in the response"
    return match.group(1)


def simulator_session(client, user):
    """Give a logged-in student a live simulator credential session."""
    if not user.student_id:
        from accounts.models import allocate_student_id

        user.student_id = allocate_student_id(user.first_name or user.username)
        user.save(update_fields=("student_id",))
    credential, _ = SimulatorCredential.objects.get_or_create(user=user)
    credential.issue()
    session = client.session
    session["simulator_user_id"] = str(user.pk)
    session.save()


def add_question(client, assessment_pk, prompt, correct, wrong, correct_position="1", points="1"):
    url = reverse("assessment-question-add", args=[assessment_pk])
    response = client.post(
        url,
        {
            "csrfmiddlewaretoken": csrf_from(client.get(url)),
            "prompt": prompt,
            "points": points,
            "explanation": f"Explanation: {prompt}",
            "option_1": correct if correct_position == "1" else wrong,
            "option_2": wrong if correct_position == "1" else correct,
            "option_3": "",
            "option_4": "",
            "correct_position": correct_position if correct_position in ("1", "2") else "1",
        },
    )
    assert response.status_code == 302, f"question add failed: {response.status_code}"


def pass_practice(client, module, lesson):
    """Answer every practice question of one lesson correctly so it can close."""
    url = reverse("lesson-section", args=[module.code, lesson.slug, "practice"])
    for check in lesson.knowledge_checks.all():
        client.post(
            url,
            {"action": "answer_check", "check_id": str(check.pk), "option": str(check.question_version.options.get(is_correct=True).pk)},
        )



def _theory_practical(module, title, steps):
    """A guided practical on a theory module, as the retired practical builder made it."""
    scenario = Scenario.objects.create(code=title.lower().replace(" ", "-"), title=title, area="import")
    practical = ScenarioVersion.objects.create(
        scenario=scenario, module=module, version=1, assistance_mode="beginner",
        purpose=ScenarioVersion.Purpose.PRACTICE, reference_status=ScenarioVersion.ReferenceStatus.CONCEPTUAL,
        maximum_attempts=3, briefing="E2E briefing", learning_objective="E2E objective", initial_data={},
    )
    states = [
        ScenarioState.objects.create(scenario_version=practical, key=f"step-{order}", label=label, guidance=f"Complete this training step: {label}.", order=order, is_initial=order == 1)
        for order, label in enumerate(steps, start=1)
    ]
    terminal = ScenarioState.objects.create(scenario_version=practical, key="complete", label="Practical complete", guidance="The guided flow is complete.", order=len(states) + 1, is_terminal=True)
    for order, state in enumerate(states, start=1):
        ScenarioActionDefinition.objects.create(
            scenario_version=practical, code=f"complete-step-{order}", label=steps[order - 1],
            from_state=state, to_state=states[order] if order < len(states) else terminal,
            effects={f"step_{order}_completed": True}, success_feedback=f"{steps[order - 1]} completed in the training flow.",
            beginner_hint=f"The next guided action is: {steps[order - 1]}.", order=order,
        )
    rubric = Rubric.objects.create(code=f"{scenario.code}-rubric", title=f"{title} Completion Rubric")
    rubric_version = RubricVersion.objects.create(rubric=rubric, version=1, scenario_version=practical, pass_percentage=70, is_demonstration=True)
    RubricCriterion.objects.create(rubric_version=rubric_version, code="complete-flow", title="Complete the guided practical flow", dimension=RubricCriterion.Dimension.COMPLETION, maximum_points=100, mandatory=True, evaluation_rule={"type": "completion"}, order=1)
    return practical

@pytest.fixture
def instructor(db):
    user = User.objects.create_user(username="e2e-instructor", email="e2e@example.test", password="test-password")
    user.groups.add(Group.objects.get(name="Instructor"))
    DisclaimerAcceptance.objects.get_or_create(
        user=user, disclaimer=DisclaimerVersion.objects.create(version=21, title="E2E notice", body="Training only.", is_current=True)
    )
    return user


@pytest.fixture
def disclaimer(db):
    return DisclaimerVersion.objects.create(version=20, title="E2E student notice", body="Training only.", is_current=True)


# --------------------------------------------------------------------------
# 1-4 + 9-16: the complete authoring → publish → student workflow


@pytest.mark.django_db
def test_complete_authoring_publish_and_progression_workflow(client, instructor, disclaimer):
    # ---- 1. create a draft course ------------------------------------------------
    client.force_login(instructor)
    builder_url = reverse("course-builder") + "?path=theory"
    response = client.post(
        reverse("course-create"),
        {"csrfmiddlewaretoken": csrf_from(client.get(builder_url)), "name": "E2E Programme"},
    )
    assert response.status_code == 302
    version = ProgrammeVersion.objects.get(programme__name="E2E Programme")
    assert version.status == ProgrammeVersion.Status.DRAFT
    outline = reverse("course-builder-detail", args=[version.pk])

    # ---- 2. create two modules ---------------------------------------------------
    token = csrf_from(client.get(outline))
    client.post(reverse("course-builder-module-create", args=[version.pk]), {"csrfmiddlewaretoken": token, "title": "Module One", "description": "first"})
    token = csrf_from(client.get(outline))
    client.post(reverse("course-builder-module-create", args=[version.pk]), {"csrfmiddlewaretoken": token, "title": "Module Two", "description": "second"})
    module_one, module_two = list(version.modules.order_by("order"))
    assert [module_one.title, module_two.title] == ["Module One", "Module Two"]

    # ---- 3. edit module details and prerequisite ---------------------------------
    client.post(
        reverse("module-edit", args=[module_two.pk]),
        {"title": "Module Two (requires One)", "description": "second", "prerequisite": str(module_one.pk)},
    )
    module_two.refresh_from_db()
    assert module_two.prerequisite_id == module_one.pk

    # ---- 4. reorder modules and confirm the saved order ---------------------------
    token = csrf_from(client.get(outline))
    client.post(reverse("module-move", args=[module_two.pk]), {"csrfmiddlewaretoken": token, "direction": "up"})
    module_one.refresh_from_db(); module_two.refresh_from_db()
    assert (module_two.order, module_one.order) == (1, 2)
    token = csrf_from(client.get(outline))
    client.post(reverse("module-move", args=[module_two.pk]), {"csrfmiddlewaretoken": token, "direction": "down"})
    module_one.refresh_from_db(); module_two.refresh_from_db()
    assert (module_one.order, module_two.order) == (1, 2)

    # ---- 5. add lessons to the correct modules -----------------------------------
    def build_lesson(module, title):
        new_lesson_url = reverse("lesson-builder", args=[module.pk])
        token = csrf_from(client.get(new_lesson_url))
        response = client.post(
            reverse("lesson-create", args=[module.pk]),
            {
                "csrfmiddlewaretoken": token,
                "title": title,
                "summary": f"{title} summary",
                "objectives": f"{title} objective",
                "key_terms": "Term :: definition",
            },
        )
        assert response.status_code == 302
        lesson = Lesson.objects.get(module=module, title=title)
        # creation only opens the tabbed editor: the teaching section and the
        # knowledge check are added there, the way an instructor now does it
        client.post(reverse("lesson-section-add", args=[lesson.pk]), {"kind": "text"})
        block = lesson.blocks.get()
        response = client.post(
            reverse("lesson-edit", args=[lesson.pk]),
            {
                "title": title,
                "summary": f"{title} summary",
                "objectives": f"{title} objective",
                "key_terms": "Term :: definition",
                "form-TOTAL_FORMS": "1",
                "form-INITIAL_FORMS": "1",
                "form-MIN_NUM_FORMS": "0",
                "form-MAX_NUM_FORMS": "1000",
                "form-0-id": str(block.pk),
                "form-0-heading": "Key concept",
                "form-0-body": f"{title} teaching body",
            },
        )
        assert response.status_code == 302
        practice_url = reverse("lesson-practice-add", args=[lesson.pk])
        response = client.post(
            practice_url,
            {
                "csrfmiddlewaretoken": csrf_from(client.get(practice_url)),
                "prompt": f"{title} check?",
                "points": "1",
                "explanation": "Because.",
                "option_1": "Correct answer",
                "option_2": "Wrong one",
                "option_3": "Wrong two",
                "option_4": "",
                "correct_position": "1",
                # add_to_assessment unchecked: assessments are managed in stage 3
            },
        )
        assert response.status_code == 302
        return lesson

    lesson_one = build_lesson(module_one, "Lesson One")
    assert lesson_one.module_id == module_one.pk
    lesson_two = build_lesson(module_two, "Lesson Two")
    assert lesson_two.module_id == module_two.pk

    # ---- 6. edit lesson content, reading sections, and knowledge checks ----------
    edit_url = reverse("lesson-edit", args=[lesson_one.pk])
    block = lesson_one.blocks.get()
    check = LessonCheck.objects.get(lesson=lesson_one)
    token = csrf_from(client.get(edit_url))
    options = list(check.question_version.options.order_by("order"))
    edit_payload = {
        "csrfmiddlewaretoken": token,
        "title": "Lesson One (edited)",
        "summary": "Edited summary",
        "form-TOTAL_FORMS": "1", "form-INITIAL_FORMS": "1", "form-MIN_NUM_FORMS": "0", "form-MAX_NUM_FORMS": "1000",
        "form-0-id": str(block.pk), "form-0-heading": "Edited heading", "form-0-body": "Edited body",
        "q0-prompt": "Edited check?",
        "q0-explanation": "Edited explanation",
        "q0-correct_option": str(options[0].pk),
    }
    for index, option in enumerate(options, start=1):
        edit_payload[f"q0-option_{index}"] = f"Edited answer {index}"
    response = client.post(edit_url, edit_payload)
    assert response.status_code == 302, "lesson edit should save and redirect"
    lesson_one.refresh_from_db(); block.refresh_from_db(); check.refresh_from_db()
    assert lesson_one.title == "Lesson One (edited)"
    assert block.body == "<p>Edited body</p>"
    assert check.question_version.prompt == "Edited check?"

    # ---- 7. reorder lessons and confirm the saved order ---------------------------
    extra_lesson = build_lesson(module_one, "Lesson One B")
    client.post(reverse("lesson-move", args=[extra_lesson.pk]), {"direction": "up"})
    assert [lesson.title for lesson in module_one.lessons.order_by("order")] == ["Lesson One B", "Lesson One (edited)"]
    client.post(reverse("lesson-move", args=[extra_lesson.pk]), {"direction": "down"})
    assert [lesson.title for lesson in module_one.lessons.order_by("order")] == ["Lesson One (edited)", "Lesson One B"]

    # ---- 13-14 (early pass): review identifies the missing assessments and blocks publish
    review = client.get(reverse("course-review", args=[version.pk])).content.decode()
    assert "Not ready to publish" in review
    assert "Add a module assessment to" in review
    assert "Add a final theory examination" in review
    client.post(reverse("course-publish", args=[version.pk]))
    version.refresh_from_db()
    assert version.status == ProgrammeVersion.Status.DRAFT  # blocked publish stays draft
    assert not Module.objects.filter(programme_version=version, is_published=True).exists()

    # ---- 8-9. module assessment with questions, options, correct answers, pass mark
    client.post(reverse("module-assessment-create", args=[module_one.pk]), {"title": "Module One Assessment", "pass_percentage": "70", "maximum_attempts": "3"})
    module_assessment = module_one.assessments.get(assessment_type=Assessment.Type.MODULE)
    add_question(client, module_assessment.pk, "Module question 1?", "M1 correct", "M1 wrong")
    add_question(client, module_assessment.pk, "Module question 2?", "M2 correct", "M2 wrong")
    assert module_assessment.items.count() == 2
    client.post(reverse("module-assessment-create", args=[module_two.pk]), {"title": "Module Two Assessment", "pass_percentage": "70"})
    module_two_assessment = module_two.assessments.get(assessment_type=Assessment.Type.MODULE)
    add_question(client, module_two_assessment.pk, "Module Two question?", "MT correct", "MT wrong")

    # ---- 10. final theory exam ---------------------------------------------------
    client.post(reverse("final-exam-create", args=[version.pk]), {"title": "E2E Final Examination", "pass_percentage": "70"})
    final_exam = version.assessments.get(assessment_type=Assessment.Type.FINAL_THEORY)
    add_question(client, final_exam.pk, "Final question?", "Final correct", "Final wrong")

    # ---- 11. guided practical ----------------------------------------------------
    # The Theory builder's own practical pages were retired (plan 2026-12-10,
    # step 1); a theory practical that already exists still publishes and runs
    # for learners, so the test builds one the way those pages did.
    practical = _theory_practical(module_one, "E2E Practical", ["Stage one", "Stage two"])
    assert practical.states.count() == 3  # two stages + terminal

    # ---- 12. previews ------------------------------------------------------------
    for url in [
        reverse("lesson-preview", args=[lesson_one.pk]),
        reverse("assessment-preview", args=[module_assessment.pk]),
        reverse("assessment-preview", args=[final_exam.pk]),
    ]:
        preview = client.get(url)
        assert preview.status_code == 200
        assert "PREVIEW" in preview.content.decode()

    # ---- 13-14 (final pass): review is now satisfied ------------------------------
    review = client.get(reverse("course-review", args=[version.pk])).content.decode()
    assert "Ready to publish" in review

    # ---- 15. publish through the real endpoint ------------------------------------
    response = client.post(reverse("course-publish", args=[version.pk]))
    assert response.status_code == 302
    version.refresh_from_db()
    assert version.status == ProgrammeVersion.Status.PUBLISHED
    for module in version.modules.all():
        assert module.is_published
        for lesson in module.lessons.all():
            assert lesson.is_published
    for assessment in version.assessments.all():
        assert assessment.is_published
        for item in assessment.items.all():
            assert item.question_version.is_published

    # ---- 16. student-facing visibility and progression ----------------------------
    student = User.objects.create_user(username="e2e-student", email="e2e-student@example.test", password="test-password")
    student.groups.add(Group.objects.get(name="Student"))
    from onboarding.services import current_disclaimer

    DisclaimerAcceptance.objects.get_or_create(user=student, disclaimer=current_disclaimer())
    Enrolment.objects.create(student=student, programme_version=version, status="active")
    student_client = __import__("django.test", fromlist=["Client"]).Client()
    student_client.force_login(student)

    # draft courses are not exposed: build a second draft course via HTTP
    client.post(reverse("course-create"), {"csrfmiddlewaretoken": csrf_from(client.get(builder_url)), "name": "E2E Draft (unpublished)"})
    draft_version = ProgrammeVersion.objects.get(programme__name="E2E Draft (unpublished)")
    token = csrf_from(client.get(reverse("course-builder-detail", args=[draft_version.pk])))
    client.post(reverse("course-builder-module-create", args=[draft_version.pk]), {"csrfmiddlewaretoken": token, "title": "Draft module"})
    draft_module = draft_version.modules.get()
    draft_lesson_url = reverse("lesson-detail", args=[draft_module.code, "any-lesson-slug"])
    assert student_client.get(draft_lesson_url).status_code == 404  # draft lesson not exposed

    # roadmap: published modules in the saved order
    roadmap = student_client.get(reverse("roadmap"))
    assert roadmap.status_code == 200
    titles = [summary["module"].title for summary in roadmap.context["module_summaries"]]
    assert titles == ["Module One", "Module Two (requires One)"]

    # lesson + knowledge check + completion
    module_one.refresh_from_db()
    lesson_detail_url = reverse("lesson-detail", args=[module_one.code, Lesson.objects.get(module=module_one, title="Lesson One (edited)").slug])
    page = student_client.get(lesson_detail_url, follow=True)
    assert page.status_code == 200  # base URL redirects to the current section page
    check = LessonCheck.objects.get(lesson__title="Lesson One (edited)")
    print("CHECK OPTIONS AFTER EDIT:", list(check.question_version.options.order_by("order").values_list("label", "is_correct", "order")), "| QV:", check.question_version.pk)
    correct_option = check.question_version.options.get(is_correct=True)
    wrong_options = check.question_version.options.filter(is_correct=False)
    assert wrong_options.count() >= 1
    wrong_option = wrong_options.first()
    practice_url = reverse("lesson-section", args=[module_one.code, Lesson.objects.get(module=module_one, title="Lesson One (edited)").slug, "practice"])
    checked = student_client.post(practice_url, {"action": "answer_check", "check_id": str(check.pk), "option": str(wrong_option.pk)})
    assert checked.status_code == 302
    assert LessonCheckResponse.objects.filter(is_correct=False).exists()  # wrong answer recorded

    # Practice is unscored but compulsory: the lesson stays open until every
    # question has been answered correctly, however many attempts that takes.
    for _ in range(6):
        stuck = student_client.post(lesson_detail_url, {"action": "continue"})
        assert "/theory/" in stuck.url
    assert LessonProgress.objects.get(enrolment__student=student, lesson=lesson_one).completed_at is None

    student_client.post(practice_url, {"action": "answer_check", "check_id": str(check.pk), "option": str(correct_option.pk)})
    for _ in range(6):
        completed = student_client.post(lesson_detail_url, {"action": "continue"})
        assert completed.status_code == 302
        if "/theory/" not in completed.url:
            break
    lesson_one_progress = LessonProgress.objects.get(enrolment__student=student, lesson=lesson_one)
    assert lesson_one_progress.completed_at is not None

    # module cannot complete without its assessment: no ModuleProgress yet
    assert not ModuleProgress.objects.filter(module=module_one, status=ModuleProgress.Status.COMPLETED).exists()

    # every published lesson of the module must be completed first
    extra_lesson_progress_url = reverse("lesson-detail", args=[module_one.code, extra_lesson.slug])
    pass_practice(student_client, module_one, extra_lesson)
    for _ in range(6):
        step = student_client.post(extra_lesson_progress_url, {"action": "continue"})
        if "/theory/" not in step.url:
            break
    assert LessonProgress.objects.get(lesson=extra_lesson, enrolment__student=student).completed_at is not None

    # pass the module assessment through the real take flow
    take_url = reverse("assessment-take", args=[module_assessment.pk])
    assert student_client.get(take_url).status_code == 200
    attempt = TheoryAttempt.objects.get(enrolment__student=student, assessment=module_assessment)
    answers = {str(item.question_version.pk): str(item.question_version.options.get(is_correct=True).pk) for item in attempt.items.all()}
    result = student_client.post(take_url, answers)
    assert result.status_code == 302
    attempt.refresh_from_db()
    assert attempt.outcome == "pass"
    assert ModuleProgress.objects.get(module=module_one).status == ModuleProgress.Status.COMPLETED

    # finish module two the same way
    lesson_two_url = reverse("lesson-detail", args=[module_two.code, Lesson.objects.get(module=module_two, title="Lesson Two").slug])
    pass_practice(student_client, module_two, Lesson.objects.get(module=module_two, title="Lesson Two"))
    for _ in range(6):
        step = student_client.post(lesson_two_url, {"action": "continue"})
        if "/theory/" not in step.url:
            break
    take_two = student_client.get(reverse("assessment-take", args=[module_two_assessment.pk]))
    assert take_two.status_code == 200
    attempt_two = TheoryAttempt.objects.get(enrolment__student=student, assessment=module_two_assessment)
    student_client.post(reverse("assessment-take", args=[module_two_assessment.pk]), {str(item.question_version.pk): str(item.question_version.options.get(is_correct=True).pk) for item in attempt_two.items.all()})
    assert ModuleProgress.objects.get(module=module_two).status == ModuleProgress.Status.COMPLETED

    # final exam was locked until all modules completed; now available and passing unlocks orientation
    final_url = reverse("assessment-take", args=[final_exam.pk])
    final_page = student_client.get(final_url)
    assert final_page.status_code == 200
    final_attempt = TheoryAttempt.objects.get(enrolment__student=student, assessment=final_exam)
    student_client.post(final_url, {str(item.question_version.pk): str(item.question_version.options.get(is_correct=True).pk) for item in final_attempt.items.all()})
    progress = ProgrammeProgress.objects.get(enrolment__student=student)
    assert progress.theory_completed_at is not None
    assert progress.orientation_unlocked_at is not None
    assert progress.orientation_completed_at is None

    # orientation completes; practical unlocks
    assert student_client.post(reverse("orientation")).status_code == 302
    progress.refresh_from_db()
    assert progress.orientation_completed_at is not None

    # guided practical through the real student flow
    simulator_session(student_client, student)
    start = student_client.post(reverse("scenario-start", args=[practical.pk]))
    assert start.status_code == 302
    attempt = ScenarioAttempt.objects.get(enrolment__student=student, scenario_version=practical)
    workspace = student_client.get(reverse("scenario-workspace", args=[attempt.pk]))
    assert workspace.status_code == 200
    actions = list(attempt.scenario_version.action_definitions.order_by("order"))
    for action in actions:
        assert student_client.post(reverse("scenario-action", args=[attempt.pk, action.pk])).status_code == 302
    attempt.refresh_from_db()
    assert attempt.status == "completed"
    assert PracticalEvaluation.objects.filter(attempt=attempt).exists()
    # resume, limits, scoring remain: starting again resumes the completed scenario's scenario, not a duplicate
    # a completed practical is not resumed: a fresh attempt starts (limit 3 allows it)
    resume = student_client.post(reverse("scenario-start", args=[practical.pk]))
    assert resume.status_code == 302
    assert ScenarioAttempt.objects.filter(enrolment__student=student, scenario_version=practical).count() == 2
    second = ScenarioAttempt.objects.filter(enrolment__student=student, scenario_version=practical, attempt_number=2).get()
    assert second.status == "in_progress"
    # and an in-progress attempt is always resumed, never duplicated
    student_client.post(reverse("scenario-start", args=[practical.pk]))
    assert ScenarioAttempt.objects.filter(enrolment__student=student, scenario_version=practical).count() == 2

    # instructor previews leave no student state behind
    before = (LessonProgress.objects.count(), TheoryAttempt.objects.count(), ScenarioAttempt.objects.count(), Certificate.objects.count())
    client.get(reverse("lesson-preview", args=[lesson_one.pk]))
    client.get(reverse("assessment-preview", args=[module_assessment.pk]))
    after = (LessonProgress.objects.count(), TheoryAttempt.objects.count(), ScenarioAttempt.objects.count(), Certificate.objects.count())
    assert before == after


def current_disclaimer_safe():
    from onboarding.services import current_disclaimer

    return current_disclaimer()


# --------------------------------------------------------------------------
# 3. publication safeguards at the workflow level


@pytest.mark.django_db
def test_failed_publish_leaves_a_consistent_draft(client, instructor, disclaimer):
    client.force_login(instructor)
    client.post(reverse("course-create"), {"csrfmiddlewaretoken": csrf_from(client.get(reverse("course-builder") + "?path=theory")), "name": "Safeguard Course"})
    version = ProgrammeVersion.objects.get(programme__name="Safeguard Course")
    outline = reverse("course-builder-detail", args=[version.pk])
    token = csrf_from(client.get(outline))
    client.post(reverse("course-builder-module-create", args=[version.pk]), {"csrfmiddlewaretoken": token, "title": "Safeguard Module"})
    module = version.modules.get()

    # publish without a module assessment: blocked
    client.post(reverse("course-publish", args=[version.pk]))
    version.refresh_from_db()
    assert version.status == ProgrammeVersion.Status.DRAFT

    # add the module assessment but leave it without questions: still blocked
    client.post(reverse("module-assessment-create", args=[module.pk]), {"title": "SA", "pass_percentage": "70"})
    assessment = module.assessments.get(assessment_type=Assessment.Type.MODULE)
    client.post(reverse("course-publish", args=[version.pk]))
    version.refresh_from_db()
    assert version.status == ProgrammeVersion.Status.DRAFT

    # add a question with one option through the real form: rejected
    add_url = reverse("assessment-question-add", args=[assessment.pk])
    response = client.post(add_url, {
        "csrfmiddlewaretoken": csrf_from(client.get(add_url)),
        "prompt": "One option?", "points": "1", "explanation": "",
        "option_1": "Only", "option_2": "", "option_3": "", "option_4": "", "correct_position": "1",
    })
    assert response.status_code == 200
    client.post(reverse("course-publish", args=[version.pk]))
    version.refresh_from_db()
    assert version.status == ProgrammeVersion.Status.DRAFT

    # nothing was partially published
    assert not module.is_published
    assert not assessment.is_published
    assert not version.modules.model.objects.filter(programme_version=version, is_published=True).exists()

    # complete the course the same way the workflow does: publish succeeds
    lesson_url = reverse("lesson-builder", args=[module.pk])
    token = csrf_from(client.get(lesson_url))
    client.post(reverse("lesson-create", args=[module.pk]), {
        "csrfmiddlewaretoken": token, "title": "SL", "summary": "s",
        "objectives": "o", "key_terms": "t",
    })
    lesson = module.lessons.get()
    client.post(reverse("lesson-section-add", args=[lesson.pk]), {"kind": "text"})
    block = lesson.blocks.get()
    client.post(reverse("lesson-edit", args=[lesson.pk]), {
        "title": "SL", "summary": "s",
        "form-TOTAL_FORMS": "1", "form-INITIAL_FORMS": "1", "form-MIN_NUM_FORMS": "0", "form-MAX_NUM_FORMS": "1000",
        "form-0-id": str(block.pk), "form-0-heading": "h", "form-0-body": "b",
    })
    practice_url = reverse("lesson-practice-add", args=[lesson.pk])
    client.post(practice_url, {
        "csrfmiddlewaretoken": csrf_from(client.get(practice_url)),
        "prompt": "q?", "points": "1", "explanation": "e",
        "option_1": "c", "option_2": "w", "option_3": "w2", "option_4": "",
        "correct_position": "1",
    })
    client.post(reverse("assessment-question-add", args=[assessment.pk]), {
        "csrfmiddlewaretoken": csrf_from(client.get(reverse("assessment-question-add", args=[assessment.pk]))),
        "prompt": "Two options?", "points": "1", "explanation": "",
        "option_1": "Right", "option_2": "Wrong", "option_3": "", "option_4": "", "correct_position": "1",
    })
    client.post(reverse("final-exam-create", args=[version.pk]), {"title": "SF", "pass_percentage": "70"})
    final = version.assessments.get(assessment_type=Assessment.Type.FINAL_THEORY)
    client.post(reverse("assessment-question-add", args=[final.pk]), {
        "csrfmiddlewaretoken": csrf_from(client.get(reverse("assessment-question-add", args=[final.pk]))),
        "prompt": "Final q?", "points": "1", "explanation": "",
        "option_1": "Right", "option_2": "Wrong", "option_3": "", "option_4": "", "correct_position": "1",
    })
    from instructor_portal.views import _course_issues

    print("SAFEGUARD FINAL ISSUES:", _course_issues(version))
    client.post(reverse("course-publish", args=[version.pk]))
    version.refresh_from_db()
    assert version.status == ProgrammeVersion.Status.PUBLISHED
    assessment.refresh_from_db()
    assert assessment.is_published


# --------------------------------------------------------------------------
# 5. permissions and data isolation (compact workflow-level checks)


@pytest.mark.django_db
def test_authoring_endpoints_enforce_access_and_methods(client, instructor, disclaimer):
    client.force_login(instructor)
    client.post(reverse("course-create"), {"csrfmiddlewaretoken": csrf_from(client.get(reverse("course-builder") + "?path=theory")), "name": "Isolation Course"})
    version = ProgrammeVersion.objects.get(programme__name="Isolation Course")
    outline = reverse("course-builder-detail", args=[version.pk])
    token = csrf_from(client.get(outline))
    client.post(reverse("course-builder-module-create", args=[version.pk]), {"csrfmiddlewaretoken": token, "title": "Iso Module"})
    module = version.modules.get()
    new_lesson_url = reverse("lesson-builder", args=[module.pk])
    token = csrf_from(client.get(new_lesson_url))
    client.post(reverse("lesson-create", args=[module.pk]), {
        "csrfmiddlewaretoken": token, "title": "Iso Lesson", "summary": "s",
        "objectives": "o", "key_terms": "t",
    })
    lesson = module.lessons.get()

    # state-changing moves require POST
    assert client.get(reverse("module-move", args=[module.pk]), {"direction": "down"}).status_code == 405
    assert client.get(reverse("lesson-move", args=[lesson.pk]), {"direction": "up"}).status_code == 405
    delete_get = client.get(reverse("assessment-question-delete", args=["00000000-0000-0000-0000-000000000000", "00000000-0000-0000-0000-000000000000"]))
    assert delete_get.status_code in (404, 405)  # safely rejected, never executed

    # unknown ids fail safely
    assert client.post(reverse("module-move", args=["00000000-0000-0000-0000-000000000000"]), {"direction": "up"}).status_code == 404
    assert client.get(reverse("lesson-edit", args=["00000000-0000-0000-0000-000000000000"])).status_code == 404
    assert client.get(reverse("module-assessment-create", args=["00000000-0000-0000-0000-000000000000"])).status_code == 404  # unknown id fails safely

    # unknown module id fails safely (404, not a form or an error page)
    unknown_create = client.get(reverse("module-assessment-create", args=["00000000-0000-0000-0000-000000000000"]))
    assert unknown_create.status_code == 404  # unknown id fails safely

    # students cannot reach authoring or preview endpoints
    student = User.objects.create_user(username="iso-student", email="iso@example.test", password="test-password")
    student_client = __import__("django.test", fromlist=["Client"]).Client()
    student_client.force_login(student)
    for url in [
        reverse("course-edit", args=[version.pk]),
        reverse("module-edit", args=[module.pk]),
        reverse("lesson-edit", args=[lesson.pk]),
        reverse("lesson-preview", args=[lesson.pk]),
        reverse("course-publish", args=[version.pk]),
        reverse("module-assessment-create", args=[module.pk]),
    ]:
        response = student_client.get(url)
        assert response.status_code == 302  # gated with a message, never an error page
