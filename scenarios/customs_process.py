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
    """The first step not recorded yet, or None once the BOE is assessed."""
    if declaration.status != declaration.Status.SUBMITTED:
        return None
    events = list(declaration.stage_events.all())
    for step in CUSTOMS_STEPS:
        # Events from before the process was stored carry the action alone.
        if not any(event.name == step.action and event.process in ("", step.process) for event in events):
            return step
    return None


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
        # Saving the Assessment step assesses the declaration (BoeStageEvent.save).
        BoeStageEvent.objects.create(
            declaration=declaration, process=step.process, name=step.action,
            remarks=risk if step.number == RISK_STEP else "", created_by=user,
        )
    return step


def processing_history(declaration):
    """Processing History rows, newest first."""
    events = list(declaration.stage_events.select_related("created_by"))
    return [
        {"number": number, "at": event.created_at, "process": event.process or event.name,
         "action": event.name, "remarks": event.remarks, "by": event.created_by}
        for number, event in enumerate(events, start=1)
    ][::-1]
