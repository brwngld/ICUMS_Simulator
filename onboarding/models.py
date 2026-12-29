import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class Programme(models.Model):
    class Difficulty(models.TextChoices):
        BEGINNER = "beginner", "Beginner"
        BEGINNER_INTERMEDIATE = "beginner-intermediate", "Beginner to Intermediate"
        INTERMEDIATE = "intermediate", "Intermediate"
        INTERMEDIATE_ADVANCED = "intermediate-advanced", "Intermediate to Advanced"
        ADVANCED = "advanced", "Advanced"
        BEGINNER_ADVANCED = "beginner-advanced", "Beginner to Advanced"

        @classmethod
        def ladder_choices(cls):
            """The five levels a learner climbs, in order.

            ``beginner-advanced`` describes a whole main course rather than one rung,
            so it is left out here and stays available on the main-course badge.
            """
            return [choice for choice in cls.choices if choice[0] != cls.BEGINNER_ADVANCED]

    class Track(models.TextChoices):
        THEORY = "theory", "Theory"
        HYBRID = "hybrid", "Theory & Practical"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=150)
    code = models.SlugField(max_length=50, unique=True)
    is_active = models.BooleanField(default=True)
    learning_track = models.CharField(
        max_length=12,
        choices=Track.choices,
        default=Track.THEORY,
        help_text=(
            "Which learning system this programme belongs to. Theory programmes run the "
            "existing theory portal unchanged; hybrid programmes carry the Theory & "
            "Practical curriculum in the hybrid app."
        ),
    )
    description = models.TextField(
        blank=True,
        help_text="Shown on the learner Course Overview page below the course title.",
    )
    learning_outcomes = models.TextField(
        blank=True,
        help_text="One outcome per line. Shown on the Learning outcomes tab and the Overview feature cards.",
    )
    overview_summary = models.TextField(
        blank=True,
        help_text="A concise summary shown in the What you’ll learn course overview card.",
    )
    target_audience = models.TextField(
        blank=True,
        help_text="Who this course is designed for. Shown on the learner course overview.",
    )
    learning_approach = models.TextField(
        blank=True,
        help_text="One learning method per line. Shown in the How you’ll learn overview card.",
    )
    difficulty = models.CharField(
        max_length=30,
        choices=Difficulty.choices,
        blank=True,
        help_text="Shown as a badge on the learner course overview.",
    )
    use_in_between_levels = models.BooleanField(
        default=False,
        help_text="Theory courses: also offer Beginner to Intermediate and Intermediate to Advanced as module levels.",
    )
    estimated_weeks = models.PositiveSmallIntegerField(
        blank=True,
        null=True,
        help_text="Approximate number of weeks to complete. Displayed alongside module and lesson counts.",
    )
    cover_image = models.ImageField(
        upload_to="course_covers/",
        blank=True,
        help_text="Displayed in the learner course overview hero. Recommended size: 1200 × 600 px.",
    )

    def get_outcomes_list(self):
        """Return learning outcomes as a list of non-empty strings."""
        return [line.strip() for line in self.learning_outcomes.splitlines() if line.strip()]

    def get_learning_approach_list(self):
        """Return configured learning methods as a list of non-empty strings."""
        return [line.strip() for line in self.learning_approach.splitlines() if line.strip()]

    def __str__(self):
        return self.name


class ProgrammeVersion(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        PUBLISHED = "published", "Published"
        RETIRED = "retired", "Retired"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    programme = models.ForeignKey(Programme, on_delete=models.PROTECT, related_name="versions")
    version = models.PositiveIntegerField()
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.DRAFT)
    created_at = models.DateTimeField(auto_now_add=True)
    published_at = models.DateTimeField(blank=True, null=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("programme", "version"), name="unique_programme_version")]
        ordering = ("programme__name", "version")

    def __str__(self):
        return f"{self.programme.name} v{self.version}"


class Enrolment(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        COMPLETED = "completed", "Completed"
        WITHDRAWN = "withdrawn", "Withdrawn"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="enrolments")
    enrolled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        blank=True,
        null=True,
        on_delete=models.PROTECT,
        related_name="enrolments_created",
    )
    programme_version = models.ForeignKey(ProgrammeVersion, on_delete=models.PROTECT, related_name="enrolments")
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.ACTIVE)
    enrolled_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(blank=True, null=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("student", "programme_version"), name="unique_student_programme_enrolment")]

    def clean(self):
        """The admin forms refuse a new enrolment in a course still being
        written. Enrolments that already exist can still be edited."""
        super().clean()
        if (
            self._state.adding
            and self.programme_version_id
            and self.programme_version.status == ProgrammeVersion.Status.DRAFT
        ):
            raise ValidationError({"programme_version": "This course is still a draft. Publish it before enrolling a student."})

    def __str__(self):
        return f"{self.student} — {self.programme_version}"


class DisclaimerVersion(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    version = models.PositiveIntegerField(unique=True)
    title = models.CharField(max_length=150)
    body = models.TextField()
    is_current = models.BooleanField(default=False)
    published_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-version",)

    def __str__(self):
        return f"Disclaimer v{self.version}"


class DisclaimerAcceptance(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="disclaimer_acceptances")
    disclaimer = models.ForeignKey(DisclaimerVersion, on_delete=models.PROTECT, related_name="acceptances")
    accepted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("user", "disclaimer"), name="unique_disclaimer_acceptance")]
