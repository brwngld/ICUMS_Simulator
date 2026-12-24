"""The Theory & Practical curriculum tree.

A hybrid programme teaches theory reading and practical simulator work in one
lesson, so it gets its own content tree beside ``learning``'s: same shape,
separate rows, shared programme spine. Every content row reaches a
``ProgrammeVersion`` (through its course), never an enrolment — a learner's
enrolment pins the version, and the rows of another version are never
rewritten, which is what lets instructors publish draft revisions without
disturbing learners mid-way through a published edition.

The tree deliberately mirrors ``learning``'s field names and constraint style
(UUID primary keys, ``order``/``title`` ordering, one uniqueness constraint
per parentage level) so the two systems stay easy to compare. Unlike
``learning.Module``, a hybrid module always belongs to a course, so the
version is reached through exactly one path and no denormalised version FK
exists to drift out of sync.

Learner state lives beside the content tree, never inside it:
``LessonAttempt`` is one learner's run through one lesson (resumable, with
theory acknowledgement and completion), ``StepEvent`` is the durable per-step
evidence (opened / verified / hint), and ``VerificationCondition`` is
instructor-authored, developer-constrained config saying what a step must
prove. Conditions never touch the existing Practical Builder's binding
schema; they reuse only the ``scenarios.bindings`` registries, so any
approved ICUMS workflow can be verified without hybrid code naming one.

Stage 2 adds an optional journey layer without changing those legacy rows.
Database constraints protect same-row invariants and concurrency boundaries.
Cross-row rules — canonical curriculum ordering, cycle detection, published
immutability, atomic association replacement and journey-aware verification —
remain service responsibilities for later checkpoints. Model clean methods
provide defensive validation for direct authoring, but no journey-aware
runtime behaviour is introduced here.
"""
import uuid
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils import timezone

from learning import rich_text
from onboarding.models import Enrolment, ProgrammeVersion
from scenarios.bindings import SIMULATOR_BINDING_ROUTES, STEP_SCREENS, VERIFY_RECORDS


class HybridCourse(models.Model):
    """A subject area inside a hybrid programme edition."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    programme_version = models.ForeignKey(
        ProgrammeVersion,
        on_delete=models.PROTECT,
        related_name="hybrid_courses",
        help_text="The programme edition this course belongs to. Draft revisions clone it; published editions are never rewritten.",
    )
    code = models.SlugField(max_length=60)
    title = models.CharField(max_length=180)
    description = models.TextField(blank=True)
    order = models.PositiveIntegerField(default=1)
    is_published = models.BooleanField(default=False)

    class Meta:
        ordering = ("order", "title")
        constraints = [
            models.UniqueConstraint(fields=("programme_version", "code"), name="unique_hybrid_course_code_per_programme")
        ]

    def __str__(self):
        return self.title


class HybridModule(models.Model):
    """One module of a hybrid course, taken in ``order``."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    course = models.ForeignKey(
        HybridCourse,
        on_delete=models.PROTECT,
        related_name="hybrid_modules",
        help_text="The course this module belongs to. The programme version is reached through it.",
    )
    code = models.SlugField(max_length=60)
    title = models.CharField(max_length=180)
    description = models.TextField(blank=True)
    order = models.PositiveIntegerField(default=1)
    is_published = models.BooleanField(default=False)

    class Meta:
        ordering = ("order", "title")
        constraints = [
            models.UniqueConstraint(fields=("course", "code"), name="unique_hybrid_module_code_per_course")
        ]

    def __str__(self):
        return self.title


class HybridLesson(models.Model):
    """One lesson in module order, of one of two authoring types.

    ``Kind.INTERACTIVE_PRACTICAL`` lessons are authored in the Demonstration
    Studio: theory plus a simulator demonstration with practical steps and
    verification. ``Kind.GUIDED_MATERIAL_STUDY`` lessons (theory plus
    supporting materials and optional knowledge checks) are authored in the
    lesson editor's materials stage and have no simulator walkthrough.
    """

    class Kind(models.TextChoices):
        INTERACTIVE_PRACTICAL = "interactive_practical", "Interactive Practical"
        GUIDED_MATERIAL_STUDY = "guided_material_study", "Guided Material Study"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    module = models.ForeignKey(
        HybridModule,
        on_delete=models.PROTECT,
        related_name="hybrid_lessons",
    )
    slug = models.SlugField(max_length=80)
    title = models.CharField(max_length=180)
    summary = models.TextField(blank=True)
    theory = models.TextField(
        blank=True,
        help_text="One continuous rich-text reading for the lesson's theory panel. Sanitised on save.",
    )
    kind = models.CharField(
        max_length=30,
        choices=Kind.choices,
        default=Kind.INTERACTIVE_PRACTICAL,
        help_text=(
            "Interactive Practical lessons are authored in the Demonstration Studio. "
            "Guided Material Study lessons carry supporting materials and optional knowledge checks."
        ),
    )
    class SidePanel(models.TextChoices):
        ATTACHMENT = "attachment", "An attachment"
        SIMULATOR = "simulator", "The simulator"

    side_panel = models.CharField(
        max_length=12,
        choices=SidePanel.choices,
        default=SidePanel.ATTACHMENT,
        help_text="Theory lessons only: what learners see beside the reading.",
    )
    order = models.PositiveIntegerField(default=1)
    is_published = models.BooleanField(default=False)

    class Meta:
        ordering = ("order", "title")
        constraints = [
            models.UniqueConstraint(fields=("module", "slug"), name="unique_hybrid_lesson_slug_per_module")
        ]

    def save(self, *args, **kwargs):
        self.theory = rich_text.to_safe_html(self.theory)
        super().save(*args, **kwargs)

    def __str__(self):
        return self.title


