"""UI 4 Stage 2B — converting a stopped demonstration into draft lesson steps.

The conversion is an authoring read (proposals) followed by an explicit,
once-only apply. The tests cover the proposal rules (order, collapsing, the
save anchored to its screen, no demonstration identifiers in the answer), the
apply gates (flag, ownership, lesson/edition drafts, stopped state, retention,
duplicates), server-side field validation through ``StepForm``, transactional
all-or-nothing behaviour, compatibility with the ordinary lesson editor, and
the isolation boundary between the demonstration and everything else.
"""
import json
from datetime import timedelta

import pytest
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from audit.models import AuditEvent
from demonstration_world import demo_ucr, draft_world, instructor, recording
from hybrid import conversion, demonstrations
from hybrid.models import DemonstrationSession, LessonAttempt, PracticalStep, StepEvent
from onboarding.models import Enrolment
from scenarios.models import UcrDeclaration, allocate_ucr_number

enabled = override_settings(DEMONSTRATION_RECORDING_ENABLED=True)


# --- Helpers -----------------------------------------------------------------


def drive(world, route_name=None, save=False, submit=False):
    """Append a navigation, a UCR-save or a UCR-submit event to the world's live session."""
    from demonstration_world import request_for

    request = request_for(world["instructor"], bound=world["session"].pk)
    if route_name is not None:
        return demonstrations.append_navigation_event(request, route_name=route_name)
    record = demo_ucr(world["session"])
    if submit:
        return demonstrations.append_record_event(
            request,
            event_type="record_updated",
            record_kind="ucr",
            record_id=record.pk,
            action_code="ucr.submitted",
            payload={
                "regime_code": "TN",
                "result_status": "submitted",
                "filled_sections": ["consignment", "exporter", "importer", "provider"],
            },
        )
    if save:
        return demonstrations.append_record_event(
            request,
            event_type="record_created",
            record_kind="ucr",
            record_id=record.pk,
            action_code="ucr.saved",
            payload={
                "regime_code": "TN",
                "result_status": "saved",
                "filled_sections": ["consignment", "exporter", "importer", "provider"],
            },
        )


def stop(world):
    from demonstration_world import request_for

    session = DemonstrationSession.objects.get(pk=world["session"].pk)
    return demonstrations.stop_recording(
        request_for(world["instructor"], bound=session.pk), session.pk, session.version
    )


CREATE = "single-window-create-ucr"


def act(world, *events, route=CREATE):
    """Append recorder interactions (clicks, typing, choices, picks) to the live session."""
    from demonstration_world import request_for

    request = request_for(world["instructor"], bound=world["session"].pk)
    return demonstrations.append_interaction_events(
        request, [{"route_name": route, **event} for event in events],
    )


def typed(label, value, control_id, section="Exporter", **extra):
    return {"action": "complete", "control_kind": "input", "control_id": control_id,
            "label": label, "value": value, "section": section, **extra}


def chose(label, selection, control_id, section="UCR Details"):
    return {"action": "choose", "control_kind": "select", "control_id": control_id,
            "label": label, "selection": selection, "section": section}


def clicked(label, control_id, kind="button", section=""):
    event = {"action": "activate", "control_kind": kind, "control_id": control_id, "label": label}
    if section:
        event["section"] = section
    return event


def fill_ucr_form(world):
    act(world,
        chose("Regime Type *", "TN, Transhipment", "#ucr-regime"),
        typed("Exporter name *", "ACME Trading", "#ucr-exporter-name"))


def demo_walk(world):
    """Portal → overview → create (regime, exporter, Save) → search → create again."""
    drive(world, route_name="simulator-portal")
    drive(world, route_name="single-window-overview")
    drive(world, route_name=CREATE)
    fill_ucr_form(world)
    act(world, clicked("Save", "#ucr-save"))
    drive(world, save=True)
    drive(world, route_name="single-window-search-ucr")
    drive(world, route_name=CREATE)  # genuine return, later


def import_ucr_walk(world):
    """The Import-UCR procedure, whole: overview → Create UCR → fill → Save →
    Submit → the detail screen (a record's own screen, which anchors no step)."""
    drive(world, route_name="single-window-overview")
    drive(world, route_name=CREATE)
    fill_ucr_form(world)
    act(world, clicked("Save", "#ucr-save"))
    drive(world, save=True)
    act(world, clicked("Submit", "#ucr-submit"))
    drive(world, submit=True)
    drive(world, route_name="ucr-detail")


def kinds(proposals):
    return [(proposal["action"], proposal["screen"]) for proposal in proposals]


def step_id(proposals, action, label=""):
    return next(p["id"] for p in proposals if p["action"] == action and label in p["title"])


def proposals_url(world):
    return reverse("hybrid-demonstration-proposals", args=[world["lesson"].pk, world["session"].pk])


def convert_url(world):
    return reverse("hybrid-demonstration-convert", args=[world["lesson"].pk, world["session"].pk])


def client_for(user):
    client = Client()
    client.force_login(user)
    return client


def post_convert(client, world, activities):
    return client.post(convert_url(world), json.dumps({"activities": activities}), content_type="application/json")


def get_proposals(client, world):
    return client.get(proposals_url(world))


def submission(proposals, **overrides):
    """An apply body straight from the proposals, as the review UI submits it."""
    activities = [
        {
            "proposal_id": proposal["id"],
            "title": proposal["title"],
            "instruction": proposal["instruction"],
            "outcome": proposal["outcome"],
            "hint": "",
            "with_condition": proposal["has_condition"],
        }
        for proposal in proposals
    ]
    for proposal_id, fields in overrides.items():
        for activity in activities:
            if activity["proposal_id"] == proposal_id:
                activity.update(fields)
    return activities


def applied_activities(client, world):
    proposals = json.loads(get_proposals(client, world).content)["activities"]
    return submission(proposals)


# --- Proposals: the read -----------------------------------------------------


