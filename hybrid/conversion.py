"""Demonstration-to-lesson conversion (Stage 2B, Import-UCR foundation).

A stopped recording is an authoring draft: its timeline already names the
screens the demonstration drove, the record it saved and — since the scoped
submit service — the draft → submitted transition. This module turns that
timeline into *proposed* activities and, on the instructor's explicit
confirmation, into ordinary ``PracticalStep``/``VerificationCondition`` rows
on the same draft lesson — nothing more. The verification engine, the lesson
builder and every student surface are untouched: converted steps are exactly
the rows the editor's own forms create, and publication readiness judges them
like any other step.

Rules the service enforces:

- **Proposal is a read.** ``proposals_for`` never writes, and never surfaces a
  demonstration record's id or payload values — only route names, registry
  labels and the regime *code* the timeline captured travel to the review
  interface.
- **One step per action.** Every screen opened, field filled, option chosen,
  popup row picked and button clicked is a proposed step, in the order the
  instructor did it, grouped by screen and form section, with the value that
  goes in. A click that saved a record is checked against that record; one
  that opened a screen, by the screen opening. Numbers the simulator issued
  are never written into a step: a learner gets their own.
- **Missing capture is named, not papered over.** ``capture_warnings``
  reports what the timeline cannot evidence, so a recording without a
  submission can never quietly become a lesson presented as complete.
- **Every proposal is traceable.** Each carries the ``evidence`` — the event
  sequences and action codes — that grounds it, and the apply audit record
  maps every created step to its evidence.
- **Application is explicit, once, and all-or-nothing.** Steps are created
  only from the server's own re-derived proposals (a submitted id that is not
  one of them is refused), every field passes ``StepForm`` exactly as the
  editor would validate it, and one ``AuditEvent`` per session — written in
  the same transaction, under a row lock on the session — is what makes a
  second application of the same recording a refusal instead of a duplicate.
"""
import re

from django.db import transaction
from django.utils import timezone

from audit.models import AuditEvent
from scenarios.bindings import STEP_RECORD_SCREENS, STEP_SCREENS, VERIFY_RECORDS

from .demonstrations import (
    DemonstrationError,
    authorized_instructor,
    recording_enabled,
)
from .forms import StepForm
from .models import DemonstrationSession, PracticalStep, VerificationCondition

#: The audit record that marks a recording as converted. Append-only, written
#: inside the apply transaction, and the duplicate-application gate.
CONVERSION_ACTION_CODE = "demonstration.converted"
CONVERSION_TARGET_TYPE = "hybrid_demonstrationsession"

#: How far (in timeline positions) a save may sit from the click that caused
#: it. Clicks reach the server in batches while saves are written at once, so
#: the click can land just before or just after its own save.
_SAVE_CLICK_REACH = 40

_RECORD_EVENTS = ("record_created", "record_updated")
_CLICK_KINDS = ("button", "link")
_ATTACHED_FILE = re.compile(r"\battach(ed)? file\b", re.IGNORECASE)
_FIELD_ACTIONS = ("type", "choose", "tick", "attach")
#: A button that starts another row or item, and one that opens a search popup.
_ADDS = re.compile(r"\W*add\b", re.IGNORECASE)
_OPENS_SEARCH = re.compile(r"(search|click to select)\b", re.IGNORECASE)

#: The tabs of the tabbed forms (2026-12-22). A tab only passed through is no step.
_APPLICATION_TABS = frozenset({"General", "Transport", "Invoice", "Item", "Approval", "Confirmation"})
_BOE_TABS = frozenset({"General", "BL/AWB", "Invoice", "Documents", "Item", "Summary", "Tax",
                       "Customs Response", "Assessment", "Bill of Tax"})
_TABS = {
    "consignment-application-create": _APPLICATION_TABS, "mda-consignment-application": _APPLICATION_TABS,
    "boe-declaration": _BOE_TABS, "boe-amendment": _BOE_TABS,
}
#: Tabs opened to be read: looking at one is the step.
_READING_TABS = frozenset({"Customs Response", "Assessment", "Bill of Tax"})


def _screen_label(route):
    return STEP_SCREENS.get(route, route)


def _label(text):
    """A control's visible label without the required-field star."""
    return (text or "").strip().rstrip("*").strip()


def _condition(condition):
    """The proposed verification as the review interface and apply both read it."""
    if condition.get("kind") == "screen_opened":
        return {"kind": "screen_opened", "record_kind": "", "required_status": "", "expected_fields": {}}
    return {
        "kind": "saved_record",
        "record_kind": condition["record_kind"],
        "required_status": condition["required_status"],
        "expected_fields": condition.get("expected_fields") or {},
    }