class PracticalStep(models.Model):
    """One numbered step of a lesson's practical journey in the simulator.

    ``screen`` holds a route *name* from ``scenarios.bindings``' approved
    registry — never a raw URL — so a step survives a simulator URL redesign
    and can only ever target a developer-approved screen of any supported
    workflow. A blank screen keeps whatever screen the lesson is already
    showing.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    lesson = models.ForeignKey(
        HybridLesson,
        on_delete=models.CASCADE,
        related_name="practical_steps",
        help_text="The lesson this step belongs to. Steps run in order.",
    )
    key = models.SlugField(
        max_length=60,
        help_text="Stable identifier within the lesson, used by future attempt tracking.",
    )
    title = models.CharField(max_length=180)
    instruction = models.TextField(blank=True, help_text="What the learner does on this step's screen.")
    outcome = models.TextField(blank=True, help_text="What the learner should see when the step is done.")
    hint = models.TextField(blank=True, help_text="Shown only when the learner asks for it.")
    screen = models.CharField(
        max_length=100,
        blank=True,
        help_text="An approved simulator screen route name; blank keeps the current screen.",
    )
    # Fine-grained steps (2026-12-03): one recorded action each. ``section``
    # groups steps under a form section in the studio and the learner's step
    # list; ``target`` is the recorder's identity for the control the step acts
    # on, so the learner's simulator can highlight it; ``value`` is what goes in
    # it (blank for a click, or for a number the system issues the learner).
    class Action(models.TextChoices):
        OPEN = "open", "Open a screen"
        CLICK = "click", "Click"
        TYPE = "type", "Type"
        CHOOSE = "choose", "Choose"
        TICK = "tick", "Tick or untick"
        PICK = "pick", "Pick from a popup list"
        ATTACH = "attach", "Attach a file"

    section = models.CharField(max_length=160, blank=True)
    action = models.CharField(max_length=10, choices=Action.choices, blank=True)
    target = models.CharField(max_length=255, blank=True)
    value = models.TextField(blank=True)
    order = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ("order", "id")
        constraints = [
            models.UniqueConstraint(fields=("lesson", "key"), name="unique_hybrid_step_key_per_lesson")
        ]

    def clean(self):
        if self.screen and self.screen not in STEP_SCREENS:
            raise ValidationError({"screen": "Choose a simulator screen from the approved registry."})

    def screen_label(self):
        return STEP_SCREENS.get(self.screen, "")

    def __str__(self):
        return self.title


class VerificationCondition(models.Model):
    """One server-verified requirement attached to a practical step.

    Two kinds exist in v1: ``saved_record`` — the learner owns a record of an
    approved kind in a required workflow status with exact saved values, and
    it was touched at or after the step was opened — and ``screen_opened`` —
    the learner actually passed through this step's screen. Both are checked
    entirely server-side; a browser can never certify them.
    """

    class Kind(models.TextChoices):
        SAVED_RECORD = "saved_record", "Saved record"
        SCREEN_OPENED = "screen_opened", "Screen opened"
        STAGE_EVIDENCE = "stage_evidence", "Stage evidence"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    step = models.ForeignKey(
        PracticalStep,
        on_delete=models.CASCADE,
        related_name="conditions",
        help_text="The step this condition gates.",
    )
    kind = models.CharField(max_length=20, choices=Kind.choices)
    record_kind = models.CharField(
        max_length=20,
        blank=True,
        help_text="saved_record only: which approved record kind must exist.",
    )
    required_status = models.CharField(max_length=30, blank=True, help_text="saved_record only.")
    expected_fields = models.JSONField(default=dict, blank=True, help_text="saved_record only: exact saved values.")
    order = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ("order", "id")

    def clean(self):
        if self.kind == self.Kind.SAVED_RECORD:
            if self.record_kind not in VERIFY_RECORDS:
                raise ValidationError({"record_kind": "Choose an approved record kind."})
            model = VERIFY_RECORDS[self.record_kind][0]
            valid_statuses = {value for value, _display in model._meta.get_field("status").choices}
            if self.required_status not in valid_statuses:
                raise ValidationError({"required_status": "Choose a valid status for the record."})
            allowed = {
                field.name for field in model._meta.fields
                if not field.is_relation and field.name not in {"id", "status", "created_at", "updated_at", "submitted_at"}
            }
            unknown = sorted(set(self.expected_fields or {}) - allowed)
            if unknown:
                raise ValidationError({"expected_fields": "Unknown saved-value field(s): " + ", ".join(unknown) + "."})
            if any(isinstance(value, (dict, list)) for value in (self.expected_fields or {}).values()):
                raise ValidationError({"expected_fields": "Expected saved values must be text, numbers, booleans, or null."})
        elif self.kind == self.Kind.STAGE_EVIDENCE:
            self.record_kind = ""
            self.required_status = ""
            stage = (self.expected_fields or {}).get("stage", "")
            if not stage:
                raise ValidationError({"expected_fields": "A stage name is required."})
        else:
            self.record_kind = ""
            self.required_status = ""
            self.expected_fields = {}

    def describe(self):
        """A short learner-facing label for feedback lists."""
        if self.kind == self.Kind.SCREEN_OPENED:
            return "Open the step's simulator screen"
        if self.kind == self.Kind.STAGE_EVIDENCE:
            stage = (self.expected_fields or {}).get("stage", "")
            if stage == "regime_selected":
                regime = (self.expected_fields or {}).get("value", "")
                from scenarios.views import UCR_REGIME_LABELS
                return f"The {UCR_REGIME_LABELS.get(regime, regime)} regime is selected"
            if stage == "sections_completed":
                return "The required sections are completed"
            return f"Stage evidence: {stage}"
        model, model_label = VERIFY_RECORDS[self.record_kind]
        choices = dict(model._meta.get_field("status").choices)
        return f"A {model_label} saved as “{choices.get(self.required_status, self.required_status)}”"

    def __str__(self):
        return f"{self.step.title} · {self.describe()}"


class LessonMaterial(models.Model):
    """A document or image learners read beside a guided lesson's theory.

    The uploaded file itself is the content: its name and size are what the
    editor lists and the workspace shows, and the file is served from the
    public curriculum media prefix like the lesson's rich text. Materials
    belong to the lesson, run in order, and carry no simulator role — a
    Guided Material Study lesson has no walkthrough to demonstrate.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    lesson = models.ForeignKey(
        HybridLesson,
        on_delete=models.CASCADE,
        related_name="materials",
        help_text="The guided lesson this document supports.",
    )
    file = models.FileField(upload_to="lesson_materials/")
    order = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ("order", "id")

    def name(self):
        return Path(self.file.name).name

    def size_display(self):
        size = self.file.size
        if size >= 1024 * 1024:
            return f"{size / (1024 * 1024):.1f} MB"
        return f"{max(size / 1024, 0.1):.1f} KB"

    def __str__(self):
        return self.name()


class LessonAssessment(models.Model):
    """One graded assessment of a Theory + guided practical lesson
    (2026-12-03). A lesson has as many as the instructor adds; a learner must
    pass each (70% or more) before the next lesson opens. Each assessment holds
    a pool of versions: a learner gets one at random, and a retake draws
    another when the pool has one. Timed; the clock keeps running."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    lesson = models.ForeignKey(HybridLesson, on_delete=models.CASCADE, related_name="assessments")
    order = models.PositiveIntegerField(default=1)
    time_limit_minutes = models.PositiveSmallIntegerField(default=60)

    class Meta:
        ordering = ("order", "id")

    def __str__(self):
        return f"{self.lesson.title} · Assessment {self.order}"


class AssessmentVersion(models.Model):
    """One version of an assessment: the task learners are given, the
    documents they work from, and the saved-record values they are marked on.

    ``checks`` is copied out of the instructor's recording when it is used, so
    the version keeps its marking after the recording expires. Each item is
    ``{"record_kind", "required_status", "field", "label", "value"}``; a
    learner's score is the share of these their saved record matches."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    assessment = models.ForeignKey(
        LessonAssessment, on_delete=models.CASCADE, related_name="versions", null=True, blank=True,
    )
    final = models.ForeignKey(
        "FinalAssessment", on_delete=models.CASCADE, related_name="versions", null=True, blank=True,
        help_text="A version of a module or course final's simulator task (instead of a lesson assessment).",
    )
    order = models.PositiveIntegerField(default=1)
    task = models.TextField(blank=True)
    checks = models.JSONField(default=list, blank=True)
    recorded_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("order", "id")

    def issues(self):
        problems = []
        if not self.task.strip():
            problems.append("write the task")
        if not self.checks:
            problems.append("record what is marked")
        return problems

    def __str__(self):
        return f"{self.assessment or self.final} · Version {self.order}"


