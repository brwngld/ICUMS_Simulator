"""Earlier work in the demonstration studio (2026-12-09).

While a recording is running in this browser, the simulator behaves as it
does for a learner: Search UCR, the application UCR popup and the application
searches list the UCRs and applications from all the instructor's
recordings, and a draft from an earlier recording can be continued (it moves
into the recording that continues it). Outside the studio none is listed.
Discarding a recording keeps a UCR a later recording still builds on.
"""
import json

import pytest
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone

from demonstration_world import demo_ucr, ordinary_ucr, recording
from hybrid import demonstrations
from hybrid.models import DemonstrationSession
from scenarios.demonstration_ucr import delete_demonstration_ucrs
from scenarios.models import ConsignmentApplication, UcrDeclaration

enabled = override_settings(DEMONSTRATION_RECORDING_ENABLED=True)


def _client(world, bound=True):
    client = Client()
    client.force_login(world["instructor"])
    if bound:
        store = client.session
        store[demonstrations.ACTIVE_SESSION_KEY] = str(world["session"].pk)
        store.save()
    return client


def _search(client, number):
    """The results table only (the number also sits in the search box)."""
    html = client.get(reverse("single-window-search-ucr"), {"number": number}).content.decode()
    return html[html.index('id="ucr-results"'):]


@enabled
@pytest.mark.django_db
def test_the_recordings_own_ucr_is_listed_in_the_studio(db):
    world = recording("search-studio")
    demo_ucr(world["session"], ucr_no="DEMOSEARCH0001", status=UcrDeclaration.Status.SUBMITTED)

    html = _search(_client(world), "DEMOSEARCH0001")

    assert "DEMOSEARCH0001" in html
    # Clone and Amend are recordable since 2026-12-22, for the recording's own UCRs only.
    row = UcrDeclaration.all_objects.get().pk
    assert reverse("ucr-clone", args=[row]) in html and reverse("ucr-amend", args=[row]) in html
    real = ordinary_ucr(world["instructor"], ucr_no="REALSEARCH0001", status=UcrDeclaration.Status.SUBMITTED)
    html = _search(_client(world), "REALSEARCH0001")
    assert "REALSEARCH0001" in html and reverse("ucr-clone", args=[real.pk]) not in html


@enabled
@pytest.mark.django_db
def test_outside_the_studio_a_recording_ucr_stays_hidden(db):
    world = recording("search-outside")
    demo_ucr(world["session"], ucr_no="DEMOSEARCH0002", status=UcrDeclaration.Status.SUBMITTED)

    html = _search(_client(world, bound=False), "DEMOSEARCH0002")

    assert "DEMOSEARCH0002" not in html and "No data found." in html


@enabled
@pytest.mark.django_db
def test_an_earlier_recordings_ucr_is_listed_too(db):
    earlier = recording("search-earlier")
    demo_ucr(earlier["session"], ucr_no="DEMOSEARCH0003", status=UcrDeclaration.Status.SUBMITTED)
    DemonstrationSession.objects.filter(pk=earlier["session"].pk).update(state=DemonstrationSession.State.STOPPED, stopped_at=timezone.now())
    world = recording("search-mine", instructor=earlier["instructor"])

    html = _search(_client(world), "DEMOSEARCH0003")

    assert "DEMOSEARCH0003" in html


# --- The application screens' UCR popup follows the same rule ---------------


def _picked(client, number):
    response = client.get(reverse("ucr-reference-search"), {"number": number})
    return [row["ucr_no"] for row in response.json()["results"]]


@enabled
@pytest.mark.django_db
def test_the_application_popup_finds_the_recordings_ucr_in_the_studio(db):
    world = recording("pick-studio")
    demo_ucr(world["session"], ucr_no="DEMOPICK0001", status=UcrDeclaration.Status.SUBMITTED)

    assert _picked(_client(world), "DEMOPICK0001") == ["DEMOPICK0001"]


@enabled
@pytest.mark.django_db
def test_the_application_popup_hides_recording_ucrs_outside_the_studio(db):
    world = recording("pick-outside")
    demo_ucr(world["session"], ucr_no="DEMOPICK0002", status=UcrDeclaration.Status.SUBMITTED)

    assert _picked(_client(world, bound=False), "DEMOPICK0002") == []


@enabled
@pytest.mark.django_db
def test_the_application_popup_finds_an_earlier_recordings_ucr(db):
    earlier = recording("pick-earlier")
    demo_ucr(earlier["session"], ucr_no="DEMOPICK0003", status=UcrDeclaration.Status.SUBMITTED)
    DemonstrationSession.objects.filter(pk=earlier["session"].pk).update(
        state=DemonstrationSession.State.STOPPED, stopped_at=timezone.now(),
    )
    world = recording("pick-mine", instructor=earlier["instructor"])

    assert _picked(_client(world), "DEMOPICK0003") == ["DEMOPICK0003"]