def _condition_label(condition):
    if condition.get("kind") == "screen_opened":
        return "The step's simulator screen has been opened"
    record_model, record_label = VERIFY_RECORDS[condition["record_kind"]]
    statuses = dict(record_model._meta.get_field("status").choices)
    return f"A {record_label} saved as “{statuses.get(condition['required_status'], condition['required_status'])}”"


def _issued_numbers(session):
    """Every number the simulator issued to this recording's records (temp
    no, UCR no, application no, declaration no …). A learner gets their own,
    so a step never tells them to type the instructor's."""
    from scenarios.demonstration_ucr import demonstration_ucrs

    numbers = set()
    for kind, (model, _label_text) in VERIFY_RECORDS.items():
        rows = demonstration_ucrs(session) if kind == "ucr" else model.all_objects.filter(demonstration_session=session)
        issued = [
            field.name for field in model._meta.fields
            if not field.editable and not field.is_relation and field.get_internal_type() == "CharField"
        ]
        for values in rows.values_list(*issued) if issued else ():
            numbers.update(str(value) for value in values if value)
    # A record deleted while recording is known only by the events it left.
    for payload in session.events.filter(event_type__in=_RECORD_EVENTS).values_list("payload", flat=True):
        numbers.update(str(payload[key]) for key in ("application_no", "job_no", "declaration_no") if payload.get(key))
    return numbers


def _own_row(label, issued):
    """What a list's option button selects, when its label names a record by an issued number
    ("Select MDA application …" → "MDA application"); ``None`` for any other option button."""
    words = label.split()
    if not any(word in issued for word in words):
        return None
    return re.sub(r"^select\b\s*", "", " ".join(word for word in words if word not in issued), flags=re.IGNORECASE) or "record"


#: Actions that leave no saved status to check: what a declarant does to a submitted BOE, an amended
#: UCR (submitted before and after), and a deleted record (2026-12-22).
UNCHECKED_ACTIONS = frozenset({
    "ucr.amended", "consignment.deleted", "mda.deleted", "boe.deleted",
    "boe.objected", "boe.cancellation_requested",
    "boe.amendment_started", "boe.amendment_saved", "boe.amendment_submitted", "boe.amendment_deleted",
})


def _record_condition(session, event):
    """The saved-record check a recorded save or submit grounds."""
    kind = event.record_kind
    if kind not in VERIFY_RECORDS or event.action_code in UNCHECKED_ACTIONS:
        return None
    submitted = event.payload.get("result_status") == "submitted"
    if kind == "mda":
        # IDF and GSA applications approve on submission; every other one
        # lands on SU. The recorded request's own status is the evidence.
        from scenarios.models import MdaConsignmentRequest

        record = MdaConsignmentRequest.all_objects.filter(demonstration_session=session).first()
        required = (record.status if record else "SU") if submitted else "DR"
    elif kind == "opt":
        # An Opt In/Out request is SU once submitted and AP once its bill is
        # paid (recorded as "updated"); it has no draft.
        required = "SU" if submitted else "AP"
    elif event.action_code == "boe.accepted":
        required = "accepted"
    else:
        required = "submitted" if submitted else "draft"
    return {"kind": "saved_record", "record_kind": kind, "required_status": required, "expected_fields": {}}


def _record_outcome(condition):
    record_model, record_label = VERIFY_RECORDS[condition["record_kind"]]
    statuses = dict(record_model._meta.get_field("status").choices)
    label = record_label[:1].upper() + record_label[1:]
    return f"{label} is saved as {statuses.get(condition['required_status'], condition['required_status'])}."


