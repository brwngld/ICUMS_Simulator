import uuid

from django.core.exceptions import ValidationError
from django.db import models

from learning.models import Module, Resource
from onboarding.models import Enrolment, ProgrammeVersion


class Question(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    code = models.SlugField(max_length=160, unique=True)

    def __str__(self):
        return self.code


class QuestionVersion(models.Model):
    class Type(models.TextChoices):
        SINGLE = "single", "Single choice"
        TRUE_FALSE = "true_false", "True or false"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    question = models.ForeignKey(Question, on_delete=models.PROTECT, related_name="versions")
    version = models.PositiveIntegerField()
    question_type = models.CharField(max_length=16, choices=Type.choices, default=Type.SINGLE)
    prompt = models.TextField()
    explanation = models.TextField(blank=True)
    points = models.PositiveIntegerField(default=1)
    is_published = models.BooleanField(default=False)
    remediation_resource = models.ForeignKey(Resource, blank=True, null=True, on_delete=models.SET_NULL, related_name="question_versions")

    class Meta:
        constraints = [models.UniqueConstraint(fields=("question", "version"), name="unique_question_version")]

    def __str__(self):
        return f"{self.question.code} v{self.version}"


class AnswerOption(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    question_version = models.ForeignKey(QuestionVersion, on_delete=models.CASCADE, related_name="options")
    label = models.CharField(max_length=600)
    is_correct = models.BooleanField(default=False)
    order = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ("order", "id")


class Assessment(models.Model):
    class Type(models.TextChoices):
        MODULE = "module", "Module assessment"
        FINAL_THEORY = "final_theory", "Final theory examination"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    programme_version = models.ForeignKey(ProgrammeVersion, on_delete=models.PROTECT, related_name="assessments")
    module = models.ForeignKey(Module, blank=True, null=True, on_delete=models.PROTECT, related_name="assessments")
    title = models.CharField(max_length=180)
    assessment_type = models.CharField(max_length=16, choices=Type.choices, default=Type.MODULE)
    pass_percentage = models.DecimalField(max_digits=5, decimal_places=2, default=70)
    maximum_attempts = models.PositiveIntegerField(blank=True, null=True, help_text="Leave blank for unlimited attempts.")
    randomize_questions = models.BooleanField(default=False)
    time_limit_minutes = models.PositiveIntegerField(
        blank=True, null=True,
        help_text="Leave blank for no time limit. When time runs out, the answers given so far are submitted.",
    )
    is_published = models.BooleanField(default=False)

    # Each sitting draws this many questions at most (course builder plan,
    # 2026-12-11): enough to check understanding, few enough to stay focused.
    DRAW_SIZE = {Type.MODULE: 12, Type.FINAL_THEORY: 20}
    # A module test's attempts come in rounds of ``maximum_attempts``; after a
    # failed round the learner waits this long for the next one.
    MODULE_RETRY_WAIT_HOURS = 24

    @property
    def draw_size(self):
        return self.DRAW_SIZE.get(self.assessment_type)

    def __str__(self):
        return self.title

    def clean(self):
        super().clean()
        if self.module_id and self.programme_version_id and self.module.programme_version_id != self.programme_version_id:
            raise ValidationError({"module": "The module must belong to the selected programme version."})
        if self.assessment_type == self.Type.FINAL_THEORY and self.module_id:
            raise ValidationError({"module": "A final theory examination applies to the whole programme and cannot belong to one module."})


class AssessmentItem(models.Model):
    assessment = models.ForeignKey(Assessment, on_delete=models.CASCADE, related_name="items")
    question_version = models.ForeignKey(QuestionVersion, on_delete=models.PROTECT, related_name="assessment_items")
    order = models.PositiveIntegerField(default=1)
    # Where the question comes from, so each sitting's draw is spread fairly:
    # a module test's questions carry their lesson, a final exam's their module.
    source_lesson = models.ForeignKey(
        "learning.Lesson", blank=True, null=True, on_delete=models.SET_NULL, related_name="assessment_items",
    )
    source_module = models.ForeignKey(
        Module, blank=True, null=True, on_delete=models.SET_NULL, related_name="final_items",
    )

    class Meta:
        ordering = ("order", "id")
        constraints = [models.UniqueConstraint(fields=("assessment", "question_version"), name="unique_assessment_question")]


class TheoryAttempt(models.Model):
    class Status(models.TextChoices):
        IN_PROGRESS = "in_progress", "In progress"
        SUBMITTED = "submitted", "Submitted"

    class Outcome(models.TextChoices):
        PASS = "pass", "Pass"
        FAIL = "fail", "Fail"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    enrolment = models.ForeignKey(Enrolment, on_delete=models.PROTECT, related_name="theory_attempts")
    assessment = models.ForeignKey(Assessment, on_delete=models.PROTECT, related_name="attempts")
    attempt_number = models.PositiveIntegerField()
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.IN_PROGRESS)
    started_at = models.DateTimeField(auto_now_add=True)
    submitted_at = models.DateTimeField(blank=True, null=True)
    duration_seconds = models.PositiveIntegerField(blank=True, null=True)
    score = models.PositiveIntegerField(default=0)
    maximum_score = models.PositiveIntegerField(default=0)
    percentage = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    outcome = models.CharField(max_length=8, choices=Outcome.choices, blank=True)
    # Set when a timed sitting starts; answers after it are not accepted.
    deadline_at = models.DateTimeField(blank=True, null=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("enrolment", "assessment", "attempt_number"), name="unique_theory_attempt_number")]
        ordering = ("-started_at",)


