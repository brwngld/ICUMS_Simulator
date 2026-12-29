"""Save a theory course from this database to a file ``import_curriculum`` can load.

    manage.py export_curriculum logistics

The logistics course was finished in the Theory Builder, so the builder, not
the drafts under ``curriculum/drafts``, holds its final text. Run this again
after editing the course there, then commit the file. It only reads the course.

The file has no accounts, no student work and no published state. Pictures and
uploaded files can't be carried in it: they are listed so they can be added by
hand.
"""
import json
import re
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from assessments.models import Assessment, QuestionVersion
from learning.management.commands.import_curriculum import (
    ASSESSMENT_FIELDS, LOGISTICS, LOGISTICS_FILE, PROGRAMME_FIELDS,
)
from learning import rich_text
from onboarding.models import Programme, ProgrammeVersion


def _plain_newlines(data):
    """Browsers send CRLF line ends; keep one kind so the file compares cleanly."""
    if isinstance(data, dict):
        return {key: _plain_newlines(value) for key, value in data.items()}
    if isinstance(data, list):
        return [_plain_newlines(value) for value in data]
    return data.replace("\r\n", "\n") if isinstance(data, str) else data


def _question(version):
    options = list(version.options.order_by("order"))
    correct = [place for place, option in enumerate(options, start=1) if option.is_correct]
    if version.question_type != QuestionVersion.Type.SINGLE or len(correct) != 1 or len(options) > 4:
        raise CommandError(f"“{version.prompt[:60]}” is not a question with up to four answers and one correct one.")
    return {"prompt": version.prompt, "points": version.points, "options": [option.label for option in options],
            "correct": correct[0], "explanation": version.explanation}


def _settings(assessment):
    return {"title": assessment.title, "pass_percentage": float(assessment.pass_percentage),
            **{field: getattr(assessment, field) for field in ASSESSMENT_FIELDS}}


def _items(assessment):
    return assessment.items.select_related("question_version").order_by("order", "pk")


def course_data(version):
    """The whole course as plain data, and the things that can't be carried."""
    left_out = []
    levels = {}
    for level in version.courses.order_by("order", "title"):
        levels.setdefault(level.difficulty, {"title": level.title, "description": level.description})
    if version.programme.cover_image:
        left_out.append("the course picture")
    modules, module_numbers = [], {}
    for number, module in enumerate(version.modules.select_related("course").order_by("order", "title"), start=1):
        if module.course is None:
            raise CommandError(f"“{module.title}” is not in a level.")
        module_numbers[module.pk] = number
        if module.cover_image:
            left_out.append(f"the picture of module {number}")
        if module.prerequisite_id:
            left_out.append(f"the prerequisite of module {number}")
        lessons, lesson_numbers = [], {}
        for position, lesson in enumerate(module.lessons.order_by("order", "title"), start=1):
            lesson_numbers[lesson.pk] = position
            blocks = list(lesson.blocks.order_by("order"))
            places = {block.pk: place for place, block in enumerate(blocks)}
            if any(re.search(r"<(img|video|audio|iframe)\b", block.body) for block in blocks):
                left_out.append(f"pictures or media in lesson {number}.{position}")
            resources = list(lesson.resources.order_by("title"))
            left_out += [f"the file of “{resource.title}”, lesson {number}.{position}" for resource in resources if resource.file]
            lessons.append({
                "title": lesson.title, "summary": lesson.summary, "objectives": lesson.objectives,
                "key_terms": lesson.key_terms,
                "blocks": [[block.kind, block.heading, rich_text.to_safe_html(block.body)] for block in blocks],
                "questions": [
                    {**_question(check.question_version), "after_block": places.get(check.after_block_id)}
                    for check in lesson.knowledge_checks.select_related("question_version").order_by("order")
                ],
                "resources": [[resource.title, resource.url] for resource in resources],
            })
        tests = list(module.assessments.all())
        if [test.assessment_type for test in tests] != [Assessment.Type.MODULE]:
            raise CommandError(f"“{module.title}” should have one module assessment.")
        modules.append({
            "level": module.course.difficulty, "title": module.title, "description": module.description,
            "lessons": lessons,
            "test": {**_settings(tests[0]), "questions": [
                {**_question(item.question_version), "module": number, "lesson": lesson_numbers.get(item.source_lesson_id)}
                for item in _items(tests[0])
            ]},
        })
    final = version.assessments.filter(assessment_type=Assessment.Type.FINAL_THEORY).first()
    if final is None:
        raise CommandError("The course has no final exam.")
    return {
        "course": version.programme.name,
        "details": {field: getattr(version.programme, field) for field in PROGRAMME_FIELDS},
        "in_between_levels": version.programme.use_in_between_levels,
        "levels": levels,
        "modules": modules,
        "final": {**_settings(final), "questions": [
            {**_question(item.question_version), "module": module_numbers.get(item.source_module_id)}
            for item in _items(final)
        ]},
    }, left_out


class Command(BaseCommand):
    help = "Save the logistics course from this database to the file import_curriculum loads."

    def add_arguments(self, parser):
        parser.add_argument("what", choices=("logistics",))
        parser.add_argument("--output", help=f"Where to save it (default: curriculum/{LOGISTICS_FILE}).")

    def handle(self, *args, **options):
        # The newest edition, draft or published.
        version = ProgrammeVersion.objects.filter(
            programme__name=LOGISTICS, programme__learning_track=Programme.Track.THEORY,
        ).order_by("-version").first()
        if version is None:
            raise CommandError(f"There is no theory course named “{LOGISTICS}”.")
        data, left_out = course_data(version)
        path = Path(options["output"] or Path(settings.BASE_DIR) / "curriculum" / LOGISTICS_FILE)
        path.write_text(json.dumps(_plain_newlines(data), ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
        self.stdout.write(self.style.SUCCESS(
            f"Saved version {version.version} to {path}: {len(data['modules'])} modules, "
            f"{sum(len(module['lessons']) for module in data['modules'])} lessons, "
            f"{len(data['final']['questions'])} final exam questions."
        ))
        if left_out:
            self.stdout.write("Not in the file, so add these by hand after importing:")
            for line in left_out:
                self.stdout.write(f"  {line}")