class _Step:
    """One proposed step while the timeline is read; becomes a proposal dict."""

    def __init__(self, action, screen, section="", target="", label="", value="", evidence=()):
        self.action = action
        self.screen = screen
        self.section = section
        self.target = target
        self.label = label
        self.value = value
        self.evidence = list(evidence)
        self.opens = None          # the screen a click opens
        self.condition = None
        self.record_outcome = ""
        self.searches = []         # what was typed to find a popup row
        self.notes = []            # other notes, such as a popup opening
        self.fills = {}            # what the page filled in by itself: key → (section, label, value)
        self.own_number = False    # the value is a number the system issues
        self.radio = False         # an option button: its label is the choice, its value a code
        self.tab = False           # a click on a tab of the form

    def texts(self):
        label, value = self.label, self.value
        where = f"In {self.section}, " if self.section and self.action in _FIELD_ACTIONS else ""
        if self.action == "open":
            screen = _screen_label(self.screen)
            title, instruction, outcome = f"Open {screen}", f"Open the {screen} screen.", f"The {screen} screen is open."
        elif self.action == "type":
            title = f"Type {label}"
            if self.own_number:
                instruction = f"{where}type the number your earlier step gave you in {label}."
                outcome = f"{label} shows your number."
            else:
                instruction = f"{where}type “{value}” in {label}."
                outcome = f"{label} shows “{value}”."
        elif self.action == "choose" and self.own_number:
            title, instruction = f"Select your {label}", f"In the list, select your own {label}."
            outcome = f"Your {label} is selected."
        elif self.action == "choose" and self.radio:
            title, instruction, outcome = f"Choose {label}", f"{where}choose {label}.", f"{label} is chosen."
        elif self.action == "choose":
            title, instruction, outcome = f"Choose {label}", f"{where}choose “{value}” in {label}.", f"{label} shows “{value}”."
        elif self.action == "tick":
            on = value != "unchecked"
            verb = "Tick" if on else "Untick"
            title, instruction = f"{verb} {label}", f"{where}{verb.lower()} {label}."
            outcome = f"{label} is {'ticked' if on else 'not ticked'}."
        elif self.action == "attach":
            # The learner attaches a file of their own; the demonstration's
            # file name is not theirs to type.
            title, instruction, outcome = f"Attach a file in {label}", f"{where}attach a file in {label}.", f"{label} has a file attached."
        elif self.action == "pick":
            search = f"search with {', '.join(self.searches)}, then " if self.searches else ""
            title = f"Pick {value}"
            instruction = f"In the {label} popup, {search}pick “{value}”."
            outcome = f"“{value}” is picked."
        else:  # click
            title, instruction = f"Click {label}", f"Click “{label}”."
            if self.record_outcome:
                outcome = self.record_outcome
            elif self.opens:
                outcome = f"The {_screen_label(self.opens)} screen opens."
            else:
                outcome = "" if (self.notes or self.fills) else f"The simulator responds to {label}."
        if instruction[:1].islower():
            instruction = instruction[:1].upper() + instruction[1:]
        # A label that ends in a full stop ("Tel. No.") ends the sentence too.
        if instruction.endswith(".."):
            instruction = instruction[:-1]
        outcome = " ".join(part for part in (outcome, *self.notes, *self.fill_notes()) if part)
        return title[:180], instruction, outcome

    def fill_notes(self):
        """What the page filled in by itself, one note per form section: a
        single field reads "Country fills in: GH."; several in one section
        read "Service Provider fills in: Declarant Code RD438419; …"."""
        sections = {}
        for section, label, value in self.fills.values():
            sections.setdefault(section, []).append((label, value))
        notes = []
        for section, items in sections.items():
            if len(items) == 1:
                label, value = items[0]
                notes.append(f"{label} fills in: {value}." if value else f"{label} fills in.")
            else:
                parts = "; ".join(f"{label} {value}" if value else label for label, value in items)
                notes.append(f"{section or 'The form'} fills in: {parts}.")
        return notes

    def proposal(self):
        title, instruction, outcome = self.texts()
        spec = _condition(self.condition) if self.condition else None
        first = min((event.sequence for event in self.evidence), default=0)
        return {
            "id": f"{self.action}:{first}",
            "screen": self.screen,
            "screen_label": _screen_label(self.screen),
            "section": self.section,
            "action": self.action,
            "target": self.target,
            "value": "" if self.own_number else self.value,
            "title": title,
            "instruction": instruction,
            "outcome": outcome,
            "hint": "",
            "has_condition": spec is not None,
            "condition": spec,
            "condition_label": _condition_label(spec) if spec else "",
            "evidence": [
                {"sequence": event.sequence, "action_code": event.action_code}
                for event in sorted(self.evidence, key=lambda item: item.sequence)
            ],
        }


def _timeline(session):
    """The recording's events in the order the instructor did them.

    Since 2026-12-09 the recorder stamps each action with when it happened,
    so a click that reached the server after the save or page it caused is
    put back before it. Server-written events (page opens, saves) happen when
    they are written. A recording made before the stamp keeps the order the
    server received it in.
    """
    events = list(session.events.order_by("sequence"))
    if not any(event.occurred_at for event in events):
        return events, False
    return sorted(events, key=lambda event: (event.occurred_at or event.created_at, event.sequence)), True