class AssessmentDocument(models.Model):
    """A document a learner works from in one assessment version (an invoice,
    a bill of lading). Served as published curriculum, like lesson materials."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    version = models.ForeignKey(AssessmentVersion, on_delete=models.CASCADE, related_name="documents")
    file = models.FileField(upload_to="assessment_documents/")
    order = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ("order", "id")

    def name(self):
        return Path(self.file.name).name

    def size_display(self):
        size = self.file.size
        if size >= 1024 * 1024:
            return f"{size / (1024 * 1024):.1f} MB"
        return f"{max(size / 1024, 0.1):.1f} KB"


class AssessmentAttempt(models.Model):
    """One learner's run at one lesson assessment (2026-12-03).

    The version is drawn at random when the run starts (a retake draws one the
    learner has not had, while the pool has one). The clock runs from
    ``started_at`` to ``deadline`` and keeps running if the learner leaves; a
    run still open after its deadline is marked as it stands. Marking reads
    the learner's own saved records, never values from the browser, and keeps
    one line per marked value in ``result`` so the learner can see where they
    went wrong: ``[{"label", "ok", "entered"}]``."""

    PASS_MARK = 70

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    enrolment = models.ForeignKey(Enrolment, on_delete=models.CASCADE, related_name="assessment_attempts")
    assessment = models.ForeignKey(LessonAssessment, on_delete=models.CASCADE, related_name="attempts")
    version = models.ForeignKey(AssessmentVersion, on_delete=models.PROTECT, related_name="attempts")
    started_at = models.DateTimeField()
    deadline = models.DateTimeField()
    submitted_at = models.DateTimeField(null=True, blank=True)
    timed_out = models.BooleanField(default=False)
    score = models.PositiveSmallIntegerField(null=True, blank=True)
    passed = models.BooleanField(default=False)
    result = models.JSONField(default=list, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("enrolment", "assessment"),
                condition=models.Q(submitted_at__isnull=True),
                name="unique_open_assessment_attempt",
            ),
        ]
        ordering = ("started_at",)

    def __str__(self):
        return f"{self.enrolment_id} · {self.assessment}"


class FinalAssessment(models.Model):
    """The final assessment at the end of a module or of the whole course
    (2026-12-03).

    A final has a simulator task part (a pool of versions recorded in the
    studio, one drawn per learner) and a question part (a bank of
    multiple-choice questions, a random set of ``question_count`` per learner
    in random order). Either part may be left out; with both, the score is
    the average of the two. A module final opens once every lesson of the
    module is complete and holds the next module back until passed; the
    course final opens once every module is done. ``max_attempts`` limits
    the course final's tries (blank = unlimited)."""

    class Kind(models.TextChoices):
        MODULE = "module", "Module final"
        COURSE = "course", "Course final"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    kind = models.CharField(max_length=10, choices=Kind.choices)
    module = models.OneToOneField(
        HybridModule, on_delete=models.CASCADE, related_name="final", null=True, blank=True,
    )
    course = models.OneToOneField(
        HybridCourse, on_delete=models.CASCADE, related_name="final", null=True, blank=True,
    )
    time_limit_minutes = models.PositiveSmallIntegerField(default=60)
    pass_mark = models.PositiveSmallIntegerField(default=70)
    max_attempts = models.PositiveSmallIntegerField(null=True, blank=True)
    question_count = models.PositiveSmallIntegerField(
        default=10, help_text="How many questions each learner gets from the bank.",
    )

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(Q(kind="module", module__isnull=False, course__isnull=True)
                           | Q(kind="course", course__isnull=False, module__isnull=True)),
                name="final_belongs_to_its_module_or_course",
            ),
        ]

    def owner_course(self):
        return self.course if self.kind == self.Kind.COURSE else self.module.course

    def __str__(self):
        if self.kind == self.Kind.COURSE:
            return f"{self.course.title} · Course final"
        return f"{self.module.title} · Module final"


class FinalQuestion(models.Model):
    """One multiple-choice question in a final's question bank. Authored like
    a knowledge check: up to four options and the index of the right one."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    final = models.ForeignKey(FinalAssessment, on_delete=models.CASCADE, related_name="questions")
    prompt = models.TextField(blank=True)
    options = models.JSONField(default=list, blank=True)
    answer_index = models.PositiveSmallIntegerField(default=0)
    order = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ("order", "id")

    def answerable(self):
        return bool(self.prompt.strip()) and sum(1 for text in (self.options or []) if str(text).strip()) >= 2

    def __str__(self):
        return self.prompt or "Untitled question"


class FinalAttempt(models.Model):
    """One learner's run at a module or course final.

    The task version and the questions (``question_ids``, in the order the
    learner sees them) are drawn when the run starts. ``answers`` maps a
    question id to the chosen option index. Marking fills ``task_score`` and
    ``question_score`` (either may stay empty when the final has no such
    part), ``score`` (their average), ``result`` (the task's marked lines,
    as for lesson assessments) and ``question_result``
    (``[{"id", "ok", "chosen"}]``)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    enrolment = models.ForeignKey(Enrolment, on_delete=models.CASCADE, related_name="final_attempts")
    final = models.ForeignKey(FinalAssessment, on_delete=models.CASCADE, related_name="attempts")
    version = models.ForeignKey(
        AssessmentVersion, on_delete=models.PROTECT, related_name="final_attempts", null=True, blank=True,
    )
    question_ids = models.JSONField(default=list, blank=True)
    answers = models.JSONField(default=dict, blank=True)
    started_at = models.DateTimeField()
    deadline = models.DateTimeField()
    submitted_at = models.DateTimeField(null=True, blank=True)
    timed_out = models.BooleanField(default=False)
    task_score = models.PositiveSmallIntegerField(null=True, blank=True)
    question_score = models.PositiveSmallIntegerField(null=True, blank=True)
    score = models.PositiveSmallIntegerField(null=True, blank=True)
    passed = models.BooleanField(default=False)
    result = models.JSONField(default=list, blank=True)
    question_result = models.JSONField(default=list, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("enrolment", "final"),
                condition=models.Q(submitted_at__isnull=True),
                name="unique_open_final_attempt",
            ),
        ]
        ordering = ("started_at",)

    def __str__(self):
        return f"{self.enrolment_id} · {self.final}"