@pytest.mark.django_db
@enabled
def test_every_recorded_action_becomes_a_step_in_order(db):
    world = recording("conv-order")
    demo_walk(world)
    stop(world)

    proposals = conversion.proposals_for(world["session"])

    # The simulator opens on the portal, so that first screen is no step; a
    # later return to a screen is a real step, because the learner does it too.
    assert kinds(proposals) == [
        ("open", "single-window-overview"),
        ("open", CREATE),
        ("choose", CREATE),
        ("type", CREATE),
        ("click", CREATE),
        ("open", "single-window-search-ucr"),
        ("open", CREATE),
    ]
    assert len({proposal["id"] for proposal in proposals}) == len(proposals)
    choose, typed_step = proposals[2], proposals[3]
    assert (choose["section"], choose["target"], choose["value"]) == ("UCR Details", "#ucr-regime", "TN, Transhipment")
    assert choose["instruction"] == "In UCR Details, choose “TN, Transhipment” in Regime Type."
    assert typed_step["title"] == "Type Exporter name"
    assert typed_step["outcome"] == "Exporter name shows “ACME Trading”."


@pytest.mark.django_db
@enabled
def test_a_save_is_checked_against_the_saved_record_and_screens_by_opening(db):
    world = recording("conv-save")
    demo_walk(world)
    stop(world)

    proposals = conversion.proposals_for(world["session"])
    save = proposals[4]

    assert save["title"] == "Click Save"
    assert save["condition"]["kind"] == "saved_record"
    assert (save["condition"]["record_kind"], save["condition"]["required_status"]) == ("ucr", "draft")
    assert save["outcome"].startswith("UCR declaration is saved as Draft.")
    assert any(item["action_code"] == "ucr.saved" for item in save["evidence"])
    assert all(p["condition"]["kind"] == "screen_opened" for p in proposals if p["action"] == "open")
    # A field is checked in the learner's own simulator as they go, not here.
    assert all(p["condition"] is None for p in proposals if p["action"] in ("choose", "type"))


@pytest.mark.django_db
@enabled
def test_proposals_never_carry_demonstration_record_identifiers(db):
    world = recording("conv-no-ids")
    demo_walk(world)
    record = UcrDeclaration.all_objects.filter(demonstration_session=world["session"]).first()
    # The page fills the issued number in after the save, and the instructor
    # types it into another field: neither reaches a step.
    act(world,
        typed("Temp. No.", record.temp_no, "#ucr-temp", section="UCR Details", source="script"),
        typed("UCR No.", record.temp_no, "#cd-ucr", section="Consignment"))
    stop(world)

    proposals = conversion.proposals_for(world["session"])
    payload = json.dumps(proposals)

    assert record.temp_no not in payload
    assert '"record_id"' not in payload
    assert all(
        set(proposal) == {
            "id", "screen", "screen_label", "section", "action", "target", "value", "title",
            "instruction", "outcome", "hint", "has_condition", "condition", "condition_label", "evidence",
        }
        for proposal in proposals
    )
    own_number = proposals[-1]
    assert own_number["instruction"] == "In Consignment, type the number your earlier step gave you in UCR No."
    assert own_number["value"] == ""


@pytest.mark.django_db
@enabled
def test_typing_again_keeps_the_last_value_and_page_fills_become_notes(db):
    world = recording("conv-merge")
    drive(world, route_name=CREATE)
    act(world,
        typed("Country *", "GA", "#ucr-exporter-country"),
        typed("Country *", "GH", "#ucr-exporter-country"),
        typed("Exporter country name", "Ghana", "#ucr-exporter-country-name", source="script"))
    stop(world)

    [opened, country] = conversion.proposals_for(world["session"])

    assert opened["action"] == "open"
    assert country["value"] == "GH"
    assert country["outcome"] == "Country shows “GH”. Exporter country name fills in: Ghana."


@pytest.mark.django_db
@enabled
def test_a_popup_search_folds_into_the_pick(db):
    world = recording("conv-pick")
    drive(world, route_name=CREATE)
    act(world,
        clicked("Find country", "#ucr-exporter-country-find"),
        typed("Code", "GH", "#ucr-country-filter-code", section="Common Code — Country"),
        clicked("Search", "#ucr-country-search"),  # the popup's button sits outside its titled section
        {"action": "pick", "control_kind": "row", "control_id": "#ucr-country-dialog row",
         "label": "Common Code — Country", "selection": "1 · GH · Ghana"},
        typed("Country *", "GH", "#ucr-exporter-country", source="lookup"))
    stop(world)

    [_opened, finder, pick] = conversion.proposals_for(world["session"])

    assert (finder["title"], finder["section"]) == ("Click Find country", "Exporter")
    assert finder["outcome"] == "The Common Code — Country popup opens."
    assert (pick["action"], pick["section"], pick["value"]) == ("pick", "Exporter", "GH · Ghana")
    assert pick["instruction"] == "In the Common Code — Country popup, search with Code “GH”, then pick “GH · Ghana”."
    assert pick["outcome"] == "“GH · Ghana” is picked. Country fills in: GH."


@pytest.mark.django_db
@enabled
def test_a_save_that_saved_nothing_is_left_out(db):
    world = recording("conv-failed-save")
    drive(world, route_name=CREATE)
    act(world, clicked("Save", "#ucr-save"))  # pressed before the form was complete
    fill_ucr_form(world)
    drive(world, save=True)                   # the save reaches the server first …
    act(world, clicked("Save", "#ucr-save"))  # … and its click arrives after it
    stop(world)

    proposals = conversion.proposals_for(world["session"])

    assert [p["action"] for p in proposals] == ["open", "choose", "type", "click"]
    assert proposals[-1]["condition"]["kind"] == "saved_record"


@pytest.mark.django_db
@enabled
def test_a_link_click_and_the_screen_it_opens_are_one_step(db):
    world = recording("conv-link")
    drive(world, route_name="single-window-overview")
    drive(world, route_name=CREATE)  # the new page is requested before the click is sent
    act(world, clicked("Create UCR", "#nav-create-ucr", kind="link"), route="single-window-overview")
    stop(world)

    [overview, link] = conversion.proposals_for(world["session"])

    assert overview["action"] == "open"
    assert (link["action"], link["screen"], link["target"]) == ("click", CREATE, "#nav-create-ucr")
    assert link["title"] == "Click Create UCR"
    assert link["outcome"] == "The Create a UCR declaration screen opens."
    assert link["condition"]["kind"] == "screen_opened"