def _pair_saves_with_clicks(events, timed=False):
    """Which click caused each recorded save: the nearest button click.

    In a timed recording that is the last button click before the save; in an
    older one, whose clicks may have arrived late, the nearest either side.
    Returns ``{click_pk: [record events]}`` and the set of earlier clicks of
    the same button that saved nothing (a Save pressed before the form was
    complete), which the guide leaves out.
    """
    position = {event.pk: index for index, event in enumerate(events)}
    clicks = [
        event for event in events
        if event.event_type == "interaction" and event.action_code == "activate"
        and event.payload.get("control_kind") == "button"
    ]
    paired = {}
    for record in (event for event in events if event.event_type in _RECORD_EVENTS):
        if timed:
            before = [click for click in clicks if position[click.pk] < position[record.pk]]
            near = before[-1] if before else None
            if near is not None and position[record.pk] - position[near.pk] <= _SAVE_CLICK_REACH:
                paired.setdefault(near.pk, []).append(record)
            continue
        free = [click for click in clicks if click.pk not in paired]
        near = min(free, key=lambda click: abs(click.sequence - record.sequence), default=None)
        if near is None or abs(near.sequence - record.sequence) > _SAVE_CLICK_REACH:
            near = min(clicks, key=lambda click: abs(click.sequence - record.sequence), default=None)
            if near is None or abs(near.sequence - record.sequence) > _SAVE_CLICK_REACH:
                continue
        paired.setdefault(near.pk, []).append(record)
    by_pk = {click.pk: click for click in clicks}
    saving = {(by_pk[pk].route_name, by_pk[pk].payload.get("control_id")): position[pk] for pk in paired}
    failed = {
        click.pk for click in clicks
        if click.pk not in paired
        and position[click.pk] < saving.get((click.route_name, click.payload.get("control_id")), -1)
    }
    return paired, failed


_POPUP_BUTTONS = ("search", "reset")
_CLOSES_POPUP = re.compile(r"close\b", re.IGNORECASE)


def _drop_unused_popup(steps):
    """Remove a popup's steps when it was closed without a pick.

    The popup was opened by a "Search …" button (the popup's own Search and
    Reset buttons are just "Search"/"Reset"). Everything from that opener on
    — the opener, the popup's fields and its button presses — did nothing
    the learner needs, so it is dropped. Without such an opener nothing is
    removed.
    """
    for index in range(len(steps) - 1, -1, -1):
        step = steps[index]
        if step.condition or step.action not in ("type", "choose", "click"):
            return
        label = step.label.strip().lower()
        if step.action == "click" and not step.section and label.startswith("search") and label not in _POPUP_BUTTONS:
            del steps[index:]
            return


def _entered_again(steps, index):
    """Whether the form of ``steps[index]`` was opened again since for another row: the Add button
    before it was pressed once more. Its fields are then another item's, not a correction."""
    adds = {step.target for step in steps[:index] if step.action == "click" and _ADDS.match(step.label)}
    return any(step.action == "click" and step.target in adds for step in steps[index + 1:])


def _earlier_pick(steps, target):
    """The pick this search popup made before on this screen visit, for the same field; or ``None``.

    ``steps[-1]`` is the button that has just opened the popup again."""
    opener = steps[-1] if steps else None
    if opener is None or opener.action != "click" or opener.condition or not _OPENS_SEARCH.match(opener.label):
        return None
    for index in range(len(steps) - 2, 0, -1):
        step, before = steps[index], steps[index - 1]
        if step.action == "open":
            return None
        if (step.action == "pick" and step.target == target and step.screen == opener.screen
                and before.action == "click" and before.target == opener.target):
            return None if _entered_again(steps, index) else step
    return None


def _without_passing_tabs(steps):
    """Leave out a tab clicked on the way to another, and a return to the tab still open."""
    kept = []
    for index, step in enumerate(steps):
        if step.tab and not step.condition and not step.opens:
            after = steps[index + 1] if index + 1 < len(steps) else None
            if after and after.tab and after.screen == step.screen and step.label not in _READING_TABS:
                continue
            # Filling fields and search popups leave the tab where it is; a save may move on.
            back = next((item for item in reversed(kept) if item.action not in (*_FIELD_ACTIONS, "pick")
                         and not (item.action == "click" and _OPENS_SEARCH.match(item.label))), None)
            if back is not None and back.tab and back.target == step.target and back.screen == step.screen:
                continue
        kept.append(step)
    return kept