class FinalGrant(models.Model):
    """One more try at a final, given by an instructor after reviewing a
    learner who used every try (2026-12-03). Each grant adds one try;
    ``note`` is the instructor's message, shown to the learner."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    enrolment = models.ForeignKey(Enrolment, on_delete=models.CASCADE, related_name="final_grants")
    final = models.ForeignKey(FinalAssessment, on_delete=models.CASCADE, related_name="grants")
    granted_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")
    granted_at = models.DateTimeField(auto_now_add=True)
    note = models.TextField(blank=True)

    class Meta:
        ordering = ("granted_at",)

    def __str__(self):
        return f"{self.enrolment_id} · {self.final} · another try"


class CourseUpdate(models.Model):
    """What changed when an instructor published changes to a live course
    (2026-12-03). ``changes`` lists the new and updated lessons and finals:
    ``[{"kind": "lesson"|"final", "id", "title", "where", "change":
    "new"|"updated", "practical": bool}]``; ``practical`` marks a practical
    or task that changed, which learners who finished it may redo."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    course = models.ForeignKey(HybridCourse, on_delete=models.CASCADE, related_name="updates")
    published_at = models.DateTimeField(default=timezone.now)
    changes = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ("-published_at",)

    def __str__(self):
        return f"{self.course} · updated {self.published_at:%Y-%m-%d}"


class CourseUpdateNotice(models.Model):
    """One learner's notice of a course update, shown on their course
    overview until they dismiss it."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    update = models.ForeignKey(CourseUpdate, on_delete=models.CASCADE, related_name="notices")
    enrolment = models.ForeignKey(Enrolment, on_delete=models.CASCADE, related_name="course_update_notices")
    seen_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("update", "enrolment"), name="unique_course_update_notice")]

    def __str__(self):
        return f"{self.enrolment_id} · {self.update}"


class KnowledgeCheck(models.Model):
    """One optional multiple-choice question under a guided lesson's reading.

    ``options`` holds up to four option texts in answer order and
    ``answer_index`` points at the correct one; both are authored through the
    lesson editor's check form, which refuses to save a check with fewer than
    two real options or a correct answer that is blank. Checks never gate
    lesson completion — like the reading itself, they are support, not
    assessment.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    lesson = models.ForeignKey(
        HybridLesson,
        on_delete=models.CASCADE,
        related_name="knowledge_checks",
        help_text="The guided lesson this question sits under.",
    )
    prompt = models.TextField(blank=True)
    options = models.JSONField(default=list, blank=True)
    answer_index = models.PositiveSmallIntegerField(default=0)
    order = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ("order", "id")

    def __str__(self):
        return self.prompt or "Untitled knowledge check"


class LessonAttempt(models.Model):
    """One learner's run through one hybrid lesson.

    The attempt is the progress ledger: its ``current_step`` resumes an
    interrupted journey, ``theory_acknowledged_at`` records D5's explicit
    theory acknowledgement, and ``completed_at`` is written only when every
    step is satisfied and the theory is acknowledged. Attempts belong to the
    enrolment, so they are pinned to the enrolled edition forever.

    Practical lessons are training, not examinations: a learner may repeat a
    completed lesson. At most one OPEN attempt per (enrolment, lesson) exists
    — a completed attempt is immutable history that progression reads, and a
    fresh practice attempt starts from the first step with its own state.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    enrolment = models.ForeignKey(Enrolment, on_delete=models.CASCADE, related_name="hybrid_attempts")
    lesson = models.ForeignKey(HybridLesson, on_delete=models.PROTECT, related_name="attempts")
    current_step = models.ForeignKey(
        PracticalStep,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        help_text="Where the learner stands; the workspace reopens here.",
    )
    theory_acknowledged_at = models.DateTimeField(null=True, blank=True)
    checks_passed_at = models.DateTimeField(
        null=True, blank=True,
        help_text="Theory lessons with a knowledge check: when the learner first scored the pass mark.",
    )
    check_result = models.JSONField(
        default=dict, blank=True,
        help_text="The learner's latest knowledge-check try: score, answers and which questions were wrong.",
    )
    started_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    stage_evidence = models.JSONField(
        default=dict,
        blank=True,
        help_text="Form-progress signals the learner produced inside the simulator "
        "before saving: {\"regime_selected\": \"IM\", \"sections_completed\": true, …}. "
        "Stage-evidence conditions read this; it is not learner evidence for the "
        "creation ledger.",
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("enrolment", "lesson"),
                condition=models.Q(completed_at__isnull=True),
                name="unique_hybrid_open_attempt_per_lesson",
            ),
        ]
        ordering = ("started_at",)

    def __str__(self):
        return f"{self.enrolment_id} · {self.lesson.title}"


class StepEvent(models.Model):
    """Durable evidence for one step of one attempt.

    ``opened`` rows carry the moment the learner last entered the step — the
    freshness bound every saved-record condition is judged against, so
    pre-existing records can never satisfy a new task. ``verified`` rows are
    written only by the server after every condition passes, and the partial
    unique constraint makes duplicate checkpoint completion impossible at the
    database level.
    """

    class Kind(models.TextChoices):
        OPENED = "opened", "Opened"
        VERIFIED = "verified", "Verified"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    attempt = models.ForeignKey(LessonAttempt, on_delete=models.CASCADE, related_name="step_events")
    step = models.ForeignKey(PracticalStep, on_delete=models.PROTECT, related_name="events")
    kind = models.CharField(max_length=12, choices=Kind.choices)
    occurred_at = models.DateTimeField(default=timezone.now)
    generation = models.UUIDField(
        null=True,
        blank=True,
        editable=False,
        help_text="opened rows only: the generation later evidence is bound to.",
    )

    class Meta:
        constraints = [
            # Kind.VERIFIED's value; a class-body name is not resolvable here.
            models.UniqueConstraint(
                fields=("attempt", "step"),
                condition=Q(kind="verified"),
                name="unique_hybrid_step_verified",
            ),
            models.UniqueConstraint(
                fields=("attempt", "step"),
                condition=Q(kind="opened"),
                name="unique_hybrid_step_opened",
            ),
        ]
        indexes = [models.Index(fields=("attempt", "step", "kind"))]

    def __str__(self):
        return f"{self.attempt_id} · {self.step.title} · {self.kind}"


class PracticalJourney(models.Model):
    """A versioned practical workflow spanning lessons in one hybrid course."""

    class StartMode(models.TextChoices):
        NEW_RECORD = "new_record", "New record"
        EXISTING_RECORD = "existing_record", "Existing record"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    programme_version = models.ForeignKey(
        ProgrammeVersion,
        on_delete=models.PROTECT,
        related_name="practical_journeys",
    )
    course = models.ForeignKey(
        HybridCourse,
        on_delete=models.PROTECT,
        related_name="practical_journeys",
    )
    code = models.SlugField(max_length=60)
    title = models.CharField(max_length=180)
    description = models.TextField(blank=True)
    order = models.PositiveIntegerField(default=1)
    start_mode = models.CharField(max_length=20, choices=StartMode.choices, default=StartMode.NEW_RECORD)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("order", "title")
        constraints = [
            models.UniqueConstraint(
                fields=("programme_version", "code"),
                name="unique_journey_code_per_version",
            ),
            models.UniqueConstraint(
                fields=("course", "order"),
                name="unique_journey_order_per_course",
            ),
            models.CheckConstraint(condition=Q(order__gte=1), name="journey_order_positive"),
        ]

    def clean(self):
        if self.course_id and self.programme_version_id:
            course_version_id = (
                HybridCourse.objects.filter(pk=self.course_id)
                .values_list("programme_version_id", flat=True)
                .first()
            )
            if course_version_id != self.programme_version_id:
                raise ValidationError({"course": "The course must belong to the journey's programme version."})

    def __str__(self):
        return self.title


class JourneyStep(models.Model):
    """An existing practical step assigned to a cross-lesson journey."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    journey = models.ForeignKey(PracticalJourney, on_delete=models.CASCADE, related_name="step_assignments")
    step = models.OneToOneField(PracticalStep, on_delete=models.PROTECT, related_name="journey_assignment")
    journey_order = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("journey_order", "id")
        constraints = [
            models.UniqueConstraint(
                fields=("journey", "journey_order"),
                name="unique_step_order_per_journey",
            ),
            models.CheckConstraint(condition=Q(journey_order__gte=1), name="journey_step_order_positive"),
        ]

    def clean(self):
        if not self.journey_id or not self.step_id:
            return
        step_scope = (
            PracticalStep.objects.filter(pk=self.step_id)
            .values_list("lesson__module__course_id", "lesson__module__course__programme_version_id")
            .first()
        )
        journey_scope = (
            PracticalJourney.objects.filter(pk=self.journey_id)
            .values_list("course_id", "programme_version_id")
            .first()
        )
        if step_scope and journey_scope and step_scope != journey_scope:
            raise ValidationError({"step": "The step must belong to the journey's course and programme version."})

    def __str__(self):
        return f"{self.journey.title} · {self.journey_order}. {self.step.title}"