@pytest.mark.django_db
@enabled
def test_conversion_leaves_the_recording_and_its_events_untouched(db):
    world = recording("conv-immutable")
    demo_walk(world)
    stop(world)
    events_before = list(
        DemonstrationSession.objects.get(pk=world["session"].pk).events.order_by("sequence")
    )
    version_before = DemonstrationSession.objects.get(pk=world["session"].pk).version

    client = client_for(world["instructor"])
    get_proposals(client, world)
    post_convert(client, world, applied_activities(client, world))

    session = DemonstrationSession.objects.get(pk=world["session"].pk)
    assert [event.pk for event in session.events.order_by("sequence")] == [event.pk for event in events_before]
    assert session.state == DemonstrationSession.State.STOPPED
    assert session.version == version_before  # conversion never touches the recording


# --- Application -------------------------------------------------------------


@pytest.mark.django_db
@enabled
def test_a_stopped_recording_converts_into_editor_ready_steps(db):
    world = recording("conv-apply")
    demo_walk(world)
    stop(world)
    client = client_for(world["instructor"])

    proposals = json.loads(get_proposals(client, world).content)["activities"]
    response = post_convert(client, world, submission(proposals, **{
        step_id(proposals, "click", "Save"): {"title": "Create and save a UCR draft"},
    }))

    assert response.status_code == 200
    data = json.loads(response.content)
    assert [step["order"] for step in data["steps"]] == list(range(1, len(proposals) + 1))
    created = list(world["lesson"].practical_steps.order_by("order"))
    assert [(step.action, step.screen) for step in created] == kinds(proposals)
    choose = created[2]
    assert (choose.section, choose.target, choose.value) == ("UCR Details", "#ucr-regime", "TN, Transhipment")
    assert not choose.conditions.exists()
    save = created[4]
    assert save.title == "Create and save a UCR draft"  # the instructor's edit landed
    save_condition = save.conditions.get()
    assert (save_condition.kind, save_condition.record_kind, save_condition.required_status) == ("saved_record", "ucr", "draft")
    assert all(step.conditions.get().kind == "screen_opened" for step in created if step.action == "open")
    assert DemonstrationSession.objects.get(pk=world["session"].pk).state == "stopped"
    audit = AuditEvent.objects.get(
        action_code=conversion.CONVERSION_ACTION_CODE, target_id=str(world["session"].pk),
    )
    # Every created step is traceable to the events that ground it.
    evidence = audit.metadata["evidence"]
    assert [entry["title"] for entry in evidence] == [step.title for step in created]
    assert all(entry["evidence"] for entry in evidence)
    save_entry = next(entry for entry in evidence if entry["title"] == "Create and save a UCR draft")
    assert any(item["action_code"] == "ucr.saved" for item in save_entry["evidence"])


@pytest.mark.django_db
@enabled
def test_deselected_activities_are_not_created_and_order_is_the_submitted_one(db):
    world = recording("conv-select")
    demo_walk(world)
    stop(world)
    client = client_for(world["instructor"])
    proposals = json.loads(get_proposals(client, world).content)["activities"]

    chosen = [
        proposal for proposal in proposals
        if proposal["id"] in (step_id(proposals, "open", "Search"), step_id(proposals, "click", "Save"))
    ]
    chosen.reverse()  # the instructor's submitted order, not the proposal order
    response = post_convert(client, world, submission(chosen))

    assert response.status_code == 200
    created = list(world["lesson"].practical_steps.order_by("order"))
    assert [step.screen for step in created] == ["single-window-search-ucr", CREATE]


@pytest.mark.django_db
@enabled
def test_a_second_application_of_the_same_recording_is_refused(db):
    world = recording("conv-duplicate")
    demo_walk(world)
    stop(world)
    client = client_for(world["instructor"])
    body = applied_activities(client, world)
    assert post_convert(client, world, body).status_code == 200

    refused = post_convert(client, world, body)

    assert refused.status_code == 409
    assert json.loads(refused.content)["code"] == "already_converted"
    assert world["lesson"].practical_steps.count() == len(body)  # nothing doubled


# --- Gates: identity, lesson, lifecycle, flag --------------------------------


@pytest.mark.django_db
@enabled
def test_another_instructors_recording_is_an_unknown_session(db):
    world = recording("conv-foreign")
    demo_walk(world)
    stop(world)
    stranger = instructor("conv-foreign-other")

    client = client_for(stranger)
    assert get_proposals(client, world).status_code == 404
    assert post_convert(client, world, [{"screen": "simulator-portal"}]).status_code == 404
    assert world["lesson"].practical_steps.count() == 0


@pytest.mark.django_db
@enabled
def test_a_session_of_another_lesson_cannot_convert_this_lesson(db):
    world = recording("conv-cross-lesson")
    demo_walk(world)
    stop(world)
    other = draft_world("conv-cross-lesson-other")

    client = client_for(world["instructor"])
    url = reverse("hybrid-demonstration-proposals", args=[other["lesson"].pk, world["session"].pk])
    assert client.get(url).status_code == 404
    convert = reverse("hybrid-demonstration-convert", args=[other["lesson"].pk, world["session"].pk])
    assert client.post(
        convert, json.dumps({"activities": [{"screen": "simulator-portal"}]}), content_type="application/json"
    ).status_code == 404
    assert other["lesson"].practical_steps.count() == 0


@pytest.mark.django_db
@enabled
def test_a_published_lesson_refuses_conversion(db):
    from onboarding.models import ProgrammeVersion

    world = recording("conv-published")
    demo_walk(world)
    stop(world)
    world["version"].status = ProgrammeVersion.Status.PUBLISHED
    world["version"].save(update_fields=("status",))
    client = client_for(world["instructor"])

    assert get_proposals(client, world).status_code == 404
    assert post_convert(client, world, [{"screen": "simulator-portal"}]).status_code == 404
    assert world["lesson"].practical_steps.count() == 0


