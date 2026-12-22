"""While a browser holds a recording, a simulator save with no recording-only version is refused,
so it cannot leave a real record in the instructor's account (2026-12-16)."""
import json

import pytest
from django.test import override_settings
from django.urls import reverse

from demonstration_world import recording
from hybrid import demonstrations
from scenarios.middleware import UNRECORDABLE_WRITE_MESSAGE

enabled = override_settings(DEMONSTRATION_RECORDING_ENABLED=True)


def _bind(client, world):
    client.force_login(world["instructor"])
    store = client.session
    store[demonstrations.ACTIVE_SESSION_KEY] = str(world["session"].pk)
    store.save()


@pytest.mark.django_db
def test_an_unrecordable_save_is_refused_while_recording(client):
    world = recording("unrec")
    _bind(client, world)
    with enabled:
        refused = client.post(reverse("boe-print", args=(1,)), json.dumps({}), content_type="application/json")
        assert refused.status_code == 403
        assert refused.json() == {"error": UNRECORDABLE_WRITE_MESSAGE, "code": "route_not_recordable"}
        # A save with a recording-only version still reaches its own service (which validates the body).
        allowed = client.post(reverse("ucr-save"), "{}", content_type="application/json")
        assert allowed.json().get("code") != "route_not_recordable"
        # Screens still open.
        assert client.get(reverse("single-window-create-opt-in-out")).status_code == 200


@pytest.mark.django_db
def test_without_a_recording_the_same_save_is_not_refused_here(client):
    world = recording("unrec2")
    client.force_login(world["instructor"])
    with enabled:
        response = client.post(reverse("consignment-application-copy"), "{}", content_type="application/json")
    assert response.status_code != 403 or response.json().get("code") != "route_not_recordable"


# --- The recording's MDA create follows the ordinary rules (2026-12-16) ------


def _demo_consignment(world):
    from demonstration_world import demo_ucr
    from scenarios.models import ConsignmentApplication, UcrDeclaration

    ucr = demo_ucr(world["session"], ucr_no="KGHTESTUCR9900000777", status=UcrDeclaration.Status.SUBMITTED,
                   importer_identity="C00GSANONE1")
    return ConsignmentApplication.all_objects.create(owner=world["instructor"], ucr=ucr,
                                                     demonstration_session=world["session"],
                                                     status=ConsignmentApplication.Status.DRAFT)


def _choice(code, application_code):
    from scenarios.models import MdaAgency, MdaApplication, MdaProcess

    agency = MdaAgency.objects.get_or_create(code=code, defaults={"name": f"{code} agency"})[0]
    application = MdaApplication.objects.create(mda=agency, code=application_code, name=f"{application_code} application")
    process = MdaProcess.objects.create(application=application, code=f"{application_code}01", name="Process 01")
    return {"mda_id": agency.pk, "application_id": application.pk, "process_id": process.pk, "consignment_type": "SG"}


@pytest.mark.django_db
def test_a_recorded_mda_create_keeps_the_location_and_gsa_rules(client):
    from scenarios.models import MdaConsignmentRequest
    from scenarios.opt_in_out import GSA_WARNING

    world = recording("rules")
    _bind(client, world)
    consignment = _demo_consignment(world)
    url = reverse("application-mda-request-create")

    def post(choice, **extra):
        body = {**choice, "consignment_application_id": consignment.pk, **extra}
        return client.post(url, json.dumps(body), content_type="application/json")

    with enabled:
        gsa = post(_choice("GSA", "GS91"))
        assert gsa.status_code == 400 and gsa.json() == {"error": GSA_WARNING, "warning": True}

        cust = _choice("CUST", "CU91")
        assert post(cust).json()["error"] == "Select the Location."
        made = post(cust, location="TMA1")
        assert made.status_code == 201, made.content
        assert MdaConsignmentRequest.all_objects.get(application_no=made.json()["application_no"]).location == "TMA1"

        by_boe = post(_choice("DTRD", "DT91"), job_no="JOB123")
        # Recordable since 2026-12-22, from an assessed BOE of the recordings; there is none here.
        assert by_boe.status_code == 400 and by_boe.json()["error"] == "No assessed BOE found with that Job No."