class JourneyRecordRole(models.Model):
    """A stable role for one approved kind of simulator record."""

    class CreationMode(models.TextChoices):
        NEW = "new", "New"
        EXISTING = "existing", "Existing"
        EITHER = "either", "New or existing"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    journey = models.ForeignKey(PracticalJourney, on_delete=models.CASCADE, related_name="record_roles")
    key = models.SlugField(max_length=60)
    label = models.CharField(max_length=180)
    record_kind = models.CharField(max_length=20)
    required = models.BooleanField(default=True)
    creation_mode = models.CharField(max_length=12, choices=CreationMode.choices, default=CreationMode.NEW)
    order = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ("order", "id")
        constraints = [
            models.UniqueConstraint(fields=("journey", "key"), name="unique_record_role_key"),
            models.UniqueConstraint(fields=("journey", "order"), name="unique_record_role_order"),
            models.CheckConstraint(condition=Q(order__gte=1), name="journey_role_order_positive"),
        ]

    def clean(self):
        if self.record_kind not in VERIFY_RECORDS:
            raise ValidationError({"record_kind": "Choose an approved simulator record kind."})

    def __str__(self):
        return f"{self.journey.title} · {self.label}"


class JourneyDependency(models.Model):
    """An additional forward prerequisite between two journey steps."""

    class DependencyType(models.TextChoices):
        STEP_COMPLETED = "step_completed", "Step completed"
        RECORD_AVAILABLE = "record_available", "Record available"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    journey = models.ForeignKey(PracticalJourney, on_delete=models.CASCADE, related_name="dependencies")
    predecessor_step = models.ForeignKey(
        JourneyStep,
        on_delete=models.CASCADE,
        related_name="dependent_links",
    )
    dependent_step = models.ForeignKey(
        JourneyStep,
        on_delete=models.CASCADE,
        related_name="prerequisite_links",
    )
    dependency_type = models.CharField(max_length=20, choices=DependencyType.choices)
    required_record_role = models.ForeignKey(
        JourneyRecordRole,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="dependencies",
    )
    order = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ("order", "id")
        constraints = [
            models.UniqueConstraint(
                fields=("journey", "predecessor_step", "dependent_step", "dependency_type"),
                name="unique_journey_dependency",
            ),
            models.UniqueConstraint(fields=("journey", "order"), name="unique_journey_dependency_order"),
            models.CheckConstraint(
                condition=~Q(predecessor_step=models.F("dependent_step")),
                name="journey_dependency_not_self",
            ),
            models.CheckConstraint(condition=Q(order__gte=1), name="journey_dependency_order_positive"),
        ]

    def clean(self):
        errors = {}
        if self.predecessor_step_id and self.dependent_step_id:
            predecessor = JourneyStep.objects.filter(pk=self.predecessor_step_id).first()
            dependent = JourneyStep.objects.filter(pk=self.dependent_step_id).first()
            if predecessor and dependent:
                if predecessor.journey_id != self.journey_id or dependent.journey_id != self.journey_id:
                    errors["journey"] = "Both steps must belong to this journey."
                elif predecessor.journey_order >= dependent.journey_order:
                    errors["dependent_step"] = "The dependent step must come after its predecessor."
        if self.required_record_role_id:
            role_journey_id = (
                JourneyRecordRole.objects.filter(pk=self.required_record_role_id)
                .values_list("journey_id", flat=True)
                .first()
            )
            if role_journey_id != self.journey_id:
                errors["required_record_role"] = "The record role must belong to this journey."
            if self.dependency_type != self.DependencyType.RECORD_AVAILABLE:
                errors["required_record_role"] = "Only record-available dependencies may specify a record role."
        elif self.dependency_type == self.DependencyType.RECORD_AVAILABLE:
            errors["required_record_role"] = "A record-available dependency requires a record role."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.journey.title} · {self.predecessor_step} → {self.dependent_step}"


