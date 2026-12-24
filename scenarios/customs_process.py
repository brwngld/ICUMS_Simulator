"""The customs steps a submitted BOE goes through (Customs Response tab).

The order and wording follow ICUMS's Processing History. The first three steps
are the system's own; officers record the rest one at a time. Until an officer
platform exists, the instructor's Customs desk stands in for the officers.
"""

from dataclasses import dataclass

from django.db import transaction


@dataclass(frozen=True)
class CustomsStep:
    number: int
    process: str
    action: str
    work: str


CUSTOMS_STEPS = tuple(CustomsStep(number, *step) for number, step in enumerate((
    ("BOE Received", "BOE Received", "The system issues the BOE number."),
    ("Assigned", "Assign Classification Officer", "The system assigns the BOE to a classification officer."),
    ("Accepted", "", "Customs accepts the BOE for processing."),
    ("Verified", "Register Classification Result", "Check each HS code against the attached documents and the BOE form."),
    ("Verified", "Assign Valuation Officer", "The system picks a valuation officer, who assigns the value."),
    ("Verified", "Register Verification Result", "Register what the classification and valuation officers have done."),
    ("Verified", "Assign Verification Approval Supervisor", "The supervisor checks that both officers' work follows customs law."),
    ("Verified", "Risk Selectivity", "Choose the risk colour from the HS codes and other factors, such as whether the duty is what customs expects."),
    ("Assessed", "Assessment", "Open the Assessment tab and the duty payable to the student."),
), start=1))
AUTOMATIC_STEPS = CUSTOMS_STEPS[:3]
RISK_STEP = 8
RISK_COLOURS = ("Green", "Yellow", "Red")

# Simple Amendment (2026-12-19, from Bernard's ICUMS Processing History).
# Any officer may send a Correction Query once the BOE is accepted; the declarant
# answers with a Simple Amendment, which Customs approves or rejects. The
# verification approval supervisor may call the work back (Pick) after Risk
# Selectivity; a query after that makes the officers register their results
# again once the amendment is approved, ending in a new Risk Selectivity.
VERIFIED = "Verified"
QUERY_ACTION = "Correction Query"
AMENDMENT_RECEIVED = "Simple Amendment Received"
APPROVE_ACTION = "Approve Simple Amendment"
REJECT_ACTION = "Reject Simple Amendment"
PICK_ACTION = "Pick Verification Approval Supervisor"
ACCEPTED_STEP, CLASSIFICATION_STEP, ASSESSMENT_STEP = 3, 4, 9
REDO_STEPS = (4, 6, 7, 8)
_SPECIAL_ACTIONS = (QUERY_ACTION, AMENDMENT_RECEIVED, APPROVE_ACTION, REJECT_ACTION, PICK_ACTION)


def process_state(declaration):
    """Where the BOE stands, read from its Processing History in order.

    ``done``: the step numbers recorded since the last re-registration;
    ``query_open``: a Correction Query waits for an approved Simple Amendment;
    ``amendment_waiting``: a Simple Amendment waits for Customs' answer;
    ``picked``: the supervisor called the work back and no amendment has been approved since.
    """
    done, picked, query_open, waiting = set(), False, False, False
    events = sorted(declaration.stage_events.all(), key=lambda event: (event.created_at, event.pk))
    for event in events:
        if event.name == PICK_ACTION:
            picked = True
        elif event.name == QUERY_ACTION:
            query_open = True
        elif event.name == AMENDMENT_RECEIVED:
            waiting = True
        elif event.name == APPROVE_ACTION:
            waiting = query_open = False
            if picked:
                done.difference_update(REDO_STEPS)
                picked = False
        elif event.name == REJECT_ACTION:
            waiting = False
        else:
            for step in CUSTOMS_STEPS:
                # Events from before the process was stored carry the action alone.
                if event.name == step.action and event.process in ("", step.process):
                    done.add(step.number)
                    break
    return {"done": done, "picked": picked, "query_open": query_open, "amendment_waiting": waiting}


def query_waits_for_declarant(declaration):
    """Whether Customs sent a Correction Query the declarant has not answered with a Simple Amendment."""
    state = process_state(declaration)
    return state["query_open"] and not state["amendment_waiting"]


class CustomsStepError(Exception):
    """The step cannot be recorded; the message is shown to the instructor."""


def receive_boe(declaration, user):
    """Record the system's own steps as a BOE is submitted."""
    from .models import BoeStageEvent

    for step in AUTOMATIC_STEPS:
        BoeStageEvent.objects.create(
            declaration=declaration, process=step.process, name=step.action,
            created_by=user if step.number == 1 else None,
        )


