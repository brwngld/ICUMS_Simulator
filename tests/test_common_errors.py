"""The Common errors list: instructors keep it, and the guided practical shows it (2026-12-22)."""
import importlib

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.urls import reverse

from hybrid.models import CommonError
from hybrid.views import lesson_workspace_context
from demonstration_world import draft_world
from scenarios import opt_in_out
from scenarios.customs_process import QUERY_ACTION
from scenarios.models import BoeStageEvent
from tests.test_boe_assessment_tab import boe  # noqa: F401

SEED = importlib.import_module("hybrid.migrations.0028_common_errors")


@pytest.fixture
def errors(db):
    from django.apps import apps

    CommonError.objects.all().delete()
    SEED.add_errors(apps, None)
    return {row.title: row for row in CommonError.objects.all()}


@pytest.fixture
def instructor(client, db):
    user = get_user_model().objects.create_user(username="errors-instructor", email="errors@example.test", password="x", is_staff=True)
    user.groups.add(Group.objects.get_or_create(name="Instructor")[0])
    client.force_login(user)
    return user


def _entry(errors, message):
    return next((row.title for row in errors.values() if any(phrase in message for phrase in row.phrase_list())), None)


def test_the_starting_phrases_match_the_simulators_own_messages(errors):
    source = open("scenarios/views.py", encoding="utf-8").read()
    for title in ("No Invoice or Proforma Invoice", "DPM, but the BL isn't manifested", "Manifest No. missing or wrong"):
        for phrase in errors[title].phrase_list():
            assert phrase in source, phrase
    assert _entry(errors, opt_in_out.GSA_WARNING) == "No GSA registration"
    assert _entry(errors, QUERY_ACTION) == "Correction Query"


def test_an_instructor_adds_edits_and_switches_off_an_error(client, instructor, errors):
    page = client.get(reverse("common-errors")).content.decode()
    assert "Manifest No. missing or wrong" in page and reverse("common-error-add") in page
    assert "M12 17h.01" in page  # its icon in the instructor menu is drawn, not blank
    typed = {"title": "Rate changed", "phrases": "The exchange rate\r\n  has changed  \r\n", "why": "Rates move.", "what_to_do": "Save again.", "is_active": "on"}
    assert client.get(reverse("common-error-add")).status_code == 200
    assert client.post(reverse("common-error-add"), {**typed, "phrases": "UCR"}).status_code == 200  # too short to be safe
    assert not CommonError.objects.filter(title="Rate changed").exists()
    assert client.post(reverse("common-error-add"), typed).url == reverse("common-errors")
    row = CommonError.objects.get(title="Rate changed")
    assert row.phrase_list() == ["The exchange rate", "has changed"] and row.changed_by == instructor
    edit = reverse("common-error-edit", args=(row.pk,))
    assert client.get(edit).status_code == 200
    typed.pop("is_active")
    client.post(edit, typed)
    assert "Rate changed" not in [entry["title"] for entry in CommonError.for_guide()]


def test_students_cannot_open_the_list(client, errors):
    client.force_login(get_user_model().objects.create_user(username="errors-student", email="errors-s@example.test", password="x"))
    for url in (reverse("common-errors"), reverse("common-error-add")):
        assert client.get(url).status_code in (302, 403)


def test_the_guided_practical_carries_the_list(errors):
    context = lesson_workspace_context(draft_world("errors")["lesson"])
    assert [entry["title"] for entry in context["guide_errors"]] == list(errors)


@pytest.mark.django_db
def test_the_boe_flags_only_a_query_that_waits_for_the_student(client, boe):  # noqa: F811
    type(boe).objects.filter(pk=boe.pk).update(status="submitted")
    url = reverse("boe-declaration", args=(boe.pk,))
    flag = 'data-sim-notice="Correction Query"'
    assert flag not in client.get(url).content.decode()
    BoeStageEvent.objects.create(declaration=boe, process="Verified", name=QUERY_ACTION, remarks="Check the HS code")
    assert flag in client.get(url).content.decode()
    from scenarios.customs_process import AMENDMENT_RECEIVED

    BoeStageEvent.objects.create(declaration=boe, process="Verified", name=AMENDMENT_RECEIVED)
    assert flag not in client.get(url).content.decode()
