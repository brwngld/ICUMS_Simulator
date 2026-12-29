"""Load finished curriculum drafts into a draft theory course.

    manage.py import_curriculum customs --dry-run     check everything, save nothing
    manage.py import_curriculum customs               the whole customs course
    manage.py import_curriculum logistics-final       only the logistics final questions

Nothing is published and only a draft edition is ever changed. All of it is
saved together, or none of it. ``customs`` refuses a course that already has
modules, so it can't overwrite work; the final exam step skips questions the
exam already has, so it is safe to run again.
"""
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
    help = "Load the customs course, or the logistics final exam questions, from curriculum/ into a draft."

    def add_arguments(self, parser):
        parser.add_argument("what", choices=("customs", "logistics-final"))
        parser.add_argument("--dry-run", action="store_true", help="Check everything and save nothing.")

    def handle(self, *args, **options):
        root = Path(settings.BASE_DIR) / "curriculum"
        try:
            with transaction.atomic():
                if options["what"] == "customs":
                    self._customs(root / "customs" / "drafts")
                else:
                    self._final(self._draft(LOGISTICS), root / "drafts" / "final-exam.md")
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

    def _customs(self, drafts):
        version = self._draft(CUSTOMS)
        if version.modules.exists():
            raise CommandError("The customs draft already has modules, so nothing was changed.")
        # The curriculum has five levels, like the logistics course.
        programme = version.programme
        if not programme.use_in_between_levels:
            programme.use_in_between_levels = True
            programme.save(update_fields=("use_in_between_levels",))
        levels = {row.difficulty: row for row in ensure_levels(version)}
        descriptions = read_descriptions(drafts / "module-descriptions.md")
        files, number = [], 0
        for key, title, goal, module_titles in CUSTOMS_LEVELS:
            if key not in levels:
                raise CommandError(f"The customs course does not offer the level “{LABELS[key]}”. Set the course level to Advanced first.")
            level = levels[key]
            if level.title == LABELS[key]:  # keep a title someone has already written
                level.title = title
            level.description = level.description or goal
            level.save(update_fields=("title", "description"))
            for module_title in module_titles:
                number += 1
                if module_title not in descriptions:
                    raise DraftError(f"“{module_title}” has no description.")
                files += self._module(
                    version, level, number, module_title, descriptions[module_title], drafts / f"module-{number:02d}",
                )
        self.stdout.write(f"{number} modules, {Lesson.objects.filter(module__programme_version=version).count()} lessons")
        self._final(version, drafts / "final-exam.md")
        if files:
            self.stdout.write(f"{len(files)} resource lines name a file, which can't be attached to a lesson, so they were left out:")
            for line in sorted(set(line[line.index("(file:"):] for line in files)):
                self.stdout.write(f"  {line}")

    def _module(self, version, level, number, title, description, folder):
        module = Module.objects.create(
            programme_version=version, course=level, title=title, description=description,
            difficulty=level.difficulty, order=number,
            code=_unique_slug(Module, "code", title, programme_version=version),
        )
        lessons, files = {}, []
        for position in range(1, 5):
            draft = read_lesson(folder / f"lesson-{number}.{position}.md")
            lessons[position] = self._lesson(module, position, draft)
            files += draft["files"]
        # The same settings the builder gives a new module's assessment.
        test = Assessment.objects.create(
            programme_version=version, module=module, title=f"{title} assessment",
            assessment_type=Assessment.Type.MODULE, pass_percentage=70, maximum_attempts=3, time_limit_minutes=30,
        )
        for question in read_questions(folder / f"assessment-module-{number:02d}.md"):
            if question["module"] != number or question["lesson"] not in lessons:
                raise DraftError(f"Module {number}: a test question names lesson {question['module']}.{question['lesson']}.")
            data = {**_form_data(question), "source_lesson": lessons[question["lesson"]].pk}
            _checked(AssessmentQuestionForm(data, assessment=test), question).save(test)
        return files

    def _lesson(self, module, position, draft):
        lesson = Lesson(
            module=module, title=draft["title"], summary=draft["summary"], objectives=draft["objectives"],
            order=position, slug=_unique_slug(Lesson, "slug", draft["title"][:80], module=module)[:80],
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
            LessonCheck.objects.create(lesson=lesson, after_block=blocks[0], question_version=version, order=order)
        for title, url in draft["resources"]:
            if len(title) > 180:
                raise DraftError(f"{draft['title']}: a resource title is longer than 180 characters.")
            resource = Resource.objects.filter(title=title, url=url).first() or Resource.objects.create(title=title, url=url)
            lesson.resources.add(resource)
        return lesson

    def _final(self, version, path):
        exam = _ensure_final_exam(version)
        modules = {module.order: module for module in version.modules.all()}
        if len(modules) != version.modules.count():
            raise CommandError("Two modules have the same number, so the final exam questions can't be matched to them.")
        present = {_same(prompt) for prompt in exam.items.values_list("question_version__prompt", flat=True)}
        added = skipped = 0
        for question in read_questions(path):
            if question["module"] not in modules:
                raise DraftError(f"The course has no module {question['module']}.")
            if _same(question["prompt"]) in present:
                skipped += 1
                continue
            data = {**_form_data(question), "source_module": modules[question["module"]].pk}
            _checked(AssessmentQuestionForm(data, assessment=exam), question).save(exam)
            added += 1
        self.stdout.write(f"Final exam: {added} questions added, {skipped} already there, {exam.items.count()} in total")
