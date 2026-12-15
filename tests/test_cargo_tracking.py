"""BL & Manifests (instructors) and Cargo Tracking (students)."""
from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.urls import reverse
from django.utils import timezone

from onboarding.models import Enrolment, Programme, ProgrammeVersion
from scenarios.cargo_tracking import STAGES
from scenarios.models import CargoBl, CargoManifest, CargoTrackingEvent

User = get_user_model()

MANIFEST = {
    "number": "", "carrier_code": "trn", "vessel_name": "TRAINING STAR", "voyage_no": "TS101A", "vessel_nationality": "[LR] LIBERIA",
    "rotation_no": "", "port_of_loading": "[USLGB] Long Beach", "port_of_discharge": "[GHTEM] Tema", "customs_office": "[TMA1] Tema Collection",
    "estimated_arrival": "2026-11-01", "carrier": "Training Line", "shipping_agent": "Training Agency",
}
BL = {
    "number": "", "bl_type": "Console", "cargo_type": "IM", "packages": "1", "package_unit": "PK", "packing_type": "[M] Vehicle in Container",
    "gross_weight": "2300", "net_weight": "2300", "description": "1 X 40FT CONTAINER STC 1 USED SALOON CAR", "terminal_code": "TRNTERM1",
    "terminal_name": "TRAINING TERMINAL", "delivery_code": "TRNICD01", "delivery_name": "TRAINING ICD", "forwarder": "Training Forwarders",
}


def _person(name, group=""):
    user = User.objects.create_user(username=name, email=f"{name}@example.test", password="x")
    if group:
        user.groups.add(Group.objects.get_or_create(name=group)[0])
    return user


@pytest.fixture
def people(db):
    instructor, other = _person("cargo-instructor", "Instructor"), _person("cargo-other", "Instructor")
    student, stranger = _person("cargo-student"), _person("cargo-stranger")
    programme = Programme.objects.create(code="p-cargo", name="Cargo")
    version = ProgrammeVersion.objects.create(programme=programme, version=1)
    Enrolment.objects.create(student=student, programme_version=version, enrolled_by=instructor)
    Enrolment.objects.create(student=stranger, programme_version=version, enrolled_by=other)
    return instructor, student, stranger, other


def _manifest(client, **changes):
    client.post(reverse("instructor-cargo"), {**MANIFEST, **changes})
    return CargoManifest.objects.order_by("-pk").first()


def _bl(client, manifest, **changes):
    client.post(reverse("instructor-cargo-manifest", args=(manifest.pk,)), {**BL, **changes})
    return CargoBl.objects.order_by("-pk").first()


def _stage(client, bl, number, **extra):
    return client.post(reverse("instructor-cargo-bl-stage", args=(bl.pk,)), {"stage": number, **extra})


def test_numbers_are_generated_or_typed(client, people):
    instructor = people[0]
    client.force_login(instructor)
    year = f"{timezone.localdate():%y}"
    first, second = _manifest(client), _manifest(client)
    assert (first.number, second.number, first.carrier_code) == (f"{year}TRN000001", f"{year}TRN000002", "TRN")
    typed = _manifest(client, number="26abc000033")
    assert typed.number == "26ABC000033"
    assert client.post(reverse("instructor-cargo"), {**MANIFEST, "number": "26ABC000033"}).context["form"].errors["number"]
    assert client.post(reverse("instructor-cargo"), {**MANIFEST, "carrier_code": "T1"}).context["form"].errors["carrier_code"]

    bl, typed_bl = _bl(client, first), _bl(client, first, number="medu1234567")
    assert (bl.number, bl.sequence, bl.cargo_reference) == (f"TRNU{year}000001", 1, f"{year}TRN000001-0001-000")
    assert (typed_bl.number, typed_bl.sequence) == ("MEDU1234567", 2)
    assert "number" in client.post(reverse("instructor-cargo-manifest", args=(second.pk,)), {**BL, "number": "MEDU1234567"}).context["bl_form"].errors
    assert "net_weight" in client.post(reverse("instructor-cargo-manifest", args=(second.pk,)), {**BL, "net_weight": "3000"}).context["bl_form"].errors