@pytest.mark.django_db
@enabled
def test_a_live_recording_cannot_convert(db):
    world = recording("conv-live")
    demo_walk(world)
    client = client_for(world["instructor"])

    assert get_proposals(client, world).status_code == 409
    assert post_convert(client, world, [{"screen": "simulator-portal"}]).status_code == 409
    assert world["lesson"].practical_steps.count() == 0


@pytest.mark.django_db
@enabled
def test_a_paused_recording_cannot_convert(db):
    world = recording("conv-paused")
    demo_walk(world)
    from demonstration_world import request_for

    session = DemonstrationSession.objects.get(pk=world["session"].pk)
    demonstrations.pause_recording(
        request_for(world["instructor"], bound=session.pk), session.pk, session.version
    )
    client = client_for(world["instructor"])

    assert get_proposals(client, world).status_code == 409
    assert json.loads(get_proposals(client, world).content)["code"] == "recording_not_stopped"
    assert world["lesson"].practical_steps.count() == 0


@pytest.mark.django_db
@enabled
def test_a_discarded_recording_cannot_convert(db):
    world = recording("conv-discarded")
    demo_walk(world)
    stop(world)
    from demonstration_world import request_for

    demonstrations.discard_recording(
        request_for(world["instructor"], bound=world["session"].pk), world["session"].pk
    )
    client = client_for(world["instructor"])

    assert get_proposals(client, world).status_code == 409
    assert json.loads(get_proposals(client, world).content)["code"] == "recording_not_stopped"
    assert post_convert(client, world, [{"screen": "simulator-portal"}]).status_code == 409
    assert world["lesson"].practical_steps.count() == 0


@pytest.mark.django_db
@enabled
def test_an_expired_recording_cannot_convert(db):
    world = recording("conv-expired")
    demo_walk(world)
    stop(world)
    DemonstrationSession.objects.filter(pk=world["session"].pk).update(
        retention_expires_at=timezone.now() - timedelta(days=1)
    )
    client = client_for(world["instructor"])

    assert get_proposals(client, world).status_code == 409
    assert json.loads(get_proposals(client, world).content)["code"] == "session_expired"
    assert post_convert(client, world, [{"screen": "simulator-portal"}]).status_code == 409
    assert world["lesson"].practical_steps.count() == 0


@pytest.mark.django_db
def test_conversion_refuses_while_the_flag_is_off(db):
    world = recording("conv-flag")
    demo_walk(world)
    stop(world)
    client = client_for(world["instructor"])

    assert get_proposals(client, world).status_code == 403
    assert json.loads(get_proposals(client, world).content)["code"] == "recording_disabled"
    assert post_convert(client, world, [{"screen": "simulator-portal"}]).status_code == 403
    assert world["lesson"].practical_steps.count() == 0


@pytest.mark.django_db
@enabled
def test_a_bare_staff_account_is_not_authority_to_convert(db):
    world = recording("conv-staff")
    demo_walk(world)
    stop(world)
    staff = User.objects.create_user(username="conv-staff", email="s@example.test", password="x", is_staff=True)
    client = client_for(staff)

    assert get_proposals(client, world).status_code == 403
    assert json.loads(get_proposals(client, world).content)["code"] == "not_instructor"
    assert world["lesson"].practical_steps.count() == 0


# --- Field validation and rollback -------------------------------------------


@pytest.mark.django_db
@enabled
def test_an_unsupported_activity_is_refused(db):
    world = recording("conv-screen")
    demo_walk(world)
    stop(world)
    client = client_for(world["instructor"])

    response = post_convert(client, world, [{
        # A plausible id this recording never proposed.
        "proposal_id": "open:999",
        "title": "Forged", "instruction": "x", "outcome": "y", "with_condition": False,
    }])

    assert response.status_code == 400
    assert json.loads(response.content)["code"] == "unsupported_activity"
    assert world["lesson"].practical_steps.count() == 0


@pytest.mark.django_db
@enabled
def test_a_screen_step_attests_to_its_own_reach(db):
    """A screen milestone's condition is screen_opened — the step verifies
    that the learner reached it, never a record that was never saved."""
    world = recording("conv-condition")
    drive(world, route_name="single-window-search-ucr")
    stop(world)
    client = client_for(world["instructor"])
    proposals = json.loads(get_proposals(client, world).content)["activities"]
    assert proposals[0]["condition"]["kind"] == "screen_opened"

    applied = client.post(convert_url(world), json.dumps({"activities": submission(proposals)}), content_type="application/json")
    assert applied.status_code == 200
    step = world["lesson"].practical_steps.first()
    condition = step.conditions.get()
    assert condition.kind == "screen_opened"
    assert condition.record_kind == "" and condition.required_status == ""


@pytest.mark.django_db
@enabled
def test_blank_required_fields_are_refused_by_the_authoring_rules(db):
    world = recording("conv-fields")
    demo_walk(world)
    stop(world)
    client = client_for(world["instructor"])
    proposals = json.loads(get_proposals(client, world).content)["activities"]

    response = post_convert(client, world, submission(proposals, **{
        proposals[0]["id"]: {"title": "", "instruction": ""},
    }))

    assert response.status_code == 400
    assert json.loads(response.content)["code"] == "invalid_activity"
    assert world["lesson"].practical_steps.count() == 0  # the whole batch rolled back


@pytest.mark.django_db
@enabled
def test_a_malformed_body_is_refused_without_writing(db):
    world = recording("conv-malformed")
    demo_walk(world)
    stop(world)
    client = client_for(world["instructor"])

    for body in ({}, {"activities": []}, {"activities": "nope"}, {"activities": [{"title": "no screen"}]}):
        response = client.post(convert_url(world), json.dumps(body), content_type="application/json")
        assert response.status_code == 400, body
    assert world["lesson"].practical_steps.count() == 0


# --- Compatibility with the lesson editor and the engine ---------------------