def proposals_for(session):
    """One proposed step per thing the instructor did, in the order they did it.

    Opening a screen, typing in a field, choosing an option, ticking a box,
    picking a row in a popup list and clicking a button each become a step.
    Typing in a field again, or picking for it again, keeps the last value;
    a tab only passed through is left out; what a popup search typed folds
    into the pick; what the page filled in by itself becomes a note on
    the step that caused it; a click that saved nothing before the same
    button saved is left out. A click that saved a record is checked against
    the saved record; a click that opened a screen is checked by the screen
    opening. Numbers the simulator issued are never written into a step.
    """
    events, timed = _timeline(session)
    issued = _issued_numbers(session)
    paired, failed = _pair_saves_with_clicks(events, timed)
    attached = {record.pk for records in paired.values() for record in records}

    steps = []
    bindable = None          # the last screen a step can point the learner at
    current = None           # the screen the instructor was last on
    seen_navigation = False

    def screen_for(route):
        return route if route in STEP_SCREENS else bindable

    def field_step(target, screen):
        """The step still open for this field on this screen visit, if any."""
        for index in range(len(steps) - 1, -1, -1):
            step = steps[index]
            if step.action == "open":
                return None
            if step.target == target and step.action in _FIELD_ACTIONS and step.screen == screen:
                return None if _entered_again(steps, index) else step
        return None

    shown_fills = {}         # the value each self-filled field last showed in a note

    picked_again = None      # an earlier pick just given a new value, while the page fills its fields
    previous_event = None
    for event in events:
        payload = event.payload or {}
        if not payload.get("source"):
            picked_again = None
        prior, previous_event = previous_event, event
        # Just after a save: the save itself, or the click that made it when
        # the click reached the server after the save did.
        after_save = prior is not None and (
            prior.event_type in _RECORD_EVENTS
            or bool(steps and steps[-1].condition and steps[-1].condition.get("kind") == "saved_record"
                    and any(item.pk == prior.pk for item in steps[-1].evidence if hasattr(item, "event_type")))
        )
        if event.event_type == "navigation":
            route = event.route_name
            previous, current = current, route
            first, seen_navigation = not seen_navigation, True
            saved_last = after_save and steps and steps[-1].condition and steps[-1].condition["kind"] == "saved_record"
            cloned = saved_last and any(getattr(item, "action_code", "") == "ucr.cloned" for item in steps[-1].evidence)
            if route not in STEP_SCREENS or (route in STEP_RECORD_SCREENS and saved_last) or cloned:
                # A screen no step can name, or a record's own screen a save
                # moved to: the save's step already covers it. Clone opens the
                # new draft in Create UCR, which a learner must not open afresh.
                if saved_last:
                    steps[-1].evidence.append(event)
                if route in STEP_SCREENS:
                    bindable = route
                continue
            bindable = route
            if route == previous or (first and route == "simulator-portal"):
                continue  # a reload, or the screen the simulator opens on
            last = steps[-1] if steps else None
            if last and last.action == "click" and not last.opens and not last.condition and last.screen != route:
                last.opens, last.screen = route, route
                last.condition = {"kind": "screen_opened"}
                last.evidence.append(event)
                continue
            step = _Step("open", route, evidence=[event])
            step.condition = {"kind": "screen_opened"}
            steps.append(step)
            continue

        if event.event_type in _RECORD_EVENTS:
            if event.pk in attached:
                continue
            # A save no click accounts for still gets its step.
            screen = screen_for(event.route_name) or screen_for(current)
            condition = _record_condition(session, event)
            if not screen or condition is None:
                continue
            label = "Submit" if event.payload.get("result_status") == "submitted" else "Save"
            step = _Step("click", screen, label=label, evidence=[event])
            step.condition, step.record_outcome = condition, _record_outcome(condition)
            steps.append(step)
            continue

        if event.event_type != "interaction":
            continue
        kind = payload.get("control_kind", "")
        label = _label(payload.get("label"))
        section = (payload.get("section") or "").strip()
        target = payload.get("control_id", "")
        screen = screen_for(event.route_name)
        if not screen:
            continue
        value = payload.get("selection") or payload.get("value") or ""

        if payload.get("source"):
            # Filled in by the page: a note on the step that caused it. A
            # number the system issued is named without its value. A field
            # the page clears and fills again, or fills with the value it
            # already showed, adds nothing: only the last new value is noted.
            if picked_again is not None and value:
                # What was typed in this field between the two picks did not last.
                after = steps.index(picked_again) + 1
                for gone in [step for step in steps[after:] if step.action in ("type", "choose")
                             and step.target == target and step.screen == screen]:
                    picked_again.evidence.extend(gone.evidence)
                    steps.remove(gone)
            if steps and label:
                last = picked_again or steps[-1]
                if last.action == "pick" and not last.section and section:
                    # A pick belongs with the field it fills, and so does the
                    # button that opened its popup.
                    last.section = section
                    opener = steps[steps.index(last) - 1] if steps.index(last) else None
                    if opener and opener.action == "click" and not opener.section and not opener.condition:
                        opener.section = section
                last.evidence.append(event)
                key = target or f"{section}|{label}"
                if value and shown_fills.get(key) != value:
                    shown = None if (value in issued or last.record_outcome) else value
                    last.fills[key] = (section, label, shown)
                    shown_fills[key] = value
            continue

        if event.action_code == "activate" and kind in _CLICK_KINDS:
            if event.pk in failed:
                continue
            last = steps[-1] if steps else None
            if (not timed and kind == "link" and last and last.action == "open" and len(last.evidence) == 1
                    and event.route_name != last.screen):
                # The navigation reached the server before the click that caused it.
                last.action, last.target, last.label, last.opens = "click", target, label, last.screen
                last.section = section
                last.evidence.append(event)
                continue
            if kind == "button" and _CLOSES_POPUP.match(label) and event.pk not in paired:
                # A popup closed without a pick did nothing: drop the button
                # that opened it and everything done inside it (2026-12-09).
                _drop_unused_popup(steps)
                continue
            step = _Step("click", screen, section, target, label, evidence=[event])
            step.tab = target.startswith("sem:button:") and label in _TABS.get(event.route_name, ())
            records = paired.get(event.pk, [])
            if records:
                step.evidence.extend(records)
                condition = _record_condition(session, records[-1])
                if condition:
                    step.condition, step.record_outcome = condition, _record_outcome(condition)
            steps.append(step)
            continue

        if event.action_code == "pick":
            # Steps typed into this popup's search fold into the pick.
            # A popup's own buttons (Search) may sit outside its titled
            # section, so the run reaches back to the popup's first field.
            run = len(steps)
            while (run > 0 and steps[run - 1].section in (label, "") and not steps[run - 1].condition
                   and steps[run - 1].action in ("type", "choose", "click")):
                run -= 1
            start = next((index for index in range(run, len(steps)) if steps[index].section == label), len(steps))
            searches, absorbed = [], []
            for gone in steps[start:]:
                absorbed.extend(gone.evidence)
                if gone.action in ("type", "choose") and gone.value:
                    searches.append(f"{gone.label} “{gone.value}”")
            del steps[start:]
            value = re.sub(r"^\d+ · ", "", value)  # the list's row number
            opener = steps[-1] if steps else None
            earlier = _earlier_pick(steps, target)
            if earlier is not None:
                # Picked again for the same field: one step, with the last choice.
                earlier.value, earlier.searches = value, searches
                earlier.evidence.extend([*opener.evidence, *absorbed, event])
                steps.pop()
                picked_again = earlier
                continue
            step = _Step("pick", screen, opener.section if opener else "", target, label, value, evidence=[*absorbed, event])
            step.searches = searches
            if opener and opener.action == "click" and not opener.condition and not opener.notes:
                opener.notes.append(f"The {label} popup opens.")
            steps.append(step)
            continue

        action = {"select": "choose", "radio": "choose", "checkbox": "tick", "file": "attach"}.get(kind)
        if action is None and kind == "input" and _ATTACHED_FILE.search(label):
            action = "attach"  # recorded before file inputs had their own kind
        if action is None and kind in ("input", "textarea", "search"):
            action = "type"
        if action is None or (action != "tick" and not value):
            continue
        own_row = _own_row(label, issued) if kind == "radio" else None
        # Each file attached is its own step, even in a column of like inputs.
        existing = None if action == "attach" else field_step(target, screen)
        if existing is not None:
            existing.value, existing.own_number = value, value in issued or own_row is not None
            if kind == "radio":
                existing.label = own_row or label  # each option has its own name
            existing.evidence.append(event)
            continue
        step = _Step(action, screen, section, target, own_row or label, value, evidence=[event])
        step.own_number = (action == "type" and value in issued) or own_row is not None
        step.radio = kind == "radio"
        steps.append(step)

    return [step.proposal() for step in _without_passing_tabs(steps)]