class JourneyAttempt(models.Model):
    """One enrolment's state within one published practical journey."""

    class Status(models.TextChoices):
        NOT_STARTED = "not_started", "Not started"
        IN_PROGRESS = "in_progress", "In progress"
        COMPLETED = "completed", "Completed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    enrolment = models.ForeignKey(Enrolment, on_delete=models.PROTECT, related_name="journey_attempts")
    journey = models.ForeignKey(PracticalJourney, on_delete=models.PROTECT, related_name="attempts")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.NOT_STARTED)
    current_journey_step = models.ForeignKey(
        JourneyStep,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    started_at = models.DateTimeField(null=True, blank=True)
    last_activity_at = models.DateTimeField(default=timezone.now)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-last_activity_at",)
        constraints = [
            models.UniqueConstraint(fields=("enrolment", "journey"), name="unique_enrolment_journey_attempt"),
        ]

    def clean(self):
        errors = {}
        if self.enrolment_id and self.journey_id:
            enrolment_version_id = (
                Enrolment.objects.filter(pk=self.enrolment_id)
                .values_list("programme_version_id", flat=True)
                .first()
            )
            journey_version_id = (
                PracticalJourney.objects.filter(pk=self.journey_id)
                .values_list("programme_version_id", flat=True)
                .first()
            )
            if enrolment_version_id != journey_version_id:
                errors["journey"] = "The journey must belong to the enrolment's programme version."
        if self.current_journey_step_id:
            current_journey_id = (
                JourneyStep.objects.filter(pk=self.current_journey_step_id)
                .values_list("journey_id", flat=True)
                .first()
            )
            if current_journey_id != self.journey_id:
                errors["current_journey_step"] = "The current step must belong to this journey."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.enrolment_id} · {self.journey.title}"


class JourneyRecordAssociation(models.Model):
    """The exact simulator record occupying a role in a learner journey."""

    class AssignmentSource(models.TextChoices):
        CREATED_IN_JOURNEY = "created_in_journey", "Created in journey"
        AUTHORIZED_EXISTING = "authorized_existing", "Authorized existing record"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    journey_attempt = models.ForeignKey(
        JourneyAttempt,
        on_delete=models.CASCADE,
        related_name="record_associations",
    )
    role = models.ForeignKey(
        JourneyRecordRole,
        on_delete=models.PROTECT,
        related_name="record_associations",
    )
    enrolment = models.ForeignKey(
        Enrolment,
        on_delete=models.PROTECT,
        related_name="journey_record_associations",
    )
    programme_version = models.ForeignKey(
        ProgrammeVersion,
        on_delete=models.PROTECT,
        related_name="journey_record_associations",
    )
    record_kind = models.CharField(max_length=20)
    record_id = models.PositiveBigIntegerField()
    assignment_source = models.CharField(max_length=24, choices=AssignmentSource.choices)
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="assigned_journey_records",
    )
    assigned_at = models.DateTimeField(default=timezone.now)
    is_active = models.BooleanField(default=True)
    replaced_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-assigned_at",)
        constraints = [
            models.UniqueConstraint(
                fields=("journey_attempt", "role"),
                condition=Q(is_active=True),
                name="unique_active_record_per_role",
            ),
            models.CheckConstraint(
                condition=(Q(is_active=True, replaced_at__isnull=True) | Q(is_active=False, replaced_at__isnull=False)),
                name="journey_record_active_state",
            ),
            models.UniqueConstraint(
                fields=("record_kind", "record_id"),
                condition=Q(assignment_source="created_in_journey"),
                name="unique_created_in_journey_record_claim",
            ),
        ]
        indexes = [
            models.Index(fields=("record_kind", "record_id"), name="journey_record_lookup"),
            models.Index(fields=("enrolment", "programme_version"), name="journey_record_owner"),
        ]

    def clean(self):
        errors = {}
        attempt = JourneyAttempt.objects.filter(pk=self.journey_attempt_id).select_related("journey").first()
        role = JourneyRecordRole.objects.filter(pk=self.role_id).first()
        if attempt:
            if self.enrolment_id != attempt.enrolment_id:
                errors["enrolment"] = "The enrolment must match the journey attempt."
            if self.programme_version_id != attempt.journey.programme_version_id:
                errors["programme_version"] = "The programme version must match the journey attempt."
        if role:
            if attempt and role.journey_id != attempt.journey_id:
                errors["role"] = "The record role must belong to the attempted journey."
            if self.record_kind != role.record_kind:
                errors["record_kind"] = "The record kind must match the selected role."
        if self.record_kind not in VERIFY_RECORDS:
            errors["record_kind"] = "Choose an approved simulator record kind."
        elif self.record_id and self.enrolment_id:
            model = VERIFY_RECORDS[self.record_kind][0]
            owner_id = Enrolment.objects.filter(pk=self.enrolment_id).values_list("student_id", flat=True).first()
            if owner_id and not model.objects.filter(pk=self.record_id, owner_id=owner_id).exists():
                errors["record_id"] = "The record must exist and belong to the enrolled learner."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.journey_attempt_id} · {self.role.key} · {self.record_kind}:{self.record_id}"


class JourneyConditionBinding(models.Model):
    """Binds a saved-record condition to a journey's exact record role."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    condition = models.OneToOneField(
        VerificationCondition,
        on_delete=models.CASCADE,
        related_name="journey_binding",
    )
    role = models.ForeignKey(
        JourneyRecordRole,
        on_delete=models.PROTECT,
        related_name="condition_bindings",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    def clean(self):
        errors = {}
        condition = VerificationCondition.objects.filter(pk=self.condition_id).select_related("step").first()
        role = JourneyRecordRole.objects.filter(pk=self.role_id).first()
        if condition:
            if condition.kind != VerificationCondition.Kind.SAVED_RECORD:
                errors["condition"] = "Only saved-record conditions can be bound to a journey record role."
            assignment = JourneyStep.objects.filter(step_id=condition.step_id).first()
            if not assignment:
                errors["condition"] = "The condition's step must be assigned to a journey."
            elif role and assignment.journey_id != role.journey_id:
                errors["role"] = "The condition and role must belong to the same journey."
            if role and condition.record_kind != role.record_kind:
                errors["role"] = "The condition and role must use the same record kind."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.condition_id} · {self.role.key}"


class SimulatorRecordCreation(models.Model):
    """Authoritative server-side evidence that one registry record was created.

    One row per created simulator record of an approved kind, written by the
    capture receiver in ``hybrid.creation_ledger`` inside the same database
    transaction as the record's INSERT. Every value is server-generated: the
    owner comes from the creating view, the timestamp from ``auto_now_add`` —
    nothing here is client-supplied.

    The ledger is evidence only. It carries no journey, role or attempt
    reference, and nothing in the journey engine reads it, so it cannot by
    itself claim a role, satisfy a dependency or complete a journey.
    Attribution (linking a ledger row to a journey attempt) is a separate,
    later checkpoint. ``owner`` uses ``PROTECT`` so evidence outlives user
    cleanup; ``record_id`` is kept as a plain integer reference — the ledger
    is historical evidence and deliberately does not follow record deletion.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    record_kind = models.CharField(max_length=20)
    record_id = models.PositiveBigIntegerField()
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="simulator_creation_evidence",
    )
    record_created_at = models.DateTimeField()
    captured_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("record_created_at", "id")
        constraints = [
            models.UniqueConstraint(
                fields=("record_kind", "record_id"),
                name="unique_creation_evidence_per_record",
            ),
        ]
        indexes = [
            models.Index(fields=("owner", "record_kind"), name="creation_evidence_owner_kind"),
        ]

    def clean(self):
        if self.record_kind not in VERIFY_RECORDS:
            raise ValidationError({"record_kind": "Choose an approved simulator record kind."})

    def __str__(self):
        return f"{self.record_kind}:{self.record_id} · {self.owner_id}"