@pytest.mark.django_db
@enabled
def test_converted_steps_are_ordinary_editor_rows(db):
    from hybrid.publishing import course_blockers

    world = recording("conv-editor")
    demo_walk(world)
    stop(world)
    client = client_for(world["instructor"])
    post_convert(client, world, applied_activities(client, world))

    # The studio's Review stage lists the converted steps with their screens.
    studio = reverse("hybrid-lesson-demonstration-studio", args=[world["lesson"].pk])
    editor = client.get(studio + "?stage=review")
    assert editor.status_code == 200
    assert "Create a UCR declaration" in editor.content.decode()

    # A converted step's wording is edited in Review.
    step = world["lesson"].practical_steps.filter(
        screen="single-window-create-ucr",
        conditions__kind="saved_record",
    ).first()
    response = client.post(
        studio,
        {
            "action": "save_step",
            "step_id": str(step.pk),
            f"step-{step.pk}-title": "Save a UCR draft",
            f"step-{step.pk}-instruction": step.instruction,
            f"step-{step.pk}-outcome": step.outcome,
            f"step-{step.pk}-hint": "",
        },
    )
    assert response.status_code == 302
    step.refresh_from_db()
    assert step.title == "Save a UCR draft"

    # Publication readiness judges converted steps like any other: this world's
    # only lesson now contributes no blockers of its own.
    blockers = course_blockers(world["lesson"].module.course)
    assert not any(world["lesson"].title in blocker for blocker in blockers)


@pytest.mark.django_db
@enabled
def test_the_condition_verifies_an_ordinary_student_draft(db):
    """End to end: the proposed condition is exactly what the engine checks,
    against the learner's own ordinary records — never the demonstration's."""
    from hybrid.verification import verify_step

    world = recording("conv-engine")
    demo_walk(world)
    stop(world)
    client = client_for(world["instructor"])
    post_convert(client, world, applied_activities(client, world))
    step = world["lesson"].practical_steps.filter(
        screen="single-window-create-ucr",
        conditions__kind="saved_record",
    ).first()

    learner = User.objects.create_user(username="conv-learner", email="l@example.test", password="x")
    enrolment = Enrolment.objects.create(student=learner, programme_version=world["version"])
    attempt = LessonAttempt.objects.create(enrolment=enrolment, lesson=world["lesson"])
    StepEvent.objects.create(attempt=attempt, step=step, kind=StepEvent.Kind.OPENED, occurred_at=timezone.now())

    # No record yet: refused.
    assert verify_step(attempt, step)["passed"] is False

    # The demonstration's own record never satisfies a learner's check; the
    # learner's ordinary draft does.
    own = UcrDeclaration.all_objects.filter(demonstration_session=world["session"]).first()
    assert verify_step(attempt, step)["passed"] is False

    UcrDeclaration.objects.create(
        owner=learner,
        temp_no=allocate_ucr_number(UcrDeclaration.TEMP_PREFIX),
        regime="TN",
        status=UcrDeclaration.Status.DRAFT,
    )
    assert verify_step(attempt, step)["passed"] is True
    assert own.demonstration_session_id == world["session"].pk  # untouched throughout


# --- The Import-UCR foundation: the whole procedure, captured ----------------


@pytest.mark.django_db
@enabled
def test_the_import_ucr_procedure_generates_the_complete_sequence(db):
    """Overview → Create UCR → regime → exporter → Save → Submit. The detail
    screen the submit lands on is a record's own screen: it anchors no step
    and stays evidence of the submit."""
    world = recording("conv-import")
    import_ucr_walk(world)
    stop(world)

    proposals = conversion.proposals_for(world["session"])

    assert kinds(proposals) == [
        ("open", "single-window-overview"), ("open", CREATE),
        ("choose", CREATE), ("type", CREATE), ("click", CREATE), ("click", CREATE),
    ]
    save, submit = proposals[4], proposals[5]
    assert save["condition"]["required_status"] == "draft"
    assert submit["title"] == "Click Submit"
    assert submit["condition"]["required_status"] == "submitted"
    assert submit["outcome"] == "UCR declaration is saved as Submitted."
    assert any(item["action_code"] == "ucr.submitted" for item in submit["evidence"])
    assert all(proposal["evidence"] for proposal in proposals)
    assert conversion.capture_warnings(world["session"]) == []


@pytest.mark.django_db
@enabled
def test_a_recording_without_a_save_warns_and_proposes_what_was_done(db):
    world = recording("conv-no-save")
    drive(world, route_name="single-window-overview")
    drive(world, route_name=CREATE)
    fill_ucr_form(world)
    stop(world)

    proposals = conversion.proposals_for(world["session"])
    warnings = conversion.capture_warnings(world["session"])

    assert [p["action"] for p in proposals] == ["open", "open", "choose", "type"]
    assert not any(p["condition"] and p["condition"]["kind"] == "saved_record" for p in proposals)
    assert warnings == [
        "Nothing was saved while recording, so no step checks a saved form. Record the save too if learners must save."
    ]


@pytest.mark.django_db
@enabled
def test_the_submit_condition_verifies_a_real_student_submission(db):
    """End to end: the generated submit step passes only on the learner's own
    submitted UCR — never on the demonstration's."""
    from hybrid.verification import verify_step

    world = recording("conv-import-engine")
    import_ucr_walk(world)
    stop(world)
    client = client_for(world["instructor"])
    post_convert(client, world, applied_activities(client, world))
    submit_step = world["lesson"].practical_steps.get(conditions__required_status="submitted")

    learner = User.objects.create_user(username="conv-import-learner", email="il@example.test", password="x")
    enrolment = Enrolment.objects.create(student=learner, programme_version=world["version"])
    attempt = LessonAttempt.objects.create(enrolment=enrolment, lesson=world["lesson"])
    StepEvent.objects.create(attempt=attempt, step=submit_step, kind=StepEvent.Kind.OPENED, occurred_at=timezone.now())

    # The demonstration's own submitted record never satisfies the check.
    assert verify_step(attempt, submit_step)["passed"] is False

    # The learner's own draft does not either — the step requires a submission.
    draft = UcrDeclaration.objects.create(
        owner=learner,
        temp_no=allocate_ucr_number(UcrDeclaration.TEMP_PREFIX),
        regime="TN",
        status=UcrDeclaration.Status.DRAFT,
    )
    assert verify_step(attempt, submit_step)["passed"] is False

    draft.status = UcrDeclaration.Status.SUBMITTED
    draft.ucr_no = allocate_ucr_number(UcrDeclaration.UCR_PREFIX)
    draft.submitted_at = timezone.now()
    draft.save()
    assert verify_step(attempt, submit_step)["passed"] is True