class TheoryAttemptItem(models.Model):
    """Question snapshot selected when an attempt begins."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    attempt = models.ForeignKey(TheoryAttempt, on_delete=models.CASCADE, related_name="items")
    question_version = models.ForeignKey(QuestionVersion, on_delete=models.PROTECT, related_name="attempt_items")
    order = models.PositiveIntegerField()

    class Meta:
        ordering = ("order", "id")
        constraints = [models.UniqueConstraint(fields=("attempt", "question_version"), name="unique_attempt_question_item")]


class TheoryResponse(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    attempt = models.ForeignKey(TheoryAttempt, on_delete=models.CASCADE, related_name="responses")
    question_version = models.ForeignKey(QuestionVersion, on_delete=models.PROTECT, related_name="responses")
    selected_option = models.ForeignKey(AnswerOption, blank=True, null=True, on_delete=models.PROTECT, related_name="responses")
    awarded_score = models.PositiveIntegerField(default=0)
    is_correct = models.BooleanField(default=False)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("attempt", "question_version"), name="unique_attempt_question_response")]


class LessonCheck(models.Model):
    # The practice set is edited in place, so a learner's own history outlives it:
    # TheoryAttemptItem snapshots an assessment per attempt, but nothing here
    # records which questions a finished lesson actually carried.
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    lesson = models.ForeignKey("learning.Lesson", on_delete=models.CASCADE, related_name="knowledge_checks")
    after_block = models.ForeignKey("learning.ContentBlock", on_delete=models.CASCADE, related_name="knowledge_checks")
    question_version = models.ForeignKey(QuestionVersion, on_delete=models.PROTECT, related_name="lesson_checks")
    order = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ("order", "id")
        constraints = [models.UniqueConstraint(fields=("lesson", "question_version"), name="unique_lesson_knowledge_check")]

    def clean(self):
        super().clean()
        if self.lesson_id and self.after_block_id and self.after_block.lesson_id != self.lesson_id:
            raise ValidationError({"after_block": "The selected content block must belong to this lesson."})


class LessonCheckResponse(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    enrolment = models.ForeignKey(Enrolment, on_delete=models.CASCADE, related_name="lesson_check_responses")
    lesson_check = models.ForeignKey(LessonCheck, on_delete=models.PROTECT, related_name="responses")
    attempt_number = models.PositiveIntegerField()
    selected_option = models.ForeignKey(AnswerOption, on_delete=models.PROTECT, related_name="lesson_check_responses")
    is_correct = models.BooleanField(default=False)
    responded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-responded_at",)
        constraints = [models.UniqueConstraint(fields=("enrolment", "lesson_check", "attempt_number"), name="unique_lesson_check_attempt")]


class ResitRequest(models.Model):
    """A learner who used every final-exam attempt asks for a resit
    (course builder plan, 2026-12-11). The instructor who enrolled them is
    notified; granting adds one attempt."""

    class Status(models.TextChoices):
        PENDING = "pending", "Waiting for the instructor"
        GRANTED = "granted", "Resit allowed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    enrolment = models.ForeignKey(Enrolment, on_delete=models.CASCADE, related_name="resit_requests")
    assessment = models.ForeignKey(Assessment, on_delete=models.CASCADE, related_name="resit_requests")
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)
    requested_at = models.DateTimeField(auto_now_add=True)
    granted_at = models.DateTimeField(blank=True, null=True)
    granted_by = models.ForeignKey(
        "accounts.User", blank=True, null=True, on_delete=models.SET_NULL, related_name="resits_granted",
    )

    class Meta:
        ordering = ("-requested_at",)