def capture_warnings(session):
    """What the recording cannot check, said plainly in the review."""
    if not session.events.filter(event_type__in=_RECORD_EVENTS).exists():
        return ["Nothing was saved while recording, so no step checks a saved form. Record the save too if learners must save."]
    return []



def conversion_session(user, lesson, session_id):
    """The one convertible session: this instructor's, on this lesson, stopped, unexpired.

    Every refusal is a controlled ``DemonstrationError`` the endpoint reports
    as JSON. A session of another lesson, another instructor, or an unknown id
    is the same ``session_gone`` refusal, so the error never confirms that a
    foreign recording exists.
    """
    authorized_instructor(user)
    from onboarding.models import ProgrammeVersion

    if lesson.module.course.programme_version.status != ProgrammeVersion.Status.DRAFT:
        raise DemonstrationError("Activities can only be converted in a draft lesson.", "lesson_not_draft", 403)
    session = DemonstrationSession.objects.filter(pk=session_id, instructor=user, lesson=lesson).first()
    if session is None:
        raise DemonstrationError("No such demonstration recording for this lesson.", "session_gone", 404)
    if session.state != DemonstrationSession.State.STOPPED:
        raise DemonstrationError(
            "Only a stopped recording can be converted. Stop the recording first.",
            "recording_not_stopped",
            409,
        )
    if session.retention_expires_at is not None and session.retention_expires_at <= timezone.now():
        raise DemonstrationError(
            "This recording's retention window has ended; its timeline is no longer available.",
            "session_expired",
            409,
        )
    return session