# --- Re-recording: the new steps can replace the lesson's current ones -------


def _existing_step(world):
    return PracticalStep.objects.create(
        lesson=world["lesson"], key="old-step", title="Old step", instruction="Old.", outcome="Old.",
        screen="single-window-overview", order=world["lesson"].practical_steps.count() + 1,
    )


@pytest.mark.django_db
@enabled
def test_applying_a_recording_adds_its_steps_after_the_current_ones(db):
    world = recording("conv-append")
    old = _existing_step(world)
    demo_walk(world)
    stop(world)
    client = client_for(world["instructor"])

    response = post_convert(client, world, applied_activities(client, world))

    assert response.status_code == 200
    steps = list(world["lesson"].practical_steps.order_by("order"))
    assert steps[0] == old
    assert len(steps) > 1


@pytest.mark.django_db
@enabled
def test_applying_a_recording_can_replace_the_current_steps(db):
    world = recording("conv-replace")
    old = _existing_step(world)
    demo_walk(world)
    stop(world)
    client = client_for(world["instructor"])
    activities = applied_activities(client, world)

    response = client.post(
        convert_url(world), json.dumps({"activities": activities, "replace": True}), content_type="application/json",
    )

    assert response.status_code == 200
    assert not PracticalStep.objects.filter(pk=old.pk).exists()
    assert list(world["lesson"].practical_steps.order_by("order").values_list("order", flat=True)) == list(
        range(1, len(activities) + 1)
    )


@pytest.mark.django_db
@enabled
def test_a_self_filled_block_is_noted_once_even_when_the_page_refills_it(db):
    """2026-12-04: the Service Provider block fills on load, clears when the
    regime changes, and fills again with the same values. Only the first
    fill is noted, as one note for the section, and nothing becomes a step."""
    world = recording("conv-refill")
    drive(world, route_name=CREATE)
    provider = [("Declarant Code", "RD438419", "#ucr-provider-declarant"), ("Country *", "GH", "#ucr-provider-country")]
    act(world, *[typed(label, value, cid, section="Service Provider", source="script") for label, value, cid in provider])
    act(world, chose("Regime Type *", "IM, Import", "#ucr-regime"))
    act(world, *[typed(label, "", cid, section="Service Provider", source="script") for label, _value, cid in provider])
    act(world, *[typed(label, value, cid, section="Service Provider", source="script") for label, value, cid in provider])
    stop(world)

    [opened, regime] = conversion.proposals_for(world["session"])

    assert opened["outcome"] == (
        "The Create a UCR declaration screen is open. Service Provider fills in: Declarant Code RD438419; Country GH."
    )
    assert regime["outcome"] == "Regime Type shows “IM, Import”."


@pytest.mark.django_db
@enabled
def test_a_field_cleared_and_typed_again_keeps_one_step_with_the_last_value(db):
    world = recording("conv-retype")
    drive(world, route_name=CREATE)
    act(world,
        typed("Contact No. *", "+353 61 555 018", "#ucr-exporter-contact-no"),
        typed("Contact No. *", "", "#ucr-exporter-contact-no"),
        typed("Contact Person *", "ACME", "#ucr-exporter-contact"),
        typed("Contact No. *", "+353 61 555 019", "#ucr-exporter-contact-no"))
    stop(world)

    steps = conversion.proposals_for(world["session"])[1:]

    assert [(step["title"], step["value"]) for step in steps] == [
        ("Type Contact No.", "+353 61 555 019"), ("Type Contact Person", "ACME"),
    ]


# --- 2026-12-04: the application screens, record screens and attachments ----


PREPARATION = "single-window-create-preparation-application"


@pytest.mark.django_db
@enabled
def test_steps_on_the_preparation_application_are_filed_under_it(db):
    world = recording("conv-prep")
    drive(world, route_name=CREATE)
    drive(world, route_name=PREPARATION)
    act(world, typed("UCR No. *", "UCR-FROM-EARLIER", "#app-ucr", section="General"), route=PREPARATION)
    stop(world)

    proposals = conversion.proposals_for(world["session"])

    assert kinds(proposals) == [("open", CREATE), ("open", PREPARATION), ("type", PREPARATION)]
    assert proposals[1]["title"] == "Open Create a preparation application"


@pytest.mark.django_db
@enabled
def test_a_record_screen_opened_from_a_list_gets_its_own_steps(db):
    world = recording("conv-record-screen")
    drive(world, route_name="single-window-search-consignment-application")
    act(world, clicked("Open", "#app-open", kind="link"), route="single-window-search-consignment-application")
    drive(world, route_name="mda-consignment-application")
    act(world, chose("MDA Branch *", "Tema", "#mda-branch", section="MDA"), route="mda-consignment-application")
    stop(world)

    proposals = conversion.proposals_for(world["session"])

    assert kinds(proposals) == [
        ("open", "single-window-search-consignment-application"),
        ("click", "mda-consignment-application"),
        ("choose", "mda-consignment-application"),
    ]


@pytest.mark.django_db
@enabled
def test_the_screen_a_save_moves_to_is_still_not_its_own_step(db):
    world = recording("conv-after-save")
    import_ucr_walk(world)
    stop(world)

    proposals = conversion.proposals_for(world["session"])

    assert ("open", "ucr-detail") not in kinds(proposals)


