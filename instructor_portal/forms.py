from django import forms

from django.core.exceptions import ValidationError

from assessments.models import AnswerOption, Assessment, AssessmentItem, Question, QuestionVersion
from learning.models import ContentBlock, Course, Module
from onboarding.models import Programme, ProgrammeVersion


class CourseCreateForm(forms.Form):
    name = forms.CharField(max_length=150, label="Course name")
    description = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
        label="Short description",
        help_text="Briefly describe what learners will gain from this course.",
    )
    level = forms.ChoiceField(
        choices=[],
        required=False,
        initial="beginner",
        label="Level",
        help_text="The highest level of the course. An Intermediate course offers Beginner and Intermediate modules.",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from .levels import COURSE_LEVEL_CHOICES

        self.fields["level"].choices = COURSE_LEVEL_CHOICES


def _level_field(field, version):
    """Offer the version's level rows, labelled by their level."""
    from .levels import level_rows

    rows = level_rows(version)
    field.queryset = Course.objects.filter(pk__in=[row.pk for row in rows]).order_by("order", "title")
    field.label_from_instance = lambda course: course.get_difficulty_display() or course.title


class ModuleCreateForm(forms.Form):
    title = forms.CharField(max_length=180, label="Module title")
    description = forms.CharField(
        required=False,
        label="Short description",
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text="Shown to learners under the module title.",
    )
    # The module's level, one of the course's levels (course builder plan,
    # 2026-12-11). Each level's "+ Add a module" button preselects it.
    course = forms.ModelChoiceField(
        queryset=Course.objects.none(),
        required=False,
        label="Level",
        empty_label=None,
    )

    def __init__(self, version=None, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if version is not None:
            _level_field(self.fields["course"], version)


class ProgrammeCourseForm(forms.Form):
    """One course on the learner roadmap: a subject area at one difficulty level."""

    title = forms.CharField(max_length=180, label="Course title")
    description = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text="Shown on the learner roadmap under the course title.",
    )
    difficulty = forms.ChoiceField(
        required=False,
        choices=[("", "— Select difficulty —")] + list(Programme.Difficulty.ladder_choices()),
        label="Difficulty level",
        help_text="Places the course on the roadmap ladder. Learners reach it once the level below is finished; a course with no level stays open straight away.",
    )
    is_required = forms.BooleanField(
        required=False,
        initial=True,
        label="Required for progression",
        help_text="Learners finish every required course at a level before the next level unlocks.",
    )

    def __init__(self, *args, course=None, **kwargs):
        super().__init__(*args, **kwargs)
        if course is not None:
            self.fields["title"].initial = course.title
            self.fields["description"].initial = course.description
            self.fields["difficulty"].initial = course.difficulty
            self.fields["is_required"].initial = course.is_required


class PublishCourseForm(forms.Form):
    programme_version = forms.ModelChoiceField(
        queryset=ProgrammeVersion.objects.none(),
        widget=forms.HiddenInput,
    )

    def __init__(self, *args, **kwargs):
        version = kwargs.pop("version", None)
        super().__init__(*args, **kwargs)
        if version:
            self.fields["programme_version"].queryset = ProgrammeVersion.objects.filter(pk=version.pk, status="draft")


class CourseEditForm(forms.Form):
    name = forms.CharField(max_length=150, label="Course name")
    description = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"rows": 4}),
        label="Short description",
        help_text="Shown on the learner Course Overview page below the course title.",
    )
    overview_summary = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
        label="What you’ll learn",
        help_text="Give learners a concise summary of the knowledge they will gain from this course.",
    )
    target_audience = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
        label="Target audience",
        help_text="Describe who this course is designed for. This fills the Who is this for? overview card.",
    )
    learning_approach = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"rows": 5}),
        label="Learning approach (one method per line)",
        help_text="Each line becomes an item in the How you’ll learn overview card.",
    )
    cover_image = forms.ImageField(
        required=False,
        label="Cover image",
        help_text="Displayed in the course overview hero. Recommended: 1200 × 600 px. Leave empty to keep the current image.",
    )
    clear_cover_image = forms.BooleanField(
        required=False,
        label="Remove current cover image",
    )
    learning_outcomes = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"rows": 8, "placeholder": "Explain the purpose of a conformity certificate\nIdentify GSA-regulated product categories\nDescribe the opt-in/out procedure for applicable goods"}),
        label="Skills you’ll build (one per line)",
        help_text="Each line becomes one skill in the Skills you’ll build overview card and Learning outcomes tab.",
    )
    # The course's own level, the top of the course (course builder plan,
    # 2026-12-11). "Beginner to Advanced" stays for courses made before it.
    difficulty = forms.ChoiceField(
        required=False,
        choices=[("", "— Select level —")] + [
            choice for choice in Programme.Difficulty.choices
            if choice[0] not in (Programme.Difficulty.BEGINNER_INTERMEDIATE, Programme.Difficulty.INTERMEDIATE_ADVANCED)
        ],
        label="Level",
        help_text="The highest level of the course. Shown as a badge on the learner course overview.",
    )
    use_in_between_levels = forms.BooleanField(
        required=False,
        label="Use in-between levels",
        help_text="Also offer Beginner to Intermediate and Intermediate to Advanced as module levels.",
    )
    estimated_weeks = forms.IntegerField(
        required=False,
        min_value=1,
        max_value=52,
        label="Estimated weeks to complete",
        help_text="Leave empty if self-paced with no fixed duration.",
    )