def test_stages_are_recorded_in_order(client, people):
    instructor = people[0]
    client.force_login(instructor)
    bl = _bl(client, _manifest(client))
    _stage(client, bl, 2)
    assert not bl.events.exists()
    earlier = timezone.localtime() - timedelta(hours=2)
    _stage(client, bl, 1, at=earlier.strftime("%Y-%m-%dT%H:%M"))
    _stage(client, bl, 1)
    _stage(client, bl, 2, at=(earlier - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M"))
    _stage(client, bl, 2, at=(timezone.localtime() + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M"))
    _stage(client, bl, 2, at="soon")
    assert list(bl.events.values_list("stage", flat=True)) == [1]
    for number in range(2, len(STAGES) + 1):
        _stage(client, bl, number)
    _stage(client, bl, len(STAGES) + 1)
    assert bl.events.count() == len(STAGES) and client.get(reverse("instructor-cargo-bl", args=(bl.pk,))).context["next_stage"] is None
    _stage(client, bl, 3, undo="1")
    _stage(client, bl, len(STAGES), undo="1")
    assert bl.events.count() == len(STAGES) - 1


def test_students_of_the_instructor_find_the_bl(client, people):
    instructor, student, stranger, other = people
    client.force_login(instructor)
    bl = _bl(client, _manifest(client))
    for number in range(1, 10):
        _stage(client, bl, number)
    url = reverse("cargo-tracking")

    client.force_login(student)
    page = client.get(url, {"bl": bl.number.lower()})
    assert page.context["bl"] == bl
    view = page.context["tracking"]
    assert view["current_status"] == "Auto Carry In Report Approved" and view["last_location"] == "TRAINING ICD"
    assert [row["number"] for row in view["rows"]] == list(range(9, 0, -1))
    assert all(at for _, at in view["dates"])
    assert dict(view["dates"])["Actual Date of Arrival"] == bl.events.get(stage=7).at
    html = page.content.decode()
    assert "[S] " + bl.cargo_reference in html and "[11] ICD Transfer Declaration" in html and "[56] ICD Transfer" in html
    assert client.get(url, {"mn": bl.manifest.number, "msn": "1"}).context["bl"] == bl
    assert client.get(url, {"bl": "NOPE"}).context["bl"] is None and "No cargo was found" in client.get(url, {"bl": "NOPE"}).content.decode()

    for person in (stranger, other):  # another instructor's student, and another instructor
        client.force_login(person)
        assert client.get(url, {"bl": bl.number}).context["bl"] is None
    client.logout()
    assert client.get(url, {"bl": bl.number}).status_code == 302


def test_instructors_reach_only_their_own_manifests(client, people):
    instructor, student, _, other = people
    client.force_login(instructor)
    manifest = _manifest(client)
    bl = _bl(client, manifest)
    client.force_login(other)
    assert not client.get(reverse("instructor-cargo")).context["manifests"]
    assert client.get(reverse("instructor-cargo-manifest", args=(manifest.pk,))).status_code == 404
    assert client.get(reverse("instructor-cargo-bl", args=(bl.pk,))).status_code == 404
    assert _stage(client, bl, 1).status_code == 404 and not CargoTrackingEvent.objects.exists()
    client.force_login(student)
    assert client.get(reverse("instructor-cargo")).status_code == 302


def test_menu_links(client, people):
    client.force_login(people[0])
    assert reverse("instructor-cargo") in client.get(reverse("instructor-dashboard")).content.decode()
    client.force_login(people[1])
    assert f'href="{reverse("cargo-tracking")}"' in client.get(reverse("cargo-tracking")).content.decode()