class JourneyVerificationEvidence(models.Model):
    """Immutable proof that one journey condition passed in one opening.

    A row is written once, after the server itself has re-verified the
    condition, and is never edited or deleted: it freezes which opening, which
    condition wording and which simulator record satisfied the step. The live
    predicate compares the step's current conditions and active association
    against these rows, so an edited condition, a replaced record or a reopened
    step leaves the old row intact and simply stops matching. That is why
    ``condition_fingerprint`` and ``association`` are part of
    ``unique_evidence_identity``: the same success cannot be recorded twice,
    while a changed condition or a new record records separately.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    journey_attempt = models.ForeignKey(
        JourneyAttempt,
        on_delete=models.CASCADE,
        related_name="verification_evidence",
    )
    lesson_attempt = models.ForeignKey(
        LessonAttempt,
        on_delete=models.PROTECT,
        related_name="journey_verification_evidence",
    )
    journey_step = models.ForeignKey(
        JourneyStep,
        on_delete=models.PROTECT,
        related_name="verification_evidence",
    )
    condition = models.ForeignKey(
        VerificationCondition,
        on_delete=models.PROTECT,
        related_name="journey_verification_evidence",
    )
    condition_fingerprint = models.CharField(max_length=64)
    role = models.ForeignKey(
        JourneyRecordRole,
        on_delete=models.PROTECT,
        related_name="verification_evidence",
    )
    association = models.ForeignKey(
        JourneyRecordAssociation,
        on_delete=models.PROTECT,
        related_name="verification_evidence",
    )
    record_kind = models.CharField(max_length=20)
    record_id = models.PositiveBigIntegerField()
    opening_generation = models.UUIDField()
    opening_occurred_at = models.DateTimeField()
    verified_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ("-verified_at", "id")
        constraints = [
            models.UniqueConstraint(
                fields=(
                    "lesson_attempt",
                    "journey_step",
                    "condition",
                    "opening_generation",
                    "condition_fingerprint",
                    "association",
                ),
                name="unique_evidence_identity",
            ),
        ]
        indexes = [
            models.Index(fields=("journey_attempt", "journey_step"), name="evidence_journey_step"),
            models.Index(fields=("condition",), name="evidence_condition"),
            models.Index(fields=("record_kind", "record_id"), name="evidence_record"),
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("Journey verification evidence is append-only.")
        return super().save(*args, **kwargs)

    def clean(self):
        errors = {}
        if self.record_kind not in VERIFY_RECORDS:
            errors["record_kind"] = "Choose an approved simulator record kind."
        if not self.condition_fingerprint:
            errors["condition_fingerprint"] = "Evidence must carry a condition fingerprint."
        attempt = (
            JourneyAttempt.objects.filter(pk=self.journey_attempt_id)
            .values_list("journey_id", "enrolment_id")
            .first()
        )
        assignment = (
            JourneyStep.objects.filter(pk=self.journey_step_id)
            .values_list("journey_id", "step_id")
            .first()
        )
        condition = (
            VerificationCondition.objects.filter(pk=self.condition_id)
            .values_list("step_id", "kind", "record_kind")
            .first()
        )
        role = (
            JourneyRecordRole.objects.filter(pk=self.role_id)
            .values_list("journey_id", "record_kind")
            .first()
        )
        association = (
            JourneyRecordAssociation.objects.filter(pk=self.association_id)
            .values_list(
                "journey_attempt_id", "role_id", "record_kind", "record_id", "is_active", "replaced_at",
            )
            .first()
        )
        lesson_enrolment_id = (
            LessonAttempt.objects.filter(pk=self.lesson_attempt_id)
            .values_list("enrolment_id", flat=True)
            .first()
        )
        if attempt and assignment and assignment[0] != attempt[0]:
            errors["journey_step"] = "The journey step must belong to the attempted journey."
        if attempt and lesson_enrolment_id and attempt[1] != lesson_enrolment_id:
            errors["lesson_attempt"] = "The lesson attempt must belong to the journey attempt's enrolment."
        if assignment and condition:
            if condition[0] != assignment[1]:
                errors["condition"] = "The condition must belong to the journey step's practical step."
            if condition[1] != VerificationCondition.Kind.SAVED_RECORD:
                errors["condition"] = "Only saved-record conditions produce journey evidence."
        if attempt and role and role[0] != attempt[0]:
            errors["role"] = "The record role must belong to the attempted journey."
        if role and condition and role[1] != condition[2]:
            errors["role"] = "The role must use the condition's record kind."
        if association and attempt:
            if association[0] != self.journey_attempt_id or association[1] != self.role_id:
                errors["association"] = "The association must be this role's record on this journey attempt."
            if not association[4] or association[5] is not None:
                errors["association"] = "The association must be the role's active record."
            if (association[2], association[3]) != (self.record_kind, self.record_id):
                errors["association"] = "The recorded identity must match the association."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.journey_step_id} · {self.record_kind}:{self.record_id} · {self.verified_at:%Y-%m-%d}"


#: Demonstration states that still accept a server-side binding. A stopped
#: session is sealed and a discarded one is on its way out; neither may be
#: re-opened. Module level because a nested ``class Meta`` body cannot see the
#: enclosing class body's names.
DEMONSTRATION_LIVE_STATES = ["recording", "paused"]


class DemonstrationSession(models.Model):
    """One instructor's recorded run through one draft lesson.

    The row is the authorization root for everything a recording touches: the
    owning instructor, the lesson it demonstrates, how far the lifecycle has
    got, and the next event sequence number. Nothing here is client-supplied —
    the browser holds only the session UUID, and every control re-resolves the
    session from this row plus ``request.user``.

    ``lesson`` cascades because a demonstration is worthless without the lesson
    it demonstrated, while ``instructor`` is protected so a recording can never
    be silently destroyed by account cleanup. Event ordering lives in
    ``next_sequence``/``version`` rather than in a row lock: SQLite treats
    ``select_for_update`` as a no-op, so the service allocates with a
    conditional update that both engines enforce.
    """

    class State(models.TextChoices):
        RECORDING = "recording", "Recording"
        PAUSED = "paused", "Paused"
        STOPPED = "stopped", "Stopped"
        DISCARDED = "discarded", "Discarded"

    #: States that still accept the server-side binding; see
    #: ``DEMONSTRATION_LIVE_STATES``.
    LIVE_STATES = tuple(DEMONSTRATION_LIVE_STATES)

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    lesson = models.ForeignKey(
        HybridLesson,
        on_delete=models.CASCADE,
        related_name="demonstration_sessions",
    )
    instructor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="demonstration_sessions",
    )
    state = models.CharField(max_length=12, choices=State.choices, default=State.RECORDING)
    started_at = models.DateTimeField(default=timezone.now)
    #: The last deliberate instructor action on this recording. Only the service's
    #: write paths move it: a studio page refreshing itself is not activity, and if
    #: it were, an abandoned recording could never lapse. The seal deadline and the
    #: rule that reads it live in ``hybrid.demonstrations``.
    last_activity_at = models.DateTimeField(default=timezone.now)
    paused_at = models.DateTimeField(blank=True, null=True)
    stopped_at = models.DateTimeField(blank=True, null=True)
    discarded_at = models.DateTimeField(blank=True, null=True)
    retention_expires_at = models.DateTimeField(
        blank=True,
        null=True,
        help_text="When this session's events and demonstration records become eligible for cleanup. Set when the session stops, is discarded, or is sealed for inactivity.",
    )
    next_sequence = models.PositiveBigIntegerField(default=1)
    version = models.PositiveBigIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at",)
        constraints = [
            models.UniqueConstraint(
                fields=("instructor",),
                condition=Q(state__in=DEMONSTRATION_LIVE_STATES),
                name="one_live_demonstration_session_per_instructor",
            ),
            models.CheckConstraint(condition=~Q(state="paused") | Q(paused_at__isnull=False), name="paused_session_has_pause_stamp"),
            models.CheckConstraint(condition=~Q(state="stopped") | Q(stopped_at__isnull=False), name="stopped_session_has_stop_stamp"),
            models.CheckConstraint(condition=~Q(state="discarded") | Q(discarded_at__isnull=False), name="discarded_session_has_discard_stamp"),
            models.CheckConstraint(
                condition=~Q(state="recording") | Q(stopped_at__isnull=True, discarded_at__isnull=True),
                name="recording_session_is_unsealed",
            ),
            models.CheckConstraint(condition=Q(next_sequence__gte=1), name="demonstration_sequence_counter_positive"),
            models.CheckConstraint(condition=Q(version__gte=1), name="demonstration_version_positive"),
        ]
        indexes = [
            models.Index(fields=("instructor", "state"), name="demo_session_owner_state"),
            models.Index(fields=("lesson", "created_at"), name="demo_session_lesson_created"),
            # The inactivity sweep's own shape: live states, oldest activity first.
            models.Index(fields=("state", "last_activity_at"), name="demo_session_state_activity"),
        ]

    def __str__(self):
        return f"{self.state} · lesson {self.lesson_id} · instructor {self.instructor_id}"

    def live(self):
        return self.state in self.LIVE_STATES


class DemonstrationEvent(models.Model):
    """One immutable, sanitized fact from a demonstration recording.

    A row records *that* the instructor reached an approved screen or that a
    scoped record was saved — never what they typed. The field and value
    allowlists live in ``hybrid.demonstrations`` and are enforced where the
    event is appended; ``payload`` therefore holds only approved enum codes and
    semantic field names. ``sequence`` is the authoritative order (the counter
    on the session), and ``created_at`` is supporting metadata only.

    ``idempotency_key`` is an opaque retry key supplied by the recording client;
    it authorizes nothing and orders nothing. The two unique constraints are the
    final guard against a duplicate sequence number or a duplicated retry.
    """

    class EventType(models.TextChoices):
        NAVIGATION = "navigation", "Navigation"
        RECORD_CREATED = "record_created", "Record created"
        RECORD_UPDATED = "record_updated", "Record updated"
        INTERACTION = "interaction", "Interaction"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    session = models.ForeignKey(
        DemonstrationSession,
        on_delete=models.CASCADE,
        related_name="events",
    )
    sequence = models.PositiveBigIntegerField()
    event_type = models.CharField(max_length=20, choices=EventType.choices)
    action_code = models.CharField(max_length=64, blank=True)
    route_name = models.CharField(max_length=128, blank=True)
    record_kind = models.CharField(max_length=20, blank=True)
    record_id = models.PositiveBigIntegerField(blank=True, null=True)
    payload = models.JSONField(default=dict, blank=True)
    # A key always exists; only a client that sent one can collide with itself.
    idempotency_key = models.UUIDField(default=uuid.uuid4)
    created_at = models.DateTimeField(auto_now_add=True)
    # When the instructor did it, on the server's clock (2026-12-09). Clicks
    # reach the server in batches, often after the save or page they caused;
    # conversion orders a recording by this time. Blank on server-written
    # events and on recordings made before it existed.
    occurred_at = models.DateTimeField(blank=True, null=True)

    class Meta:
        ordering = ("sequence", "id")
        constraints = [
            models.UniqueConstraint(fields=("session", "sequence"), name="unique_demonstration_event_sequence"),
            models.UniqueConstraint(fields=("session", "idempotency_key"), name="unique_demonstration_event_idempotency"),
            models.CheckConstraint(condition=Q(sequence__gte=1), name="demonstration_event_sequence_positive"),
            models.CheckConstraint(
                condition=Q(record_id__isnull=True) | ~Q(record_kind=""),
                name="demonstration_event_record_needs_kind",
            ),
        ]
        indexes = [models.Index(fields=("session", "event_type"), name="demo_event_session_type")]

    def __str__(self):
        return f"{self.sequence} · {self.event_type} · {self.action_code or self.route_name}"


class CommonError(models.Model):
    """An error the simulator shows, explained to students in the guided practical (2026-12-22).

    Instructors keep the list on the Common errors page. The guide shows an
    entry when a message in the simulator contains one of its ``phrases``.
    """

    title = models.CharField("name", max_length=120)
    phrases = models.TextField("words in the message")
    why = models.TextField("why it appears")
    what_to_do = models.TextField("what to do")
    is_active = models.BooleanField("show to students", default=True)
    changed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    changed_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("id",)

    def __str__(self):
        return self.title

    def phrase_list(self):
        return [line.strip() for line in self.phrases.splitlines() if line.strip()]

    @classmethod
    def for_guide(cls):
        """What the guide needs of every entry shown to students."""
        return [
            {"title": row.title, "phrases": row.phrase_list(), "why": row.why, "todo": row.what_to_do}
            for row in cls.objects.filter(is_active=True)
        ]
