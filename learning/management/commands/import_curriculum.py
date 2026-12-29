"""Load finished curriculum drafts into a draft theory course.

    manage.py import_curriculum customs --dry-run     check everything, save nothing
    manage.py import_curriculum customs               the whole customs course
    manage.py import_curriculum logistics             the whole logistics course
    manage.py import_curriculum logistics-final       only the 60 extra logistics final questions

``logistics`` loads the file that ``export_curriculum`` saves, which already
has every final question, so ``logistics-final`` is not needed after it.

Nothing is published and only a draft edition is ever changed. All of it is
saved together, or none of it. ``customs`` and ``logistics`` refuse a course
that already has modules, so they can't overwrite work; the final exam step
skips questions the exam already has, so it is safe to run again.
"""
import json
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from assessments.models import AnswerOption, Assessment, LessonCheck, Question, QuestionVersion
from instructor_portal.forms import AssessmentQuestionForm, LessonPracticeQuestionForm
from instructor_portal.levels import LABELS, ensure_levels
from instructor_portal.views import _ensure_final_exam, _unique_slug
from learning.curriculum_drafts import DraftError, read_descriptions, read_lesson, read_questions
from learning.models import ContentBlock, Lesson, Module, Resource
from onboarding.models import Programme, ProgrammeVersion

CUSTOMS = "Customs Clearance and Compliance"
LOGISTICS = "Logistics and Supply Chain Management"
LOGISTICS_FILE = "logistics-course.json"

# What export_curriculum saves besides the title, pass mark and questions.
ASSESSMENT_FIELDS = ("maximum_attempts", "time_limit_minutes", "randomize_questions")
PROGRAMME_FIELDS = ("description", "learning_outcomes", "overview_summary", "target_audience",
                    "learning_approach", "estimated_weeks")
# The settings the builder gives a new module's assessment.
NEW_TEST = {"pass_percentage": 70, "maximum_attempts": 3, "time_limit_minutes": 30}

# Titles and goals from "Customs Clearance Curriculum - with Courses.docx".
CUSTOMS_LEVELS = (
    ("beginner", "Customs Foundations, Documents and the Clearance Ecosystem",
     "Understand the customs mandate, the legal and operational environment, the people involved, and the documents that begin a clearance transaction.",
     ("Customs Foundations and the Legal Mandate", "Trade, Shipping and Clearance Documents", "The Port and Border Clearance Ecosystem")),
    ("beginner-intermediate", "Customs Procedures, Electronic Declarations and Import Controls",
     "Learn how to select a procedure, prepare a declaration, work in the electronic customs environment and obtain required agency approvals.",
     ("Customs Regimes and Core Procedures", "Electronic Customs Systems and Declarations", "MDA Requirements and Import Controls")),
    ("intermediate", "Classification, Valuation, Origin and Duty",
     "Apply the technical rules that determine tariff treatment, customs value, duty liability and eligibility for trade preferences.",
     ("Harmonised System Classification", "Customs Valuation and Duty Calculation", "Rules of Origin and Trade Preferences")),
    ("intermediate-advanced", "Warehousing, Special Movements, Risk and Examination",
     "Develop the ability to control suspended-duty movements, manage special procedures and respond correctly to risk and examination outcomes.",
     ("Warehousing, Reliefs and Revenue Adjustments", "Transit, Transhipment and Free Zones", "Customs Risk Management and Examination")),
    ("advanced", "Advanced Border Controls, Compliance and Professional Practice",
     "Develop the judgment required to advise traders, manage high-risk transactions, apply advanced controls and complete end-to-end clearance cases.",
     ("Special Goods and Advanced Border Controls", "Advanced Compliance and Case Management", "Professional Customs Practice and Capstone")),
)


def _form_data(question):
    data = {f"option_{n}": label for n, label in enumerate(question["options"], start=1)}
    return {**data, "prompt": question["prompt"], "points": question["points"],
            "explanation": question["explanation"], "correct_position": str(question["correct"])}


def _checked(form, question):
    """The builder's own form rules apply to imported questions too."""
    if not form.is_valid():
        raise DraftError(f"“{question['prompt'][:60]}”: {form.errors.as_text()}")
    return form