def _validated_activities(session, activities):
    """Match the submission against the server's own proposals and validate every field.

    The submission is a list of ``{proposal_id, title, instruction, outcome,
    hint, with_condition}`` in the instructor's chosen order. An id that is not
    one of this session's proposals, a repeated id, or a condition request on a
    milestone that proposes none is refused. Everything else is judged by
    ``StepForm`` — the same validation the lesson editor applies.
    """
    proposals = {proposal["id"]: proposal for proposal in proposals_for(session)}
    if not isinstance(activities, list) or not activities:
        raise DemonstrationError("Select at least one activity to convert.", "invalid_activity", 400)
    if len(activities) > len(proposals):
        raise DemonstrationError("More activities were submitted than this recording proposes.", "invalid_activity", 400)

    validated = []
    seen = set()
    for entry in activities:
        if not isinstance(entry, dict):
            raise DemonstrationError("An activity submission is malformed.", "invalid_activity", 400)
        proposal_id = entry.get("proposal_id")
        proposal = proposals.get(proposal_id) if isinstance(proposal_id, str) else None
        if proposal is None:
            raise DemonstrationError(
                "That activity is not part of this recording's proposals.",
                "unsupported_activity",
                400,
            )
        if proposal_id in seen:
            raise DemonstrationError("The same activity was submitted twice.", "invalid_activity", 400)
        seen.add(proposal_id)
        with_condition = entry.get("with_condition") is True
        if with_condition and not proposal["condition"]:
            raise DemonstrationError(
                "That activity has no saved-record proposal to attach.",
                "unsupported_condition",
                400,
            )
        form = StepForm(data={
            "title": entry.get("title") or "",
            "instruction": entry.get("instruction") or "",
            "outcome": entry.get("outcome") or "",
            "hint": entry.get("hint") or "",
            "screen": proposal["screen"],
        })
        if not form.is_valid():
            raise DemonstrationError(
                "An activity is missing required fields: "
                + "; ".join(f"{field}: {'; '.join(errors)}" for field, errors in form.errors.items()),
                "invalid_activity",
                400,
            )
        validated.append((form.save(commit=False), proposal, with_condition))
    return validated


@transaction.atomic
def apply_proposals(user, lesson, session_id, activities, replace=False):
    """Create the selected steps and conditions on the draft lesson, once.

    The session row is locked for the whole transaction so two concurrent
    applications of the same recording serialise: the second one finds the
    audit marker the first one wrote and refuses. The lock reads the session —
    it changes nothing about the recording itself, and the lifecycle's
    compare-and-set version is left exactly as the timeline left it.
    """
    from instructor_portal.views import _unique_slug

    if not recording_enabled():
        raise DemonstrationError("Demonstration recording is not enabled.", "recording_disabled", 403)
    session = conversion_session(user, lesson, session_id)
    # Serialise concurrent conversions of this recording before the marker read.
    DemonstrationSession.objects.select_for_update().get(pk=session.pk)
    if AuditEvent.objects.filter(
        action_code=CONVERSION_ACTION_CODE, target_type=CONVERSION_TARGET_TYPE, target_id=str(session.pk),
    ).exists():
        raise DemonstrationError(
            "This recording has already been converted into lesson steps. "
            "Edit its steps in Review instead.",
            "already_converted",
            409,
        )
    validated = _validated_activities(session, activities)

    if replace:
        # Re-recording: the new steps take the place of the lesson's current
        # ones. A step a practical workflow still uses is protected, and the
        # whole application is refused rather than half-applied.
        from django.db.models import ProtectedError

        try:
            lesson.practical_steps.all().delete()
        except ProtectedError:
            raise DemonstrationError(
                "Some of this lesson's steps are used by a practical workflow, so they can't be replaced.",
                "steps_protected",
                409,
            )

    created = []
    order = lesson.practical_steps.count()
    for step, proposal, with_condition in validated:
        order += 1
        step.lesson = lesson
        step.key = _unique_slug(PracticalStep, "key", step.title or "Activity", lesson=lesson)
        step.order = order
        step.section = proposal["section"][:160]
        step.action = proposal["action"]
        step.target = proposal["target"][:255]
        step.value = proposal["value"]
        step.save()
        condition_spec = proposal["condition"] if with_condition else None
        if condition_spec:
            if condition_spec.get("kind") == "screen_opened":
                condition = VerificationCondition(
                    step=step,
                    kind=VerificationCondition.Kind.SCREEN_OPENED,
                    order=1,
                )
            elif condition_spec.get("kind") == "stage_evidence":
                condition = VerificationCondition(
                    step=step,
                    kind=VerificationCondition.Kind.STAGE_EVIDENCE,
                    expected_fields=condition_spec.get("expected_fields") or {},
                    order=1,
                )
            else:
                condition = VerificationCondition(
                    step=step,
                    kind=VerificationCondition.Kind.SAVED_RECORD,
                    record_kind=condition_spec["record_kind"],
                    required_status=condition_spec["required_status"],
                    expected_fields=condition_spec.get("expected_fields") or {},
                    order=1,
                )
            condition.full_clean()
            condition.save()
        created.append(step)

    AuditEvent.objects.create(
        actor=user,
        action_code=CONVERSION_ACTION_CODE,
        target_type=CONVERSION_TARGET_TYPE,
        target_id=str(session.pk),
        summary=f"Converted {len(created)} demonstration activities into lesson steps.",
        metadata={
            "lesson_id": str(lesson.pk),
            "screens": [step.screen for step in created],
            # Per-step traceability: every created step, mapped to the captured
            # events that ground it. The demonstration timeline remains the
            # authoritative record; this is the authoring-side index into it.
            "evidence": [
                {"title": step.title, "screen": step.screen, "evidence": proposal["evidence"]}
                for step, proposal, _with in validated
            ],
        },
    )
    return created