@pytest.mark.django_db
@enabled
def test_an_attached_file_becomes_an_attach_step_per_file(db):
    world = recording("conv-attach")
    drive(world, route_name=CREATE)
    control = "sem:input:eDocuments Details › Attached file"
    act(world,
        {"action": "complete", "control_kind": "file", "control_id": control, "label": "Attached file",
         "value": "invoice.pdf", "section": "eDocuments Details"},
        # Recorded before file inputs had their own kind.
        typed("Attached file", "packing-list.pdf", control, section="eDocuments Details"))
    stop(world)

    steps = conversion.proposals_for(world["session"])[1:]

    assert [(step["action"], step["title"]) for step in steps] == [
        ("attach", "Attach a file in Attached file"), ("attach", "Attach a file in Attached file"),
    ]
    assert steps[0]["instruction"] == "In eDocuments Details, attach a file in Attached file."
    assert "invoice.pdf" not in steps[0]["instruction"]


@pytest.mark.django_db
def test_a_step_may_name_a_record_screen_and_the_guide_can_match_it(db):
    from hybrid.forms import StepForm
    from hybrid.views import _screen_path, _screen_url

    assert ("boe-declaration", "BOE declaration") in StepForm().fields["screen"].choices
    assert _screen_url("boe-declaration") == ""
    pattern = _screen_path("boe-declaration")
    import re
    assert re.match(pattern, reverse("boe-declaration", args=[42]))
    assert not re.match(pattern, reverse("boe-declaration", args=[42]) + "extra/")
    assert _screen_path(CREATE) == ""


@pytest.mark.django_db
@enabled
def test_a_submit_whose_click_arrives_late_still_covers_the_screen_it_moves_to(db):
    world = recording("conv-late-click")
    drive(world, route_name=CREATE)
    fill_ucr_form(world)
    drive(world, submit=True)
    act(world, clicked("Submit", "#ucr-submit"))
    drive(world, route_name="ucr-detail")
    stop(world)

    proposals = conversion.proposals_for(world["session"])

    assert ("open", "ucr-detail") not in kinds(proposals)
    assert proposals[-1]["title"] == "Click Submit"


# --- 2026-12-09: a recording ordered by when the instructor did things -------


def _at(event, seconds):
    """Place an event on the instructor's timeline, as the recorder's stamp would."""
    from hybrid.models import DemonstrationEvent

    moment = timezone.now().replace(microsecond=0) + timedelta(seconds=seconds)
    fields = {"created_at": moment}
    if event.event_type == "interaction":
        fields["occurred_at"] = moment
    DemonstrationEvent.objects.filter(pk=event.pk).update(**fields)


@pytest.mark.django_db
@enabled
def test_a_click_that_arrives_after_the_page_it_opened_is_put_back_before_it(db):
    world = recording("timed-opener")
    _at(drive(world, route_name=PREPARATION), 0)
    [search] = act(world, clicked("Search", "#app-search"), route=PREPARATION)
    _at(search, 1)
    _at(drive(world, route_name="consignment-application-create"), 3)
    [create] = act(world, clicked("Create Application Form", "#app-create"), route=PREPARATION)
    _at(create, 2)
    stop(world)

    proposals = conversion.proposals_for(world["session"])

    assert [(p["action"], p["title"]) for p in proposals] == [
        ("open", "Open Create a preparation application"),
        ("click", "Click Search"),
        ("click", "Click Create Application Form"),
    ]
    assert proposals[1]["has_condition"] is False
    assert proposals[2]["has_condition"] is True
    assert "Create a consignment application" in proposals[2]["outcome"]


@pytest.mark.django_db
@enabled
def test_a_save_is_paired_with_the_click_before_it_not_a_later_one_that_arrived_first(db):
    world = recording("timed-save")
    _at(drive(world, route_name=CREATE), 0)
    _at(drive(world, save=True), 2)
    [tab] = act(world, clicked("Transport", "#tab-transport"))
    _at(tab, 3)
    [save] = act(world, clicked("Save", "#ucr-save"))
    _at(save, 1)
    stop(world)

    proposals = conversion.proposals_for(world["session"])

    assert [p["title"] for p in proposals] == ["Open Create a UCR declaration", "Click Save", "Click Transport"]
    assert "saved as Draft" in proposals[1]["outcome"]
    assert proposals[2]["has_condition"] is False


@pytest.mark.django_db
@enabled
def test_the_recorder_stamp_is_moved_onto_the_server_clock(db):
    from demonstration_world import request_for

    world = recording("timed-stamp")
    request = request_for(world["instructor"], bound=world["session"].pk)
    before = timezone.now()
    browser_now = 5_000_000  # the browser's clock need not agree with the server's
    [late, odd] = demonstrations.append_interaction_events(request, [
        {"route_name": CREATE, **clicked("Save", "#ucr-save"), "at": browser_now - 1500},
        {"route_name": CREATE, **clicked("Save", "#ucr-save"), "at": browser_now + 10},  # after it was sent: ignored
    ], sent_at=browser_now)

    assert before - timedelta(milliseconds=1600) <= late.occurred_at <= timezone.now() - timedelta(milliseconds=1400)
    assert odd.occurred_at is None


# --- 2026-12-09: a popup closed without a pick leaves no steps ---------------


CONSIGNMENT = "single-window-create-consignment-application"


@pytest.mark.django_db
@enabled
def test_a_popup_closed_without_a_pick_is_dropped_and_the_form_kept(db):
    world = recording("popup-closed")
    drive(world, route_name=CONSIGNMENT)
    act(world,
        chose("Type *", "SG, Single Consignment", "#consignment-type", section="New Consignment Request"),
        clicked("Search UCR", "#consignment-ucr-search"),
        typed("UCR No.", "UCR-1", "#consignment-ucr-filter", section="Search Unique Consignment Ref."),
        clicked("Search", "#consignment-ucr-submit"),
        clicked("Close UCR search", "#consignment-ucr-close"),
        chose("MDA *", "FDA, Food and Drugs Authority", "#consignment-mdas", section="New Consignment Request"),
        route=CONSIGNMENT)
    stop(world)

    titles = [p["title"] for p in conversion.proposals_for(world["session"])][1:]

    assert titles == ["Choose Type", "Choose MDA"]