def next_step(declaration):
    """The first step not recorded yet; None once the BOE is assessed or while a query or amendment waits."""
    if declaration.status != declaration.Status.SUBMITTED:
        return None
    state = process_state(declaration)
    if state["query_open"] or state["amendment_waiting"]:
        return None
    return next((step for step in CUSTOMS_STEPS if step.number not in state["done"]), None)


def can_query(declaration, state=None):
    """An officer may send a Correction Query once the BOE is accepted, until it is assessed."""
    if declaration.status != declaration.Status.SUBMITTED:
        return False
    state = state or process_state(declaration)
    return ACCEPTED_STEP in state["done"] and not state["query_open"] and not state["amendment_waiting"]


def can_pick(declaration, state=None):
    """The supervisor may call the work back after Risk Selectivity, before Assessment."""
    if declaration.status != declaration.Status.SUBMITTED:
        return False
    state = state or process_state(declaration)
    return (RISK_STEP in state["done"] and not state["picked"]
            and not state["query_open"] and not state["amendment_waiting"])


def send_query(declaration_id, user, remarks):
    from .models import BoeDeclaration, BoeStageEvent

    remarks = str(remarks or "").strip()
    if not remarks:
        raise CustomsStepError("Write the correction the declarant must make.")
    with transaction.atomic():
        declaration = BoeDeclaration.objects.select_for_update().get(pk=declaration_id)
        if not can_query(declaration):
            raise CustomsStepError("A Correction Query can't be sent now. The page now shows where the BOE is.")
        BoeStageEvent.objects.create(declaration=declaration, process=VERIFIED, name=QUERY_ACTION,
                                     remarks=remarks[:5000], created_by=user)


def pick_supervisor(declaration_id, user):
    from .models import BoeDeclaration, BoeStageEvent

    with transaction.atomic():
        declaration = BoeDeclaration.objects.select_for_update().get(pk=declaration_id)
        if not can_pick(declaration):
            raise CustomsStepError("The work can't be called back now. The page now shows where the BOE is.")
        BoeStageEvent.objects.create(declaration=declaration, process=VERIFIED, name=PICK_ACTION, created_by=user)


def record_step(declaration_id, user, number, risk=""):
    """Record the BOE's next step.

    ``number`` is the step the officer was shown, so a second click or an
    out-of-date page never records the step after it.
    """
    from .models import BoeDeclaration, BoeStageEvent

    with transaction.atomic():
        declaration = BoeDeclaration.objects.select_for_update().get(pk=declaration_id)
        step = next_step(declaration)
        if step is None or step.number != number:
            raise CustomsStepError("This step was already recorded. The page now shows where the BOE is.")
        if step.number == RISK_STEP and risk not in RISK_COLOURS:
            raise CustomsStepError("Choose the risk colour first.")
        remarks = ""
        if step.number == RISK_STEP:
            # A second Risk Selectivity, after an amendment, is marked as in ICUMS.
            again = declaration.stage_events.filter(name=step.action).exists()
            remarks = f"[Re-Selectivity] {risk}" if again else risk
        # Saving the Assessment step assesses the declaration (BoeStageEvent.save).
        BoeStageEvent.objects.create(
            declaration=declaration, process=step.process, name=step.action,
            remarks=remarks, created_by=user,
        )
    return step


def _paid_rows(declaration):
    """A "Paid" row for each bill paid. They come from the bills, so an undone payment takes its rows with it."""
    from .models import BoeBill

    names = {BoeBill.Kind.ASSOCIATION: "CHA Association Levy"}
    rows = []
    # Bills list the levy first; reversed, it ends up above the General bill paid with it.
    for bill in reversed(declaration.bills.filter(received_at__isnull=False).prefetch_related("payments__paid_by")):
        payment = next(iter(bill.payments.all()), None)
        amount = f"{bill.amount:,.2f}".removesuffix(".00")
        rows.append({
            "at": bill.received_at, "process": "Paid", "action": "",
            "remarks": f"[{names.get(bill.kind, bill.get_kind_display())}] [{bill.number}] [{amount}]",
            "by": payment.paid_by if payment else None,
        })
    return rows


def processing_history(declaration):
    """Processing History rows, newest first: the customs steps and the bills paid."""
    rows = [
        {"at": event.created_at, "process": event.process or event.name, "action": event.name, "remarks": event.remarks, "by": event.created_by}
        for event in declaration.stage_events.select_related("created_by")
    ]
    rows = sorted(rows + _paid_rows(declaration), key=lambda row: row["at"])
    return [{"number": number, **row} for number, row in enumerate(rows, start=1)][::-1]