# --- Assessment versions (2026-12-03) -------------------------------------------


def captured_values(session):
    """What a stopped recording saved, for marking an assessment version.

    For each record kind the session saved, the latest record's checkable
    columns that hold a value: ``[{kind, label, status, status_label,
    fields: [{field, label, value}]}]``. Only columns verification can compare
    exactly are offered (``checkable_fields``); empty ones are left out.
    """
    from scenarios.bindings import checkable_fields
    from scenarios.demonstration_ucr import demonstration_ucrs

    found = []
    for kind, (model, label) in VERIFY_RECORDS.items():
        if kind == "ucr":
            rows = demonstration_ucrs(session)
        else:
            rows = model.all_objects.filter(demonstration_session=session, owner=session.instructor)
        record = rows.order_by("-created_at").first()
        if record is None:
            continue
        statuses = dict(model._meta.get_field("status").choices)
        fields = []
        for name, column_label, _kind in checkable_fields(kind):
            if not model._meta.get_field(name).editable:
                # Numbers the system generates (a UCR's temp no) differ for
                # every learner, so they can never be marked.
                continue
            value = getattr(record, name)
            if value in (None, "") or value is False:
                continue
            fields.append({"field": name, "label": column_label[:1].upper() + column_label[1:], "value": value})
        if kind == "ucr":
            fields.extend(_attached_documents(record))
        found.append({
            "kind": kind,
            "label": label[:1].upper() + label[1:],
            "status": record.status,
            "status_label": str(statuses.get(record.status, record.status)),
            "fields": fields,
        })
    return found


def _attached_documents(record):
    """The UCR's document rows that had a file attached in the recording
    (2026-12-04). Each can be marked: the learner must list the document with
    the same reference and attach a file. Rows without a file are not
    checked."""
    from .assessments import DOCUMENT_FIELD, document_value

    attached = set(record.attachments.values_list("row_index", flat=True))
    fields, seen = [], set()
    for index, row in enumerate(record.documents or []):
        code = str(row.get("code", "")).strip() if isinstance(row, dict) else ""
        if not code or code in seen or index not in attached:
            continue
        seen.add(code)
        name = str(row.get("name", "")).strip()
        fields.append({
            "field": f"{DOCUMENT_FIELD}{code}",
            "label": f"Document {code}{f' ({name})' if name else ''} attached",
            "value": document_value(row),
        })
    return fields


def version_checks(session, selected):
    """The marking for an assessment version: each selected ``kind:field``
    the recording saved, with the value read from the record itself (never
    from the browser) and the status the record was saved with."""
    checks = []
    for record in captured_values(session):
        for item in record["fields"]:
            if f"{record['kind']}:{item['field']}" in selected:
                checks.append({
                    "record_kind": record["kind"],
                    "required_status": record["status"],
                    "field": item["field"],
                    "label": f"{record['label']} · {item['label']}",
                    "value": item["value"],
                })
    return checks
