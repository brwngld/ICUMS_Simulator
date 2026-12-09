"""Marking UCR documents (2026-12-04).

A document row the instructor attached a file to in the recording can be
marked: the learner must list that document with the same reference and
attach a file. Rows recorded without a file are not offered for marking.
"""
from datetime import timedelta

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.utils import timezone

from demonstration_world import demo_ucr, ordinary_ucr, recording
from hybrid import assessments, conversion
from scenarios.models import UcrDeclaration, UcrDocumentAttachment

ROWS = [
    {"code": "003", "name": "Invoice", "reference": "INV-1"},
    {"code": "021", "name": "Packing List", "reference": "PL-1"},
]
CHECK = {"record_kind": "ucr", "required_status": "draft", "field": "document:003",
         "label": "UCR declaration · Document 003 (Invoice) attached", "value": "INV-1"}


def _attach(record, row_index):
    UcrDocumentAttachment.objects.create(
        ucr=record, row_index=row_index, file=SimpleUploadedFile("doc.pdf", b"%PDF-1.4 training"), original_name="doc.pdf",
    )


@pytest.mark.django_db
def test_only_attached_rows_are_offered_for_marking(db, tmp_path):
    with override_settings(MEDIA_ROOT=str(tmp_path)):
        world = recording("doc-offer")
        record = demo_ucr(world["session"], documents=ROWS)
        _attach(record, 0)

        [ucr] = [item for item in conversion.captured_values(world["session"]) if item["kind"] == "ucr"]

    documents = [item for item in ucr["fields"] if item["field"].startswith("document:")]
    assert documents == [{"field": "document:003", "label": "Document 003 (Invoice) attached", "value": "INV-1"}]


@pytest.mark.django_db
def test_a_listed_document_with_a_file_passes(db, tmp_path):
    with override_settings(MEDIA_ROOT=str(tmp_path)):
        world = recording("doc-pass")
        learner_ucr = ordinary_ucr(world["instructor"], documents=ROWS, status=UcrDeclaration.Status.DRAFT)
        _attach(learner_ucr, 0)

        lines = assessments.mark_checks(world["instructor"], [CHECK], timezone.now() - timedelta(hours=1))

    assert lines[-1] == {"label": CHECK["label"], "ok": True, "entered": "INV-1"}


@pytest.mark.django_db
def test_a_listed_document_without_a_file_fails(db):
    world = recording("doc-nofile")
    ordinary_ucr(world["instructor"], documents=ROWS, status=UcrDeclaration.Status.DRAFT)

    lines = assessments.mark_checks(world["instructor"], [CHECK], timezone.now() - timedelta(hours=1))

    assert lines[-1] == {"label": CHECK["label"], "ok": False, "entered": "INV-1 · no file attached"}


@pytest.mark.django_db
def test_a_wrong_reference_fails(db, tmp_path):
    with override_settings(MEDIA_ROOT=str(tmp_path)):
        world = recording("doc-wrongref")
        learner_ucr = ordinary_ucr(
            world["instructor"], documents=[{"code": "003", "name": "Invoice", "reference": "INV-9"}],
            status=UcrDeclaration.Status.DRAFT,
        )
        _attach(learner_ucr, 0)

        lines = assessments.mark_checks(world["instructor"], [CHECK], timezone.now() - timedelta(hours=1))

    assert lines[-1]["ok"] is False and lines[-1]["entered"] == "INV-9"