@pytest.mark.django_db
@enabled
def test_a_popup_searched_again_and_again_then_closed_is_dropped(db):
    world = recording("popup-repeat")
    drive(world, route_name=CONSIGNMENT)
    act(world,
        typed("Master No.", "M-1", "#consignment-master", section="New Consignment Request"),
        clicked("Search UCR", "#consignment-ucr-search"),
        *[clicked("Search", "#consignment-ucr-submit") for _ in range(5)],
        clicked("Close UCR search", "#consignment-ucr-close"),
        route=CONSIGNMENT)
    stop(world)

    titles = [p["title"] for p in conversion.proposals_for(world["session"])][1:]

    assert titles == ["Type Master No."]


@pytest.mark.django_db
@enabled
def test_a_close_with_no_popup_opener_removes_nothing(db):
    world = recording("popup-none")
    drive(world, route_name=CONSIGNMENT)
    act(world,
        clicked("Transport", "#tab-transport"),
        clicked("Close", "#panel-close"),
        route=CONSIGNMENT)
    stop(world)

    titles = [p["title"] for p in conversion.proposals_for(world["session"])][1:]

    assert titles == ["Click Transport"]


# --- 2026-12-16: screens added to the simulator after the studio was paused ----


@pytest.mark.django_db
@enabled
def test_steps_on_a_newer_screen_are_filed_under_it(db):
    world = recording("conv-opt")
    drive(world, route_name=CREATE)
    drive(world, route_name="single-window-create-opt-in-out")
    act(world, chose("MDA *", "GSA", "#opt-mda", section="Opt In/Out"), route="single-window-create-opt-in-out")
    stop(world)

    proposals = conversion.proposals_for(world["session"])

    assert kinds(proposals) == [("open", CREATE), ("open", "single-window-create-opt-in-out"),
                                ("choose", "single-window-create-opt-in-out")]
    assert proposals[1]["title"] == "Open Create an Opt In/Out request"


# --- 2026-12-22: tabs passed through, repeated picks, option buttons, a second item ----

BOE = "boe-declaration"
MDA = "mda-consignment-application"


def _tab(label):
    return clicked(label, f"sem:button:{label}")


def _picked(value, control_id="#boe-code-dialog row"):
    return {"action": "pick", "control_kind": "row", "control_id": control_id, "label": "Company", "selection": f"1 · {value}"}


def _steps(world, *events, route):
    drive(world, route_name=CREATE)
    drive(world, route_name=route)
    act(world, *events, route=route)
    stop(world)
    return [step for step in conversion.proposals_for(world["session"]) if step["screen"] == route and step["action"] != "open"]


@pytest.mark.django_db
@enabled
def test_tabs_passed_through_are_left_out_and_tabs_used_or_read_are_kept(db):
    steps = _steps(recording("tabs"),
                   _tab("BL/AWB"), typed("Vessel", "MV Sample", "#bl-vessel", section="BL/AWB Details"),
                   _tab("Invoice"), _tab("BL/AWB"), typed("Vessel", "MV Star", "#bl-vessel", section="BL/AWB Details"),
                   _tab("Invoice"), _tab("Documents"), _tab("Tax"), clicked("Compute Tax", "#tax-compute"),
                   _tab("Summary"), _tab("Bill of Tax"), _tab("Customs Response"), route=BOE)

    assert [step["title"] for step in steps] == [
        "Click BL/AWB", "Type Vessel", "Click Tax", "Click Compute Tax", "Click Bill of Tax", "Click Customs Response"]
    assert steps[1]["value"] == "MV Star"


@pytest.mark.django_db
@enabled
def test_picking_again_for_the_same_field_keeps_one_step_with_the_last_choice(db):
    finder = clicked("Search location of goods", "#bl-location-search")
    steps = _steps(recording("repick"),
                   _tab("BL/AWB"), finder, _picked("WAAA · First Shed"),
                   typed("Location code", "WAAA", "#bl-location", section="BL/AWB Details", source="lookup"),
                   typed("Marks", "M1", "#bl-marks", section="BL/AWB Details"),
                   _tab("Invoice"), _tab("BL/AWB"),
                   typed("Location code", "WXXX", "#bl-location", section="BL/AWB Details"),
                   finder, _picked("WBBB · Second Shed"),
                   typed("Location code", "WBBB", "#bl-location", section="BL/AWB Details", source="lookup"),
                   clicked("Save", "#save-bl-draft"), route=BOE)

    assert [step["title"] for step in steps] == [
        "Click BL/AWB", "Click Search location of goods", "Pick WBBB · Second Shed", "Type Marks", "Click Save"]
    assert "Location code fills in: WBBB." in steps[2]["outcome"] and "WAAA" not in steps[2]["outcome"]


@pytest.mark.django_db
@enabled
def test_two_searches_for_two_fields_stay_two_picks(db):
    steps = _steps(recording("twopicks"),
                   clicked("Search location of goods", "#one"), _picked("WAAA · First"),
                   clicked("Search customs area", "#two"), _picked("WBBB · Second"), route=BOE)
    assert [step["value"] for step in steps if step["action"] == "pick"] == ["WAAA · First", "WBBB · Second"]


@pytest.mark.django_db
@enabled
def test_a_second_item_in_the_same_form_keeps_its_own_steps(db):
    add = clicked("Add Item", "#app-item-add")

    def item(hs):
        return typed("HS *", hs, "sem:input:Item › HS *", section="Item")

    steps = _steps(recording("two-items"),
                   _tab("Item"), add, item("3924"), item("3924100000"), clicked("▣ Save Item", "#app-item-save"),
                   add, item("7318150000"), clicked("▣ Save Item", "#app-item-save"), route=MDA)
    assert [step["value"] for step in steps if step["action"] == "type"] == ["3924100000", "7318150000"]


@pytest.mark.django_db
@enabled
def test_an_option_button_is_named_by_the_option_chosen_last(db):
    def option(label, value):
        return {"action": "toggle", "control_kind": "radio", "control_id": "[name=approval-term]",
                "label": label, "selection": value, "section": "Approval Term"}

    [step] = _steps(recording("radio"), option("New Master Request", "master"),
                    option("New Consignment Request", "consignment"), route=PREPARATION)
    assert (step["title"], step["value"]) == ("Choose New Consignment Request", "consignment")
    assert step["instruction"] == "In Approval Term, choose New Consignment Request."