class ModuleEditForm(forms.Form):
    title = forms.CharField(max_length=180, label="Module title")
    description = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text="Briefly describe what learners will be able to do after this module.",
    )
    course = forms.ModelChoiceField(
        queryset=Course.objects.none(),
        required=False,
        label="Level",
        empty_label=None,
        help_text="One of the course's levels. Moves the module, with its lessons and assessment.",
    )
    cover_image = forms.ImageField(
        required=False,
        label="Cover image",
        help_text="Shown on the learner module overview and as a thumbnail on the course overview. Recommended: 1200 × 400 px. Leave empty to keep the current image.",
    )
    clear_cover_image = forms.BooleanField(
        required=False,
        label="Remove current cover image",
    )
    prerequisite = forms.ModelChoiceField(
        queryset=Module.objects.none(),
        required=False,
        label="Required before this module",
        help_text="Students must complete the prerequisite module first. Leave empty for no requirement.",
    )

    def __init__(self, module, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.module = module
        self.fields["prerequisite"].queryset = Module.objects.filter(
            programme_version=module.programme_version
        ).exclude(pk=module.pk).order_by("order")
        _level_field(self.fields["course"], module.programme_version)
        self.fields["title"].initial = module.title
        self.fields["description"].initial = module.description
        self.fields["course"].initial = module.course_id
        self.fields["prerequisite"].initial = module.prerequisite_id

    def clean_prerequisite(self):
        prerequisite = self.cleaned_data.get("prerequisite")
        if prerequisite is None:
            return None
        # Walk the prerequisite chain: this module must never appear in it,
        # or the course would lock itself in a cycle.
        current = prerequisite
        seen = 0
        while current is not None and seen < 50:
            if current.pk == self.module.pk:
                raise forms.ValidationError(
                    "This prerequisite would create a cycle: it (directly or indirectly) already requires this module."
                )
            current = current.prerequisite
            seen += 1
        return prerequisite


class LessonEditForm(forms.Form):
    title = forms.CharField(max_length=180, label="Lesson title")
    summary = forms.CharField(widget=forms.Textarea(attrs={"rows": 3}))
    objectives = forms.CharField(
        required=False, widget=forms.Textarea(attrs={"rows": 3}),
        label="Learning objectives (one per line)",
        help_text="Shown at the top of the lesson as the orientation box.",
    )
    key_terms = forms.CharField(
        required=False, widget=forms.Textarea(attrs={"rows": 3}),
        label="Key terms (one per line: Term :: definition)",
        help_text="Shown within the lesson content.",
    )


class ContentBlockSectionForm(forms.ModelForm):
    class Meta:
        model = ContentBlock
        fields = ("heading", "body")
        widgets = {"body": forms.Textarea(attrs={"rows": 5})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # A section that is not written yet stays savable; the review checklist is
        # what refuses to publish a lesson with empty teaching content.
        self.fields["body"].required = False


BlockFormSet = forms.modelformset_factory(ContentBlock, form=ContentBlockSectionForm, extra=0)


class LessonCheckEditForm(forms.Form):
    """Edits one knowledge check attached to a lesson: its prompt,
    explanation, answer labels, and which answer is correct."""

    def __init__(self, question_version, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.question_version = question_version
        # Option fields mirror the question's existing options, so lessons
        # built with any number of answers (two, three, or four) edit cleanly.
        self.options = list(question_version.options.order_by("order"))
        self.fields["prompt"] = forms.CharField(
            label="Knowledge-check question", widget=forms.Textarea(attrs={"rows": 3}), initial=question_version.prompt
        )
        self.fields["explanation"] = forms.CharField(
            label="Explanation", help_text="Shown after the learner answers.",
            widget=forms.Textarea(attrs={"rows": 3}), initial=question_version.explanation,
        )
        choices = []
        for index, option in enumerate(self.options, start=1):
            self.fields[f"option_{index}"] = forms.CharField(
                max_length=600, label=f"Answer {index}", initial=option.label
            )
            choices.append((str(option.pk), f"Answer {index}"))
        correct = next((option.pk for option in self.options if option.is_correct), None)
        self.fields["correct_option"] = forms.ChoiceField(
            label="Correct answer", choices=choices, initial=str(correct) if correct else None
        )

    def save(self):
        data = self.cleaned_data
        question_version = self.question_version
        question_version.prompt = data["prompt"]
        question_version.explanation = data["explanation"]
        question_version.save(update_fields=("prompt", "explanation"))
        for option in self.options:
            option.label = data[f"option_{self.options.index(option) + 1}"]
            option.is_correct = str(option.pk) == data["correct_option"]
            option.save(update_fields=("label", "is_correct"))


class AssessmentSettingsForm(forms.Form):
    title = forms.CharField(max_length=180, label="Assessment title")
    pass_percentage = forms.DecimalField(
        label="Pass mark (%)", min_value=1, max_value=100, initial=70,
        decimal_places=2, max_digits=5,
        help_text="Students pass by scoring at least this percentage.",
    )
    maximum_attempts = forms.IntegerField(
        required=False, min_value=1, initial=3, label="Maximum attempts",
        help_text="Leave empty for unlimited attempts.",
    )
    randomize_questions = forms.BooleanField(required=False, initial=False, label="Show questions in random order")
    time_limit_minutes = forms.IntegerField(
        required=False, min_value=1, max_value=600, initial=30, label="Time limit (minutes)",
        help_text="When time runs out, the answers given so far are submitted. Leave empty for no time limit.",
    )


class AssessmentQuestionForm(forms.Form):
    """Creates or edits one multiple-choice question: prompt, points,
    explanation, and up to four answer options with exactly one correct."""

    prompt = forms.CharField(label="Question", widget=forms.Textarea(attrs={"rows": 3}))
    points = forms.IntegerField(min_value=1, initial=1, label="Points")
    explanation = forms.CharField(
        required=False, label="Explanation",
        help_text="Shown after the learner answers, so explain why the correct answer is right.",
        widget=forms.Textarea(attrs={"rows": 3}),
    )
    option_1 = forms.CharField(max_length=600, label="Answer 1")
    option_2 = forms.CharField(max_length=600, label="Answer 2")
    option_3 = forms.CharField(max_length=600, label="Answer 3", required=False)
    option_4 = forms.CharField(max_length=600, label="Answer 4", required=False)
    correct_position = forms.ChoiceField(
        label="Correct answer",
        choices=(("1", "Answer 1"), ("2", "Answer 2"), ("3", "Answer 3"), ("4", "Answer 4")),
        initial="1",
    )

    def __init__(self, *args, assessment=None, **kwargs):
        super().__init__(*args, **kwargs)
        # Where the question comes from, so each sitting's draw is spread
        # fairly (course builder plan, 2026-12-11): a module test's question
        # names its lesson, a final exam's its module.
        self.source_field = None
        if assessment is not None and assessment.assessment_type == Assessment.Type.MODULE and assessment.module_id:
            self.fields["source_lesson"] = forms.ModelChoiceField(
                queryset=assessment.module.lessons.order_by("order", "title"), required=False,
                label="From lesson", empty_label="— Choose the lesson —",
                help_text="Each student gets questions spread across the lessons.", widget=forms.Select(attrs={"class": "select"}),
            )
            self.source_field = "source_lesson"
        elif assessment is not None and assessment.assessment_type == Assessment.Type.FINAL_THEORY:
            self.fields["source_module"] = forms.ModelChoiceField(
                queryset=assessment.programme_version.modules.order_by("order", "title"), required=False,
                label="From module", empty_label="— Choose the module —",
                help_text="Each student gets questions spread across the modules.", widget=forms.Select(attrs={"class": "select"}),
            )
            self.source_field = "source_module"

    @property
    def answer_fields(self):
        """The four answer boxes, in order, for templates that lay them out themselves."""
        return [self[f"option_{position}"] for position in range(1, 5)]

    def clean(self):
        cleaned = super().clean()
        options = [(position, (cleaned.get(f"option_{position}") or "").strip()) for position in range(1, 5)]
        completed = [(position, label) for position, label in options if label]
        if len(completed) < 2:
            raise ValidationError("Add at least two answer options.")
        correct_position = cleaned.get("correct_position")
        if correct_position not in {str(position) for position, _label in completed}:
            raise ValidationError("The correct answer must be one of the completed answer options.")
        cleaned["completed_options"] = completed
        return cleaned

    def save(self, assessment, question_version=None):
        """Create (or, in a draft, update) the question version and its options."""
        from django.utils.text import slugify

        from .views import _unique_slug

        data = self.cleaned_data
        if question_version is None:
            question = Question.objects.create(
                code=_unique_slug(Question, "code", slugify(data["prompt"])[:60] or "assessment-question")
            )
            question_version = QuestionVersion.objects.create(
                question=question, version=1, prompt=data["prompt"],
                explanation=data.get("explanation", ""), points=data["points"],
            )
            last_order = assessment.items.count()
            AssessmentItem.objects.create(
                assessment=assessment, question_version=question_version, order=last_order + 1,
                **({self.source_field: data.get(self.source_field)} if self.source_field else {}),
            )
        else:
            question_version.prompt = data["prompt"]
            question_version.explanation = data.get("explanation", "")
            question_version.points = data["points"]
            question_version.save(update_fields=("prompt", "explanation", "points"))
            question_version.options.all().delete()
            if self.source_field:
                AssessmentItem.objects.filter(assessment=assessment, question_version=question_version).update(
                    **{self.source_field: data.get(self.source_field)}
                )
        for order, (position, label) in enumerate(data["completed_options"], start=1):
            AnswerOption.objects.create(
                question_version=question_version, label=label,
                is_correct=str(position) == data["correct_position"], order=order,
            )
        return question_version


class LessonPracticeQuestionForm(AssessmentQuestionForm):
    """Adds the lesson editor's option to also file the question on the module assessment."""

    add_to_assessment = forms.BooleanField(
        required=False,
        initial=False,
        label="Also add this question to the module assessment",
    )