def _same(text):
    return " ".join(text.split())


class Command(BaseCommand):
    help = "Load the customs course, the logistics course or the extra logistics final questions from curriculum/ into a draft."

    def add_arguments(self, parser):
        parser.add_argument("what", choices=("customs", "logistics", "logistics-final"))
        parser.add_argument("--dry-run", action="store_true", help="Check everything and save nothing.")

    def handle(self, *args, **options):
        root = Path(settings.BASE_DIR) / "curriculum"
        try:
            with transaction.atomic():
                if options["what"] == "customs":
                    self._customs(root / "customs" / "drafts")
                elif options["what"] == "logistics":
                    self._logistics(root / LOGISTICS_FILE)
                else:
                    self._final(self._draft(LOGISTICS), read_questions(root / "drafts" / "final-exam.md"))
                if options["dry_run"]:
                    transaction.set_rollback(True)
        except (DraftError, OSError) as exc:
            raise CommandError(f"Nothing was saved. {exc}") from exc
        self.stdout.write(self.style.SUCCESS(
            "Dry run: nothing was saved." if options["dry_run"] else "Saved as a draft. Nothing was published."
        ))

    def _draft(self, name):
        versions = list(ProgrammeVersion.objects.select_for_update().filter(
            programme__name=name, programme__learning_track=Programme.Track.THEORY,
            status=ProgrammeVersion.Status.DRAFT,
        ))
        if len(versions) != 1:
            raise CommandError(f"Expected one draft of “{name}” but found {len(versions)}. Create the draft in the Theory Builder first.")
        return versions[0]

    def _empty_draft(self, name, in_between_levels):
        """The course's draft, which must have no modules yet, and its level rows."""
        version = self._draft(name)
        if version.modules.exists():
            raise CommandError(f"The draft of “{name}” already has modules, so nothing was changed.")
        programme = version.programme
        if programme.use_in_between_levels != in_between_levels:
            programme.use_in_between_levels = in_between_levels
            programme.save(update_fields=("use_in_between_levels",))
        return version, {row.difficulty: row for row in ensure_levels(version)}

    def _level(self, levels, key, title, goal):
        if key not in levels:
            raise CommandError(f"The course does not offer the level “{LABELS.get(key, key)}”. Set the course level to Advanced first.")
        level = levels[key]
        if level.title == LABELS[key]:  # keep a title someone has already written
            level.title = title
        level.description = level.description or goal
        level.save(update_fields=("title", "description"))
        return level

    def _customs(self, drafts):
        # The curriculum has five levels, like the logistics course.
        version, levels = self._empty_draft(CUSTOMS, in_between_levels=True)
        descriptions = read_descriptions(drafts / "module-descriptions.md")
        files, number = [], 0
        for key, title, goal, module_titles in CUSTOMS_LEVELS:
            level = self._level(levels, key, title, goal)
            for module_title in module_titles:
                number += 1
                if module_title not in descriptions:
                    raise DraftError(f"“{module_title}” has no description.")
                folder = drafts / f"module-{number:02d}"
                lessons = [read_lesson(folder / f"lesson-{number}.{position}.md") for position in range(1, 5)]
                files += [line for lesson in lessons for line in lesson["files"]]
                self._module(
                    version, level, number, module_title, descriptions[module_title], lessons,
                    {"title": f"{module_title} assessment", **NEW_TEST},
                    read_questions(folder / f"assessment-module-{number:02d}.md"),
                )
        self._report(version)
        self._final(version, read_questions(drafts / "final-exam.md"))
        if files:
            self.stdout.write(f"{len(files)} resource lines name a file, which can't be attached to a lesson, so they were left out:")
            for line in sorted(set(line[line.index("(file:"):] for line in files)):
                self.stdout.write(f"  {line}")

    def _logistics(self, path):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise DraftError(f"{path.name} can't be read: {exc}") from exc
        version, levels = self._empty_draft(LOGISTICS, data["in_between_levels"])
        programme = version.programme
        for field, value in data["details"].items():
            if not getattr(programme, field):  # keep what someone has already written
                setattr(programme, field, value)
        programme.save(update_fields=tuple(data["details"]))
        for key, level in data["levels"].items():
            self._level(levels, key, level["title"], level["description"])
        for number, module in enumerate(data["modules"], start=1):
            test = dict(module["test"])
            questions = test.pop("questions")
            self._module(
                version, levels[module["level"]], number, module["title"], module["description"],
                module["lessons"], test, questions,
            )
        self._report(version)
        final = dict(data["final"])
        questions = final.pop("questions")
        exam = _ensure_final_exam(version)
        for field, value in final.items():
            setattr(exam, field, value)
        exam.save(update_fields=tuple(final))
        self._final(version, questions)

    def _report(self, version):
        lessons = Lesson.objects.filter(module__programme_version=version).count()
        self.stdout.write(f"{version.modules.count()} modules, {lessons} lessons")

    def _module(self, version, level, number, title, description, lesson_drafts, test_settings, questions):
        module = Module.objects.create(
            programme_version=version, course=level, title=title, description=description,
            difficulty=level.difficulty, order=number,
            code=_unique_slug(Module, "code", title, programme_version=version),
        )
        lessons = {
            position: self._lesson(module, position, draft) for position, draft in enumerate(lesson_drafts, start=1)
        }
        test = Assessment.objects.create(
            programme_version=version, module=module, assessment_type=Assessment.Type.MODULE, **test_settings,
        )
        for question in questions:
            if question["module"] != number or question["lesson"] not in lessons:
                raise DraftError(f"Module {number}: a test question names lesson {question['module']}.{question['lesson']}.")
            data = {**_form_data(question), "source_lesson": lessons[question["lesson"]].pk}
            _checked(AssessmentQuestionForm(data, assessment=test), question).save(test)

    def _lesson(self, module, position, draft):
        lesson = Lesson(
            module=module, title=draft["title"], summary=draft["summary"], objectives=draft["objectives"],
            key_terms=draft.get("key_terms", ""), order=position, slug=_unique_slug(Lesson, "slug", draft["title"][:80], module=module)[:80],
        )
        lesson.save()
        blocks = [
            ContentBlock.objects.create(lesson=lesson, kind=kind, heading=heading, body=body, order=order)
            for order, (kind, heading, body) in enumerate(draft["blocks"], start=1)
        ]
        for order, question in enumerate(draft["questions"], start=1):
            data = _checked(LessonPracticeQuestionForm(_form_data(question)), question).cleaned_data
            version = QuestionVersion.objects.create(
                question=Question.objects.create(code=_unique_slug(Question, "code", data["prompt"][:60])),
                version=1, prompt=data["prompt"], explanation=data["explanation"], points=data["points"],
            )
            for place, (option, label) in enumerate(data["completed_options"], start=1):
                AnswerOption.objects.create(
                    question_version=version, label=label, order=place, is_correct=str(option) == data["correct_position"],
                )
            place = question.get("after_block", 0)
            LessonCheck.objects.create(
                lesson=lesson, after_block=None if place is None else blocks[place], question_version=version, order=order,
            )
        for title, url in draft["resources"]:
            if len(title) > 180:
                raise DraftError(f"{draft['title']}: a resource title is longer than 180 characters.")
            resource = Resource.objects.filter(title=title, url=url).first() or Resource.objects.create(title=title, url=url)
            lesson.resources.add(resource)
        return lesson

    def _final(self, version, questions):
        exam = _ensure_final_exam(version)
        modules = {module.order: module for module in version.modules.all()}
        if len(modules) != version.modules.count():
            raise CommandError("Two modules have the same number, so the final exam questions can't be matched to them.")
        present = {_same(prompt) for prompt in exam.items.values_list("question_version__prompt", flat=True)}
        added = skipped = 0
        for question in questions:
            if question["module"] not in modules:
                raise DraftError(f"The course has no module {question['module']}.")
            if _same(question["prompt"]) in present:
                skipped += 1
                continue
            data = {**_form_data(question), "source_module": modules[question["module"]].pk}
            _checked(AssessmentQuestionForm(data, assessment=exam), question).save(exam)
            added += 1
        self.stdout.write(f"Final exam: {added} questions added, {skipped} already there, {exam.items.count()} in total")