# --- Continuing earlier work --------------------------------------------------


def _stopped(world):
    DemonstrationSession.objects.filter(pk=world["session"].pk).update(
        state=DemonstrationSession.State.STOPPED, stopped_at=timezone.now(),
    )


def _party(name, country):
    return {"same": False, "name": name, "code": name, "physical_country": country,
            "physical_address": "1 Training Road", "tel": "0200000000"}


def _application(ucr_no, **extra):
    return json.dumps({
        "ucr_no": ucr_no, "exporter": _party("Training Exporter", "IE"), "consignor": {"same": True},
        "importer": _party("C0000000007, Training Importer", "GH"), "consignee": {"same": True},
        "vessel_name": "MV TRAINING STAR", "port_arrival": "GHTEM", "currency": "",
        "fob_fcy": "", "freight_fcy": "", "insurance_fcy": "", "exchange_rate": "",
        "shipment_date": "2026-12-01", **extra,
    })


@enabled
@pytest.mark.django_db
def test_a_recording_builds_an_application_on_an_earlier_recordings_ucr(db):
    earlier = recording("reuse-earlier")
    demo_ucr(earlier["session"], ucr_no="DEMOREUSE0001", status=UcrDeclaration.Status.SUBMITTED)
    _stopped(earlier)
    world = recording("reuse-now", instructor=earlier["instructor"])

    response = _client(world).post(reverse("application-save"), data=_application("DEMOREUSE0001"), content_type="application/json")

    assert response.status_code == 200, response.content
    assert ConsignmentApplication.all_objects.get().demonstration_session_id == world["session"].pk


@enabled
@pytest.mark.django_db
def test_an_earlier_draft_application_is_continued_and_moves_into_this_recording(db):
    earlier = recording("draft-earlier")
    ucr = demo_ucr(earlier["session"], ucr_no="DEMODRAFT0001", status=UcrDeclaration.Status.SUBMITTED)
    client = _client(earlier)
    client.post(reverse("application-save"), data=_application("DEMODRAFT0001"), content_type="application/json")
    draft = ConsignmentApplication.all_objects.get()
    _stopped(earlier)
    world = recording("draft-now", instructor=earlier["instructor"])

    response = _client(world).post(
        reverse("application-save"), data=_application(ucr.ucr_no, app_id=draft.pk, vessel_name="MV CONTINUED"),
        content_type="application/json",
    )

    assert response.status_code == 200, response.content
    draft.refresh_from_db()
    assert (draft.vessel_name, draft.demonstration_session_id) == ("MV CONTINUED", world["session"].pk)
    assert ConsignmentApplication.all_objects.count() == 1


@enabled
@pytest.mark.django_db
def test_discarding_a_recording_keeps_the_ucr_a_later_recording_uses(db):
    earlier = recording("keep-earlier")
    ucr = demo_ucr(earlier["session"], ucr_no="DEMOKEEP0001", status=UcrDeclaration.Status.SUBMITTED)
    spare = demo_ucr(earlier["session"], ucr_no="DEMOKEEP0002", status=UcrDeclaration.Status.SUBMITTED)
    _stopped(earlier)
    world = recording("keep-now", instructor=earlier["instructor"])
    _client(world).post(reverse("application-save"), data=_application("DEMOKEEP0001"), content_type="application/json")

    delete_demonstration_ucrs(earlier["session"])
    DemonstrationSession.objects.filter(pk=earlier["session"].pk).delete()  # it expires

    ucr = UcrDeclaration.all_objects.get(pk=ucr.pk)
    assert ucr.demonstration_session_id == world["session"].pk
    assert not UcrDeclaration.all_objects.filter(pk=spare.pk).exists()


@enabled
@pytest.mark.django_db
def test_preparation_search_lists_recording_applications_only_in_the_studio(db):
    world = recording("prep-search")
    demo_ucr(world["session"], ucr_no="DEMOPREP0001", status=UcrDeclaration.Status.SUBMITTED)
    _client(world).post(reverse("application-save"), data=_application("DEMOPREP0001"), content_type="application/json")
    number = ConsignmentApplication.all_objects.get().application_no
    url = reverse("single-window-search-preparation-application")

    inside = _client(world).get(url, {"ucr": "DEMOPREP0001", "searched": "1"}).content.decode()
    outside = _client(world, bound=False).get(url, {"ucr": "DEMOPREP0001", "searched": "1"}).content.decode()

    assert number in inside and number not in outside
