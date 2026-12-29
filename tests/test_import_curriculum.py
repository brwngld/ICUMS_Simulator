"""The curriculum import: a complete draft, nothing published, nothing overwritten."""
import json
from io import StringIO
from pathlib import Path

import pytest
from django.conf import settings
from django.core.management import CommandError, call_command

from assessments.models import Assessment
from instructor_portal.views import _course_issues
from learning.curriculum_drafts import DraftError, _question, to_html
from learning.management.commands.import_curriculum import CUSTOMS, LOGISTICS, LOGISTICS_FILE
from learning.models import ContentBlock, Course, Lesson, Module, Resource
from onboarding.models import Programme, ProgrammeVersion


def _course(name, status="draft"):
    programme = Programme.objects.create(name=name, code=name.split()[0].lower(), learning_track="theory")
    return ProgrammeVersion.objects.create(programme=programme, version=1, status=status)


def _run(*args):
    out = StringIO()
    call_command("import_curriculum", *args, stdout=out)
    return out.getvalue()


def _final(version):
    return version.assessments.get(assessment_type=Assessment.Type.FINAL_THEORY)


def test_body_markdown_becomes_lesson_html():
    html = to_html("A **bold** & *soft* word\n\n- one\n- two\n\n3. three\n4. four\n\n> said\n\n| H | I |\n|---|---|\n| a | b |")
    assert html == (
        "<p>A <strong>bold</strong> &amp; <em>soft</em> word</p><ul><li>one</li><li>two</li></ul>"
        '<ol start="3"><li>three</li><li>four</li></ol><blockquote><p>said</p></blockquote>'
        '<table><thead><tr><th scope="col">H</th><th scope="col">I</th></tr></thead>'
        "<tbody><tr><td>a</td><td>b</td></tr></tbody></table>"
    )


def test_a_question_with_markdown_marks_is_refused():
    text = "QUESTION:\nQ?\nPOINTS: 1\nOPTIONS:\n1. a\n2. b\n3. c\n4. d\nCORRECT: 2\nEXPLANATION:\nIt is **b**."
    with pytest.raises(DraftError):
        _question(text, "test")
    assert _question(text.replace("**", ""), "test")["correct"] == 2


@pytest.mark.django_db
def test_customs_import_builds_a_complete_unpublished_draft():
    version = _course(CUSTOMS)
    _run("customs", "--dry-run")
    assert not version.modules.exists() and not Course.objects.exists()

    _run("customs")
    lessons = Lesson.objects.filter(module__programme_version=version)
    assert (version.modules.count(), lessons.count()) == (15, 60)
    assert all(module.description.startswith("This module") for module in version.modules.all())
    assert all(lesson.knowledge_checks.count() == 3 for lesson in lessons)
    tests = version.assessments.filter(assessment_type=Assessment.Type.MODULE)
    assert [test.items.filter(source_lesson__module=test.module).count() for test in tests] == [12] * 15
    assert _final(version).items.filter(source_module__isnull=False).count() == 60
    assert _course_issues(version) == []
    assert not ContentBlock.objects.filter(body__contains="**").exists()
    assert not Resource.objects.filter(title__icontains=".pdf").exists()
    version.refresh_from_db()
    assert version.status == "draft"
    assert not version.modules.filter(is_published=True).exists() and not lessons.filter(is_published=True).exists()

    with pytest.raises(CommandError, match="already has modules"):
        _run("customs")


@pytest.mark.django_db
def test_logistics_import_rebuilds_the_exported_course(tmp_path):
    version = _course(LOGISTICS)
    _run("logistics", "--dry-run")
    assert not version.modules.exists() and not Course.objects.exists()

    _run("logistics")
    lessons = Lesson.objects.filter(module__programme_version=version)
    assert (version.modules.count(), lessons.count()) == (15, 60)
    assert _final(version).items.filter(source_module__isnull=False).count() == 105
    assert _course_issues(version) == []
    assert not version.modules.filter(is_published=True).exists() and not lessons.filter(is_published=True).exists()

    # Exporting what was imported gives the same file, so nothing was lost.
    copy = tmp_path / "copy.json"
    call_command("export_curriculum", "logistics", output=str(copy), stdout=StringIO())
    saved = Path(settings.BASE_DIR) / "curriculum" / LOGISTICS_FILE
    assert json.loads(copy.read_text(encoding="utf-8")) == json.loads(saved.read_text(encoding="utf-8"))

    with pytest.raises(CommandError, match="already has modules"):
        _run("logistics")


@pytest.mark.django_db
def test_logistics_final_adds_each_question_once():
    version = _course(LOGISTICS)
    for number in range(1, 16):
        Module.objects.create(programme_version=version, code=f"m{number}", title=f"M{number}", order=number)
    _run("logistics-final")
    assert "0 questions added, 60 already there" in _run("logistics-final")
    exam = _final(version)
    assert exam.items.count() == 60
    assert all(exam.items.filter(source_module=module).count() == 4 for module in version.modules.all())
    assert all(item.question_version.options.filter(is_correct=True).count() == 1 for item in exam.items.all())


@pytest.mark.django_db
def test_a_published_course_is_never_changed():
    _course(LOGISTICS, status="published")
    with pytest.raises(CommandError, match="found 0"):
        _run("logistics-final")
